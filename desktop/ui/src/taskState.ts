// Pure state of one running task, built from its Server-Sent Events.
import type { ApiErrorBody, TaskEvent, TaskResult } from "./api";

export type StepStatus = "pending" | "active" | "done" | "skipped";

export interface Step {
  node: string;
  label: string;
  status: StepStatus;
  runs: number;
}

// The audit graph's main path, in order (docs/SPEC.md section 4).
export const AUDIT_STEPS: [string, string][] = [
  ["input_guard", "Check the request"],
  ["load_page", "Load the page"],
  ["content_guard", "Scan for hidden AI instructions"],
  ["run_checks", "Run the 24 checks"],
  ["retrieve_rules", "Retrieve rules (RAG)"],
  ["write_report", "Write the report"],
  ["evaluator", "Review the report"],
  ["confirm_save", "Ask before saving"],
  ["save_report", "Save the report"],
];

export const SUMMARY_STEPS: [string, string][] = [
  ["confirm_summary", "Ask before saving"],
  ["save_summary", "Save the summary"],
];

const EXTRA_LABELS: Record<string, string> = { refuse: "Refuse (out of scope)" };

export interface TaskView {
  id: string;
  kind: "audit" | "summary";
  status: TaskResult["status"];
  steps: Step[];
  report: string;
  question: string;
  summary: string;
  warnings: string[];
  error: ApiErrorBody | null;
  result: TaskResult | null;
  lastSeq: number;
}

export function newTask(id: string, kind: "audit" | "summary"): TaskView {
  const path = kind === "audit" ? AUDIT_STEPS : SUMMARY_STEPS;
  return {
    id,
    kind,
    status: "running",
    steps: path.map(([node, label]) => ({ node, label, status: "pending", runs: 0 })),
    report: "",
    question: "",
    summary: "",
    warnings: [],
    error: null,
    result: null,
    lastSeq: -1,
  };
}

function enter(steps: Step[], node: string): Step[] {
  const known = steps.some((s) => s.node === node);
  const list = known
    ? steps
    : [...steps, { node, label: EXTRA_LABELS[node] ?? node, status: "pending" as StepStatus, runs: 0 }];
  return list.map((s) => {
    if (s.node === node) return { ...s, status: "active", runs: s.runs + 1 };
    // A node entered again (the one revision loop) re-opens the steps after it.
    return s.status === "active" ? { ...s, status: "done" } : s;
  });
}

function finishSteps(steps: Step[]): Step[] {
  return steps.map((s) =>
    s.status === "active" ? { ...s, status: "done" } : s.status === "pending" ? { ...s, status: "skipped" } : s,
  );
}

export function applyEvent(view: TaskView, event: TaskEvent): TaskView {
  if (event.seq <= view.lastSeq) return view; // replayed after a reconnect
  const next: TaskView = { ...view, lastSeq: event.seq };
  switch (event.type) {
    case "node":
      return { ...next, status: "running", steps: enter(view.steps, event.node) };
    case "node_done":
      return {
        ...next,
        steps: view.steps.map((s) => (s.node === event.node ? { ...s, status: "done" } : s)),
      };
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
        error: event.result.error ?? view.error,
        result: event.result,
        steps: finishSteps(view.steps),
      };
    default:
      return next;
  }
}
