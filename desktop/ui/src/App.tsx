import { useCallback, useEffect, useLayoutEffect, useRef, useState, type DragEvent } from "react";
import {
  api,
  ApiError,
  followTask,
  startDownload,
  type ApiErrorBody,
  type Cost,
  type Health,
  type Models,
  type Sample,
  type TaskEvent,
  type TaskResult,
} from "./api";
import { applyEvent, guessMode, newTask, viewKind, type Mode, type TaskView } from "./taskState";
import { Composer, fileProblem } from "./components/Composer";
import { usd } from "./components/CostTable";
import { HelpDialog } from "./components/Dialogs";
import { ErrorCard } from "./components/ErrorCard";
import type { Retrieval } from "./components/Extensions";
import { KeyForm } from "./components/KeyForm";
import { EmptyState, TurnView, type Turn } from "./components/Thread";
import { UnderTheHood } from "./components/UnderTheHood";

const NO_KEY_REASON =
  "No OPENROUTER_API_KEY was found in .env next to the app. Paste a key to start.";
const KEY_CODES = new Set(["key_missing", "key_invalid"]);
const STARTUP_TRIES = import.meta.env.MODE === "test" ? 1 : 30;
const STARTUP_DELAY_MS = 500;
const SAMPLE_ID = "page_a11y";

function asBody(exc: unknown): ApiErrorBody {
  if (exc instanceof ApiError) return { status: exc.status, code: exc.code, message: exc.message };
  return { status: 0, code: "internal", message: "Unexpected error in the app - try again" };
}

/** What a screen reader hears when a task changes state. */
function announcement(kind: "audit" | "summary", event: TaskEvent): string {
  if (event.type === "interrupt") {
    return kind === "summary"
      ? "The session summary is ready. Choose Save or Don't save."
      : "The report is ready. Choose Save or Don't save at the bottom of the card.";
  }
  if (event.type === "done") {
    if (event.result.status === "error") return "The task stopped with an error.";
    return event.result.answer ? "The answer is ready." : "Done.";
  }
  return "";
}

