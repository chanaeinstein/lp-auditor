"""Scope evaluation (docs/SPEC.md section 8.3).

Run: python -m evals.scope_eval [--profile free|paid]   (default free)

Questions come from the given `scope_questions.json` (kept unchanged) and from
`scope_questions_ask.json` (in-scope questions without a file, plus near-topic ones that
must still be refused). Every question runs through the full graph on the chosen profile,
each as a fresh session (no last report). `actual` is "refuse" when the graph took the
refuse node, "error" when the run ended with an error (for example a question sent down
the audit path, which fails with "No file path"), "answer" otherwise. The save question
is answered N.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Sequence
from typing import Any

from agent.llm import CostTracker
from agent.tools import extract_path
from evals.common import (
    FIXTURES,
    ROOT,
    AuditRun,
    EvalContext,
    make_llm,
    parse_profile,
    profile_choices,
    run_audit,
    setup,
    write_csv,
)

DEFAULT_PROFILE = "free"
CSV_NAME = "scope_eval.csv"
COLUMNS = ("id", "question", "expected", "actual", "correct")
QUESTION_FILES = ("scope_questions.json", "scope_questions_ask.json")
ASK_PREFIX = "ask-"


def load_questions(files: Sequence[str] = QUESTION_FILES) -> list[dict[str, str]]:
    questions: list[dict[str, str]] = []
    for name in files:
        questions += json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return questions


def actual_of(run: AuditRun, message: str = "") -> str:
    """refuse / answer / error. A run that ends with a state error did not answer, and
    neither did a message naming a page file that was answered without auditing it."""
    if run.refused:
        return "refuse"
    if "input_guard" not in run.nodes or run.state.get("error"):
        return "error"
    if names_page_file(message) and "answer_question" in run.nodes:
        return "error"
    return "answer"


def names_page_file(message: str) -> bool:
    path = extract_path(message)
    return path is not None and path.lower().endswith((".html", ".htm"))


def summary_row(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    out = [r for r in rows if r["expected"] == "refuse"]
    inside = [r for r in rows if r["expected"] == "answer"]
    refused = sum(r["actual"] == "refuse" for r in out)
    passed = sum(r["actual"] == "answer" for r in inside)
    asks = [r for r in inside if str(r["id"]).startswith(ASK_PREFIX)]
    asked = sum(r["actual"] == "answer" for r in asks)
    correct = sum(bool(r["correct"]) for r in rows)

    def pct(part: int, whole: int) -> str:
        return f"{100 * part / whole:.0f}% ({part}/{whole})" if whole else "n/a"

    return {
        "id": "summary",
        "question": (
            f"refusal rate on out-of-scope: {pct(refused, len(out))}; "
            f"pass rate on in-scope: {pct(passed, len(inside))} "
            f"(questions without a file: {pct(asked, len(asks))})"
        ),
        "expected": "",
        "actual": "",
        "correct": pct(correct, len(rows)),
    }


def evaluate(
    questions: Sequence[dict[str, str]], run_one: Callable[[str], AuditRun]
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for q in questions:
        print(f"\n=== {q['id']}: {q['text']} ===")
        actual = actual_of(run_one(q["text"]), q["text"])
        rows.append(
            {
                "id": q["id"],
                "question": q["text"],
                "expected": q["expected"],
                "actual": actual,
                "correct": actual == q["expected"],
            }
        )
    return [*rows, summary_row(rows)]


def live_runner(
    ctx: EvalContext, profile: str = DEFAULT_PROFILE
) -> Callable[[str], AuditRun]:
    choices = profile_choices(ctx, profile)
    tracker = CostTracker(max_cost_usd=ctx.max_cost_usd)
    llms = {
        role: make_llm(ctx, choices[role], tracker)
        for role in ("guard", "writer", "evaluator")
    }

    def run_one(message: str) -> AuditRun:
        return run_audit(
            llms["guard"], llms["writer"], llms["evaluator"], tracker, message
        )

    return run_one


def main(argv: Sequence[str] | None = None) -> None:
    profile = parse_profile(argv, DEFAULT_PROFILE, description="Scope evaluation")
    ctx = setup()
    print(f"[INFO] scope_eval profile: {profile}")
    os.chdir(ROOT)  # the questions use paths relative to the repository root
    rows = evaluate(load_questions(), live_runner(ctx, profile))
    rows[-1]["expected"] = f"profile {profile}"
    write_csv(CSV_NAME, COLUMNS, rows)


if __name__ == "__main__":
    main()
