import { useEffect, useState } from "react";
import { formatElapsed, type Step } from "../taskState";

const ICONS: Record<Step["status"], string> = {
  pending: "○",
  active: "●",
  done: "✓",
  skipped: "–",
};

/** Re-render every `ms` while `on` is true, so a running clock moves. */
export function useTick(on: boolean, ms = 250): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!on) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), ms);
    return () => window.clearInterval(timer);
  }, [on, ms]);
  return now;
}

export function Steps({ steps, waiting }: { steps: Step[]; waiting: boolean }) {
  const running = steps.some((s) => s.status === "active" && s.endedAt === undefined);
  const now = useTick(running);

  return (
    <ol className="steps" aria-label="Agent steps">
      {steps.map((step) => {
        const paused = waiting && step.status === "active";
        const timed = step.startedAt !== undefined && step.status !== "pending" && step.status !== "skipped";
        const live = step.status === "active" && step.endedAt === undefined;
        const elapsed = timed ? (step.endedAt ?? Math.max(now, step.startedAt!)) - step.startedAt! : 0;
        return (
          <li
            key={step.node}
            className={`step step-${step.status}${paused ? " step-paused" : ""}`}
          >
            <span className="step-icon" aria-hidden="true">
              {ICONS[step.status]}
            </span>
            <span className="step-label">{step.label}</span>
            <code className="step-node">{step.node}</code>
            {step.runs > 1 && <span className="step-runs">×{step.runs}</span>}
            {timed && (
              <span
                className={`step-time${live ? " step-time-live" : ""}`}
                title={live ? "Time in this step so far" : "Time in this step"}
                data-testid={`time-${step.node}`}
              >
                {formatElapsed(elapsed)}
              </span>
            )}
            <span className="visually-hidden">
              {paused ? "waiting for your answer" : step.status}
            </span>
          </li>
        );
      })}
    </ol>
  );
}
