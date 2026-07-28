"""
RAGAS evaluation of the RAG pipeline.

Metrics:
  - ContextRecall: retriever fetches all needed chunks
  - ContextPrecision: most relevant chunks ranked highest
  - Faithfulness: answer stays within retrieved context
  - AnswerRelevancy: answer addresses the question

Usage:
    python evaluation/run_eval.py
    python evaluation/run_eval.py --samples 5
    python evaluation/run_eval.py --output evaluation/report.csv
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import warnings
from datetime import datetime

import pandas as pd
from langchain_openai import ChatOpenAI
from ragas.embeddings import LangchainEmbeddingsWrapper
from ragas.llms import LangchainLLMWrapper

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from dotenv import load_dotenv

load_dotenv()

from ragas import evaluate
from ragas.dataset_schema import SingleTurnSample, EvaluationDataset
from ragas.metrics import (
    LLMContextRecall,
    LLMContextPrecisionWithReference,
    Faithfulness,
    AnswerRelevancy,
)
from rag.embeddings import get_embeddings
from rag.retriever import get_retriever

from agents.rag_agent import build_chat_model

DATASET_PATH = os.path.join(os.path.dirname(__file__), "eval_dataset.json")

warnings.filterwarnings(
    "ignore",
    category=DeprecationWarning,
)


def load_dataset(max_samples: int | None = None) -> list[dict]:
    with open(DATASET_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data[:max_samples] if max_samples else data


def get_full_response(question: str, chat_model) -> str:
    from agents.rag_agent import stream_chat
    gen = stream_chat(question, [], chat_model)
    full = ""
    try:
        while True:
            full += next(gen)
    except StopIteration:
        pass
    return full


def build_evaluation_dataset(
        samples: list[dict],
        chat_model,
) -> EvaluationDataset:
    print(f"\n🔄 Running {len(samples)} questions through RAG pipeline...\n")

    retriever = get_retriever()
    eval_samples = []
    total = len(samples)

    for i, item in enumerate(samples, 1):
        question = item["question"]
        ground_truth = item["ground_truth"]

        print(f"  [{i:02d}/{total}] {question[:60]}...")
        t = time.time()

        docs = retriever.invoke(question)
        contexts = [doc.page_content for doc in docs]
        response = get_full_response(question, chat_model)

        print(f"          ✓ {time.time() - t:.1f}s | {len(contexts)} chunks")

        eval_samples.append(
            SingleTurnSample(
                user_input=question,
                retrieved_contexts=contexts,
                response=response,
                reference=ground_truth,
            )
        )

    return EvaluationDataset(samples=eval_samples)


def get_eval() -> ChatOpenAI:
    """
    Returns configured OpenAI chat instance.
    """
    return ChatOpenAI(
        model=os.getenv("OPENAI_EVAL_MODEL", "gpt-4o-mini"),
        temperature=0,
    )


def run_evaluation(
        max_samples: int | None = None,
        output_path: str | None = None,
) -> None:
    eval = get_eval()
    embeddings = get_embeddings()

    print("=" * 60)
    print("  LC Parking — RAGAS Evaluation")
    print("=" * 60)
    print(f"  Eval model   : {eval.model}")
    print(f"  Embed model  : {embeddings.model}")
    print(f"  Samples      : {max_samples or 20}")
    print()

    samples = load_dataset(max_samples)
    chat_model = build_chat_model()
    eval_dataset = build_evaluation_dataset(samples, chat_model)
    eval_llm = LangchainLLMWrapper(eval)
    eval_embeddings = LangchainEmbeddingsWrapper(embeddings)
    metrics = [
        LLMContextRecall(llm=eval_llm),
        LLMContextPrecisionWithReference(llm=eval_llm),
        Faithfulness(llm=eval_llm),
        AnswerRelevancy(llm=eval_llm, embeddings=eval_embeddings),
    ]

    print("\n🧪 Running RAGAS evaluation (LLM-as-judge)...\n")
    t = time.time()
    results = evaluate(
        dataset=eval_dataset,
        metrics=metrics,
        llm=eval_llm,
        embeddings=eval_embeddings,
        raise_exceptions=True,
    )
    elapsed = time.time() - t

    # Print results
    print(f"\n{'═' * 60}")
    print(f"  📊 Results  ({elapsed:.0f}s)")
    print(f"{'═' * 60}\n")

    df = results.to_pandas()

    metric_cols = {
        "context_recall": "Context Recall    ",
        "llm_context_precision_with_reference": "Context Precision ",
        "faithfulness": "Faithfulness      ",
        "answer_relevancy": "Answer Relevancy  ",
    }

    for col, label in metric_cols.items():
        if col in df.columns:
            score = df[col].mean()
            if pd.isna(score):
                print(f"  ❌ {label} {'░' * 20}  NaN — metric failed")
                continue
            bar = "█" * int(score * 20) + "░" * (20 - int(score * 20))
            grade = "✅" if score >= 0.7 else ("⚠️ " if score >= 0.5 else "❌")
            print(f"  {grade} {label} {bar}  {score:.3f}")

    print()
    print("  Scoring guide: ✅ ≥0.70 | ⚠️  0.50–0.69 | ❌ <0.50")

    # Worst performers
    score_cols = [c for c in metric_cols if c in df.columns]
    df["avg_score"] = df[score_cols].mean(axis=1)
    worst = df.nsmallest(5, "avg_score")

    print(f"\n{'─' * 60}")
    print("  Worst performers:")
    print(f"{'─' * 60}")
    for _, row in worst.iterrows():
        q = str(row.get("user_input", ""))[:55]
        print(f"  {row['avg_score']:.2f}  {q}...")

    # Save CSV
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    report_path = output_path or f"evaluation/reports/report_{timestamp}.csv"
    df.to_csv(report_path, index=False)
    print(f"\n  📁 Report saved: {report_path}")
    print(f"{'═' * 60}\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run RAGAS evaluation")
    parser.add_argument("--samples", type=int, default=None)
    parser.add_argument("--output", type=str, default=None)
    args = parser.parse_args()
    run_evaluation(max_samples=args.samples, output_path=args.output)
