// Pure state of one running task, built from its Server-Sent Events.
import type { ApiErrorBody, Finding, Score, TaskEvent, TaskResult } from "./api";

export type StepStatus = "pending" | "active" | "done" | "skipped";

export interface Step {
  node: string;
  label: string;
  status: StepStatus;
  runs: number;
  /** Epoch ms when the step was last entered, and when it finished (or paused). */
  startedAt?: number;
  endedAt?: number;
}

export type Mode = "audit" | "question";

// The graph's two main paths, in order (docs/SPEC.md section 4).
export const AUDIT_STEPS: [string, string][] = [
  ["input_guard", "Check the request"],
  ["load_page", "Load the page"],
  ["content_guard", "Scan for hidden AI instructions"],
  ["run_checks", "Run the checks"],
  ["retrieve_rules", "Retrieve rules (RAG)"],
  ["write_report", "Write the report"],
  ["evaluator", "Review the report"],
  ["confirm_save", "Ask before saving"],
  ["save_report", "Save the report"],
];

export const QUESTION_STEPS: [string, string][] = [
  ["input_guard", "Check the request"],
  ["retrieve_rules", "Retrieve rules (RAG)"],
  ["answer_question", "Write the answer"],
];

export const SUMMARY_STEPS: [string, string][] = [
  ["confirm_summary", "Ask before saving"],
  ["save_summary", "Save the summary"],
];

const PLANS = [AUDIT_STEPS, QUESTION_STEPS];

const EXTRA_LABELS: Record<string, string> = {
  refuse: "Refuse (out of scope)",
  no_report: "No audit yet",
};

/** A first guess of the path, only for the step list shown before the guard decides. */
export function guessMode(message: string, hasFile: boolean): Mode {
  if (hasFile || /\.html?\b/i.test(message) || /^\s*audit\b/i.test(message)) return "audit";
  return "question";
}

export interface TaskView {
  id: string;
  kind: "audit" | "summary";
  status: TaskResult["status"];
  steps: Step[];
  report: string;
  question: string;
  summary: string;
  warnings: string[];
  /** Structured findings and score, from run_checks on (null until it ran). */
  findings: Finding[] | null;
  score: Score | null;
  /** Rule ids retrieved by the RAG step (null until it ran). */
  retrieved: string[] | null;
  error: ApiErrorBody | null;
  result: TaskResult | null;
  lastSeq: number;
}

function planSteps(plan: [string, string][]): Step[] {
  return plan.map(([node, label]) => ({ node, label, status: "pending", runs: 0 }));
}

export function newTask(id: string, kind: "audit" | "summary", mode: Mode = "audit"): TaskView {
  const plan = kind === "summary" ? SUMMARY_STEPS : mode === "audit" ? AUDIT_STEPS : QUESTION_STEPS;
  return {
    id,
    kind,
    status: "running",
    steps: planSteps(plan),
    report: "",
    question: "",
    summary: "",
    warnings: [],
    findings: null,
    score: null,
    retrieved: null,
    error: null,
    result: null,
    lastSeq: -1,
  };
}

/** The guess was wrong (a question routed to load_page, or the other way round):
 * switch to the plan that has this node, keeping what already happened. */
function rebase(steps: Step[], node: string): Step[] {
  const seen = new Map(steps.map((s) => [s.node, s]));
  const plan = PLANS.find(
    (p) =>
      p.some(([n]) => n === node) &&
      steps.every((s) => s.status === "pending" || p.some(([n]) => n === s.node)),
  );
  if (!plan) {
    return [...steps, { node, label: EXTRA_LABELS[node] ?? node, status: "pending", runs: 0 }];
  }
  return planSteps(plan).map((s) => seen.get(s.node) ?? s);
}

function enter(steps: Step[], node: string, now: number): Step[] {
  const list = steps.some((s) => s.node === node) ? steps : rebase(steps, node);
  return list.map((s) => {
    if (s.node === node) {
      return { ...s, status: "active", runs: s.runs + 1, startedAt: now, endedAt: undefined };
    }
    // A node entered again (the one revision loop) re-opens the steps after it.
    return s.status === "active" ? { ...s, status: "done", endedAt: s.endedAt ?? now } : s;
  });
}

