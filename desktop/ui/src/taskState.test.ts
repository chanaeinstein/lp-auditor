import { describe, expect, it } from "vitest";
import type { TaskEvent, TaskResult } from "./api";
import { apiBaseFor } from "./api";
import { keepHtmlVisible } from "./components/MarkdownView";
import { applyEvent, AUDIT_STEPS, formatElapsed, guessMode, newTask } from "./taskState";

describe("apiBaseFor", () => {
  it("talks to the sidecar port only inside the Tauri window", () => {
    expect(apiBaseFor({ protocol: "tauri:", hostname: "localhost" })).toBe("http://127.0.0.1:8765");
    expect(apiBaseFor({ protocol: "http:", hostname: "tauri.localhost" })).toBe("http://127.0.0.1:8765");
    expect(apiBaseFor({ protocol: "http:", hostname: "127.0.0.1" })).toBe("");
  });
});

describe("keepHtmlVisible", () => {
  it("escapes < outside code only", () => {
    expect(keepHtmlVisible("change <h1> to `<h2>`")).toBe("change \\<h1> to `<h2>`");
    expect(keepHtmlVisible("```html\n<img src=a>\n```\nthen <p>")).toBe(
      "```html\n<img src=a>\n```\nthen \\<p>",
    );
  });
});

// Omit over each member of the union, so every event keeps its own fields.
type WithoutSeq<T> = T extends unknown ? Omit<T, "seq"> : never;

function run(events: WithoutSeq<TaskEvent>[]) {
  return events.reduce(
    (view, event, seq) => applyEvent(view, { ...event, seq } as TaskEvent),
    newTask("t1", "audit"),
  );
}

const RESULT = {
  id: "t1",
  kind: "audit",
  status: "done",
  report: "# Landing Page Audit: a.html",
  reply: "Report not saved.",
  error: null,
} as unknown as TaskResult;

describe("applyEvent", () => {
  it("lights up the entered node and completes the previous one", () => {
    const view = run([
      { type: "node", node: "input_guard", line: "" },
      { type: "node_done", node: "input_guard" },
      { type: "node", node: "load_page", line: "" },
    ]);
    const status = Object.fromEntries(view.steps.map((s) => [s.node, s.status]));
    expect(status.input_guard).toBe("done");
    expect(status.load_page).toBe("active");
    expect(status.run_checks).toBe("pending");
  });

  it("pauses at the interrupt and keeps the question and report", () => {
    const view = run([
      { type: "node", node: "confirm_save", line: "" },
      { type: "interrupt", question: "Save report to a.report.md? [Y/N]", report: "# R", summary: "" },
    ]);
    expect(view.status).toBe("waiting");
    expect(view.question).toContain("Save report");
    expect(view.report).toBe("# R");
  });

  it("counts a second run of the writer (the revision loop)", () => {
    const view = run([
      { type: "node", node: "write_report", line: "" },
      { type: "node", node: "evaluator", line: "" },
      { type: "node", node: "write_report", line: "" },
    ]);
    const writer = view.steps.find((s) => s.node === "write_report")!;
    expect(writer.runs).toBe(2);
    expect(writer.status).toBe("active");
  });

  it("adds the refuse node and marks steps never reached as skipped", () => {
    const view = run([
      { type: "node", node: "input_guard", line: "" },
      { type: "node", node: "refuse", line: "" },
      { type: "done", result: RESULT },
    ]);
    const status = Object.fromEntries(view.steps.map((s) => [s.node, s.status]));
    expect(status.refuse).toBe("done");
    expect(status.load_page).toBe("skipped");
    expect(view.status).toBe("done");
  });

  it("ignores events replayed after a reconnect", () => {
    const first = applyEvent(newTask("t1", "audit"), {
      type: "warn",
      seq: 0,
      text: "[WARN] Switching model: a -> b",
    });
    const again = applyEvent(first, { type: "warn", seq: 0, text: "[WARN] Switching model: a -> b" });
    expect(again.warnings).toHaveLength(1);
  });

  it("times each step from the server timestamps and freezes it at the interrupt", () => {
    let view = newTask("t1", "audit");
    view = applyEvent(view, { type: "node", seq: 0, ts: 100, node: "input_guard", line: "" });
    view = applyEvent(view, { type: "node_done", seq: 1, ts: 101.5, node: "input_guard" });
    view = applyEvent(view, { type: "node", seq: 2, ts: 102, node: "confirm_save", line: "" });
    const guard = view.steps.find((s) => s.node === "input_guard")!;
    expect(guard.endedAt! - guard.startedAt!).toBe(1500);
    const confirm = view.steps.find((s) => s.node === "confirm_save")!;
    expect(confirm.startedAt).toBe(102000);
    expect(confirm.endedAt).toBeUndefined(); // still running: the UI clock ticks
    view = applyEvent(view, {
      type: "interrupt",
      seq: 3,
      ts: 102.25,
      question: "Save? [Y/N]",
      report: "",
      summary: "",
    });
    expect(view.steps.find((s) => s.node === "confirm_save")!.endedAt).toBe(102250);
  });

  it("switches to the question path when the guard sends a question to retrieval", () => {
    const view = run([
      { type: "node", node: "input_guard", line: "" },
      { type: "node", node: "retrieve_rules", line: "" },
      { type: "rules", ids: ["A11Y-01"] },
      { type: "node", node: "answer_question", line: "" },
    ]);
    expect(view.steps.map((s) => s.node)).toEqual(["input_guard", "retrieve_rules", "answer_question"]);
    expect(view.retrieved).toEqual(["A11Y-01"]);
  });

  it("switches to the audit path when a guessed question turns out to be an audit", () => {
    let view = newTask("t1", "audit", "question");
    view = applyEvent(view, { type: "node", seq: 0, node: "input_guard", line: "" });
    view = applyEvent(view, { type: "node", seq: 1, node: "load_page", line: "" });
    expect(view.steps.map((s) => s.node)).toEqual(AUDIT_STEPS.map(([n]) => n));
    expect(view.steps[0].status).toBe("done");
  });

  it("adds no_report to the question path", () => {
    let view = newTask("t1", "audit", "question");
    view = applyEvent(view, { type: "node", seq: 0, node: "input_guard", line: "" });
    view = applyEvent(view, { type: "node", seq: 1, node: "no_report", line: "" });
    view = applyEvent(view, { type: "done", seq: 2, result: RESULT });
    const status = Object.fromEntries(view.steps.map((s) => [s.node, s.status]));
    expect(status.no_report).toBe("done");
    expect(status.answer_question).toBe("skipped");
  });

  it("formats elapsed time", () => {
    expect(formatElapsed(800)).toBe("0.8s");
    expect(formatElapsed(12_400)).toBe("12s");
    expect(formatElapsed(65_000)).toBe("1m 05s");
  });

  it("guesses the path only from the shape of the message", () => {
    expect(guessMode("audit C:\\a.html", false)).toBe("audit");
    expect(guessMode("is promo.htm ready?", false)).toBe("audit");
    expect(guessMode("", true)).toBe("audit");
    expect(guessMode("why does alt text matter?", false)).toBe("question");
  });

  it("keeps the error of a failed task", () => {
    const error = { status: 429, code: "rate_limit", message: "Rate limit reached (429)" };
    const view = run([
      { type: "error", error },
      { type: "done", result: { ...RESULT, status: "error", error } },
    ]);
    expect(view.status).toBe("error");
    expect(view.error).toEqual(error);
  });
});
