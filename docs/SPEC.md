# LP Auditor Agent - Specification

## 1. Purpose

A focused agent, not a general chat. The user can ask it to perform the task or ask it questions:

- **Audit**: the user gives a path to a local landing-page HTML file. The agent finds SEO, accessibility, basic performance, i18n and link-safety issues, explains each one and suggests a fix, and saves a Markdown report after the user approves.
- **Question**: the user asks about landing-page SEO, accessibility, performance, i18n or link safety, or about the last audit report of the session. The agent answers only from the retrieved rule chunks and the last report; when they do not cover the question it says so instead of guessing.

Out of scope: anything else, including nearby topics such as general coding help. The agent refuses politely with a fixed reply that says what it does.

Target audience: frontend developers, marketing web teams, landing-page owners.

## 2. Stack

- LangGraph for the workflow, LangSmith for tracing, OpenRouter as the only LLM provider.
- BeautifulSoup4 (`html.parser`, no lxml) for HTML checks.
- `rank-bm25` for retrieval over `agent/knowledge/rules.md`. No embeddings.
- `rich` + `prompt_toolkit` for the CLI.
- PyInstaller, one-file console build: `dist/agent.exe`.

## 3. Folder tree

```
lp-auditor/
├── agent/
│   ├── __init__.py
│   ├── graph.py          # LangGraph workflow
│   ├── nodes.py          # guards, report writer, evaluator, HITL
│   ├── tools.py          # load_page, run_checks, BM25 retrieval, cost helpers
│   ├── cli.py            # CLI entrypoint
│   ├── models.yaml       # model ids per role and profile
│   └── knowledge/
│       └── rules.md      # rule base for RAG (given)
├── evals/
│   ├── compare_models.py
│   ├── cost_eval.py
│   ├── scope_eval.py
│   ├── rubric.md
│   ├── fixtures/         # sample pages, expected.json, scope_questions.json (given)
│   └── results/          # CSV outputs
├── tests/
├── scripts/build.ps1
├── docs/SPEC.md, docs/PROMPTS.md
├── desktop/              # bonus: desktop app (React UI + Tauri shell) over agent/api.py
├── manifest.json
├── requirements.txt
├── README.md
├── .env.example
└── .gitignore
```

## 4. Graph

State (TypedDict): `user_message`, `intent` (`audit` / `question` / `out_of_scope`), `last_report` (input: the last report of the session, or empty), `page_path`, `html`, `page_text`, `in_scope`, `injection_in_message`, `injection_in_page`, `findings` (list), `rules` (list of retrieved rule chunks), `report`, `eval_passed`, `eval_feedback`, `revision_count`, `save_approved`, `saved_path`, `usage` (list of per-call records), `error`, `reply` (text the CLI prints), `answer`.

Session memory is short on purpose: the CLI keeps only the last audit report and passes it in `last_report`. There is no chat history, so every task starts from a fresh state and a question can refer only to that report.

```mermaid
flowchart TD
    START([user message]) --> input_guard
    input_guard -- "audit, no injection" --> load_page
    input_guard -- "question, no injection" --> retrieve_rules
    input_guard -- "asks about the report, no audit yet" --> no_report
    no_report --> END
    input_guard -- "out of scope / injection" --> refuse
    refuse --> END([END])
    load_page -- "file OK" --> content_guard
    load_page -- "file error" --> END
    content_guard --> run_checks
    run_checks --> retrieve_rules
    retrieve_rules -- "audit (findings)" --> write_report
    retrieve_rules -- "question" --> answer_question
    answer_question --> END
    write_report --> evaluator
    evaluator -- "passed" --> confirm_save
    evaluator -- "failed, revision_count < 1" --> write_report
    evaluator -- "failed again: warning line" --> confirm_save
    confirm_save -- "interrupt() Y" --> save_report
    confirm_save -- "N" --> END
    save_report --> END
```

