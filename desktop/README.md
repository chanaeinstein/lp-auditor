# LP Auditor - Desktop (Track B)

A desktop UI on top of the same agent the CLI runs. It replaces nothing: `agent.exe` and
`python -m agent.cli` work exactly as before.

```
desktop/ui (React + Vite + TypeScript)  --HTTP/SSE-->  agent/api.py (FastAPI sidecar)  -->  agent/graph.py
```

## Run (no Tauri needed)

```powershell
# 1. Python side (from the repo root)
.venv\Scripts\pip install -r requirements.txt
# 2. Build the UI once
cd desktop\ui; npm install; npm run build; cd ..\..
# 3. Start the sidecar - it also serves the built UI
.venv\Scripts\python -m agent.api
# open http://127.0.0.1:8765
```

For UI development, run `python -m agent.api` and `npm run dev` in `desktop/ui`
(http://localhost:5173, `/api` is proxied to the sidecar).

## Settings (environment or `.env` next to the app)

| Name | Default | Meaning |
| --- | --- | --- |
| `OPENROUTER_API_KEY` | - | If missing, the UI asks for a key (kept in memory only) |
| `PROFILE`, `MAX_COST_USD` | `free`, `0.50` | Same as the CLI |
| `LP_API_PORT` | `8765` | Sidecar port (always bound to 127.0.0.1) |
| `LP_UPLOAD_DIR` | `%TEMP%\lp-auditor\uploads` | Where dropped files are copied (one random folder each, deleted when the task ends) |
| `LP_SUMMARY_DIR` | `Documents\LP Auditor` | Where the session summary is saved after approval |
| `LP_UI_DIR` | `desktop/ui/dist` (or inside the server exe) | Built UI to serve at `/` |
| `LP_DEBUG` | off | `1` writes tracebacks to `agent.log` |
| `LP_EXIT_ON_STDIN_EOF` | off | `1` (set by Tauri) stops the server when its stdin closes |

## The window

- **Header**: app name, profile badge, session cost, and Help / Session summary / New session.
- **Conversation**: the message box is at the bottom (Send, a paperclip to attach a file, and
  drag-and-drop anywhere on the window). The hint under the box says *Audit* when a file or an
  `.html` path is present, *Question* otherwise. An empty session shows three examples.
- **A question** shows as two bubbles: what you asked, and the answer (Markdown) with its
  `Context:` line.
- **An audit** shows as one card: score, severity chips, issues by severity (each opens to
  Where / Why / Fix), a Security notes box when `SEC-INJ` is found, a one-line progress with a
  *details* toggle, and the full report. The card is built from the structured findings
  (`findings` event, sent right after `run_checks`); the report Markdown is only rendered.
- **Under the hood** (right edge, closed by default): steps with times, retrieved rules (RAG),
  models per role, cost table.

## Sample page

`GET /api/samples` lists the bundled sample pages, and `POST /api/audit/sample {"id": "page_a11y"}`
audits one (ids only, never a path). The file is `evals/fixtures/page_a11y.html`; the server exe
carries a copy in `samples/` (`scripts/build_server.ps1`). It runs like a dropped file: a temp
copy, and after Save the report is a download.

## Saving reports

Save is the graph's `interrupt()`: nothing is written before the user clicks Save at the
bottom of the report card.

- A page given by path: `<page>.report.md` is written next to the page (as in the CLI); a
  download link is offered too.
- A dropped page or the sample: nothing is written; the browser downloads `<page>.report.md`
  from `GET /api/tasks/{id}/download`, which serves the approved text from memory (409 before
  Save).

## Tests

```powershell
.venv\Scripts\python -m pytest tests/test_api.py -q   # API, fake LLMs
cd desktop\ui; npm test                               # UI, fake server
```

### End-to-end (browser)

`tests/e2e/` drives the built UI in headless Chromium (Playwright) against the real FastAPI
server on 127.0.0.1. Models are faked (`tests/e2e/fake_llm.py`), so the run is fast and
free. Extra test pages (`notes.txt`, `empty.html`, a 2 MB+ `big.html`, `xss.html`) are made
in a temp folder; screenshots of key states go to `%TEMP%\lp-auditor-e2e\screenshots`.

```powershell
.venv\Scripts\python -m playwright install chromium   # once
cd desktop\ui; npm run build; cd ..\..                # the tests use desktop/ui/dist
.venv\Scripts\python -m pytest tests/e2e -q           # fake models
.venv\Scripts\python -m pytest tests/e2e -m live -q   # real free models, 3 audits, on demand
```

Without Playwright, Chromium or a built UI the e2e tests are skipped, so `pytest` and CI
run as before. The live group needs `OPENROUTER_API_KEY` and uses `PROFILE=free`; a 429
from a free model is reported as xfail (the UI shows it as a red card).

## Tauri (desktop/tauri)

- `src-tauri/` - Tauri v2 app: `tauri.conf.json`, `src/main.rs` (starts the server sidecar
  with `LP_EXIT_ON_STDIN_EOF=1`, kills it on exit), icons, capabilities.
- `scripts/build_server.ps1` - builds `dist/lp-auditor-server.exe` (PyInstaller, UI bundled)
  and copies it to `src-tauri/binaries/lp-auditor-server-<target triple>.exe`.
- Inside the Tauri window the UI talks to `http://127.0.0.1:8765` (see `src/api.ts`).
- CI: `.github/workflows/desktop-build.yml` builds the NSIS installer on `windows-latest`
  and uploads it as the artifact `lp-auditor-desktop-windows`.

Local build (needs Rust + Visual Studio Build Tools with "Desktop development with C++"):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_server.ps1
cd desktop\tauri; npm ci; npx tauri build
# installer: desktop\tauri\src-tauri\target\release\bundle\nsis\LP Auditor_1.1.0_x64-setup.exe
```
