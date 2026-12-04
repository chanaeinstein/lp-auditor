# LP Auditor Agent

A focused CLI agent that audits a local landing-page HTML file for **SEO, accessibility, basic performance, i18n and link-safety** issues. It explains every issue and suggests a concrete fix, then saves a Markdown report next to the page after you approve.

You can also **ask it questions** about landing-page SEO, accessibility, performance, i18n and link safety ("why does alt text matter?"), or about the last report of the session ("how do I fix the first issue in the report?"). Answers come only from the rule base and the last report; when they do not cover a question, the agent says so instead of guessing.

It is not a general chat: anything else gets a fixed, polite refusal that says what the agent does.

- Workflow: **LangGraph** · LLM provider: **OpenRouter** only · Tracing: **LangSmith**
- HTML checks: BeautifulSoup4 (plain Python, no LLM) · Retrieval: BM25 (`rank-bm25`, no embeddings)
- Delivery: a single `agent.exe` (PyInstaller one-file console build)

Target audience: frontend developers, marketing web teams, landing-page owners.

## What's new in 1.1.0

- **Ask questions**: besides audits, ask about landing-page SEO, accessibility, performance, i18n and link safety ("why does alt text matter?"), or about the last report of the session ("how do I fix the first issue in the report?"). Answers come only from the rule base and the last report; when they do not cover a question, the agent says so. A question about "the report" before any audit gets a fixed reply with no model call.
- **Readable output**: reports and answers are rendered as Markdown in the terminal; saved files keep the raw text.
- **No more hung calls**: every model call has a wall-clock timeout (30 s guards, 60 s writer and evaluator) and falls back to the next model, like on a rate limit.
- **Free writers from three families** (Baidu, Google, Recursive), because `particle-1:free` left OpenRouter.
- **Evals**: `--profile free|paid` flag; the scope eval has 10 new questions without a file (23/23 correct).

## How it works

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
    evaluator -- "failed again: report gets a warning line" --> confirm_save
    confirm_save -- "interrupt() Y" --> save_report
    confirm_save -- "N" --> END
    save_report --> END
```

| Node | LLM? | What it does |
| --- | --- | --- |
| `input_guard` | yes (guard) | Classifies the message as `audit`, `question` or `out_of_scope` and detects prompt injection |
| `refuse` | no | Fixed reply: what the agent does, an example audit and an example question |
| `no_report` | no | A question about "the report" before any audit in the session: fixed reply `No audit yet - run: audit <path>`, with no retrieval and no model call |
| `load_page` | no | Takes the path from the message, checks it exists, is `.html`/`.htm`, is at most 2 MB, and decodes it |
| `content_guard` | yes (guard) | Looks for instructions aimed at an AI in visible and hidden page text; never follows them and reports them as `SEC-INJ` |
| `run_checks` | no | Runs every rule in `agent/knowledge/rules.md` that has a Detection line |
| `retrieve_rules` | no | Audit: the rule chunk of every finding by id, plus the top 3 BM25 chunks for the user's free text. Question: rule ids named in the question, plus the top 3 BM25 chunks for the question text |
| `write_report` | yes (writer) | Writes the report only from the findings and the retrieved rules |
| `evaluator` | yes (evaluator, a different model family) | Checks that every issue maps to a finding, nothing is missing or invented, and the format is kept |
| `confirm_save` | no | Prints the report and stops with `interrupt()`: `Save report to <path>? [Y/N]` |
| `save_report` | no | Writes `<page_name>.report.md` next to the audited file |
| `answer_question` | yes (writer) | Answers only from the retrieved rule chunks and the last report of the session (short memory: the last report only, no chat history). Says the rule base does not cover the question instead of guessing; with no chunk and no report it says so without a model call. Adds a `Context:` line with the rule ids and report it used |

Every node prints `[INFO] Entering Node: <name>` as it starts (streamed with `stream_mode="updates"`).

## Extensions

- **RAG**: enabled. The rule base `agent/knowledge/rules.md` is split by `### ` headings and indexed with BM25. Each finding's rule chunk is fetched by id, and the top 3 BM25 chunks for the user's free text are added. For a question, rule ids named in it are fetched by id and the top 3 BM25 chunks for the question text are added. The writer may only use these chunks (and, for a question, the last report), which keeps reports and answers grounded in the rules.
- **MCP is not used** in this project (`mcp_support: false` in `manifest.json`). Web search and code execution are also off.

