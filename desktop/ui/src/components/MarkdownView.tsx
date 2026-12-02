import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";

const CODE_FENCE = /(^[ \t]*```[\s\S]*?^[ \t]*```[ \t]*$)/m;
const CODE_SPAN = /(`+)(?!`)[\s\S]+?(?<!`)\1(?!`)/g;

/** Backslash-escape `<` outside code, so a quoted tag ("change <h1> to <h2>") is shown as
 * text. react-markdown drops raw HTML (it never renders it), and reports and answers
 * quote tags all the time. Same rule as `keep_html_visible` in agent/cli.py. */
export function keepHtmlVisible(text: string): string {
  const parts = text.split(new RegExp(CODE_FENCE.source, "gm"));
  return parts
    .map((part, i) => {
      if (i % 2 === 1) return part; // a fenced code block
      let out = "";
      let pos = 0;
      for (const span of part.matchAll(CODE_SPAN)) {
        out += part.slice(pos, span.index).replaceAll("<", "\\<") + span[0];
        pos = span.index! + span[0].length;
      }
      return out + part.slice(pos).replaceAll("<", "\\<");
    })
    .join("");
}

// react-markdown builds React elements (no innerHTML): raw HTML is not rendered and
// unsafe link URLs are dropped, so text quoted from the audited page stays plain text.
export function MarkdownView({ text }: { text: string }) {
  return (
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
        {keepHtmlVisible(text)}
      </Markdown>
    </div>
  );
}
