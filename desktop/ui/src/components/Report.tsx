import { useState } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";

// react-markdown builds React elements (no innerHTML): raw HTML in the report is not
// rendered and unsafe link URLs are dropped, so quoted page snippets stay plain text.
export function Report({ markdown, savedPath }: { markdown: string; savedPath: string }) {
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
        <button type="button" className="btn btn-ghost" onClick={copy}>
          {copied ? "Copied" : "Copy Markdown"}
        </button>
      </div>
      {savedPath && (
        <p className="saved-note">
          Saved to <code>{savedPath}</code>
        </p>
      )}
      <div className="markdown">
        <Markdown
          remarkPlugins={[remarkGfm]}
          components={{
            a: ({ href, children }) => (
              <a href={href} target="_blank" rel="noopener noreferrer">
                {children}
              </a>
            ),
          }}
        >
          {markdown}
        </Markdown>
      </div>
    </section>
  );
}
