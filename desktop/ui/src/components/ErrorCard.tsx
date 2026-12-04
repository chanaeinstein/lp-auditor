import type { ReactNode } from "react";
import type { ApiErrorBody } from "../api";

const TITLES: Record<string, string> = {
  key_missing: "API key needed",
  key_invalid: "API key rejected",
  key_format: "API key looks wrong",
  no_credit: "No OpenRouter credit",
  rate_limit: "Rate limit reached",
  network: "Network problem",
  server_unreachable: "Server not running",
  stream_lost: "Connection lost",
  timeout: "The model took too long",
  file_not_found: "File not found",
  not_html: "Not an HTML file",
  file_too_big: "File too big",
  empty_file: "Empty file",
  no_path: "No file to audit",
  busy: "Busy",
  waiting_for_answer: "Answer the save question first",
  budget_exceeded: "Cost limit reached",
  no_tasks: "Nothing to summarize",
  models_unavailable: "No model available",
  bad_model_output: "The model answered badly",
  sample_not_found: "Sample not available",
};

// What to do next, when the server's one-line message does not already say it.
const HINTS: Record<string, string> = {
  key_missing: "Paste an OpenRouter key in the form at the top.",
  key_invalid: "Check the key in .env next to the app, or paste a new one.",
  stream_lost: "Check that the app's server is still running, then send the request again.",
  server_unreachable: "Restart the app. If it keeps happening, check that port 8765 is free.",
  rate_limit: "Wait a minute and send the request again.",
  timeout: "Send the request again; a free model is sometimes slow.",
  busy: "Wait for the current task to finish.",
  waiting_for_answer: "Click Save or Don't save on the report first.",
  internal: "Try again. With LP_DEBUG=1 the details go to agent.log.",
};

export function errorTitle(code: string): string {
  return TITLES[code] ?? "Something went wrong";
}

/** Server and app messages end with their advice after " - " ("File not found: x.html -
 * check the path and try again"). Split it off, so every card shows the problem and a
 * separate "What to do" line. */
export function splitAdvice(message: string): { problem: string; advice: string } {
  const at = message.lastIndexOf(" - ");
  if (at <= 0) return { problem: message, advice: "" };
  const advice = message.slice(at + 3).trim();
  return {
    problem: message.slice(0, at).trim(),
    advice: advice ? advice[0].toUpperCase() + advice.slice(1).replace(/\.?$/, ".") : "",
  };
}

const DEFAULT_HINT = "Try again. If it keeps happening, start a new session.";

export function ErrorCard({
  error,
  onDismiss,
  action,
}: {
  error: ApiErrorBody;
  onDismiss?: () => void;
  action?: ReactNode;
}) {
  const { problem, advice } = splitAdvice(error.message);
  const hint = HINTS[error.code] ?? (advice || DEFAULT_HINT);
  return (
    <div className="error-card" role="alert">
      <div className="error-text">
        <p className="error-title">
          {errorTitle(error.code)}
          {error.status > 0 && <span className="error-code">HTTP {error.status}</span>}
        </p>
        <p dir="auto">{HINTS[error.code] ? error.message : problem}</p>
        <p className="error-hint">What to do: {hint}</p>
        {action}
      </div>
      {onDismiss && (
        <button type="button" className="icon-btn" aria-label="Dismiss" onClick={onDismiss}>
          ×
        </button>
      )}
    </div>
  );
}
