import { useCallback, useEffect, useRef, useState } from "react";
import {
  api,
  ApiError,
  apiUrl,
  followTask,
  startDownload,
  type ApiErrorBody,
  type Cost,
  type Health,
  type Models,
  type TaskResult,
} from "./api";
import { applyEvent, guessMode, newTask, type Mode, type TaskView } from "./taskState";
import { Composer } from "./components/Composer";
import { CostPanel } from "./components/CostPanel";
import { HelpDialog, SaveDialog } from "./components/Dialogs";
import { ErrorBanner } from "./components/ErrorBanner";
import { ModelsCard, RagPanel, type Retrieval } from "./components/Extensions";
import { KeyForm } from "./components/KeyForm";
import { Answer, Report } from "./components/Report";
import { Steps } from "./components/Steps";

const NO_KEY_REASON =
  "No OPENROUTER_API_KEY was found in .env next to the app. Paste a key to start.";
const KEY_CODES = new Set(["key_missing", "key_invalid"]);
const STARTUP_TRIES = import.meta.env.MODE === "test" ? 1 : 30;
const STARTUP_DELAY_MS = 500;

const STATUS_TEXT: Record<TaskView["status"], string> = {
  running: "Working...",
  waiting: "Waiting for your answer",
  done: "Done",
  error: "Stopped with an error",
  cancelled: "Cancelled",
};

interface Notice {
  text: string;
  downloadUrl?: string;
  downloadName?: string;
}

function asBody(exc: unknown): ApiErrorBody {
  if (exc instanceof ApiError) return { status: exc.status, code: exc.code, message: exc.message };
  return { status: 0, code: "internal", message: "Unexpected error in the app - try again" };
}

