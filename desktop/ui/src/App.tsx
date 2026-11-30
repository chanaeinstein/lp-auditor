import { useCallback, useEffect, useRef, useState } from "react";
import {
  api,
  ApiError,
  followTask,
  type ApiErrorBody,
  type Cost,
  type Health,
  type Models,
  type TaskResult,
} from "./api";
import { applyEvent, newTask, type TaskView } from "./taskState";
import { Composer } from "./components/Composer";
import { CostPanel } from "./components/CostPanel";
import { HelpDialog, SaveDialog } from "./components/Dialogs";
import { ErrorBanner } from "./components/ErrorBanner";
import { ModelsCard, RagPanel } from "./components/Extensions";
import { KeyForm } from "./components/KeyForm";
import { Report } from "./components/Report";
import { Steps } from "./components/Steps";

const NO_KEY_REASON =
  "No OPENROUTER_API_KEY was found in .env next to the app. Paste a key to start auditing.";
const KEY_CODES = new Set(["key_missing", "key_invalid"]);

const STATUS_TEXT: Record<TaskView["status"], string> = {
  running: "Working...",
  waiting: "Waiting for your answer",
  done: "Done",
  error: "Stopped with an error",
  cancelled: "Cancelled",
};

function asBody(exc: unknown): ApiErrorBody {
  if (exc instanceof ApiError) return { status: exc.status, code: exc.code, message: exc.message };
  return { status: 0, code: "internal", message: "Unexpected error in the app - try again" };
}

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [serverDown, setServerDown] = useState("");
  const [keyReason, setKeyReason] = useState("");
  const [models, setModels] = useState<Models | null>(null);
  const [task, setTask] = useState<TaskView | null>(null);
  const [lastAudit, setLastAudit] = useState<TaskResult | null>(null);
  const [sessionCost, setSessionCost] = useState<Cost | null>(null);
  const [error, setError] = useState<ApiErrorBody | null>(null);
  const [notice, setNotice] = useState("");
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
    void refreshHealth();
    return () => stopStream.current?.();
  }, [refreshHealth]);

  useEffect(() => {
    if (health?.key_configured) void loadModels();
  }, [health?.key_configured, loadModels]);

  const onDone = useCallback(
    (result: TaskResult) => {
      if (result.error) showError(result.error);
      if (result.kind === "audit") {
        setLastAudit(result);
        void loadModels(); // a fallback may have switched a model
      }
      if (result.reply && !result.error) setNotice(result.reply);
      void refreshHealth();
      setSessionCost((current) => {
        if (current) void api.cost().then(setSessionCost).catch(() => undefined);
        return current;
      });
    },
    [loadModels, refreshHealth, showError],
  );

  const follow = useCallback(
    (id: string, kind: "audit" | "summary") => {
      stopStream.current?.();
      setTask(newTask(id, kind));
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

  async function startAudit(message: string, file: File | null) {
    setError(null);
    setNotice("");
    try {
      const started = file ? await api.upload(file, message) : await api.audit(message);
      follow(started.task_id, "audit");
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
    setNotice("");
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
      setLastAudit(null);
      setSessionCost(null);
      setNotice("Session cleared.");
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
  const reportTask = task?.kind === "audit" ? task : null;
  const refused = result?.kind === "audit" && result.in_scope === false;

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
              <p>{notice}</p>
              <button
                type="button"
                className="icon-btn"
                aria-label="Dismiss"
                onClick={() => setNotice("")}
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
                setNotice("Key accepted. It is kept in memory only.");
                void refreshHealth().then(loadModels);
              }}
            />
          )}

          <Composer
            disabled={busy || blocked}
            onSubmit={startAudit}
            onReject={(message) =>
              showError({ status: 0, code: message.startsWith("File too big") ? "file_too_big" : "not_html", message })
            }
          />

          {task && (
            <section className="card" aria-label="Progress" aria-live="polite">
              <div className="card-head">
                <h2>{task.kind === "audit" ? "Audit steps" : "Session summary"}</h2>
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

          {reportTask?.report && (
            <Report markdown={reportTask.report} savedPath={reportTask.result?.saved_path ?? ""} />
          )}

          <CostPanel
            taskCost={lastAudit?.cost ?? null}
            sessionCost={sessionCost}
            onShowSession={showSessionCost}
            onHideSession={() => setSessionCost(null)}
          />
        </main>

        <aside className="side" aria-label="Side panel">
          <RagPanel retrieved={lastAudit?.retrieved_rules ?? []} />
          <ModelsCard models={models} />
        </aside>
      </div>

      {task?.status === "waiting" && (
        <SaveDialog
          kind={task.kind}
          question={task.question}
          summary={task.summary}
          busy={answering}
          onAnswer={answer}
        />
      )}
      {help && <HelpDialog onClose={() => setHelp(false)} />}
    </div>
  );
}
