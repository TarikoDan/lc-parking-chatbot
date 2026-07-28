"""
Conversational RAG agent for LC Parking chatbot.
Architecture: Chain with tool binding.
"""
from __future__ import annotations

import os
from typing import Any, Generator

from dotenv import load_dotenv
from langchain.chat_models import init_chat_model
from langchain_core.messages import (
    HumanMessage,
    AIMessage,
    SystemMessage,
    ToolMessage,
    BaseMessage, AIMessageChunk,
)
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool

from agents.tools.rag_tool import search_parking_knowledge
from agents.tools.sql_tools import (
    get_parking_prices,
    get_availability,
    create_reservation,
    get_own_reservation,
    cancel_reservation,
)
from agents.promts.prompt_guard import SYSTEM_PROMPT

load_dotenv()
MAX_AGENT_ITERATIONS = int(os.getenv("MAX_AGENT_ITERATIONS", "3"))
# ---------------------------------------------------------------------------
# Tools registry
# ---------------------------------------------------------------------------
TOOLS: list[BaseTool] = [
    search_parking_knowledge,
    get_parking_prices,
    get_availability,
    create_reservation,
    get_own_reservation,
    cancel_reservation,
]

TOOLS_BY_NAME: dict[str, BaseTool] = {t.name: t for t in TOOLS}


# ---------------------------------------------------------------------------
# LLM + tool binding
# ---------------------------------------------------------------------------
def build_chat_model() -> Runnable[Any, AIMessage]:
    """Returns LLM with tools bound. Call once at app startup."""
    chat_model = init_chat_model(
        f"openai:{os.getenv('OPENAI_CHAT_MODEL', 'gpt-5-nano')}",
        temperature=0.2,
    )
    return chat_model.bind_tools(TOOLS)


# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------
def build_prompt() -> ChatPromptTemplate:
    """
    Chat prompt template.
    Slots: {history} ← BaseMessage list | {input} ← current user message
    """
    return ChatPromptTemplate.from_messages([
        SystemMessage(content=SYSTEM_PROMPT),
        MessagesPlaceholder(variable_name="history"),
        ("human", "{input}"),
    ])


# ---------------------------------------------------------------------------
# Tool execution
# ---------------------------------------------------------------------------
def execute_tool_calls(ai_message: AIMessage) -> list[ToolMessage]:
    """
    Executes all tool calls in a single LLM response.
    Returns ToolMessage results to feed back into the message loop.
    """
    results = []

    for tool_call in ai_message.tool_calls:
        tool_name = tool_call["name"]
        tool_args = tool_call["args"]
        tool_id = tool_call["id"]

        tool = TOOLS_BY_NAME.get(tool_name)

        if tool is None:
            content = f"Error: tool '{tool_name}' not found."
        else:
            try:
                content = tool.invoke(tool_args)
            except Exception as e:
                content = f"Error executing {tool_name}: {str(e)}"

        results.append(ToolMessage(content=str(content), tool_call_id=tool_id))

    return results


# ---------------------------------------------------------------------------
# Format messages for LLM call
# ---------------------------------------------------------------------------
def _format_messages(
        user_message: str,
        history: list[BaseMessage],
) -> list[BaseMessage]:
    """Formats history + user input into prompt messages for the LLM."""
    prompt = build_prompt()
    return prompt.format_messages(
        history=history,
        input=user_message,
    )


# ---------------------------------------------------------------------------
# Public API — streaming chat response
# ---------------------------------------------------------------------------
def stream_chat(
        user_message: str,
        history: list[BaseMessage],
        chat_model: Runnable,
) -> Generator[str, None, list[BaseMessage]]:
    """
    Token streaming. Yields text tokens as the LLM generates them.
    Returns (via StopIteration.value):
        list[BaseMessage] — updated history including this exchange.
    """
    messages = list(history)
    history_additions: list[BaseMessage] = [HumanMessage(content=user_message)]

    for iteration in range(MAX_AGENT_ITERATIONS):
        formatted = _format_messages(user_message, messages)

        aggregated: AIMessageChunk | None = None
        text_holder = ""

        for chunk in chat_model.stream(formatted):
            if aggregated is None:
                aggregated = chunk
            else:
                aggregated = aggregated + chunk

            if chunk.content:
                text_holder += chunk.content
                yield chunk.content

        # After stream completes: inspect aggregated message
        final_ai_message = AIMessage(
            content=aggregated.content if aggregated else "",
            tool_calls=aggregated.tool_calls if aggregated else [],
        )

        if not final_ai_message.tool_calls:
            history_additions.append(final_ai_message)
            updated_history = list(history) + history_additions
            return updated_history

        tool_results = execute_tool_calls(final_ai_message)
        history_additions.append(final_ai_message)
        history_additions.extend(tool_results)

        # Feed tool results into messages for next LLM call
        messages = messages + [final_ai_message] + tool_results

    # Safety fallback
    fallback = (
        "I'm having trouble processing your request. "
        "Please try rephrasing or contact support@lc-parking.com."
    )
    yield fallback
    updated_history = list(history) + history_additions + [AIMessage(content=fallback)]
    return updated_history
