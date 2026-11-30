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
| `LP_UPLOAD_DIR` | `uploads/` next to the app | Where dropped files are copied |
| `LP_UI_DIR` | `desktop/ui/dist` | Built UI to serve at `/` |
| `LP_DEBUG` | off | `1` writes tracebacks to `agent.log` |

## Tests

```powershell
.venv\Scripts\python -m pytest tests/test_api.py -q   # API, fake LLMs
cd desktop\ui; npm test                               # UI, fake server
```

## Tauri

Not built yet: Rust/cargo is not installed on the development machine. The UI reads
`VITE_API_BASE` (for example `http://127.0.0.1:8765`) so it can run inside a Tauri
window, and the sidecar already allows the Tauri origins in CORS.