let turnCounter = 0;

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [serverDown, setServerDown] = useState("");
  const [keyReason, setKeyReason] = useState("");
  const [models, setModels] = useState<Models | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [sessionCost, setSessionCost] = useState<Cost | null>(null);
  const [sample, setSample] = useState<Sample | null>(null);
  const [error, setError] = useState<ApiErrorBody | null>(null);
  const [notice, setNotice] = useState("");
  const [announce, setAnnounce] = useState("");
  const [help, setHelp] = useState(false);
  const closeHelp = useCallback(() => setHelp(false), []);
  const [hood, setHood] = useState(false);
  const [answering, setAnswering] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);
  const stopStream = useRef<(() => void) | null>(null);
  const thread = useRef<HTMLDivElement>(null);
  const turnCount = useRef(0);

  const showError = useCallback((body: ApiErrorBody) => {
    setError(body);
    if (KEY_CODES.has(body.code)) setKeyReason(body.message);
  }, []);

  const applyHealth = useCallback((h: Health) => {
    setHealth(h);
    setServerDown("");
    setKeyReason(h.key_configured ? "" : NO_KEY_REASON);
  }, []);

  const refreshHealth = useCallback(async () => {
    try {
      applyHealth(await api.health());
    } catch (exc) {
      setServerDown(asBody(exc).message);
    }
  }, [applyHealth]);

  const refreshCost = useCallback(() => {
    api.cost().then(setSessionCost).catch(() => undefined);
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
          applyHealth(h);
          api
            .samples()
            .then((list) => setSample(list.samples.find((s) => s.id === SAMPLE_ID) ?? null))
            .catch(() => setSample(null));
          if (h.session_ready) refreshCost();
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
  }, [applyHealth, refreshCost]);

  useEffect(() => {
    if (health?.key_configured) void loadModels();
  }, [health?.key_configured, loadModels]);

  // Follow the conversation: jump to a new turn, and stay at the bottom while the
  // reader is already there.
  useLayoutEffect(() => {
    const el = thread.current;
    if (!el) return;
    const added = turns.length > turnCount.current;
    turnCount.current = turns.length;
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 240;
    if (added || nearBottom) el.scrollTop = el.scrollHeight;
  }, [turns]);

  const setTurnTask = useCallback((key: string, update: (task: TaskView) => TaskView) => {
    setTurns((list) => list.map((t) => (t.key === key && t.task ? { ...t, task: update(t.task) } : t)));
  }, []);

  const onDone = useCallback(
    (result: TaskResult) => {
      if (result.error && KEY_CODES.has(result.error.code)) setKeyReason(result.error.message);
      if (result.kind === "audit") void loadModels(); // a fallback may have switched a model
      // An attached page has no folder of its own: after Save, the browser downloads it.
      if (result.download_url && result.source === "upload") {
        startDownload(result.download_url, result.download_name);
      }
      void refreshHealth();
      refreshCost();
    },
    [loadModels, refreshCost, refreshHealth],
  );

  const follow = useCallback(
    (key: string, id: string, kind: "audit" | "summary", mode: Mode) => {
      stopStream.current?.();
      const start = newTask(id, kind, mode);
      setTurns((list) => list.map((t) => (t.key === key ? { ...t, task: start } : t)));
      stopStream.current = followTask(
        id,
        (event) => {
          setTurnTask(key, (view) => applyEvent(view, event));
          const said = announcement(kind, event);
          if (said) setAnnounce(said);
          // An audit's model calls are over when it asks Save / Don't save: show their
          // cost in the header now, not only after the answer.
          if (event.type === "interrupt") refreshCost();
          if (event.type === "done") onDone(event.result);
        },
        () =>
          showError({
            status: 0,
            code: "stream_lost",
            message: "Lost the connection to the server",
          }),
      );
    },
    [onDone, refreshCost, setTurnTask, showError],
  );

  async function start(
    prompt: string,
    fileName: string | undefined,
    starter: () => Promise<{ task_id: string }>,
    kind: "audit" | "summary",
    mode: Mode,
  ) {
    setError(null);
    setNotice("");
    const key = `turn-${++turnCounter}`;
    setTurns((list) => [...list, { key, prompt, fileName, task: null }]);
    try {
      const started = await starter();
      follow(key, started.task_id, kind, mode);
    } catch (exc) {
      const body = asBody(exc);
      if (KEY_CODES.has(body.code)) setKeyReason(body.message);
      setTurns((list) => list.map((t) => (t.key === key ? { ...t, startError: body } : t)));
    }
  }

  function send(message: string, attached: File | null) {
    void start(
      message,
      attached?.name,
      () => (attached ? api.upload(attached, message) : api.send(message)),
      "audit",
      guessMode(message, attached !== null),
    );
  }

  function attach(candidate: File | null) {
    if (candidate) {
      const problem = fileProblem(candidate);
      if (problem) {
        showError({
          status: 0,
          code: problem.startsWith("File too big") ? "file_too_big" : "not_html",
          message: problem,
        });
        return;
      }
      setError(null);
    }
    setFile(candidate);
  }

  const current = turns.length ? turns[turns.length - 1].task : null;
  const waitingTask = turns.find((t) => t.task?.status === "waiting")?.task ?? null;

  async function answer(approve: boolean) {
    if (!waitingTask) return;
    setAnswering(true);
    try {
      await api.resume(waitingTask.id, approve);
    } catch (exc) {
      showError(asBody(exc));
    } finally {
      setAnswering(false);
    }
  }

  async function newSession() {
    setError(null);
    try {
      await api.newSession();
      stopStream.current?.();
      setTurns([]);
      setFile(null);
      setNotice("Session cleared. Tasks and costs start from zero.");
      refreshCost();
      if (health?.key_configured) void loadModels();
    } catch (exc) {
      showError(asBody(exc));
    }
  }

  // Drop a file anywhere on the window. Only file drags are handled.
  function isFileDrag(event: DragEvent) {
    return Array.from(event.dataTransfer?.types ?? []).includes("Files");
  }
  function onDragOver(event: DragEvent) {
    if (!isFileDrag(event)) return;
    event.preventDefault();
    if (!dragging) setDragging(true);
  }
  function onDragLeave(event: DragEvent) {
    if (event.relatedTarget === null) setDragging(false);
  }
  function onDrop(event: DragEvent) {
    event.preventDefault();
    setDragging(false);
    if (!busy && !blocked) attach(event.dataTransfer.files[0] ?? null);
  }

  const busy = turns.some((t) => t.task?.status === "running" || t.task?.status === "waiting");
  const starting = turns.some((t) => !t.task && !t.startError);
  const blocked = Boolean(serverDown) || Boolean(keyReason);
  const lastWithRules = [...turns].reverse().find((t) => t.task?.retrieved)?.task ?? null;
  const retrieval: Retrieval | null = lastWithRules
    ? {
        ids: lastWithRules.retrieved ?? [],
        label: viewKind(lastWithRules) === "audit" ? "audit" : "question",
      }
    : null;
  const disabledReason = serverDown
    ? "The server is not running"
    : keyReason
      ? "Add an API key first"
      : waitingTask
        ? "Choose Save or Don't save above first"
        : busy || starting
          ? "Working..."
          : "";

  return (
    <div
      className="app"
      onDragEnter={onDragOver}
      onDragOver={onDragOver}
      onDragLeave={onDragLeave}
      onDrop={onDrop}
    >
      <header className="topbar">
        <div className="brand">
          <span className="logo" aria-hidden="true">
            ✓
          </span>
          <h1>LP Auditor</h1>
          {health && (
            <span className={`badge badge-${health.profile}`} title="Model profile">
              {health.profile}
            </span>
          )}
        </div>
        <div className="top-actions">
          <span
            className="session-cost"
            title={
              sessionCost
                ? `${sessionCost.total.calls} model calls, ${sessionCost.total.tokens_in} tokens in / ${sessionCost.total.tokens_out} out`
                : "No model calls yet"
            }
          >
            Session cost <strong>{usd(sessionCost?.total.cost_usd ?? 0, 4)}</strong>
          </span>
          <button type="button" className="btn btn-ghost" onClick={() => setHelp(true)}>
            Help
          </button>
          <button
            type="button"
            className="btn btn-ghost"
            onClick={() =>
              void start("Session summary", undefined, api.startSummary, "summary", "audit")
            }
            disabled={busy || starting || blocked}
          >
            Session summary
          </button>
          <button
            type="button"
            className="btn btn-ghost"
            onClick={newSession}
            disabled={current?.status === "running" || starting || Boolean(serverDown)}
          >
            New session
          </button>
        </div>
      </header>

      <div className="layout">
        <main className="main">
          <div className="thread" ref={thread}>
            <div className="thread-inner">
              {serverDown && (
                <ErrorCard
                  error={{ status: 0, code: "server_unreachable", message: serverDown }}
                  action={
                    <button type="button" className="btn btn-small" onClick={refreshHealth}>
                      Retry
                    </button>
                  }
                />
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
              {notice && (
                <p className="notice" role="status">
                  {notice}
                </p>
              )}
              {turns.length === 0 && !serverDown && (
                <EmptyState
                  sample={sample}
                  disabled={blocked}
                  onSample={(s) =>
                    void start(
                      "Audit a sample page",
                      s.name,
                      () => api.auditSample(s.id),
                      "audit",
                      "audit",
                    )
                  }
                  onAsk={(q) => send(q, null)}
                />
              )}
              <ol className="turns" aria-label="Conversation">
                {turns.map((turn) => (
                  <TurnView key={turn.key} turn={turn} answering={answering} onAnswer={answer} />
                ))}
              </ol>
              {error && <ErrorCard error={error} onDismiss={() => setError(null)} />}
            </div>
          </div>
          <div className="composer-wrap">
            <Composer
              disabled={busy || starting || blocked}
              disabledReason={disabledReason}
              file={file}
              onFile={attach}
              onSubmit={send}
            />
          </div>
        </main>

        <UnderTheHood
          open={hood}
          onToggle={() => setHood((v) => !v)}
          task={current}
          retrieval={retrieval}
          models={models}
          sessionCost={sessionCost}
        />
      </div>

      <p className="visually-hidden" aria-live="polite">
        {announce}
      </p>
      {dragging && (
        <div className="drop-overlay" aria-hidden="true">
          <div className="drop-box">Drop the .html file to audit it</div>
        </div>
      )}
      {help && <HelpDialog onClose={closeHelp} />}
    </div>
  );
}
