// Client for the FastAPI sidecar (agent/api.py).
// In dev and when the sidecar serves the built UI, the API is on the same origin.
// Inside the Tauri window the page comes from tauri://localhost (or http(s)://tauri.localhost
// on Windows), so the API is the sidecar on its fixed local port. VITE_API_BASE overrides both.
export const SIDECAR_URL = "http://127.0.0.1:8765";

export function apiBaseFor(location: { protocol: string; hostname: string }): string {
  return location.protocol === "tauri:" || location.hostname === "tauri.localhost"
    ? SIDECAR_URL
    : "";
}

export const API_BASE: string =
  import.meta.env.VITE_API_BASE ??
  (typeof window === "undefined" ? "" : apiBaseFor(window.location));

// Every request that changes something carries this header (the server rejects it otherwise).
const CLIENT_HEADER = { "X-LP-Auditor": "1" };

export interface ApiErrorBody {
  status: number;
  code: string;
  message: string;
}

export class ApiError extends Error {
  status: number;
  code: string;

  constructor(body: ApiErrorBody) {
    super(body.message);
    this.status = body.status;
    this.code = body.code;
  }
}

export interface Health {
  status: string;
  version: string;
  key_configured: boolean;
  key_source: string;
  session_ready: boolean;
  profile: string;
  tracing: boolean;
}

export interface CostRow {
  node: string;
  model: string;
  calls: number;
  tokens_in: number;
  tokens_out: number;
  cost_usd: number;
  theoretical_cost_usd: number;
}

export interface Cost {
  rows: CostRow[];
  total: Omit<CostRow, "node" | "model">;
  line: string;
  table: string;
}

/** One structured finding of run_checks (or content_guard), with its rule from rules.md. */
export interface Finding {
  rule_id: string;
  severity: string;
  element: string;
  detail: string;
  title: string;
  why: string;
  fix: string;
}

export interface Score {
  passed: number;
  total: number;
}

export interface Sample {
  id: string;
  name: string;
  label: string;
}

export interface TaskResult {
  id: string;
  /** "audit" for every agent task (an audit or a question); "summary" for /summary. */
  kind: "audit" | "summary";
  message: string;
  status: "running" | "waiting" | "done" | "error" | "cancelled";
  /** What input_guard decided: audit | question | out_of_scope (empty before it ran). */
  intent: string;
  /** Set when the task ends: audited | answered | refused | error. */
  outcome: string;
  nodes: string[];
  /** "path" (local file), "upload" (dropped file) or "" (no page). */
  source: string;
  question: string;
  report: string;
  summary: string;
  reply: string;
  answer: string;
  context: string;
  page_path: string;
  saved_path: string;
  download_url: string;
  download_name: string;
  findings: Finding[];
  /** Passed / total checks; null when the page was never checked (a question). */
  score: Score | null;
  retrieved_rules: string[];
  in_scope: boolean | null;
  injection_in_message: boolean;
  injection_in_page: boolean;
  eval_passed: boolean | null;
  error: ApiErrorBody | null;
  cost: Cost | null;
}

export interface Models {
  profile: string;
  roles: { role: string; model: string; fallbacks: string[] }[];
  judge: string;
  text: string;
}

export interface RagRule {
  id: string;
  title: string;
  severity: string;
  detected_by_code: boolean;
}

export interface RagInfo {
  method: string;
  count: number;
  rules: RagRule[];
}

export interface RagHit {
  id: string;
  title: string;
  severity: string;
  text: string;
}

// Every event carries seq (its index) and ts (server time in seconds).
type EventBase = { seq: number; ts?: number };

export type TaskEvent = EventBase &
  (
    | { type: "node"; node: string; line: string }
    | { type: "node_done"; node: string }
    | { type: "log"; text: string }
    | { type: "warn"; text: string }
    | { type: "rules"; ids: string[] }
    | { type: "findings"; findings: Finding[]; score: Score }
    | { type: "report"; markdown: string }
    | { type: "interrupt"; question: string; report: string; summary: string }
    | { type: "answer"; approved: boolean }
    | { type: "error"; error: ApiErrorBody }
    | { type: "done"; result: TaskResult }
  );

