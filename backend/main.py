"""Checkpoint 6 - command line interface.

    python main.py "which cohort had the best retention last quarter?"
    python main.py --trace "total spending on groceries per plan"   # watch the loop
    python main.py --load bank.xlsx "how much did we spend on rent?" # your data (fresh warehouse)
    python main.py --url https://huggingface.co/datasets/scikit-learn/iris "average petal length per species"
    python main.py --provider ollama "..."                           # fully local model
    python main.py                                                   # interactive mode
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

import pandas as pd

from agent import AgentResult, StopReason, build_agent
from config import settings
from database import describe, ingest, seed_demo
from llm import LLMError
from sources import SourceError, download


def print_result(r: AgentResult, trace: bool) -> None:
    if trace:
        for s in r.trace:
            if s.tool:
                status = "ok" if s.ok else f"ERROR {s.output.get('message') or s.output.get('error')}"
                args = " ".join(str(s.args.get("sql", s.args)).split())
                print(f"  step {s.step}: {s.tool}({args[:200]}) -> {status}")
    print(f"\n{r.answer}\n")
    if r.sql:
        print("SQL:\n" + r.sql.strip() + "\n")
    if r.result:
        frame = pd.DataFrame(r.result.rows, columns=r.result.columns)
        print(frame.head(20).to_string(index=False))
        if len(frame) > 20 or r.result.truncated:
            print(f"... ({'more than ' if r.result.truncated else ''}{len(frame)} rows; showing 20)")
    flag = "" if r.stop_reason is StopReason.ANSWERED else "  <- not a clean finish"
    print(f"\n[{r.steps} steps · {r.tokens:,} tokens · {r.seconds}s · stop: {r.stop_reason.value}]{flag}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Ask questions about your data in plain English.")
    parser.add_argument("question", nargs="?", help="omit for interactive mode")
    parser.add_argument("--load", nargs="+", type=Path, metavar="FILE",
                        help="CSV/Excel/Parquet files to load into a FRESH warehouse first")
    parser.add_argument("--url", help="Kaggle / Hugging Face dataset page or direct file link to load first")
    parser.add_argument("--provider", choices=["gemini", "ollama"], help="LLM backend (default: LLM_PROVIDER)")
    parser.add_argument("--trace", action="store_true", help="show every tool call of the agent loop")
    parser.add_argument("-v", "--verbose", action="store_true", help="log LLM calls (model, latency, tokens)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="  %(name)s: %(message)s")
    for noisy in ("httpx", "httpx2", "google_genai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    if args.url:
        try:
            source, files = download(args.url, settings.data_dir / "downloads")
        except SourceError as e:
            raise SystemExit(str(e)) from None
        print(f"Downloaded {source.label}: {', '.join(f.name for f in files)}")
        ingest(files, settings.db_path, fresh=True)
    elif args.load:
        ingest(args.load, settings.db_path, fresh=True)
    elif not settings.db_path.exists():
        print("No warehouse yet: building the demo dataset...")
        seed_demo(settings.db_path)
    print("Tables: " + ", ".join(f"{t} ({n:,})" for t, n in describe(settings.db_path).items()))

    try:
        agent = build_agent(settings.db_path, args.provider)
    except LLMError as e:
        raise SystemExit(str(e)) from None

    if args.question:
        print_result(agent.ask(args.question), args.trace)
        return
    print("Ask a question (empty line or Ctrl-D to quit).")
    while True:
        try:
            question = input("\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not question:
            break
        print_result(agent.ask(question), args.trace)


if __name__ == "__main__":
    main()