/** Which path the task took, from the nodes it entered. */
function taskLabel(view: TaskView): Mode {
  return view.steps.some((s) => s.node === "load_page" && s.runs > 0) ? "audit" : "question";
}

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [serverDown, setServerDown] = useState("");
  const [keyReason, setKeyReason] = useState("");
  const [models, setModels] = useState<Models | null>(null);
  const [task, setTask] = useState<TaskView | null>(null);
  const [taskCost, setTaskCost] = useState<Cost | null>(null);
  const [retrieval, setRetrieval] = useState<Retrieval | null>(null);
  const [sessionCost, setSessionCost] = useState<Cost | null>(null);
  const [error, setError] = useState<ApiErrorBody | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [help, setHelp] = useState(false);
  const [answering, setAnswering] = useState(false);
  const stopStream = useRef<(() => void) | null>(null);

  const showError = useCallback((body: ApiErrorBody) => {
    setError(body);
    if (KEY_CODES.has(body.code)) setKeyReason(body.message);
  }, []);

  const refreshHealth = useCallback(async () => {
    try {
      const h = await api.health();
      setHealth(h);
      setServerDown("");
      setKeyReason(h.key_configured ? "" : NO_KEY_REASON);
    } catch (exc) {
      setServerDown(asBody(exc).message);
    }
  }, []);

  const loadModels = useCallback(async () => {
    try {
      setModels(await api.models());
    } catch (exc) {
      showError(asBody(exc));
    }
  }, [showError]);

  useEffect(() => {
    // In the desktop app the window can open before the sidecar listens: retry the first
    // health check for a few seconds before showing "Server not running".
    let cancelled = false;
    async function firstContact() {
      for (let attempt = 0; attempt < STARTUP_TRIES && !cancelled; attempt++) {
        try {
          const h = await api.health();
          if (cancelled) return;
          setHealth(h);
          setServerDown("");
          setKeyReason(h.key_configured ? "" : NO_KEY_REASON);
          return;
        } catch (exc) {
          if (attempt === STARTUP_TRIES - 1) setServerDown(asBody(exc).message);
          else await new Promise((resolve) => window.setTimeout(resolve, STARTUP_DELAY_MS));
        }
      }
    }
    void firstContact();
    return () => {
      cancelled = true;
      stopStream.current?.();
    };
  }, []);

  useEffect(() => {
    if (health?.key_configured) void loadModels();
  }, [health?.key_configured, loadModels]);

  // The RAG panel follows every audit and question as soon as its retrieval step ran.
  const retrievedIds = task?.retrieved;
  const retrievedLabel = task ? taskLabel(task) : "audit";
  useEffect(() => {
    if (retrievedIds) setRetrieval({ ids: retrievedIds, label: retrievedLabel });
  }, [retrievedIds, retrievedLabel]);

  const onDone = useCallback(
    (result: TaskResult) => {
      if (result.error) showError(result.error);
      if (result.kind === "audit") {
        setTaskCost(result.cost);
        void loadModels(); // a fallback may have switched a model
      }
      const refused = result.outcome === "refused";
      if (result.reply && !result.error && !result.answer && !refused) {
        setNotice({
          text: result.reply,
          downloadUrl: result.download_url || undefined,
          downloadName: result.download_name || undefined,
        });
      }
      // An uploaded page has no folder of its own: after Save, the browser downloads it.
      if (result.download_url && result.source === "upload") {
        startDownload(result.download_url, result.download_name);
      }
      void refreshHealth();
      setSessionCost((current) => {
        if (current) void api.cost().then(setSessionCost).catch(() => undefined);
        return current;
      });
    },
    [loadModels, refreshHealth, showError],
  );

  const follow = useCallback(
    (id: string, kind: "audit" | "summary", mode: Mode = "audit") => {
      stopStream.current?.();
      setTask(newTask(id, kind, mode));
      stopStream.current = followTask(
        id,
        (event) => {
          setTask((view) => (view && view.id === id ? applyEvent(view, event) : view));
          if (event.type === "done") onDone(event.result);
        },
        () =>
          showError({
            status: 0,
            code: "stream_lost",
            message: "Lost the connection to the server - check that it is still running",
          }),
      );
    },
    [onDone, showError],
  );

  async function send(message: string, file: File | null) {
    setError(null);
    setNotice(null);
    try {
      const started = file ? await api.upload(file, message) : await api.send(message);
      follow(started.task_id, "audit", guessMode(message, file !== null));
    } catch (exc) {
      showError(asBody(exc));
    }
  }

  async function answer(approve: boolean) {
    if (!task) return;
    setAnswering(true);
    try {
      await api.resume(task.id, approve);
    } catch (exc) {
      showError(asBody(exc));
    } finally {
      setAnswering(false);
    }
  }

  async function startSummary() {
    setError(null);
    setNotice(null);
    try {
      const started = await api.startSummary();
      follow(started.task_id, "summary");
    } catch (exc) {
      showError(asBody(exc));
    }
  }

  async function newSession() {
    setError(null);
    try {
      await api.newSession();
      stopStream.current?.();
      setTask(null);
      setTaskCost(null);
      setRetrieval(null);
      setSessionCost(null);
      setNotice({ text: "Session cleared." });
      if (health?.key_configured) void loadModels();
    } catch (exc) {
      showError(asBody(exc));
    }
  }

  async function showSessionCost() {
    try {
      setSessionCost(await api.cost());
    } catch (exc) {
      showError(asBody(exc));
    }
  }

  const busy = task?.status === "running" || task?.status === "waiting";
  const blocked = Boolean(serverDown) || Boolean(keyReason);
  const result = task?.result ?? null;
  const agentTask = task?.kind === "audit" ? task : null;
  const refused = result?.kind === "audit" && result.outcome === "refused";
  const isAudit = agentTask ? taskLabel(agentTask) === "audit" : true;

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="logo" aria-hidden="true">
            ✓
          </span>
          <div>
            <h1>LP Auditor</h1>
            <p className="tagline">Landing-page audit: SEO, accessibility, performance, i18n</p>
          </div>
        </div>
        <div className="top-actions">
          {health && (
            <span className="pill" title="Model profile">
              {health.profile}
            </span>
          )}
          <button
            type="button"
            className="btn"
            onClick={startSummary}
            disabled={busy || blocked}
          >
            Session summary
          </button>
          <button type="button" className="btn" onClick={newSession} disabled={task?.status === "running" || Boolean(serverDown)}>
            New session
          </button>
          <button
            type="button"
            className="icon-btn help-btn"
            aria-label="Help"
            title="Help"
            onClick={() => setHelp(true)}
          >
            ?
          </button>
        </div>
      </header>

      <div className="layout">
        <main className="main">
          {serverDown && (
            <div className="banner banner-error" role="alert">
              <div>
                <strong>Server not running</strong>
                <p>{serverDown}</p>
              </div>
              <button type="button" className="btn" onClick={refreshHealth}>
                Retry
              </button>
            </div>
          )}
          {error && <ErrorBanner error={error} onDismiss={() => setError(null)} />}
          {notice && !error && (
            <div className="banner banner-info" role="status">
              <p>
                {notice.text}
                {notice.downloadUrl && (
                  <>
                    {" "}
                    <a href={apiUrl(notice.downloadUrl)} download={notice.downloadName}>
                      Download {notice.downloadName}
                    </a>
                  </>
                )}
              </p>
              <button
                type="button"
                className="icon-btn"
                aria-label="Dismiss"
                onClick={() => setNotice(null)}
              >
                ×
              </button>
            </div>
          )}

          {!serverDown && keyReason && (
            <KeyForm
              reason={keyReason}
              onSaved={() => {
                setError(null);
                setNotice({ text: "Key accepted. It is kept in memory only." });
                void refreshHealth().then(loadModels);
              }}
            />
          )}

          <Composer
            disabled={busy || blocked}
            onSubmit={send}
            onReject={(message) =>
              showError({ status: 0, code: message.startsWith("File too big") ? "file_too_big" : "not_html", message })
            }
          />

          {task && (
            <section className="card" aria-label="Progress" aria-live="polite">
              <div className="card-head">
                <h2>
                  {task.kind === "summary"
                    ? "Session summary"
                    : isAudit
                      ? "Audit steps"
                      : "Question steps"}
                </h2>
                <span className={`status status-${task.status}`}>{STATUS_TEXT[task.status]}</span>
              </div>
              <Steps steps={task.steps} waiting={task.status === "waiting"} />
              {task.warnings.map((w) => (
                <p key={w} className="warn-line">
                  {w}
                </p>
              ))}
            </section>
          )}

          {refused && result?.reply && (
            <section className="card" aria-label="Reply">
              <h2>Reply</h2>
              <p className="reply">{result.reply}</p>
            </section>
          )}

          {result?.answer && <Answer answer={result.answer} context={result.context} />}

          {agentTask?.report && (
            <Report
              markdown={agentTask.report}
              savedPath={agentTask.result?.saved_path ?? ""}
              downloadUrl={agentTask.result?.download_url ?? ""}
              downloadName={agentTask.result?.download_name ?? ""}
            />
          )}

          <CostPanel
            taskCost={taskCost}
            sessionCost={sessionCost}
            onShowSession={showSessionCost}
            onHideSession={() => setSessionCost(null)}
          />
        </main>

        <aside className="side" aria-label="Side panel">
          <RagPanel retrieval={retrieval} />
          <ModelsCard models={models} />
        </aside>
      </div>

      {task?.status === "waiting" && (
        <SaveDialog
          kind={task.kind}
          question={task.question}
          summary={task.summary}
          upload={task.question.includes("(download)")}
          busy={answering}
          onAnswer={answer}
        />
      )}
      {help && <HelpDialog onClose={() => setHelp(false)} />}
    </div>
  );
}
