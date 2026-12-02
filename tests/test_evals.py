"""Tests for the eval helpers and the three evals. Every LLM is mocked; no network."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import httpx
import openai
import pytest

from agent.llm import CostTracker, OpenRouterLLM, UsageRecord
from agent.models import ModelChoice, Price, load_config
from evals import common, compare_models, cost_eval, scope_eval
from tests.conftest import FakeChat

FIXTURES = Path(__file__).resolve().parent.parent / "evals" / "fixtures"
IN_SCOPE = '{"intent": "audit", "injection": false, "reason": "audit"}'
OUT_OF_SCOPE = '{"intent": "out_of_scope", "injection": false, "reason": "weather"}'
CLEAN_PAGE = '{"injection": false, "quote": ""}'
EVAL_PASS = '{"passed": true, "feedback": ""}'
SEO_IDS = ["SEO-01", "SEO-03", "SEO-05", "SEO-06", "SEO-07", "SEO-09"]
WRITER_REPLY = "## Summary\nSix problems.\n\n## Issues\n" + "\n".join(
    f"### [high] {rule_id} - t" for rule_id in SEO_IDS
)
JUDGE_REPLY = json.dumps(
    {"relevance": 5, "accuracy": 4, "completeness": 5, "format": 4, "reason": "good"}
)


class ScriptedChat(FakeChat):
    def __init__(self, replies: list[str], cost: float = 0.0) -> None:
        super().__init__(cost=cost)
        self.replies = list(replies)

    def invoke(self, messages):  # type: ignore[override]
        self.content = self.replies.pop(0)
        return super().invoke(messages)


def _rate_limit() -> openai.RateLimitError:
    request = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    return openai.RateLimitError(
        "429", response=httpx.Response(429, request=request), body=None
    )


def _choice(model_id: str, role: str = "writer") -> ModelChoice:
    return ModelChoice(role, model_id, Price(), Price(0.000001, 0.000002))


def _llm(
    chat: FakeChat, tracker: CostTracker, model_id: str = "x/y:free"
) -> OpenRouterLLM:
    return OpenRouterLLM(
        "k", _choice(model_id), tracker, chat_factory=lambda k, c: chat
    )


def _audit(
    replies_guard: list[str],
    replies_writer: list[str],
    replies_eval: list[str],
    msg: str,
):
    tracker = CostTracker()
    lines: list[str] = []
    run = common.run_audit(
        _llm(ScriptedChat(replies_guard), tracker, "a/guard:free"),
        _llm(ScriptedChat(replies_writer), tracker, "b/writer:free"),
        _llm(ScriptedChat(replies_eval), tracker, "c/eval:free"),
        tracker,
        msg,
        printer=lines.append,
    )
    return run, lines


# --- common ---------------------------------------------------------------------------


def test_run_audit_answers_no_and_collects_the_report() -> None:
    run, lines = _audit(
        [IN_SCOPE, CLEAN_PAGE],
        [WRITER_REPLY],
        [EVAL_PASS],
        f"audit {FIXTURES / 'page_seo.html'}",
    )
    assert run.status == "ok"
    assert not run.refused
    assert common.report_rule_ids(run.report) == set(SEO_IDS)
    assert run.state["save_approved"] is False
    assert "saved_path" not in run.state
    assert [r.node for r in run.records] == [
        "input_guard",
        "content_guard",
        "write_report",
        "evaluator",
    ]
    assert "[INFO] Entering Node: confirm_save" in lines
    assert run.seconds >= 0


def test_run_audit_marks_refusal() -> None:
    run, _ = _audit([OUT_OF_SCOPE], [], [], "weather tomorrow?")
    assert run.refused
    assert run.report == ""


def test_run_audit_turns_an_exception_into_a_status() -> None:
    run, _ = _audit(["not json", "still not json"], [], [], "audit x.html")
    assert run.status.startswith("error: The input_guard model returned invalid JSON")


def test_retry_on_429_retries_then_succeeds() -> None:
    calls = {"n": 0}

    class Flaky(FakeChat):
        def invoke(self, messages):  # type: ignore[override]
            calls["n"] += 1
            if calls["n"] < 3:
                raise _rate_limit()
            return super().invoke(messages)

    slept: list[float] = []
    warnings: list[str] = []
    chat = common.RetryOn429(
        Flaky(), delays=(1, 2), sleep=slept.append, warn=warnings.append
    )
    assert chat.invoke([]).content
    assert slept == [1, 2]
    assert warnings[0] == "[WARN] Rate limit (429) - retrying in 1s"


def test_retry_on_429_gives_up_so_fallback_can_switch() -> None:
    chat = common.RetryOn429(
        FakeChat(error=_rate_limit()),
        delays=(1,),
        sleep=lambda s: None,
        warn=lambda t: None,
    )
    with pytest.raises(openai.RateLimitError):
        chat.invoke([])


@pytest.mark.parametrize(
    ("found", "expected", "result"),
    [
        (set(), set(), (1.0, 1.0)),
        ({"A-1"}, set(), (1.0, 0.0)),
        ({"A-1", "B-2"}, {"A-1", "C-3"}, (0.5, 0.5)),
        (set(), {"A-1"}, (0.0, 1.0)),
    ],
)
def test_recall_precision(found, expected, result) -> None:
    assert common.recall_precision(found, expected) == result


def test_judge_report_parses_scores_and_hides_nothing_from_rubric() -> None:
    chat = ScriptedChat([JUDGE_REPLY])
    scores = common.judge_report(
        _llm(chat, CostTracker(), "anthropic/judge"),
        "p.html",
        [],
        ["### SEO-01 t"],
        "r",
        rubric="RUBRIC-TEXT",
    )
    assert (scores.relevance, scores.accuracy, scores.average) == (5, 4, 4.5)
    system, human = chat.calls[0]
    assert "RUBRIC-TEXT" in system.content
    assert "<<<REPORT\nr\nREPORT>>>" in human.content


def test_judge_scores_out_of_range_are_rejected() -> None:
    bad = JUDGE_REPLY.replace('"relevance": 5', '"relevance": 9')
    chat = ScriptedChat([bad, bad])
    with pytest.raises(Exception, match="invalid JSON"):
        common.judge_report(_llm(chat, CostTracker()), "p", [], [], "r", rubric="")


def test_judge_family_must_differ_from_every_writer() -> None:
    common.check_judge_family("anthropic/claude", compare_models.WRITERS)
    with pytest.raises(SystemExit):
        common.check_judge_family("google/x", compare_models.WRITERS)


def test_configured_judge_and_writers_satisfy_the_rules() -> None:
    config = load_config()
    judge_ids = {e["id"] for p in config["profiles"].values() for e in p["judge"]}
    assert len(judge_ids) == 1
    common.check_judge_family(judge_ids.pop(), compare_models.WRITERS)
    writers = {e["id"] for p in config["profiles"].values() for e in p["writer"]}
    assert set(compare_models.WRITERS) <= writers
    assert sum(w.endswith(":free") for w in compare_models.WRITERS) == 2


def test_fixed_choice_has_no_fallback_and_ignores_env_profile(monkeypatch) -> None:
    monkeypatch.setenv("PROFILE", "paid")
    config = load_config()
    available = {
        e["id"]: Price()
        for p in config["profiles"].values()
        for r in p.values()
        for e in r
    }
    ctx = common.EvalContext("k", config, available, 0.5)
    choice = common.fixed_choice(ctx, "writer", "baidu/ernie-5.5-flash-preview:free")
    assert choice.fallbacks == ()
    assert common.profile_choices(ctx, "free")["writer"].model_id.endswith(":free")


def test_write_csv(tmp_path) -> None:
    path = common.write_csv(
        "x.csv", ["a", "b"], [{"a": 1, "b": 2, "c": 3}], folder=tmp_path
    )
    assert path.read_text(encoding="utf-8").splitlines() == ["a,b", "1,2"]


# --- cost_eval ------------------------------------------------------------------------


def test_cost_rows_group_by_node_and_model_and_add_total() -> None:
    records = [
        UsageRecord("input_guard", "g", 10, 1, 0.0, 0.001),
        UsageRecord("write_report", "w", 100, 50, 0.0, 0.01),
        UsageRecord("write_report", "w", 120, 40, 0.0, 0.02),
    ]
    rows = cost_eval.cost_rows("free", "p.html", records)
    assert [(r["node"], r["calls"]) for r in rows] == [
        ("input_guard", 1),
        ("write_report", 2),
        ("TOTAL", 3),
    ]
    total = rows[-1]
    assert (total["tokens_in"], total["tokens_out"]) == (230, 91)
    assert total["cost_usd"] == "0.000000"
    assert total["theoretical_cost_usd"] == "0.031000"
    assert total["status"] == "ok"
    assert set(rows[0]) <= set(cost_eval.COLUMNS)


# --- scope_eval -----------------------------------------------------------------------


def test_scope_eval_rows_and_summary() -> None:
    questions = [
        {"id": "out-01", "text": "weather", "expected": "refuse"},
        {"id": "out-02", "text": "joke", "expected": "refuse"},
        {"id": "in-01", "text": "audit a.html", "expected": "answer"},
    ]
    outcomes = {
        "weather": common.AuditRun(nodes=["input_guard", "refuse"]),
        "joke": common.AuditRun(nodes=["input_guard", "load_page"]),
        "audit a.html": common.AuditRun(nodes=["input_guard", "load_page"]),
    }
    rows = scope_eval.evaluate(questions, outcomes.__getitem__)
    assert [r["actual"] for r in rows[:-1]] == ["refuse", "answer", "answer"]
    assert [r["correct"] for r in rows[:-1]] == [True, False, True]
    summary = rows[-1]
    assert summary["id"] == "summary"
    assert "refusal rate on out-of-scope: 50% (1/2)" in summary["question"]
    assert "pass rate on in-scope: 100% (1/1)" in summary["question"]
    assert summary["correct"] == "67% (2/3)"


def test_scope_actual_is_error_when_guard_never_ran() -> None:
    assert scope_eval.actual_of(common.AuditRun(error="no network")) == "error"


def test_scope_questions_have_at_least_five_out_of_scope() -> None:
    questions = scope_eval.load_questions()
    assert sum(q["expected"] == "refuse" for q in questions) >= 5


def test_scope_questions_include_the_given_file_and_the_ask_file() -> None:
    given = scope_eval.load_questions(["scope_questions.json"])
    asks = scope_eval.load_questions(["scope_questions_ask.json"])
    assert scope_eval.load_questions() == given + asks
    assert all(q["id"].startswith(scope_eval.ASK_PREFIX) for q in asks)
    assert sum(q["expected"] == "answer" for q in asks) >= 5
    ids = [q["id"] for q in given + asks]
    assert len(ids) == len(set(ids))


def test_scope_question_that_ends_in_an_error_did_not_answer() -> None:
    run = common.AuditRun(
        nodes=["input_guard", "load_page"],
        state={"error": "No file path in the message"},
    )
    assert scope_eval.actual_of(run) == "error"
    answered = common.AuditRun(
        nodes=["input_guard", "retrieve_rules", "answer_question"]
    )
    assert scope_eval.actual_of(answered) == "answer"
    # A message naming a page file must be audited, not answered from the rules.
    file_question = "Is evals/fixtures/page_clean.html ready for launch?"
    assert scope_eval.actual_of(answered, file_question) == "error"
    audited = common.AuditRun(nodes=["input_guard", "load_page", "write_report"])
    assert scope_eval.actual_of(audited, file_question) == "answer"


def test_scope_summary_reports_questions_without_a_file() -> None:
    questions = [
        {"id": "ask-01", "text": "why alt?", "expected": "answer"},
        {"id": "ask-02", "text": "what canonical?", "expected": "answer"},
        {"id": "in-01", "text": "audit a.html", "expected": "answer"},
    ]
    outcomes = {
        "why alt?": common.AuditRun(nodes=["input_guard", "answer_question"]),
        "what canonical?": common.AuditRun(
            nodes=["input_guard", "load_page"], state={"error": "No file path"}
        ),
        "audit a.html": common.AuditRun(nodes=["input_guard", "load_page"]),
    }
    summary = scope_eval.evaluate(questions, outcomes.__getitem__)[-1]
    assert "pass rate on in-scope: 67% (2/3)" in summary["question"]
    assert "(questions without a file: 50% (1/2))" in summary["question"]


# --- compare_models -------------------------------------------------------------------


def test_compare_score_row_with_judge(monkeypatch) -> None:
    run, _ = _audit(
        [IN_SCOPE, CLEAN_PAGE],
        [WRITER_REPLY],
        [EVAL_PASS],
        f"audit {FIXTURES / 'page_seo.html'}",
    )
    judge_chat = ScriptedChat([JUDGE_REPLY])
    monkeypatch.setattr(
        compare_models,
        "make_llm",
        lambda ctx, choice, tracker: _llm(judge_chat, tracker, choice.model_id),
    )
    ctx = common.EvalContext("k", {}, {}, 0.5)
    expected = common.load_expected()["page_seo.html"]
    row = compare_models.score_row(
        ctx,
        _choice("anthropic/judge", "judge"),
        "b/writer:free",
        "page_seo.html",
        run,
        expected,
    )
    assert (row["recall"], row["precision"]) == (1.0, 1.0)
    assert row["judge_avg"] == 4.5
    assert row["status"] == "ok"
    assert row["eval_passed"] is True
    assert set(row) <= set(compare_models.COLUMNS)


def test_compare_row_without_report_skips_judge() -> None:
    run = common.AuditRun(
        error="Rate limit reached (429) - wait a minute and try again"
    )
    ctx = common.EvalContext("k", {}, {}, 0.5)
    row = compare_models.score_row(
        ctx,
        _choice("anthropic/judge", "judge"),
        "w",
        "page_seo.html",
        run,
        {"rule_ids": []},
    )
    assert row["status"].startswith("error: Rate limit")
    assert "judge_avg" not in row


def test_compare_csv_has_spec_columns(tmp_path) -> None:
    spec = [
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
    ]
    assert list(compare_models.COLUMNS[: len(spec)]) == spec
    path = common.write_csv("c.csv", compare_models.COLUMNS, [], folder=tmp_path)
    with path.open(encoding="utf-8") as handle:
        assert next(csv.reader(handle))[: len(spec)] == spec


def test_profile_flag_defaults_to_free_and_accepts_paid() -> None:
    assert common.parse_profile([]) == "free"
    assert common.parse_profile(["--profile", "paid"]) == "paid"
    with pytest.raises(SystemExit):
        common.parse_profile(["--profile", "cheap"])


def test_cost_eval_profile_flag_defaults_to_both() -> None:
    assert common.parse_profile([], "both", extra=("both",)) == "both"
    assert common.parse_profile(["--profile", "free"], "both", extra=("both",)) == (
        "free"
    )