| Node | LLM? | Does | Next |
| --- | --- | --- | --- |
| `input_guard` | yes, `guard` role | Classifies the user message: `audit` (check a landing-page file), `question` (about landing-page SEO, accessibility, performance, i18n, link safety, or the last report) or `out_of_scope`; detects prompt-injection attempts. Structured output `{intent, injection, reason}`. | injection or `out_of_scope` -> `refuse`; a path to an `.html`/`.htm` file -> `load_page`; refers to the report and no `last_report` -> `no_report`; `audit` -> `load_page`; `question` -> `retrieve_rules`. An `audit` with no path while a last report exists is a follow-up about it -> `retrieve_rules` |
| `refuse` | no | Fixed English reply: what the agent does + an example audit and question. If injection, says the request was blocked. | END |
| `no_report` | no | The message refers to an earlier report or audit ("the report", "the last audit") and `last_report` is empty: fixed reply `No audit yet - run: audit <path>`. No retrieval and no model call, because there is nothing to ground an answer on. | END |
| `load_page` | no | Extracts the path from the message (or from `audit <path>`). Validates: exists, `.html`/`.htm`, size <= 2 MB, UTF-8 (fallback cp1255/latin-1). Clear error otherwise. | `content_guard` or END on error |
| `content_guard` | yes, `guard` role | Looks at visible and hidden page text (including `display:none` elements and HTML comments) for instructions aimed at an AI. Never follows them. Sets `injection_in_page` and adds a `SEC-INJ` finding with the quoted text. | `run_checks` |
| `run_checks` | no | Runs every rule in `rules.md` that has a Detection line, exactly as written there. Each finding: `{rule_id, severity, element (short HTML snippet <= 200 chars), detail}`. | `retrieve_rules` |
| `retrieve_rules` | no | BM25 index over `rules.md` split by `### ` headings. Audit: for each distinct `rule_id` in findings, takes that rule's chunk by id; plus top-3 BM25 chunks for the user's free text. Question: chunks of rule ids named in the question by id, plus top-3 BM25 chunks for the whole question text. | audit (has `page_path`) -> `write_report`; question -> `answer_question` |
| `write_report` | yes, `writer` role | Writes the report (format below) only from `findings` + `rules`. If `eval_feedback` exists, fixes exactly those points. | `evaluator` |
| `evaluator` | yes, `evaluator` role (different model family from writer) | Checks: every issue in the report maps to a finding; no finding is missing; no invented issues; format kept. Structured output `{passed, feedback}`. | passed -> `confirm_save`; failed and `revision_count < 1` -> `write_report`; else -> `confirm_save` with a warning line added to the report |
| `confirm_save` | no | Prints the report and asks via `interrupt()`: `Save report to <path>? [Y/N]`. | Y -> `save_report`; N -> END |
| `save_report` | no | Writes `<page_name>.report.md` next to the audited file. | END |
| `answer_question` | yes, `writer` role | Answers only from `rules` and `last_report`, naming the rule ids it relies on. If they do not cover the question, says so instead of guessing; if the question refers to a report and there is none, says no audit has run yet and how to start one. With no chunk and no report, replies that the rule base does not cover it without a model call. Appends `Context: <rule ids>; last audit report`, computed in Python. | END |

### Report format

```
# Landing Page Audit: <file name>
Score: <passed checks>/<total checks> | Issues: <n> (high <h>, medium <m>, low <l>)

## Summary
<2-3 sentences: the most important problems and their effect on users/search>

## Issues
### [<severity>] <rule_id> - <rule title>
- Where: `<element snippet>`
- Why it matters: <from the rule>
- Fix: <concrete, using the element>

## Security notes
<only if SEC-INJ: quote the hidden instruction and say it was ignored>
```

Severities come from `rules.md`. Issues are ordered high -> low.

## 5. Models

