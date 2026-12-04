import { useState } from "react";
import { apiUrl, type Finding } from "../api";
import type { TaskView } from "../taskState";
import { ErrorCard } from "./ErrorCard";
import { MarkdownView } from "./MarkdownView";
import { ProgressLine } from "./Progress";

const SEVERITIES = ["high", "medium", "low"] as const;
const SEC_INJ = "SEC-INJ";

/** "Save report to C:\x.report.md? [Y/N]" -> "Save report to C:\x.report.md?" */
export function plainQuestion(question: string): string {
  return question.replace(/\s*\[Y\/N\]\s*$/, "");
}

/** Page name: the report title, else the attached file, else a path in the message. */
export function pageName(report: string, fileName: string, prompt: string): string {
  const title = /^# Landing Page Audit: (.+)$/m.exec(report);
  if (title) return title[1].trim();
  if (fileName) return fileName;
  const path = /([^\\/"\s]+\.html?)\b/i.exec(prompt);
  return path ? path[1] : "";
}

export function SeverityChips({ findings }: { findings: Finding[] }) {
  return (
    <ul className="sev-chips" aria-label="Issues by severity">
      {SEVERITIES.map((sev) => {
        const count = findings.filter((f) => f.severity === sev).length;
        return (
          <li key={sev} className={`chip chip-${sev}${count === 0 ? " chip-zero" : ""}`}>
            {count} {sev}
          </li>
        );
      })}
    </ul>
  );
}

function FindingItem({ finding }: { finding: Finding }) {
  return (
    <li className="finding">
      <details>
        <summary>
          <code className="rule-id">{finding.rule_id}</code>
          <span className="finding-title">{finding.title || finding.detail}</span>
        </summary>
        <dl className="finding-body">
          <div>
            <dt>Where</dt>
            <dd>
              <code className="element" dir="auto">
                {finding.element}
              </code>
              {finding.detail && (
                <span className="finding-detail" dir="auto">
                  {finding.detail}
                </span>
              )}
            </dd>
          </div>
          {finding.why && (
            <div>
              <dt>Why</dt>
              <dd>{finding.why}</dd>
            </div>
          )}
          {finding.fix && (
            <div>
              <dt>Fix</dt>
              <dd>
                <MarkdownView text={finding.fix} inline />
              </dd>
            </div>
          )}
        </dl>
      </details>
    </li>
  );
}

function FindingGroups({ findings }: { findings: Finding[] }) {
  if (findings.length === 0) {
    return <p className="all-clear">No issues found - the page passed every check.</p>;
  }
  return (
    <div className="groups">
      {SEVERITIES.map((sev) => {
        const items = findings.filter((f) => f.severity === sev);
        if (items.length === 0) return null;
        return (
          <section key={sev} className={`group group-${sev}`} aria-label={`${sev} severity issues`}>
            <h3>
              <span className={`dot dot-${sev}`} aria-hidden="true" />
              {sev[0].toUpperCase() + sev.slice(1)} <span className="count">({items.length})</span>
            </h3>
            <ul className="findings">
              {items.map((f, i) => (
                <FindingItem key={`${f.rule_id}-${i}`} finding={f} />
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );
}

/** The HITL step: the graph waits at interrupt() until one of these buttons is clicked. */
export function SaveBar({
  question,
  upload,
  busy,
  onAnswer,
  what = "report",
}: {
  question: string;
  upload: boolean;
  busy: boolean;
  onAnswer: (approve: boolean) => void;
  what?: string;
}) {
  return (
    <div className="save-bar" role="group" aria-labelledby="save-question">
      <p id="save-question" className="save-question">
        {plainQuestion(question)}
      </p>
      <p className="save-note">
        {upload
          ? `Nothing is written until you choose. Save downloads the ${what} through your browser.`
          : `Nothing is written to disk until you choose.`}
      </p>
      <div className="save-actions">
        <button
          type="button"
          className="btn btn-primary"
          disabled={busy}
          onClick={() => onAnswer(true)}
        >
          Save
        </button>
        <button type="button" className="btn" disabled={busy} onClick={() => onAnswer(false)}>
          Don't save
        </button>
      </div>
    </div>
  );
}

export function Outcome({ task }: { task: TaskView }) {
  const result = task.result;
  if (!result || !result.reply || result.status !== "done") return null;
  return (
    <p className="outcome" role="status">
      {result.reply}
      {result.download_url && (
        <>
          {" "}
          <a href={apiUrl(result.download_url)} download={result.download_name}>
            Download {result.download_name}
          </a>
        </>
      )}
    </p>
  );
}

export function AuditCard({
  task,
  fileName = "",
  prompt = "",
  answering,
  onAnswer,
}: {
  task: TaskView;
  fileName?: string;
  prompt?: string;
  answering: boolean;
  onAnswer: (approve: boolean) => void;
}) {
  const [copied, setCopied] = useState(false);
  const findings = task.findings ?? [];
  const security = findings.filter((f) => f.rule_id === SEC_INJ);
  const name = pageName(task.report, fileName, prompt);
  const waiting = task.status === "waiting";

  async function copy() {
    try {
      await navigator.clipboard.writeText(task.report);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false);
    }
  }

  return (
    <article className="card audit-card" aria-label={name ? `Audit of ${name}` : "Audit"}>
      <header className="audit-head">
        <div>
          <p className="eyebrow">Audit</p>
          <h2 className="audit-title" dir="auto">
            {name || "Landing page"}
          </h2>
        </div>
        {task.score && (
          <div className="score" aria-label={`Score ${task.score.passed} of ${task.score.total} checks passed`}>
            <span className="score-num">
              {task.score.passed}
              <span className="score-total">/{task.score.total}</span>
            </span>
            <span className="score-label">checks passed</span>
          </div>
        )}
      </header>

      <ProgressLine task={task} />

      {task.warnings.map((w, i) => (
        <p key={`${i}-${w}`} className="note-warn">
          {w}
        </p>
      ))}

      {task.findings && (
        <>
          <SeverityChips findings={findings} />
          {security.length > 0 && (
            <section className="security" aria-label="Security notes">
              <h3>Security notes</h3>
              {security.map((f, i) => (
                <p key={i} dir="auto">
                  {f.detail}
                </p>
              ))}
              <p className="security-why">
                The page hides text aimed at AI tools. The agent ignored it. {security[0].fix}
              </p>
            </section>
          )}
          <FindingGroups findings={findings} />
        </>
      )}

      {task.report && (
        <details className="full-report">
          <summary>Full report</summary>
          <div className="full-report-tools">
            <button type="button" className="btn btn-small" onClick={copy}>
              {copied ? "Copied" : "Copy Markdown"}
            </button>
          </div>
          <MarkdownView text={task.report} />
        </details>
      )}

      {task.error && <ErrorCard error={task.error} />}

      {waiting && (
        <SaveBar
          question={task.question}
          upload={task.question.includes("(download)")}
          busy={answering}
          onAnswer={onAnswer}
        />
      )}
      <Outcome task={task} />
      {task.result?.cost && (
        <p className="card-foot">
          This audit: ${task.result.cost.total.cost_usd.toFixed(4)} · {task.result.cost.total.calls} model{" "}
          {task.result.cost.total.calls === 1 ? "call" : "calls"}
        </p>
      )}
    </article>
  );
}
