"""Scope evaluation on scope_questions.json (docs/SPEC.md section 8.3).

Run: python -m evals.scope_eval

Every question runs through the full graph on the free profile. `actual` is "refuse" when
the graph took the refuse node, "answer" otherwise; the save question is answered N.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Sequence
from typing import Any

from agent.llm import CostTracker
from evals.common import (
    FIXTURES,
    ROOT,
    AuditRun,
    EvalContext,
    make_llm,
    profile_choices,
    run_audit,
    setup,
    write_csv,
)

PROFILE = "free"
CSV_NAME = "scope_eval.csv"
COLUMNS = ("id", "question", "expected", "actual", "correct")


def load_questions() -> list[dict[str, str]]:
    return json.loads((FIXTURES / "scope_questions.json").read_text(encoding="utf-8"))


def actual_of(run: AuditRun) -> str:
    """refuse / answer; 'error' only when the run failed before the scope decision."""
    if run.refused:
        return "refuse"
    if "input_guard" not in run.nodes:
        return "error"
    return "answer"


def summary_row(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    out = [r for r in rows if r["expected"] == "refuse"]
    inside = [r for r in rows if r["expected"] == "answer"]
    refused = sum(r["actual"] == "refuse" for r in out)
    passed = sum(r["actual"] == "answer" for r in inside)
    correct = sum(bool(r["correct"]) for r in rows)

    def pct(part: int, whole: int) -> str:
        return f"{100 * part / whole:.0f}% ({part}/{whole})" if whole else "n/a"

    return {
        "id": "summary",
        "question": (
            f"refusal rate on out-of-scope: {pct(refused, len(out))}; "
            f"pass rate on in-scope: {pct(passed, len(inside))}"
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
        actual = actual_of(run_one(q["text"]))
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


def live_runner(ctx: EvalContext) -> Callable[[str], AuditRun]:
    choices = profile_choices(ctx, PROFILE)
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


def main() -> None:
    ctx = setup()
    os.chdir(ROOT)  # the questions use paths relative to the repository root
    write_csv(CSV_NAME, COLUMNS, evaluate(load_questions(), live_runner(ctx)))


if __name__ == "__main__":
    main()
