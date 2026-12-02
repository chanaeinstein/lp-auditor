"""Cost per profile, page, node and model (docs/SPEC.md section 8.2).

Run: python -m evals.cost_eval

The 3 fixture audits run once on the free profile and once on the paid profile. Free models
cost $0 in practice; theoretical_cost_usd prices the same tokens at the paid twin's rate.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from agent.llm import CostTracker, UsageRecord
from evals.common import (
    FIXTURES,
    PAGES,
    EvalContext,
    make_llm,
    money,
    parse_profile,
    profile_choices,
    run_audit,
    setup,
    write_csv,
)

PROFILES_UNDER_TEST: tuple[str, ...] = ("free", "paid")
CSV_NAME = "cost_eval.csv"
COLUMNS = (
    "profile",
    "page",
    "node",
    "model",
    "tokens_in",
    "tokens_out",
    "cost_usd",
    "theoretical_cost_usd",
    "calls",
    "status",
)


def cost_rows(
    profile: str, page: str, records: Sequence[UsageRecord], status: str = "ok"
) -> list[dict[str, Any]]:
    """One row per (node, model) in call order, then a TOTAL row for the task."""
    groups: dict[tuple[str, str], list[UsageRecord]] = {}
    for record in records:
        groups.setdefault((record.node, record.model), []).append(record)

    def row(node: str, model: str, group: Sequence[UsageRecord]) -> dict[str, Any]:
        return {
            "profile": profile,
            "page": page,
            "node": node,
            "model": model,
            "tokens_in": sum(r.prompt_tokens for r in group),
            "tokens_out": sum(r.completion_tokens for r in group),
            "cost_usd": money(sum(r.cost_usd for r in group)),
            "theoretical_cost_usd": money(sum(r.theoretical_cost_usd for r in group)),
            "calls": len(group),
        }

    rows = [row(node, model, group) for (node, model), group in groups.items()]
    total = row("TOTAL", "", records)
    total["status"] = status
    return [*rows, total]


def evaluate(
    ctx: EvalContext, profiles: Sequence[str] = PROFILES_UNDER_TEST
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for profile in profiles:
        choices = profile_choices(ctx, profile)
        for page in PAGES:
            print(f"\n=== profile {profile} | {page} ===")
            tracker = CostTracker(max_cost_usd=ctx.max_cost_usd)
            run = run_audit(
                make_llm(ctx, choices["guard"], tracker),
                make_llm(ctx, choices["writer"], tracker),
                make_llm(ctx, choices["evaluator"], tracker),
                tracker,
                f"audit {FIXTURES / page}",
            )
            rows += cost_rows(profile, page, run.records, run.status)
    return rows


def main(argv: Sequence[str] | None = None) -> None:
    # Without the flag both profiles run, because comparing them is this eval's job.
    profile = parse_profile(
        argv, "both", extra=("both",), description="Cost per profile and node"
    )
    profiles = PROFILES_UNDER_TEST if profile == "both" else (profile,)
    ctx = setup()
    write_csv(CSV_NAME, COLUMNS, evaluate(ctx, profiles))


if __name__ == "__main__":
    main()
