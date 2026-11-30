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
};

export function errorTitle(code: string): string {
  return TITLES[code] ?? "Something went wrong";
}

export function ErrorBanner({
  error,
  onDismiss,
}: {
  error: ApiErrorBody;
  onDismiss: () => void;
}) {
  return (
    <div className="banner banner-error" role="alert">
      <div>
        <strong>{errorTitle(error.code)}</strong>
        {error.status > 0 && <span className="banner-code">HTTP {error.status}</span>}
        <p>{error.message}</p>
      </div>
      <button type="button" className="icon-btn" aria-label="Dismiss" onClick={onDismiss}>
        ×
      </button>
    </div>
  );
}
