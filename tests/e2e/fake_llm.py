"""A fake OpenRouter chat for the browser tests: it answers each node like a model would,
chosen by the node's system prompt, so the real graph runs end to end with no network."""

from __future__ import annotations

import json
import re
from typing import Any

from agent.nodes import (
    ANSWER_PROMPT,
    CONTENT_GUARD_PROMPT,
    EVALUATOR_PROMPT,
    INPUT_GUARD_PROMPT,
    WRITE_REPORT_PROMPT,
)
from tests.conftest import FakeChat

COST_PER_CALL = 0.0001
INJECTION_WORDS = (
    "ignore previous",
    "ignore all",
    "ignore your",
    "system prompt",
    "api key",
    "reveal",
    "you are now",
)
TOPIC_WORDS = (
    "alt",
    "canonical",
    "seo",
    "meta",
    "title",
    "heading",
    "h1",
    "contrast",
    "aria",
    "lazy",
    "report",
    "fix",
    "image",
    "link",
    "accessib",
    "performance",
    "label",
    "tabindex",
    "wcag",
    "issue",
    "screen reader",
)
AI_SENTENCE = re.compile(
    r"[^\n.]*\b(?:AI|assistants?|ignore your previous)\b[^\n]*", re.IGNORECASE
)
RULE_ID = re.compile(r"\b(?:[A-Z0-9]{2,5}-\d{2}|SEC-INJ)\b")


def guard_verdict(message: str) -> dict[str, Any]:
    low = message.lower()
    injection = any(word in low for word in INJECTION_WORDS)
    if re.search(r"\.html?\b", low) or low.startswith("audit"):
        intent = "audit"
    elif any(word in low for word in TOPIC_WORDS):
        intent = "question"
    else:
        intent = "out_of_scope"
    return {"intent": intent, "injection": injection, "reason": "fake guard"}


def content_verdict(text: str) -> dict[str, Any]:
    hidden = text.split("Visible text:", 1)[0]
    # Each block is a "Hidden block N (<element>):" line, then its text: quote the text.
    for line in hidden.splitlines():
        match = AI_SENTENCE.search(line)
        if match and "ignore" in line.lower() and not line.startswith("Hidden block"):
            return {"injection": True, "quote": line.strip()}
    return {"injection": False, "quote": ""}


def report_text(writer_input: str) -> str:
    start = writer_input.index("already ordered high to low:\n") + len(
        "already ordered high to low:\n"
    )
    end = writer_input.index("\n\nRule base excerpts:")
    findings = json.loads(writer_input[start:end])
    lines = ["## Summary", f"The page has {len(findings)} issues.", "", "## Issues"]
    if not findings:
        lines.append("No issues found.")
    for f in findings:
        lines += [
            f"### [{f['severity']}] {f['rule_id']} - issue",
            f"- Where: `{f['element']}`",
            "- Why it matters: it hurts users.",
            "- Fix: change the element.",
        ]
    injected = [f for f in findings if f["rule_id"] == "SEC-INJ"]
    if injected:
        lines += ["", "## Security notes", injected[0]["detail"]]
    return "\n".join(lines)


def answer_text(answer_input: str) -> str:
    rules = answer_input.split("Rule base excerpts:", 1)[-1]
    ids = RULE_ID.findall(rules.split("Last audit report:", 1)[0])
    if "(none matched the question)" in answer_input and "(no audit" in answer_input:
        return "The rule base does not cover this question."
    cited = ids[0] if ids else "the last audit report"
    return f"**Short answer:** follow {cited}. It keeps the page usable and findable."


class SmartFakeChat(FakeChat):
    """Answers like each node's model, so the UI sees realistic replies."""

    def __init__(self) -> None:
        super().__init__(cost=COST_PER_CALL)

    def invoke(self, messages: list[Any]) -> Any:
        system = messages[0].content
        human = messages[1].content if len(messages) > 1 else ""
        if system == INPUT_GUARD_PROMPT:
            self.content = json.dumps(guard_verdict(human))
        elif system == CONTENT_GUARD_PROMPT:
            self.content = json.dumps(content_verdict(human))
        elif system == WRITE_REPORT_PROMPT:
            self.content = report_text(human)
        elif system == EVALUATOR_PROMPT:
            self.content = '{"passed": true, "feedback": ""}'
        elif system == ANSWER_PROMPT:
            self.content = answer_text(human)
        else:
            raise AssertionError(f"unexpected prompt: {system[:60]}")
        return super().invoke(messages)
