"""Compare writer models on the three fixture pages (docs/SPEC.md section 8.1).

Run: python -m evals.compare_models

Only the writer changes between rows. Guard and evaluator are the free-profile models for
every row, and the judge is the one fixed paid model from models.yaml.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from agent.llm import CostTracker
from evals.common import (
    FIXTURES,
    PAGES,
    EvalContext,
    check_judge_family,
    fixed_choice,
    judge_report,
    load_expected,
    make_llm,
    money,
    parse_profile,
    profile_choices,
    recall_precision,
    report_rule_ids,
    run_audit,
    setup,
    write_csv,
)

# 2 free + 1 paid writer, all listed in agent/models.yaml.
WRITERS: tuple[str, ...] = (
    "baidu/ernie-5.5-flash-preview:free",
    "google/gemma-4-31b-it:free",
    "google/gemini-3.1-flash-lite",
)
CSV_NAME = "compare_models.csv"
COLUMNS = (
    "model",
    "page",
    "seconds",
    "cost_usd",
    "theoretical_cost_usd",
    "recall",
    "precision",
    "judge_relevance",
    "judge_accuracy",
    "judge_completeness",
    "judge_format",
    "judge_avg",
    "status",
    "eval_passed",
    "judge_model",
    "judge_cost_usd",
    "judge_reason",
)


def compare(
    ctx: EvalContext, writers: tuple[str, ...] = WRITERS, profile: str = "free"
) -> list[dict[str, Any]]:
    base = profile_choices(ctx, profile)  # guard and evaluator
    judge_choice = profile_choices(ctx, "paid")["judge"]
    check_judge_family(judge_choice.model_id, writers)
    expected = load_expected()
    rows: list[dict[str, Any]] = []
    for writer_id in writers:
        for page in PAGES:
            print(f"\n=== writer {writer_id} | {page} ===")
            tracker = CostTracker(max_cost_usd=ctx.max_cost_usd)
            run = run_audit(
                make_llm(ctx, base["guard"], tracker),
                make_llm(ctx, fixed_choice(ctx, "writer", writer_id), tracker),
                make_llm(ctx, base["evaluator"], tracker),
                tracker,
                f"audit {FIXTURES / page}",
            )
            rows.append(
                score_row(ctx, judge_choice, writer_id, page, run, expected[page])
            )
    return rows


def score_row(
    ctx: EvalContext,
    judge_choice: Any,
    writer_id: str,
    page: str,
    run: Any,
    expected: dict[str, Any],
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "model": writer_id,
        "page": page,
        "seconds": run.seconds,
        "cost_usd": money(sum(r.cost_usd for r in run.records)),
        "theoretical_cost_usd": money(sum(r.theoretical_cost_usd for r in run.records)),
        "status": run.status,
        "eval_passed": run.state.get("eval_passed", ""),
        "judge_model": judge_choice.model_id,
    }
    if not run.report:
        return row
    found = report_rule_ids(run.report)
    row["recall"], row["precision"] = recall_precision(found, set(expected["rule_ids"]))
    judge_tracker = CostTracker(max_cost_usd=ctx.max_cost_usd)
    judge = make_llm(ctx, judge_choice, judge_tracker)
    try:
        scores = judge_report(
            judge,
            page,
            run.state.get("findings", []),
            run.state.get("rules", []),
            run.report,
        )
    except Exception as exc:  # noqa: BLE001 - a judge failure is recorded in the row
        row["judge_reason"] = f"judge failed: {type(exc).__name__}"
    else:
        row.update(
            judge_relevance=scores.relevance,
            judge_accuracy=scores.accuracy,
            judge_completeness=scores.completeness,
            judge_format=scores.format,
            judge_avg=scores.average,
            judge_reason=scores.reason,
        )
    row["judge_cost_usd"] = money(sum(r.cost_usd for r in judge_tracker.records))
    return row


def main(argv: Sequence[str] | None = None) -> None:
    profile = parse_profile(
        argv, "free", description="Writer comparison (profile of guard and evaluator)"
    )
    ctx = setup()
    write_csv(CSV_NAME, COLUMNS, compare(ctx, profile=profile))


if __name__ == "__main__":
    main()
