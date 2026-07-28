"""
Interactive terminal chatbot — simulates the full conversation experience
without starting Streamlit. Useful for quick testing during development.

Usage:
    python scripts/run_chat.py

Commands:
    /history    — show message count in current session
    /clear      — start a new conversation
    /quit       — exit
    Ctrl+C      — exit
"""

import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from dotenv import load_dotenv
load_dotenv()

from langchain_core.messages import BaseMessage
from agents.rag_agent import build_chat_model, stream_chat


def print_banner() -> None:
    print()
    print("╔══════════════════════════════════════════════════════╗")
    print("║          🅿️  LC Parking — Terminal Chat               ║")
    print("║                                                      ║")
    print("║  Commands: /history  /clear  /quit                   ║")
    print("╚══════════════════════════════════════════════════════╝")
    print()


def main() -> None:
    print_banner()

    print("⏳ Loading chat model and tools...")
    chat_model = build_chat_model()
    print("✅ Ready.\n")

    history: list[BaseMessage] = []

    while True:
        try:
            user_input = input("You: ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\n\nGoodbye! 👋")
            break

        if not user_input:
            continue

        if user_input.lower() == "/quit":
            print("\nGoodbye! 👋")
            break

        if user_input.lower() == "/clear":
            history = []
            print("🔄 Conversation cleared. Starting fresh.\n")
            continue

        if user_input.lower() == "/history":
            print(f"📋 History: {len(history)} messages in current session.\n")
            continue

        print("Bot: ", end="", flush=True)
        try:
            gen = stream_chat(user_input, history, chat_model)
            try:
                while True:
                    token = next(gen)
                    print(token, end="", flush=True)
            except StopIteration as e:
                history = e.value  # updated history returned by generator
            print("\n")
        except Exception as e:
            print(f"\n❌ Error: {e}\n")


if __name__ == "__main__":
    main()