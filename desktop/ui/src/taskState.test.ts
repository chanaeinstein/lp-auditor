import { describe, expect, it } from "vitest";
import type { TaskEvent, TaskResult } from "./api";
import { applyEvent, newTask } from "./taskState";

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
