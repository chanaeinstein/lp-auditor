import { useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { looksLikeAudit } from "../taskState";

export const MAX_BYTES = 2 * 1024 * 1024;

export function isHtmlFile(name: string): boolean {
  return /\.html?$/i.test(name);
}

/** Why a picked or dropped file cannot be audited, or "" when it can. */
export function fileProblem(file: File): string {
  if (!isHtmlFile(file.name)) {
    return `Not an HTML file: ${file.name} - give a .html or .htm file`;
  }
  if (file.size > MAX_BYTES) {
    const mb = (file.size / 1024 / 1024).toFixed(1);
    return `File too big: ${mb} MB - the limit is 2 MB, audit a smaller page`;
  }
  return "";
}

/** The message box at the bottom of the thread. The attached file is held by the App,
 * so a file dropped anywhere on the window lands here too. */
export function Composer({
  disabled,
  disabledReason,
  file,
  onFile,
  onSubmit,
}: {
  disabled: boolean;
  disabledReason: string;
  file: File | null;
  onFile: (file: File | null) => void;
  onSubmit: (message: string, file: File | null) => void;
}) {
  const [message, setMessage] = useState("");
  const input = useRef<HTMLInputElement>(null);

  function clearFile() {
    onFile(null);
    if (input.current) input.current.value = "";
  }

  function submit(event?: FormEvent) {
    event?.preventDefault();
    if (disabled || (!message.trim() && !file)) return;
    onSubmit(message.trim(), file);
    setMessage("");
    clearFile();
  }

  // Enter sends, Shift+Enter starts a new line (Ctrl+Enter also sends).
  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      submit();
    }
  }

  const canSend = !disabled && (message.trim().length > 0 || file !== null);
  const audit = looksLikeAudit(message, file !== null);

  return (
    <form className="composer" onSubmit={submit} aria-label="Send an audit or a question">
      {file && (
        <div className="attached">
          <span className="file-chip">
            <span aria-hidden="true">📄</span> {file.name}
            <button
              type="button"
              className="icon-btn icon-btn-small"
              aria-label={`Remove ${file.name}`}
              onClick={clearFile}
            >
              ×
            </button>
          </span>
        </div>
      )}
      <div className={`composer-box${disabled ? " is-disabled" : ""}`}>
        <label htmlFor="file" className="visually-hidden">
          HTML file to audit
        </label>
        <input
          ref={input}
          id="file"
          type="file"
          accept=".html,.htm,text/html"
          className="visually-hidden"
          tabIndex={-1}
          disabled={disabled}
          onChange={(e) => {
            const picked = e.target.files?.[0];
            if (picked) onFile(picked);
          }}
        />
        <button
          type="button"
          className="icon-btn attach-btn"
          aria-label="Attach an HTML file"
          title="Attach an HTML file (.html or .htm, up to 2 MB)"
          disabled={disabled}
          onClick={() => input.current?.click()}
        >
          <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" focusable="false">
            <path
              d="M16.5 6.5v10a4.5 4.5 0 0 1-9 0V6a3 3 0 0 1 6 0v10a1.5 1.5 0 0 1-3 0V7"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.8"
              strokeLinecap="round"
            />
          </svg>
        </button>
        <label htmlFor="message" className="visually-hidden">
          Message
        </label>
        <textarea
          id="message"
          rows={1}
          placeholder={
            disabled && disabledReason
              ? disabledReason
              : file
                ? "Optional: what should the audit focus on?"
                : "Ask a question, or attach a page to audit"
          }
          value={message}
          disabled={disabled}
          onChange={(e) => setMessage(e.target.value)}
          onKeyDown={onKeyDown}
          maxLength={4000}
          aria-describedby="composer-hint"
        />
        <button type="submit" className="btn btn-primary send-btn" disabled={!canSend}>
          Send
        </button>
      </div>
      <p id="composer-hint" className="composer-hint">
        {/* Only a hint: the agent's input guard decides what the message is. */}
        <span className={`mode mode-${audit ? "audit" : "question"}`} data-testid="mode">
          {audit ? "Audit" : "Question"}
        </span>
        <span className="hint">
          {audit
            ? "The agent will check this page and write a fix report."
            : "The agent will answer from its rule base. Drop or attach an .html file to audit it."}
        </span>
        <span className="hint keys">Enter to send · Shift+Enter for a new line</span>
      </p>
    </form>
  );
}
