import { useEffect, useRef, type ReactNode } from "react";

function Modal({
  title,
  onClose,
  children,
  footer,
  wide = false,
  docked = false,
}: {
  title: string;
  onClose?: () => void;
  children: ReactNode;
  footer?: ReactNode;
  wide?: boolean;
  docked?: boolean;
}) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const first = ref.current?.querySelector<HTMLElement>("[data-autofocus], button");
    first?.focus();
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape" && onClose) onClose();
    }
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      previous?.focus();
    };
  }, [onClose]);

  // A docked dialog leaves the page usable (the report stays readable behind it).
  return (
    <div className={docked ? "dock" : "backdrop"}>
      <div
        ref={ref}
        className={`dialog${wide ? " dialog-wide" : ""}`}
        role={docked ? "alertdialog" : "dialog"}
        aria-modal={docked ? undefined : true}
        aria-labelledby="dialog-title"
        aria-describedby={footer ? "dialog-question" : undefined}
      >
        <div className="dialog-head">
          <h2 id="dialog-title">{title}</h2>
          {onClose && (
            <button type="button" className="icon-btn" aria-label="Close" onClick={onClose}>
              ×
            </button>
          )}
        </div>
        <div className="dialog-body">{children}</div>
        {footer && <div className="dialog-foot">{footer}</div>}
      </div>
    </div>
  );
}

/** The HITL step: the graph is paused at interrupt() until one of these is clicked. */
export function SaveDialog({
  kind,
  question,
  summary,
  upload = false,
  busy,
  onAnswer,
}: {
  kind: "audit" | "summary";
  question: string;
  summary: string;
  /** The page was uploaded: Save means a browser download, nothing is written next to it. */
  upload?: boolean;
  busy: boolean;
  onAnswer: (approve: boolean) => void;
}) {
  const title = kind === "audit" ? "Save the report?" : "Save the session summary?";
  return (
    <Modal
      title={title}
      wide={kind === "summary"}
      docked={kind === "audit"}
      footer={
        <>
          <button
            type="button"
            className="btn"
            disabled={busy}
            onClick={() => onAnswer(false)}
          >
            Don't save
          </button>
          <button
            type="button"
            className="btn btn-primary"
            data-autofocus
            disabled={busy}
            onClick={() => onAnswer(true)}
          >
            Save
          </button>
        </>
      }
    >
      <p className="question" id="dialog-question">{question.replace(/\s*\[Y\/N\]\s*$/, "")}</p>
      {kind === "summary" ? (
        <pre className="summary-text">{summary}</pre>
      ) : (
        <p className="muted">
          {upload
            ? "The agent has paused. Save hands the report to your browser as a download; " +
              "the uploaded copy is deleted when the task ends."
            : "The agent has paused. Nothing is written to disk until you choose - read the " +
              "report first if you like."}
        </p>
      )}
    </Modal>
  );
}

export function HelpDialog({ onClose }: { onClose: () => void }) {
  return (
    <Modal title="How to use LP Auditor" onClose={onClose} wide>
      <p>
        LP Auditor checks one landing-page HTML file for <strong>SEO</strong>,{" "}
        <strong>accessibility</strong>, basic <strong>performance</strong>,{" "}
        <strong>i18n</strong> and <strong>link-safety</strong> issues, then writes a fix
        report. You can also ask questions on those topics, or about the last report of
        this session. Anything else gets a short refusal.
      </p>
      <h3>Ask a question</h3>
      <p>
        Type a question without a file, for example <em>why does alt text matter?</em> or{" "}
        <em>how do I fix the first issue in the report?</em> The answer is written only from
        the rule base and the last report; the <code>Context:</code> line under it says which
        rules (and whether the report) it used.
      </p>
      <h3>Run an audit</h3>
      <ol>
        <li>
          Drop an <code>.html</code> file on the message box (or click <em>Choose file</em>),
          or type a path: <code>audit C:\pages\black-friday.html</code>
        </li>
        <li>
          Optionally add what you care about, for example <em>focus on accessibility</em>.
        </li>
        <li>
          Click <strong>Audit</strong> (or press Ctrl+Enter). The steps light up as the agent
          enters each one.
        </li>
        <li>
          When the report is ready the agent pauses and asks whether to save it. For a typed
          path, <strong>Save</strong> writes <code>&lt;page&gt;.report.md</code> next to the
          page; for a dropped file, the browser downloads it. <strong>Don't save</strong>{" "}
          writes nothing. Dropped files are copied to a temp folder and deleted when the task
          ends.
        </li>
      </ol>
      <h3>Buttons</h3>
      <ul>
        <li>
          <strong>Session summary</strong> - a summary of every task so far, saved to a .txt
          file only after you approve (same as <code>/summary</code>).
        </li>
        <li>
          <strong>New session</strong> - clears tasks and costs (same as <code>/new</code>).
        </li>
        <li>
          <strong>Full session table</strong> - cost and tokens by node and model (same as{" "}
          <code>/cost</code>). The side panel shows the active models (same as{" "}
          <code>/models</code>).
        </li>
      </ul>
      <h3>Extensions: RAG</h3>
      <p>
        The report is written only from the checks' findings and the matching rules, which
        are retrieved with BM25 from the built-in rule base. The side panel shows which rules
        were retrieved and lets you search the rule base.
      </p>
      <h3>API key</h3>
      <p>
        The app reads <code>OPENROUTER_API_KEY</code> from <code>.env</code> next to the app.
        Without one, paste a key in the form; it is kept in memory only and is gone when the
        app closes.
      </p>
    </Modal>
  );
}
