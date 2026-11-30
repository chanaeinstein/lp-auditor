import type { Step } from "../taskState";

const ICONS: Record<Step["status"], string> = {
  pending: "○",
  active: "●",
  done: "✓",
  skipped: "–",
};

export function Steps({ steps, waiting }: { steps: Step[]; waiting: boolean }) {
  return (
    <ol className="steps" aria-label="Agent steps">
      {steps.map((step) => {
        const paused = waiting && step.status === "active";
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
            <span className="visually-hidden">
              {paused ? "waiting for your answer" : step.status}
            </span>
          </li>
        );
      })}
    </ol>
  );
}
