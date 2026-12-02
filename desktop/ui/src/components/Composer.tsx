import { useRef, useState, type DragEvent, type FormEvent, type KeyboardEvent } from "react";
import { guessMode } from "../taskState";

const MAX_BYTES = 2 * 1024 * 1024;

export function isHtmlFile(name: string): boolean {
  return /\.html?$/i.test(name);
}

export function Composer({
  disabled,
  onSubmit,
  onReject,
}: {
  disabled: boolean;
  onSubmit: (message: string, file: File | null) => void;
  onReject: (message: string) => void;
}) {
  const [message, setMessage] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  function pick(candidate: File | undefined) {
    if (!candidate) return;
    if (!isHtmlFile(candidate.name)) {
      onReject(`Not an HTML file: ${candidate.name} - give a .html or .htm file`);
      return;
    }
    if (candidate.size > MAX_BYTES) {
      const mb = (candidate.size / 1024 / 1024).toFixed(1);
      onReject(`File too big: ${mb} MB - the limit is 2 MB, audit a smaller page`);
      return;
    }
    setFile(candidate);
  }

  function onDrop(event: DragEvent) {
    event.preventDefault();
    setDragging(false);
    if (!disabled) pick(event.dataTransfer.files[0]);
  }

  function submit(event?: FormEvent) {
    event?.preventDefault();
    if (disabled || (!message.trim() && !file)) return;
    onSubmit(message.trim(), file);
    setFile(null);
    setMessage("");
    if (input.current) input.current.value = "";
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) submit();
  }

  const canSend = !disabled && (message.trim().length > 0 || file !== null);

  return (
    <form
      className={`card composer${dragging ? " composer-drag" : ""}`}
      onSubmit={submit}
      onDragOver={(e) => {
        e.preventDefault();
        if (!disabled) setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={onDrop}
      aria-label="New audit or question"
    >
      <label htmlFor="message" className="visually-hidden">
        Message
      </label>
      <textarea
        id="message"
        rows={3}
        placeholder={
          file
            ? "Optional: what should the audit focus on?"
            : "audit C:\\pages\\landing.html, drop an .html file here, or ask: why does alt text matter?"
        }
        value={message}
        disabled={disabled}
        onChange={(e) => setMessage(e.target.value)}
        onKeyDown={onKeyDown}
        maxLength={4000}
      />
      <div className="composer-bar">
        <div className="file-zone">
          <input
            ref={input}
            id="file"
            type="file"
            accept=".html,.htm,text/html"
            className="visually-hidden"
            disabled={disabled}
            onChange={(e) => pick(e.target.files?.[0])}
          />
          {file ? (
            <span className="file-chip">
              <span aria-hidden="true">📄</span> {file.name}
              <button
                type="button"
                className="icon-btn"
                aria-label={`Remove ${file.name}`}
                onClick={() => {
                  setFile(null);
                  if (input.current) input.current.value = "";
                }}
              >
                ×
              </button>
            </span>
          ) : (
            <label htmlFor="file" className={`btn btn-ghost${disabled ? " is-disabled" : ""}`}>
              Choose file
            </label>
          )}
          <span className="hint">.html / .htm, up to 2 MB · Ctrl+Enter to send</span>
        </div>
        <button type="submit" className="btn btn-primary" disabled={!canSend}>
          {/* Only a label: the agent's input guard decides what the message is. */}
          {!message.trim() || guessMode(message, file !== null) === "audit" ? "Audit" : "Ask"}
        </button>
      </div>
      {dragging && (
        <div className="drop-overlay" aria-hidden="true">
          Drop the .html file to audit it
        </div>
      )}
    </form>
  );
}
