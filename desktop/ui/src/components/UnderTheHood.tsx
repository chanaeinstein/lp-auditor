import type { Cost, Models } from "../api";
import type { TaskView } from "../taskState";
import { CostTable } from "./CostTable";
import { ModelsCard, RagPanel, type Retrieval } from "./Extensions";
import { Steps } from "./Steps";

/** The technical view, closed by default: steps with timers, retrieved rules (RAG),
 * models per role, and the cost table. */
export function UnderTheHood({
  open,
  onToggle,
  task,
  retrieval,
  models,
  sessionCost,
}: {
  open: boolean;
  onToggle: () => void;
  task: TaskView | null;
  retrieval: Retrieval | null;
  models: Models | null;
  sessionCost: Cost | null;
}) {
  return (
    <aside className={`hood${open ? " hood-open" : ""}`} aria-label="Under the hood">
      <button
        type="button"
        className="hood-toggle"
        aria-expanded={open}
        aria-controls="hood-body"
        onClick={onToggle}
      >
        <span aria-hidden="true">{open ? "›" : "‹"}</span> Under the hood
      </button>
      <div id="hood-body" className="hood-body" hidden={!open}>
        {open && (
          <>
            <section className="hood-section" aria-label="Steps">
              <h2>Steps</h2>
              {task ? (
                <Steps steps={task.steps} waiting={task.status === "waiting"} />
              ) : (
                <p className="muted">The agent's steps and their times show here.</p>
              )}
            </section>
            <RagPanel retrieval={retrieval} />
            <ModelsCard models={models} />
            <section className="hood-section" aria-label="Cost">
              <h2>Cost</h2>
              {task?.result?.cost && (
                <>
                  <h3 className="sub">Last task</h3>
                  <CostTable cost={task.result.cost} />
                </>
              )}
              <h3 className="sub">Whole session</h3>
              {sessionCost ? (
                <CostTable cost={sessionCost} />
              ) : (
                <p className="muted">No model calls yet in this session.</p>
              )}
            </section>
          </>
        )}
      </div>
    </aside>
  );
}
