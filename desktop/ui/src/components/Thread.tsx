import type { ApiErrorBody, Sample } from "../api";
import { viewKind, type TaskView } from "../taskState";
import { AuditCard, Outcome, SaveBar } from "./AuditCard";
import { ErrorCard } from "./ErrorCard";
import { MarkdownView } from "./MarkdownView";
import { ProgressLine } from "./Progress";

/** One exchange in the conversation: what the user sent and the task it started. */
export interface Turn {
  key: string;
  prompt: string;
  fileName?: string;
  task: TaskView | null;
  /** The request was refused before a task started (bad path, busy, no key...). */
  startError?: ApiErrorBody;
}

export function UserBubble({ turn }: { turn: Turn }) {
  return (
    <div className="bubble-row bubble-row-user">
      <div className="bubble bubble-user" dir="auto">
        {turn.fileName && (
          <span className="file-chip">
            <span aria-hidden="true">📄</span> {turn.fileName}
          </span>
        )}
        {turn.prompt && <p>{turn.prompt}</p>}
      </div>
    </div>
  );
}

function AnswerBubble({ task }: { task: TaskView }) {
  const result = task.result;
  const refused = result?.outcome === "refused";
  const text = result?.answer || result?.reply || "";
  return (
    <div className="bubble-row">
      <section className="bubble bubble-agent" aria-label="Answer">
        {!result && <ProgressLine task={task} />}
        {text &&
          (result?.answer ? (
            <MarkdownView text={result.answer} />
          ) : (
            <p className={refused ? "reply reply-refused" : "reply"} dir="auto">
              {text}
            </p>
          ))}
        {result?.context && <p className="context-line">{result.context}</p>}
        {task.warnings.map((w, i) => (
          <p key={`${i}-${w}`} className="note-warn">
            {w}
          </p>
        ))}
        {task.error && <ErrorCard error={task.error} />}
      </section>
    </div>
  );
}

function SummaryCard({
  task,
  answering,
  onAnswer,
}: {
  task: TaskView;
  answering: boolean;
  onAnswer: (approve: boolean) => void;
}) {
  return (
    <article className="card summary-card" aria-label="Session summary">
      <p className="eyebrow">Session summary</p>
      <ProgressLine task={task} />
      {task.summary && <pre className="summary-text">{task.summary}</pre>}
      {task.error && <ErrorCard error={task.error} />}
      {task.status === "waiting" && (
        <SaveBar
          question={task.question}
          upload={false}
          busy={answering}
          onAnswer={onAnswer}
          what="summary"
        />
      )}
      <Outcome task={task} />
    </article>
  );
}

export function TurnView({
  turn,
  answering,
  onAnswer,
}: {
  turn: Turn;
  answering: boolean;
  onAnswer: (approve: boolean) => void;
}) {
  const task = turn.task;
  const kind = task ? viewKind(task) : null;
  return (
    <li className="turn">
      {(turn.prompt || turn.fileName) && <UserBubble turn={turn} />}
      {turn.startError && <ErrorCard error={turn.startError} />}
      {task && kind === "audit" && (
        <AuditCard
          task={task}
          fileName={turn.fileName}
          prompt={turn.prompt}
          answering={answering}
          onAnswer={onAnswer}
        />
      )}
      {task && kind === "summary" && (
        <SummaryCard task={task} answering={answering} onAnswer={onAnswer} />
      )}
      {task && kind === "question" && <AnswerBubble task={task} />}
    </li>
  );
}

export const EXAMPLE_QUESTIONS = ["why does alt text matter?", "what is a canonical link?"];

export function EmptyState({
  sample,
  disabled,
  onSample,
  onAsk,
}: {
  sample: Sample | null;
  disabled: boolean;
  onSample: (sample: Sample) => void;
  onAsk: (question: string) => void;
}) {
  return (
    <div className="empty">
      <h2 className="welcome">
        Check a landing page for SEO, accessibility and performance issues, and get a fix
        report. Or ask a question about those topics.
      </h2>
      <p className="muted">Try one:</p>
      <ul className="examples">
        {sample && (
          <li>
            <button
              type="button"
              className="example"
              disabled={disabled}
              onClick={() => onSample(sample)}
            >
              <span className="example-kind">Audit</span>
              Audit a sample page
            </button>
          </li>
        )}
        {EXAMPLE_QUESTIONS.map((q) => (
          <li key={q}>
            <button type="button" className="example" disabled={disabled} onClick={() => onAsk(q)}>
              <span className="example-kind">Question</span>
              {q[0].toUpperCase() + q.slice(1)}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
