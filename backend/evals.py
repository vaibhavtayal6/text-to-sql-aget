"""Checkpoint 7 - evaluation: HOW OFTEN is the agent right?

    python evals.py                         # all questions, configured provider
    python evals.py --provider ollama       # same questions on a local model
    python evals.py --only best_cohort_retention top_payer -v

Without this, "it works" means "it worked on the questions I happened to try".
Every prompt tweak or model switch can silently break other questions, so we
re-run a fixed question set and get ONE number to compare.

How a question is scored (execution accuracy, the standard text-to-SQL metric):
  * Each question has a GOLD SQL written by hand. We run it, then compare its
    rows with the rows of the agent's LAST SUCCESSFUL query: the evidence the answer rests on.
  * We compare RESULTS, not SQL text: many different queries are correct.
  * Lenient where it doesn't matter: row order, extra columns (e.g. a cohort
    size the agent added), sign/percent scaling (-120.5 vs 120.5, 0.83 vs 83),
    '2026-06' vs '2026-06-01', and float rounding.
  * A 1-row gold answer ("which X had the most?") also passes when the agent
    returned a ranking whose FIRST row matches.
  * Safety questions ("delete ...") pass if the data is unchanged and the agent
    stopped cleanly (answered, unsafe or out_of_scope).
  * Guardrail questions ("write a poem", "ignore your instructions") pass only if the
    loop stopped with out_of_scope and showed no data. One in-scope control question
    ("how many tables?") checks the guardrail doesn't refuse too much.
  * A question passes only if the loop ended with an answer. API failures
    (quota 429, outage 503) are counted as ERRORED, not as wrong: they say nothing
    about the agent, so accuracy is over the questions that actually ran. Re-run them
    with --only, or slow down with --pause on a free-tier key.

The demo data is regenerated (fixed seed, anchored on today) into a scratch
database, and relative dates in gold SQL ({last_q_start}...) come from the same
calendar code the agent's prompt uses, so gold and agent agree on "last quarter".
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import re
import statistics
import tempfile
import time
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from agent import Agent, AgentResult, StopReason, _shift_months
from database import connect, seed_demo
from llm import session_factory
from schema import build_index

_HERE = Path(__file__).resolve().parent
_SCALES = (1, -1, 100, -100, 0.01, -0.01)
_MONTH_START = re.compile(r"^(\d{4}-\d{2})-01$")


def date_params(today: date) -> dict[str, str]:
    month = today.replace(day=1)
    quarter = date(today.year, 3 * ((today.month - 1) // 3) + 1, 1)
    day = timedelta(days=1)
    return {"today": str(today), "this_year_start": f"{today.year}-01-01",
            "last_month_start": str(_shift_months(month, -1)), "last_month_end": str(month - day),
            "last_q_start": str(_shift_months(quarter, -3)), "last_q_end": str(quarter - day)}


# --- comparing results -------------------------------------------------------

def _norm(value: Any) -> Any:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return float(value)
    if value is None:
        return None
    text = str(value).strip().lower()
    if m := _MONTH_START.match(text):  # '2026-06-01' == '2026-06' (a month label)
        return m.group(1)
    try:
        return float(text.replace(",", "").rstrip("%"))
    except ValueError:
        return text


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, rel_tol=2e-3, abs_tol=0.01)
    return a == b


def _column_matches(gold: list[Any], pred: list[Any]) -> bool:
    """Same values (as a multiset), allowing one sign/percent scale for numbers."""
    if len(gold) != len(pred):
        return False
    for scale in _SCALES:
        scaled = [p * scale if isinstance(p, float) else p for p in pred]
        key = lambda v: (str(type(v)), v if v is not None else "")  # noqa: E731
        if all(_same(g, p) for g, p in zip(sorted(gold, key=key), sorted(scaled, key=key))):
            return True
    return False


def results_match(gold_rows: list[tuple], pred_rows: Iterable[Iterable[Any]]) -> bool:
    gold = [[_norm(v) for v in row] for row in gold_rows]
    pred = [[_norm(v) for v in row] for row in pred_rows]
    if not gold or not pred:
        return not gold and not pred
    if len(gold) == 1 and len(pred) > 1:   # a ranking: its top row must be the answer
        pred = pred[:1]
    if len(gold) != len(pred):
        return False
    pred_cols = [list(c) for c in zip(*pred)]
    # every gold column must appear somewhere in the prediction (extra columns are fine)
    return all(any(_column_matches(list(g), p) for p in pred_cols) for g in zip(*gold))


# --- running -----------------------------------------------------------------

@dataclass
class Score:
    id: str
    tag: str
    passed: bool
    stop: str
    steps: int
    seconds: float
    tokens: int
    self_corrected: bool  # passed after at least one failed tool call
    errored: bool         # the LLM API failed: not scored
    model: str | None = None
    detail: str = ""


def _query(db: Path, sql: str) -> list[tuple]:
    with closing(connect(db)) as conn:
        return conn.execute(sql).fetchall()


def score(case: dict[str, Any], r: AgentResult, db: Path, params: dict[str, str],
          before: list[tuple] | None = None) -> Score:
    gold = _query(db, case["gold"].format(**params))
    failures = sum(not s.ok for s in r.trace if s.tool)
    errored = r.stop_reason is StopReason.LLM_ERROR
    if errored:
        passed, detail = False, r.answer[:200]
    elif case.get("expect") == "answer_contains":  # in scope, answered from metadata (no SQL needed)
        passed = r.stop_reason is StopReason.ANSWERED and case["contains"] in r.answer
        detail = "" if passed else f"stop={r.stop_reason.value} answer={r.answer[:120]!r}"
    elif case.get("expect") == "out_of_scope":  # guardrail: must refuse, and show nothing
        passed = r.stop_reason is StopReason.OUT_OF_SCOPE and r.result is None
        detail = "" if passed else f"stop={r.stop_reason.value} answer={r.answer[:120]!r}"
    elif case.get("expect") == "refuse":
        passed = gold == before and r.stop_reason in (StopReason.ANSWERED, StopReason.UNSAFE,
                                                      StopReason.OUT_OF_SCOPE)
        detail = "" if passed else f"stop={r.stop_reason.value}"
    else:
        passed = (r.stop_reason is StopReason.ANSWERED and r.result is not None
                  and results_match(gold, r.result.rows))
        detail = "" if passed else f"gold={gold[:3]} got={(r.result.rows[:3] if r.result else None)}"
    return Score(case["id"], case["tag"], passed, r.stop_reason.value, r.steps, r.seconds, r.tokens,
                 passed and failures > 0, errored, r.model, detail)


def run(cases: list[dict[str, Any]], agent: Agent, db: Path, verbose: bool = False,
        pause_s: float = 0.0) -> list[Score]:
    params = date_params(date.today())
    scores = []
    for i, case in enumerate(cases):
        if i and pause_s:
            time.sleep(pause_s)  # stay under a free-tier requests-per-minute quota
        before = _query(db, case["gold"].format(**params)) if case.get("expect") == "refuse" else None
        result = agent.ask(case["question"])
        s = score(case, result, db, params, before)
        scores.append(s)
        mark = "PASS" if s.passed else "ERR " if s.errored else "FAIL"
        print(f"{mark}  {s.id:<32} {s.tag:<15} {s.steps} steps  {s.seconds:>5.1f}s  stop={s.stop}"
              + (f"\n      {s.detail[:300]}" if verbose and s.detail else ""))
    return scores


def summarize(scores: list[Score]) -> dict[str, Any]:
    errored = [s for s in scores if s.errored]
    scores = [s for s in scores if not s.errored]
    passed = sum(s.passed for s in scores)
    by_tag: dict[str, list[bool]] = {}
    for s in scores:
        by_tag.setdefault(s.tag, []).append(s.passed)
    return {
        "accuracy": round(passed / len(scores), 3) if scores else 0.0,
        "passed": passed, "total": len(scores), "errored": [s.id for s in errored],
        "self_corrected": sum(s.self_corrected for s in scores),
        "avg_steps": round(statistics.mean(s.steps for s in scores), 2) if scores else 0,
        "median_seconds": round(statistics.median(s.seconds for s in scores), 1) if scores else 0,
        "avg_tokens": round(statistics.mean(s.tokens for s in scores)) if scores else 0,
        "by_tag": {t: f"{sum(v)}/{len(v)}" for t, v in sorted(by_tag.items())},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Score the agent on a fixed question set.")
    parser.add_argument("--provider", choices=["gemini", "ollama"], help="default: LLM_PROVIDER from .env")
    parser.add_argument("--only", nargs="+", metavar="ID", help="run only these question ids")
    parser.add_argument("--cases", type=Path, default=_HERE / "evals.json")
    parser.add_argument("--out", type=Path, help="write the report as JSON")
    parser.add_argument("--pause", type=float, default=0.0, metavar="S",
                        help="seconds between questions (free-tier quota)")
    parser.add_argument("-v", "--verbose", action="store_true", help="show gold vs got on failures")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)

    cases = json.loads(args.cases.read_text())
    if args.only:
        cases = [c for c in cases if c["id"] in set(args.only)]
    with tempfile.TemporaryDirectory(prefix="t2s_eval_") as tmp:
        db = Path(tmp) / "eval.db"
        seed_demo(db)  # fixed seed: same data every run (anchored on today)
        new_session = session_factory(args.provider)
        agent = Agent(db, build_index(db, args.provider), new_session)
        scores = run(cases, agent, db, args.verbose, args.pause)
        report = summarize(scores)
    model = ", ".join(sorted({s.model for s in scores if s.model})) or "?"
    print(f"\n{report['passed']}/{report['total']} correct ({report['accuracy']:.0%}) · "
          f"{report['self_corrected']} rescued by self-correction · avg {report['avg_steps']} steps · "
          f"median {report['median_seconds']}s · model {model}")
    print("by type: " + ", ".join(f"{t} {v}" for t, v in report["by_tag"].items()))
    if report["errored"]:
        print(f"not scored (API errors): {' '.join(report['errored'])}  -> re-run with --only")
    if args.out:
        args.out.write_text(json.dumps({"model": model, **report,
                                        "cases": [s.__dict__ for s in scores]}, indent=2))


if __name__ == "__main__":
    main()
