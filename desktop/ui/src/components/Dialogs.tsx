import { useEffect, useRef, type ReactNode } from "react";

const FOCUSABLE = "a[href], button:not([disabled]), input, textarea, summary, [tabindex='0']";

function Modal({
  title,
  onClose,
  children,
  wide = false,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
  wide?: boolean;
}) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    ref.current?.querySelector<HTMLElement>("button")?.focus();
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
      if (event.key !== "Tab" || !ref.current) return;
      // Keep Tab inside the dialog while it is open.
      const items = Array.from(ref.current.querySelectorAll<HTMLElement>(FOCUSABLE));
      if (items.length === 0) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      previous?.focus();
    };
  }, [onClose]);

  return (
    <div className="backdrop" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div
        ref={ref}
        className={`dialog${wide ? " dialog-wide" : ""}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby="dialog-title"
      >
        <div className="dialog-head">
          <h2 id="dialog-title">{title}</h2>
          <button type="button" className="icon-btn" aria-label="Close" onClick={onClose}>
            ×
          </button>
        </div>
        <div className="dialog-body">{children}</div>
      </div>
    </div>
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
      <h3>Run an audit</h3>
      <ol>
        <li>
          Drop an <code>.html</code> file anywhere on the window, click the paperclip, or
          type a path: <code>audit C:\pages\black-friday.html</code>. The hint under the
          box says <em>Audit</em> when a page is attached.
        </li>
        <li>
          Optionally add what you care about, for example <em>focus on accessibility</em>,
          and press <strong>Send</strong> (or Enter).
        </li>
        <li>
          The card shows one progress line; click <em>details</em> to see every step. When
          the checks are done you get the score, the issues by severity (open one to see{" "}
          <em>Where</em>, <em>Why</em> and <em>Fix</em>), and the full report.
        </li>
        <li>
          The agent then pauses. <strong>Save</strong> writes{" "}
          <code>&lt;page&gt;.report.md</code> next to a typed path, or downloads it for an
          attached file. <strong>Don't save</strong> writes nothing. Attached files are
          copied to a temp folder and deleted when the task ends.
        </li>
      </ol>
      <h3>Ask a question</h3>
      <p>
        Type a question without a file, for example <em>why does alt text matter?</em> or{" "}
        <em>how do I fix the first issue in the report?</em> The answer uses only the rule
        base and the last report; the small <code>Context:</code> line under it says which.
      </p>
      <h3>Buttons</h3>
      <ul>
        <li>
          <strong>Session summary</strong> - every task so far, saved to a .txt file only
          after you approve (same as <code>/summary</code>).
        </li>
        <li>
          <strong>New session</strong> - clears the conversation, tasks and costs (same as{" "}
          <code>/new</code>).
        </li>
        <li>
          <strong>Under the hood</strong> (right edge) - the steps with their times, the
          rules retrieved by RAG (BM25 over the built-in rule base, no embeddings), the
          model of each role (<code>/models</code>) and the cost table (<code>/cost</code>).
        </li>
      </ul>
      <h3>API key</h3>
      <p>
        The app reads <code>OPENROUTER_API_KEY</code> from <code>.env</code> next to the app.
        Without one, paste a key in the form; it is kept in memory only and is gone when the
        app closes.
      </p>
    </Modal>
  );
}
