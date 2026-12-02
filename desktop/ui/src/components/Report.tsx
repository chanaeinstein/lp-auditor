import { useState } from "react";
import { apiUrl } from "../api";
import { MarkdownView } from "./MarkdownView";

export function Report({
  markdown,
  savedPath,
  downloadUrl,
  downloadName,
}: {
  markdown: string;
  savedPath: string;
  downloadUrl: string;
  downloadName: string;
}) {
  const [copied, setCopied] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(markdown);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false);
    }
  }

  return (
    <section className="card report" aria-label="Report">
      <div className="card-head">
        <h2>Report</h2>
        <div className="row">
          {downloadUrl && (
            <a className="btn" href={apiUrl(downloadUrl)} download={downloadName}>
              Download {downloadName}
            </a>
          )}
          <button type="button" className="btn btn-ghost" onClick={copy}>
            {copied ? "Copied" : "Copy Markdown"}
          </button>
        </div>
      </div>
      {savedPath && (
        <p className="saved-note">
          Saved to <code>{savedPath}</code>
        </p>
      )}
      <MarkdownView text={markdown} />
    </section>
  );
}

/** The answer to a question, rendered as Markdown, with the context it was grounded on. */
export function Answer({ answer, context }: { answer: string; context: string }) {
  return (
    <section className="card report" aria-label="Answer">
      <div className="card-head">
        <h2>Answer</h2>
      </div>
      <MarkdownView text={answer} />
      {context && <p className="context-line">{context}</p>}
    </section>
  );
}