`agent/models.yaml`: for each role (`guard`, `writer`, `evaluator`, `judge`) and each profile (`free`, `paid`), a list of 2-3 OpenRouter model ids. At startup the agent calls `GET https://openrouter.ai/api/v1/models` once and uses the first listed id that is available. If none is available: a clear error, not a crash.

- `free` profile: models whose id ends with `:free`. `writer` and `evaluator` must be from different model families.
- `paid` profile: cheap models (for example a Gemini Flash class model). Used only in evals.
- `judge` (evals only): one fixed paid model, never the same as the writer under test.
- On HTTP 429, a model error, or a timeout: try the next model in the role list, print `[WARN] Switching model: <a> -> <b>`.
- Every model call has a wall-clock timeout: 30 s for the `guard` role, 60 s for `writer` and `evaluator` (`ROLE_TIMEOUTS_S` in `agent/llm.py`). The httpx timeout alone is per read, and OpenRouter keeps slow requests alive, so a call could hang for many minutes. A call that times out prints `[WARN] <model> did not answer within <n>s` and is not recorded (OpenRouter reports cost only in the response).
- Every structured-output call gets one retry on invalid JSON before switching model.

## 6. Cost tracking

- Every LLM call records `{node, model, prompt_tokens, completion_tokens, cost_usd}`. Use OpenRouter usage accounting (`usage: {include: true}`) to get `cost`.
- For `:free` models also compute `theoretical_cost_usd` from the pricing of the paired paid model in `models.yaml` (`theoretical_price_from`), taken from the models endpoint.
- After each task print: `[COST] total $<x> (theoretical $<y>) | tokens in <a> / out <b> | calls <n>`.
- `MAX_COST_USD` (default 0.50) per task: if the next call would exceed it, stop and tell the user.

## 7. CLI

Start: `agent.exe` or `python -m agent.cli`. Key from `.env` next to the exe; if missing, hidden prompt (`getpass`). LangSmith key optional: without it, one line `[INFO] LangSmith tracing is off`.

| Command | Does |
| --- | --- |
| `help`, `?` | Short guide: what the agent does, commands, audit and question examples |
| `audit <path>` or a message containing a path | Runs the graph (audit path) |
| a question without a path | Runs the graph (question path); the answer is printed inline with the `[COST]` line |
| `/cost` | Cost and tokens so far this session, by node and model |
| `/models` | Active model per role and profile |
| `/new` | Clears session state, including the last report |
| `/summary` | Bonus: writes the session summary (audits, and questions with their answers) to a local `.txt` after `[Y/N]` |
| `/quit` | Exit |

Streaming: `graph.stream(..., stream_mode="updates")`; every node prints `[INFO] Entering Node: <name>`.

Rendering: the report (in `confirm_save`) and answers are rendered as Markdown with `rich` (`hyperlinks=False`, so a link shows its real URL). `<` outside code is escaped first, because `rich` drops raw HTML and a fix often quotes a tag. Everything else (`[INFO]`, `[COST]`, `[ERROR]`, refusals, `/summary`) is printed as plain text. Saved `.report.md` and `/summary` `.txt` files keep the raw text.

Errors: one line `[ERROR] <what happened> - <what to do>`. Dedicated messages for: missing/invalid key (401), no credit (402), rate limit (429), no network, file not found, not HTML, file too big. Traceback only with `--debug` and in `agent.log`.

`--auto` flag: runs one audit non-interactively (`--auto <path> --yes|--no`), used by the evals.

## 8. Evals

All results are CSV files in `evals/results/`. Every eval takes `--profile free|paid` (default `free`; `cost_eval` runs both profiles when the flag is left out, since comparing them is its job). Output is line-buffered, so progress shows while it runs. Fixtures in `evals/fixtures/` (given): three pages and `expected.json` with the expected rule ids per page.