function finishSteps(steps: Step[], now: number): Step[] {
  return steps.map((s) =>
    s.status === "active"
      ? { ...s, status: "done", endedAt: s.endedAt ?? now }
      : s.status === "pending"
        ? { ...s, status: "skipped" }
        : s,
  );
}

export function applyEvent(view: TaskView, event: TaskEvent, clock: number = Date.now()): TaskView {
  if (event.seq <= view.lastSeq) return view; // replayed after a reconnect
  const now = event.ts ? event.ts * 1000 : clock;
  const next: TaskView = { ...view, lastSeq: event.seq };
  switch (event.type) {
    case "node":
      return { ...next, status: "running", steps: enter(view.steps, event.node, now) };
    case "node_done":
      return {
        ...next,
        steps: view.steps.map((s) =>
          s.node === event.node ? { ...s, status: "done", endedAt: now } : s,
        ),
      };
    case "rules":
      return { ...next, retrieved: event.ids };
    case "findings":
      return { ...next, findings: event.findings, score: event.score };
    case "report":
      return { ...next, report: event.markdown };
    case "warn":
      return { ...next, warnings: [...view.warnings, event.text] };
    case "interrupt":
      return {
        ...next,
        status: "waiting",
        question: event.question,
        report: event.report || view.report,
        summary: event.summary,
        // The clock of the paused step stops: the wait is the user's time, not the agent's.
        steps: view.steps.map((s) => (s.status === "active" ? { ...s, endedAt: now } : s)),
      };
    case "answer":
      return { ...next, status: "running", question: "" };
    case "error":
      return { ...next, error: event.error };
    case "done":
      return {
        ...next,
        status: event.result.status,
        question: "",
        report: event.result.report || view.report,
        findings: view.findings ?? (event.result.score ? event.result.findings : null),
        score: view.score ?? event.result.score ?? null,
        retrieved: view.retrieved ?? (event.result.retrieved_rules?.length ? event.result.retrieved_rules : null),
        error: event.result.error ?? view.error,
        result: event.result,
        steps: finishSteps(view.steps, now),
      };
    default:
      return next;
  }
}

/** A page is in play: an attached file or an .html path in the text. Only a hint for the
 * user; the agent's input guard decides what the message really is. */
export function looksLikeAudit(message: string, hasFile: boolean): boolean {
  return hasFile || /\.html?\b/i.test(message);
}

export type ViewKind = "audit" | "question" | "summary";

const QUESTION_NODES = new Set(["answer_question", "refuse", "no_report"]);

/** How a task is shown in the thread: an audit card, a question bubble, or a summary. */
export function viewKind(view: TaskView): ViewKind {
  if (view.kind === "summary") return "summary";
  const result = view.result;
  if (result && (result.outcome === "refused" || result.answer || result.intent === "question")) {
    return "question";
  }
  if (view.steps.some((s) => QUESTION_NODES.has(s.node) && s.runs > 0)) return "question";
  if (view.findings || view.steps.some((s) => s.node === "load_page")) return "audit";
  return "question";
}

/** The step to name in the one-line progress: the active one, else the last that ran. */
export function currentStep(steps: Step[]): Step | null {
  const active = steps.find((s) => s.status === "active");
  if (active) return active;
  const ran = steps.filter((s) => s.startedAt !== undefined);
  return ran.length ? ran.reduce((a, b) => (b.startedAt! >= a.startedAt! ? b : a)) : null;
}

/** Wall time from the first step entered to the last step finished (or now). */
export function totalElapsed(steps: Step[], now: number): number {
  const started = steps.map((s) => s.startedAt).filter((t): t is number => t !== undefined);
  if (!started.length) return 0;
  const live = steps.some((s) => s.status === "active" && s.endedAt === undefined);
  const ended = steps.map((s) => s.endedAt).filter((t): t is number => t !== undefined);
  const end = live || !ended.length ? Math.max(now, ...ended) : Math.max(...ended);
  return end - Math.min(...started);
}

/** "0.8s", "12s", "1m 05s". */
export function formatElapsed(ms: number): string {
  const seconds = Math.max(0, ms) / 1000;
  if (seconds < 10) return `${seconds.toFixed(1)}s`;
  if (seconds < 60) return `${Math.floor(seconds)}s`;
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m}m ${String(s).padStart(2, "0")}s`;
}