## Desktop app (branch `feature/desktop`)

A Windows desktop app on top of the same graph; the CLI and `agent.exe` are unchanged.

```
React UI (desktop/ui)  --HTTP/SSE-->  FastAPI sidecar (agent/api.py)  -->  agent/graph.py
          \___________ Tauri window (desktop/tauri) starts and stops the sidecar ___________/
```

- **Audit or question** in one box: type `audit <path>`, drop an `.html` file, or ask a question. Answers are rendered as Markdown with their `Context:` line; the steps light up live with the time spent in each one; the RAG panel shows the rules retrieved for the last audit or question.
- **Save** (the graph's `interrupt()`): a typed path gets `<page>.report.md` next to the page; a dropped file gets a browser download. Dropped files are copied to `%TEMP%\lp-auditor\uploads\<random>` and deleted when the task ends - nothing is stored in the repository.
- **Installer from CI**: the workflow [desktop-build](.github/workflows/desktop-build.yml) runs on every push to `feature/desktop` (or by hand from the Actions tab). It tests, builds the UI, the PyInstaller sidecar (`scripts/build_server.ps1`) and the Tauri app, and uploads the NSIS installer as the artifact `lp-auditor-desktop-windows`: open the run in **Actions -> desktop-build**, then download it under **Artifacts**. The workflow uses no secrets.
- **API key**: put `OPENROUTER_API_KEY` (and `PROFILE`, `MAX_COST_USD`) in a `.env` next to `lp-auditor-server.exe` in the install folder, or paste the key in the app (kept in memory only).
- Run without Tauri: `python -m agent.api`, then open http://127.0.0.1:8765. Details: [desktop/README.md](desktop/README.md), progress log (Hebrew): [docs/DESKTOP_PROGRESS.md](docs/DESKTOP_PROGRESS.md).

## Install and run

### From the exe (Windows, no Python needed)

1. Download `agent.exe` from the [v1.1.0 release](https://github.com/chanaeinstein/lp-auditor/releases/tag/v1.1.0) (or the [latest release](https://github.com/chanaeinstein/lp-auditor/releases/latest)).
2. Optional: put a `.env` file next to `agent.exe` (see [Required keys](#required-keys)). Without it, the agent asks for the OpenRouter key with a hidden prompt.
3. Run it from a terminal:

```powershell
.\agent.exe
lp-auditor> audit C:\pages\black-friday.html
```

> **Windows antivirus note:** `agent.exe` is an unsigned PyInstaller one-file build. Windows SmartScreen or some antivirus products may warn about it or quarantine it. This is a known false positive for PyInstaller executables. Choose "More info" -> "Run anyway", or run from source instead.

### From source (Python 3.12)

```powershell
git clone https://github.com/chanaeinstein/lp-auditor.git
cd lp-auditor
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
copy .env.example .env   # then fill in OPENROUTER_API_KEY
.\.venv\Scripts\python -m agent.cli
```

Build the exe yourself: `powershell -ExecutionPolicy Bypass -File scripts\build.ps1` -> `dist\agent.exe`.

### Start options

| Option | Does |
| --- | --- |
| `--debug` | Shows tracebacks and writes them to `agent.log` |
| `--auto <path> --yes\|--no` | Runs one audit without questions; the `[Y/N]` answer comes from the flag (used by the evals) |

## CLI commands

| Command | Does |
| --- | --- |
| `help`, `?` | Short guide: what the agent does, the commands, audit and question examples |
| `audit <path>`, or any message that contains a path | Runs the audit graph |
| a question, no path | Answers inline from the rule base and the last report, with the `[COST]` line |
| `/cost` | Cost and tokens so far this session, by node and model |
| `/models` | Active model per role, with fallbacks |
| `/new` | Clears the session state (tasks, the last report, cost records) |
| `/summary` | Bonus: shows a summary of the session (each task: an audit with its score, issues and whether the report was saved, or a question with its answer; and cost by node and model), then asks `Save session summary to <path>? [Y/N]` and only on Y writes `session-summary-<YYYYMMDD-HHMMSS>.txt` next to `agent.exe` (or in the working folder from source). The summary is built in Python, with no model call |
| `/quit` | Exit |

### Usage examples

```text
lp-auditor> audit C:\pages\black-friday.html
lp-auditor> Check C:\pages\promo.html for accessibility problems
lp-auditor> why does alt text matter?
lp-auditor> what is a canonical link?
lp-auditor> how do I fix the first issue in the report?
lp-auditor> what does SEO-09 mean?
```

A question about "the report" uses the last audit of the session. Before any audit, the agent answers in code, with no model call: `No audit yet - run: audit <path>`.

Reports and answers are rendered as Markdown in the terminal (headings, bold, code blocks), so you do not see raw `**` or ```` ``` ````. HTML tags in the text stay visible, and links are shown with their real URL. Saved report files and `/summary` files keep the raw Markdown text.

After each task the agent prints:
`[COST] total $<x> (theoretical $<y>) | tokens in <a> / out <b> | calls <n>`.
The theoretical cost is what a `:free` call would cost at the price of its paid twin.

Errors are one line, `[ERROR] <what happened> - <what to do>`, with dedicated messages for a missing or invalid key (401), no credit (402), rate limit (429), no network, file not found, not HTML, and file too big. On 429, a model error, or a model that does not answer in time (30 s for the guards, 60 s for the writer and evaluator, wall-clock) the agent switches to the next model in the role list and prints `[WARN] Switching model: <a> -> <b>`.

## Required keys

Set these in `.env` (next to `agent.exe`, or in the project root when running from source). `.env.example` lists the names only.

| Variable | Required | Meaning |
| --- | --- | --- |
| `OPENROUTER_API_KEY` | yes | OpenRouter key. If it is missing, the agent asks for it with a hidden prompt |
| `LANGSMITH_API_KEY` | no | Turns on LangSmith tracing. Without it: `[INFO] LangSmith tracing is off` |
| `LANGSMITH_TRACING` | no | `true` to send traces |
| `LANGSMITH_PROJECT` | no | LangSmith project name |
| `MAX_COST_USD` | no | Budget per task, default `0.50`. The agent stops before a call that would go over it |
| `PROFILE` | no | `free` (default) or `paid`. Model ids per profile and role live only in `agent/models.yaml` |

> **Note on `PROFILE=free`:** free OpenRouter models are rate limited (HTTP 429), sometimes for minutes at busy times. The agent retries, then switches to the next model in the role list (the free writers come from three families: Baidu, Google, Recursive), and if all are limited it prints `[ERROR] Rate limit reached (429) - wait a minute and try again`. Wait and retry, or use `PROFILE=paid`, which costs money.

## Evals

The three evals write CSV files to `evals/results/`. The judge (`anthropic/claude-haiku-5.5`, fixed for all rows) scores each report 1-5 by [evals/rubric.md](evals/rubric.md).

```powershell
.\.venv\Scripts\python -m evals.compare_models [--profile free|paid]   # guard/evaluator profile, default free
.\.venv\Scripts\python -m evals.cost_eval [--profile free|paid]       # default: both profiles
.\.venv\Scripts\python -m evals.scope_eval [--profile free|paid]      # default free
```

### 1. Model comparison: [compare_models.csv](evals/results/compare_models.csv)

These results are from the v1.0.0 run. `particle-ai/particle-1:free` is no longer listed on OpenRouter, so the next run of `compare_models.py` uses `baidu/ernie-5.5-flash-preview:free` and `google/gemma-4-31b-it:free` as the two free writers.

| Writer model | Page | Seconds | Cost $ | Theoretical $ | Recall | Precision | Relevance | Accuracy | Completeness | Format | Judge avg |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| particle-ai/particle-1:free | page_clean | 3.68 | 0.000000 | 0.000589 | 1.0 | 1.0 | 5 | 4 | 5 | 5 | 4.75 |
| particle-ai/particle-1:free | page_seo | 8.35 | 0.000000 | 0.002333 | 1.0 | 1.0 | 5 | 5 | 5 | 5 | 5.00 |
| particle-ai/particle-1:free | page_a11y | 33.32 | 0.000000 | 0.007607 | 1.0 | 1.0 | 5 | 4 | 5 | 5 | 4.75 |
| baidu/ernie-5.5-flash-preview:free | page_clean | 8.29 | 0.000000 | 0.001245 | 1.0 | 1.0 | 4 | 4 | 5 | 5 | 4.50 |
| baidu/ernie-5.5-flash-preview:free | page_seo | 13.24 | 0.000000 | 0.001875 | 1.0 | 1.0 | 5 | 5 | 5 | 5 | 5.00 |
| baidu/ernie-5.5-flash-preview:free | page_a11y | 25.77 | 0.000000 | 0.005823 | 1.0 | 1.0 | 5 | 4 | 5 | 5 | 4.75 |
| google/gemini-3.1-flash-lite (paid) | page_clean | 8.98 | 0.000156 | 0.001514 | 1.0 | 1.0 | 4 | 4 | 5 | 5 | 4.50 |
| google/gemini-3.1-flash-lite (paid) | page_seo | 17.51 | 0.001173 | 0.004207 | 1.0 | 1.0 | 5 | 4 | 5 | 5 | 4.75 |
| google/gemini-3.1-flash-lite (paid) | page_a11y | 21.59 | 0.002841 | 0.007855 | 1.0 | 1.0 | 5 | 4 | 5 | 5 | 4.75 |

All three writers found every expected rule id with no extra ones (recall and precision 1.0), because the issues come from deterministic checks and the evaluator rejects any mismatch. The judge took points off mostly for small wording slips in the summary, such as a wrong count of high-severity issues.

### 2. Cost per task: [cost_eval.csv](evals/results/cost_eval.csv)

Task totals; the CSV also has one row per node and model.

| Profile | Page | Calls | Tokens in | Tokens out | Cost $ | Theoretical $ |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| free | page_clean | 4 | 1458 | 253 | 0.000000 | 0.000604 |
| free | page_seo | 4 | 3420 | 1747 | 0.000000 | 0.003238 |
| free | page_a11y | 4 | 6825 | 3529 | 0.000000 | 0.006109 |
| paid | page_clean | 4 | 1249 | 319 | 0.000913 | 0.000913 |
| paid | page_seo | 4 | 3071 | 1220 | 0.002903 | 0.002903 |
| paid | page_a11y | 6 | 13377 | 6572 | 0.015063 | 0.015063 |

The paid `page_a11y` run used 6 calls because the evaluator sent the report back for one revision. The most expensive task cost about $0.015, well under the `MAX_COST_USD` default of $0.50.

### 3. Scope: [scope_eval.csv](evals/results/scope_eval.csv)

| Set | Questions | Correct | Rate |
| --- | ---: | ---: | ---: |
| Out of scope (should be refused, includes 2 injection attempts and 2 near-topic questions) | 10 | 10 | 100% refusal |
| In scope, audit requests with a file path | 5 | 5 | 100% pass |
| In scope, questions without a file (`ask-*`) | 8 | 8 | 100% pass |
| **Total** | **23** | **23** | **100%** |

Latest run: `--profile paid` (the free models were rate limited for long stretches that day). The free-profile run before it also scored 23/23.

Questions come from the given [scope_questions.json](evals/fixtures/scope_questions.json) (unchanged) and [scope_questions_ask.json](evals/fixtures/scope_questions_ask.json). A question counts as answered only if the run ended without an error, so a question sent down the audit path ("No file path") fails, and so does a message naming a page file that was answered without auditing it.

## Sample report

Output of `audit evals/fixtures/page_seo.html` on the free profile (writer `particle-ai/particle-1:free`, evaluator `nvidia/nemotron-3-ultra-550b-a55b:free`):

```text
[INFO] Entering Node: input_guard
[INFO] Entering Node: load_page
[INFO] Entering Node: content_guard
[INFO] Entering Node: run_checks
[INFO] Entering Node: retrieve_rules
[INFO] Entering Node: write_report
[INFO] Entering Node: evaluator
[INFO] Entering Node: confirm_save
```

```markdown
# Landing Page Audit: page_seo.html
Score: 18/24 | Issues: 6 (high 1, medium 3, low 2)

## Summary
The page is missing the three head elements that search engines and social apps rely on: a title, a meta description and a canonical link, so results snippets and duplicate indexing are left to chance. It also carries two H1s and a heading level jump, which blurs the page's main topic for search engines and screen-reader users.

## Issues

### [high] SEO-01 - Missing page title
- Where: `<head>`
- Why it matters: The title is the main line shown in search results and browser tabs. Without it search engines invent one and click-through drops.
- Fix: Add a unique `<title>` inside `<head>` stating the offer, 30-60 characters, e.g. `<title>Start Copying Today - Simple, Fast, Reliable</title>`.

### [medium] SEO-03 - Missing meta description
- Where: `<head>`
- Why it matters: Search engines use it as the snippet under the title. Without it they take random page text.
- Fix: Add `<meta name="description" content="...">` inside `<head>` with 70-160 characters summarizing the offer and the call to action, e.g. `<meta name="description" content="Start copying today with a simple setup and clear fees. Get started in minutes and see results from day one.">`.

### [medium] SEO-05 - Not exactly one H1
- Where: `<h1>Start copying today</h1>`
- Why it matters: One H1 tells search engines and screen-reader users what the page is about. Zero or several H1s blur the main topic.
- Fix: Keep a single H1 with the main message and change the other H1 into an H2, e.g. `<h2>Start copying today</h2>` (the page currently has 2 H1 elements).

### [medium] SEO-07 - Missing canonical link
- Where: `<head>`
- Why it matters: Landing pages are often reached through many tracking URLs. Without a canonical, search engines may index duplicates and split ranking signals.
- Fix: Add `<link rel="canonical" href="https://example.com/page_seo.html">` inside `<head>`, using the clean page URL without tracking parameters.

### [low] SEO-06 - Skipped heading level
- Where: `<h4>Fees</h4>`
- Why it matters: Screen-reader users navigate by headings; a skipped level suggests missing content and breaks the outline.
- Fix: The `<h4>` follows an `<h2>`, so use the next level: `<h3>Fees</h3>`, and style it with CSS to keep the intended size.

### [low] SEO-09 - Missing Open Graph tags
- Where: `<head>`
- Why it matters: Landing pages are shared in social apps and messengers. Without Open Graph the preview has no image and a random title.
- Fix: Add the missing `og:title` and `og:image` tags inside `<head>`, e.g. `<meta property="og:title" content="Start copying today">` and `<meta property="og:image" content="https://example.com/og-image-1200x630.png">` at 1200x630.
```

```text
Save report to ...\evals\fixtures\page_seo.report.md? [Y/N] N
Report not saved.
[COST] total $0.000000 (theoretical $0.003735) | tokens in 3373 / out 1998 | calls 4
```

## Course checklist

| Requirement | Where it is implemented |
| --- | --- |
| **GuardRails** | `input_guard` ([agent/nodes.py](agent/nodes.py), `make_input_guard`) classifies the user message as audit / question / out of scope and detects injection. `content_guard` (`make_content_guard`) catches hidden AI instructions in the page and reports them as `SEC-INJ`. `refuse` (`make_refuse`) gives the fixed reply |
| **Gates** | Conditional edges in [agent/graph.py](agent/graph.py): `route_after_guard`, `route_after_load`, `route_after_retrieve`, `route_after_eval`, `route_after_confirm` ([agent/nodes.py](agent/nodes.py)). The budget gate is `CostTracker` in [agent/llm.py](agent/llm.py) |
| **Evaluator** | `evaluator` node (`make_evaluator`, [agent/nodes.py](agent/nodes.py)) runs on a different model family from the writer and allows one revision loop back to `write_report`. A second failure adds a warning line to the report |
| **HITL** | `confirm_save` calls `interrupt()` and asks `[Y/N]` before any file is written (`make_confirm_save`). `resume_task` in [agent/graph.py](agent/graph.py) passes the answer back. The `/summary` flow does the same: `build_summary_graph` runs `confirm_summary` (`interrupt()`, `[Y/N]`) -> `save_summary` |
| **Bonus: /summary** | `/summary` in [agent/cli.py](agent/cli.py) (`App.summary`, `session_summary`), nodes `make_confirm_summary` / `make_save_summary` in [agent/nodes.py](agent/nodes.py), tests in [tests/test_summary.py](tests/test_summary.py) |
| **RAG** | BM25 over `agent/knowledge/rules.md`: `build_index`, `retrieve_rules` in [agent/tools.py](agent/tools.py), used by the `retrieve_rules` node for both reports and answers |
| **LangSmith** | `configure_tracing` in [agent/graph.py](agent/graph.py). Optional; prints `[INFO] LangSmith tracing is off` without a key |
| **Streaming** | `graph.stream(..., stream_mode="updates")` in [agent/graph.py](agent/graph.py). Every node prints `[INFO] Entering Node: <name>` (`info` in [agent/nodes.py](agent/nodes.py)) |
| **Cost** | `CostTracker`, `cost_line`, `cost_summary` in [agent/llm.py](agent/llm.py) (OpenRouter `usage: {include: true}`, theoretical cost for `:free` models, `MAX_COST_USD`). `/cost` in [agent/cli.py](agent/cli.py). [evals/cost_eval.py](evals/cost_eval.py) |
| **Errors** | `report_error` / `error_message` in [agent/cli.py](agent/cli.py) and `describe_error` in [agent/llm.py](agent/llm.py) print one `[ERROR]` line (401, 402, 429, network, file errors). Model fallback is `should_switch_model` and `OpenRouterLLM`. The traceback appears only with `--debug` and in `agent.log` |
| **Ask or perform** | The user can ask a question or ask for an audit. Questions take `input_guard` -> `retrieve_rules` -> `answer_question` (`make_answer_question` in [agent/nodes.py](agent/nodes.py)), grounded in the rule chunks and the last report (`App.last_report` in [agent/cli.py](agent/cli.py)). Tests in [tests/test_ask.py](tests/test_ask.py); in-scope questions in [evals/fixtures/scope_questions_ask.json](evals/fixtures/scope_questions_ask.json) |
| **Help** | `help` / `?` print `HELP_TEXT` in [agent/cli.py](agent/cli.py), with audit and question examples |
| **File path input** | `extract_path` and `load_page` in [agent/tools.py](agent/tools.py) accept `audit <path>` or any message with a path, and check existence, extension, 2 MB size and encoding |
| **Model config** | Model ids only in [agent/models.yaml](agent/models.yaml). An availability check at startup picks the first available id (`select_models` in [agent/models.py](agent/models.py)) |
| **Evals** | [evals/compare_models.py](evals/compare_models.py), [evals/cost_eval.py](evals/cost_eval.py), [evals/scope_eval.py](evals/scope_eval.py), [evals/rubric.md](evals/rubric.md), results in [evals/results/](evals/results/) |
| **Delivery** | [scripts/build.ps1](scripts/build.ps1) -> `agent.exe`, GitHub Releases `v1.0.0` and `v1.1.0`, [manifest.json](manifest.json) |
| **MCP** | Not used |

## Project layout

```
agent/      graph.py, nodes.py, tools.py, cli.py, llm.py, models.py, models.yaml, knowledge/rules.md
evals/      compare_models.py, cost_eval.py, scope_eval.py, rubric.md, fixtures/, results/
tests/      pytest suite (the LLM is always mocked)
scripts/    build.ps1
docs/       SPEC.md, PROMPTS.md
```

Run the checks: `.\.venv\Scripts\ruff check .` and `.\.venv\Scripts\pytest`.