1. `compare_models.py`: run the audit of all three fixture pages with 3 writer models (2 free + 1 paid). Columns: `model, page, seconds, cost_usd, theoretical_cost_usd, recall (expected rule ids found in report), precision (report rule ids that are expected), judge_relevance, judge_accuracy, judge_completeness, judge_format, judge_avg`. The judge model is fixed for all rows and scores 1-5 by `evals/rubric.md`.
2. `cost_eval.py`: 3 common tasks (the 3 fixture pages), one free and one paid profile. Columns: `profile, page, node, model, tokens_in, tokens_out, cost_usd, theoretical_cost_usd`, plus a total row per task.
3. `scope_eval.py`: all questions in `evals/fixtures/scope_questions.json` (given, unchanged) and `evals/fixtures/scope_questions_ask.json` (ids `ask-*`: in-scope questions without a file, plus near-topic questions that must be refused). Columns: `id, question, expected, actual, correct`. `actual` is `error` when the run ends with an error, so a question sent down the audit path does not count as answered. Last row: refusal rate on out-of-scope questions and pass rate on in-scope questions, with the pass rate on the `ask-*` questions shown separately.

## 9. Delivery

- `scripts/build.ps1`: PyInstaller one-file console build, includes `agent/knowledge/rules.md` and `agent/models.yaml` as data files.
- GitHub Release `v1.0.0` with `agent.exe`, then `v1.1.0` (ask mode), then `v1.2.0` (desktop app installer as a bonus). `manifest.json` `download_url` points to the latest one.
- README: what the agent does, graph diagram (Mermaid), extensions (RAG), install and run (source and exe), CLI commands, evals with latest results table, required keys, sample report.
- `.env.example`: `OPENROUTER_API_KEY`, `LANGSMITH_API_KEY`, `LANGSMITH_TRACING`, `LANGSMITH_PROJECT`, `MAX_COST_USD`, `PROFILE` - names only.

## 10. Day plan

Each day ends with: tests pass, `ruff` clean, exe builds, commit + push.

| Day | Date | Task | Done when |
| --- | --- | --- | --- |
| 1 | Thu 19.11 | Scaffold, requirements, `.env.example`, `.gitignore`, `models.yaml` with startup availability check, OpenRouter client with cost record, CLI REPL with `help`/`?`/`/quit` | `python -m agent.cli` starts, `help` works, a test question returns an answer and a `[COST]` line |
| 2 | Fri 20.11 | Skeleton graph (`input_guard` -> `refuse` / echo), `[INFO]` streaming, LangSmith, `scripts/build.ps1`, first exe | `agent.exe` runs from another folder; the run appears in LangSmith |
| 3 | Sun 22.11 | `load_page`, `run_checks` for every rule with a Detection line | For each fixture page, `run_checks` returns exactly the ids in `expected.json` except `SEC-INJ` (that one comes from `content_guard` on day 5); pytest covers it |
| 4 | Mon 23.11 | `retrieve_rules` (BM25), `write_report` | A full report is printed for a fixture page; every issue cites a rule id |
| 5 | Tue 24.11 | `content_guard`, `evaluator` with one revision loop, `confirm_save` with `interrupt()`, `save_report` | End-to-end run: stops at `[Y/N]`, saves the report; out-of-scope question is refused; hidden instruction in the a11y fixture is reported, not followed |
| 6 | Wed 25.11 | `/cost`, `/models`, `/new`, central error handling, key prompt, model fallback on 429/402, `--debug`, `--auto` | All commands work inside the exe; wrong path and wrong key give a clear one-line error |
| 7 | Thu 26.11 | `rubric.md`, judge, the three evals, first run on the paid profile | Three CSV files in `evals/results/` |
| 8 | Fri 27.11 | README, `manifest.json`, final build, Release `v1.0.0` | Download from Releases and run works |
| 9 | Sun 29.11 | Checklist pass, clean-machine test (no Python), `/summary` if time allows | Every row of the course checklist is checked |

If time runs short, drop `/summary` first, then `/models`. Never drop days 7-8.