export const EVENT_TYPES: TaskEvent["type"][] = [
  "node",
  "node_done",
  "log",
  "warn",
  "rules",
  "findings",
  "report",
  "interrupt",
  "answer",
  "error",
  "done",
];

const NETWORK_ERROR: ApiErrorBody = {
  status: 0,
  code: "server_unreachable",
  message: "Cannot reach the LP Auditor server - start it with: python -m agent.api",
};

/** Turn any failed response into an ApiError with the server's one-line message. */
export async function toApiError(response: Response): Promise<ApiError> {
  try {
    const body = await response.json();
    if (body?.error?.message) {
      return new ApiError({ status: response.status, ...body.error });
    }
  } catch {
    // not JSON - fall through
  }
  return new ApiError({
    status: response.status,
    code: "http_error",
    message: `The server answered HTTP ${response.status} - try again`,
  });
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(API_BASE + path, init);
  } catch {
    throw new ApiError(NETWORK_ERROR);
  }
  if (!response.ok) throw await toApiError(response);
  return (await response.json()) as T;
}

function post<T>(path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { ...CLIENT_HEADER };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  return request<T>(path, {
    method: "POST",
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

interface Started {
  task_id: string;
  status: string;
}

export const api = {
  health: () => request<Health>("/api/health"),
  setKey: (apiKey: string) => post<{ key_configured: boolean }>("/api/key", { api_key: apiKey }),
  models: () => request<Models>("/api/models"),
  cost: () => request<Cost>("/api/cost"),
  newSession: () => post<{ message: string }>("/api/session/new"),
  /** An audit or a question: the agent's input guard decides which. */
  send: (message: string) => post<Started>("/api/audit", { message }),
  upload: (file: File, message: string) => {
    const form = new FormData();
    form.append("file", file);
    form.append("message", message);
    return request<Started & { page_path: string }>("/api/audit/upload", {
      method: "POST",
      headers: CLIENT_HEADER,
      body: form,
    });
  },
  samples: () => request<{ samples: Sample[] }>("/api/samples"),
  auditSample: (id: string) =>
    post<Started & { page_path: string }>("/api/audit/sample", { id }),
  task: (id: string) => request<TaskResult>(`/api/tasks/${encodeURIComponent(id)}`),
  resume: (id: string, approve: boolean) =>
    post<Started>(`/api/tasks/${encodeURIComponent(id)}/resume`, { approve }),
  summaryPreview: () => request<{ has_tasks: boolean; text: string }>("/api/summary"),
  startSummary: () => post<Started>("/api/summary"),
  rag: () => request<RagInfo>("/api/rag"),
  ragSearch: (q: string) =>
    request<{ query: string; results: RagHit[] }>(`/api/rag/search?q=${encodeURIComponent(q)}&k=3`),
};

/** Absolute URL of a server path (used for the report download link). */
export function apiUrl(path: string): string {
  return API_BASE + path;
}

/** Start a browser download of an approved report or summary. */
export function startDownload(url: string, name: string): void {
  const link = document.createElement("a");
  link.href = apiUrl(url);
  link.download = name;
  link.rel = "noopener";
  document.body.appendChild(link);
  link.click();
  link.remove();
}

/** Follow a task's Server-Sent Events. Returns a function that stops listening. */
export function followTask(
  id: string,
  onEvent: (event: TaskEvent) => void,
  onLost: () => void,
): () => void {
  const source = new EventSource(`${API_BASE}/api/tasks/${encodeURIComponent(id)}/events`);
  for (const type of EVENT_TYPES) {
    source.addEventListener(type, (message) => {
      const event = JSON.parse((message as MessageEvent<string>).data) as TaskEvent;
      onEvent(event);
      // The stream ends after "done"; close it so EventSource does not reconnect.
      if (event.type === "done") source.close();
    });
  }
  source.onerror = () => {
    // EventSource retries by itself (with Last-Event-ID); report only a closed stream.
    if (source.readyState === EventSource.CLOSED) onLost();
  };
  return () => source.close();
}
