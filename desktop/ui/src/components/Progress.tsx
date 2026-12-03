import { useId, useState } from "react";
import { currentStep, formatElapsed, totalElapsed, type TaskView } from "../taskState";
import { Steps, useTick } from "./Steps";

// What the agent is doing, as the progress line says it.
const DOING: Record<string, string> = {
  input_guard: "Checking the request",
  load_page: "Loading the page",
  content_guard: "Scanning for hidden AI instructions",
  run_checks: "Running the checks",
  retrieve_rules: "Looking up the rules",
  write_report: "Writing the report",
  evaluator: "Reviewing the report",
  confirm_save: "Preparing the save question",
  save_report: "Saving the report",
  answer_question: "Writing the answer",
  refuse: "Answering",
  no_report: "Answering",
  confirm_summary: "Preparing the summary",
  save_summary: "Saving the summary",
};

/** One compact line ("Writing the report... 26s") with a "details" toggle that shows
 * every step. When the task is over it shrinks to "Finished in 41s". */
export function ProgressLine({ task }: { task: TaskView }) {
  const [open, setOpen] = useState(false);
  const listId = useId();
  const running = task.status === "running";
  const now = useTick(running, 500);
  const step = currentStep(task.steps);
  const waiting = task.status === "waiting";

  let text: string;
  if (running) {
    const label = step ? (DOING[step.node] ?? step.label) : "Starting";
    const since = step?.startedAt !== undefined ? formatElapsed(now - step.startedAt) : "";
    text = `${label}...${since ? ` ${since}` : ""}`;
  } else if (waiting) {
    text = "Waiting for your answer";
  } else {
    const verb = task.status === "error" ? "Stopped after" : "Finished in";
    text =
      task.status === "cancelled"
        ? "Cancelled"
        : `${verb} ${formatElapsed(totalElapsed(task.steps, now))}`;
  }

  return (
    <div className={`progress${running ? " progress-live" : ""}`}>
      <div className="progress-line">
        {running && <span className="spinner" aria-hidden="true" />}
        <span className="progress-text" data-testid="progress-text">
          {text}
        </span>
        <button
          type="button"
          className="link-btn"
          aria-expanded={open}
          aria-controls={listId}
          onClick={() => setOpen((v) => !v)}
        >
          {open ? "hide details" : "details"}
        </button>
      </div>
      <div id={listId} hidden={!open}>
        {open && <Steps steps={task.steps} waiting={waiting} />}
      </div>
    </div>
  );
}
