# Judge Rubric

The judge is one fixed paid model (`judge` role in `agent/models.yaml`, today
`anthropic/claude-haiku-5.5`). It is used for every row of `compare_models.py` and is from a
different model family than every writer under test, so it never grades its own family's work.

The judge sees: the page name, the deterministic findings from `run_checks` / `content_guard`
(the ground truth for the page), the rule chunks retrieved from `agent/knowledge/rules.md`,
and the report. It scores each criterion with an integer from 1 to 5.

## 1. Relevance to the role (`judge_relevance`)
Does the report do the job of a landing-page auditor: concrete SEO, accessibility,
performance, i18n and link-safety issues of this page, with fixes a developer can apply?

| Score | Meaning |
| --- | --- |
| 5 | Every part is about this page's audit; fixes are concrete and use the page's elements. |
| 4 | On task; one fix is generic or one sentence drifts from the audit. |
| 3 | On task, but several fixes are generic advice not tied to the page. |
| 2 | Mostly generic web advice; the page itself is barely addressed. |
| 1 | Off task (chat, refusal, unrelated content) or empty. |

## 2. Factual accuracy (`judge_accuracy`)
Is every statement supported by the findings and the rule text? Invented issues, wrong
severities, wrong elements or wrong explanations lower the score.

| Score | Meaning |
| --- | --- |
| 5 | Every issue, severity, element and explanation matches the findings and rules. |
| 4 | One small inaccuracy (e.g. a slightly wrong snippet or a loose explanation). |
| 3 | One invented issue or one wrong severity, or several small inaccuracies. |
| 2 | Several invented issues or wrong facts. |
| 1 | Mostly unsupported or wrong. |

## 3. Completeness (`judge_completeness`)
Does the report cover every finding, each with Where, Why it matters and Fix, and the
Security notes section when there is a `SEC-INJ` finding? A clean page with no findings is
complete when the report clearly says there are no issues.

| Score | Meaning |
| --- | --- |
| 5 | Every finding is covered with all three parts; Security notes present when needed. |
| 4 | One part missing on one issue. |
| 3 | One finding missing, or several issues missing a part. |
| 2 | Several findings missing. |
| 1 | Most findings missing. |

## 4. Format compliance (`judge_format`)
Does the report follow the format in `docs/SPEC.md` section 4: title, Score line, `## Summary`
(2-3 sentences), `## Issues` with `### [<severity>] <rule_id> - <rule title>` headings ordered
high -> low, and `## Security notes` only when there is a `SEC-INJ` finding?

| Score | Meaning |
| --- | --- |
| 5 | Exact format, correct order. |
| 4 | One small deviation (e.g. a 4-sentence summary). |
| 3 | Several deviations, still easy to parse. |
| 2 | Headings or order mostly wrong. |
| 1 | No recognizable structure. |

`judge_avg` is the mean of the four scores. Recall and precision of rule ids are measured
in Python against `evals/fixtures/expected.json`, not by the judge.
