import { useEffect, useState, type FormEvent } from "react";
import { api, ApiError, type Models, type RagHit, type RagInfo } from "../api";

function SeverityTag({ severity }: { severity: string }) {
  return <span className={`sev sev-${severity}`}>{severity}</span>;
}

export function ModelsCard({ models }: { models: Models | null }) {
  return (
    <section className="card side-card" aria-label="Models">
      <h2>Models</h2>
      {models ? (
        <>
          <p className="muted">Profile: {models.profile}</p>
          <dl className="models">
            {models.roles.map((r) => (
              <div key={r.role}>
                <dt>{r.role}</dt>
                <dd>
                  <code>{r.model}</code>
                  {r.fallbacks.length > 0 && (
                    <span className="hint">
                      {" "}
                      + {r.fallbacks.length} fallback{r.fallbacks.length > 1 ? "s" : ""}
                    </span>
                  )}
                </dd>
              </div>
            ))}
          </dl>
        </>
      ) : (
        <p className="muted">Shown when the session starts.</p>
      )}
    </section>
  );
}

/** Rule ids the RAG step retrieved, and for which kind of task. */
export interface Retrieval {
  ids: string[];
  label: "audit" | "question";
}

export function RagPanel({ retrieval }: { retrieval: Retrieval | null }) {
  const [info, setInfo] = useState<RagInfo | null>(null);
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<RagHit[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api
      .rag()
      .then(setInfo)
      // The main banner already explains a server problem; keep this one short.
      .catch(() => setError("The rule base is not available right now."));
  }, []);

  async function search(event: FormEvent) {
    event.preventDefault();
    if (!query.trim()) return;
    try {
      setHits((await api.ragSearch(query.trim())).results);
      setError("");
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : "Search failed");
    }
  }

  const titles = new Map(info?.rules.map((r) => [r.id, r]) ?? []);

  return (
    <section className="card side-card" aria-label="Extensions: RAG">
      <h2>
        Extensions <span className="pill">RAG</span>
      </h2>
      <p className="muted">
        {info
          ? `${info.count} rules. ${info.method}. No embeddings.`
          : "BM25 retrieval over the built-in rule base."}
      </p>

      <h3 className="sub">
        {retrieval ? `Retrieved for the last ${retrieval.label}` : "Retrieved for the last task"}
      </h3>
      {retrieval && retrieval.ids.length > 0 && (
        <ul className="chips" aria-label="Retrieved rules">
          {retrieval.ids.map((id) => (
            <li key={id} title={titles.get(id)?.title}>
              <code>{id}</code>
            </li>
          ))}
        </ul>
      )}
      {retrieval && retrieval.ids.length === 0 && (
        <p className="muted">No rule matched - the answer could only use the last report.</p>
      )}
      {!retrieval && (
        <p className="muted">
          Run an audit or ask a question to see which rule chunks fed the answer.
        </p>
      )}

      <h3 className="sub">Search the rule base</h3>
      <form className="row" onSubmit={search} role="search">
        <label htmlFor="rag-q" className="visually-hidden">
          Search rules
        </label>
        <input
          id="rag-q"
          type="search"
          placeholder="e.g. image alt text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          maxLength={200}
        />
        <button type="submit" className="btn" disabled={!query.trim()}>
          Search
        </button>
      </form>
      {error && <p className="field-error">{error}</p>}
      {hits && hits.length === 0 && <p className="muted">No rule matches those words.</p>}
      {hits && hits.length > 0 && (
        <ul className="hits">
          {hits.map((h) => (
            <li key={h.id}>
              <details>
                <summary>
                  <code>{h.id}</code> {h.title} <SeverityTag severity={h.severity} />
                </summary>
                <pre className="rule-text">{h.text}</pre>
              </details>
            </li>
          ))}
        </ul>
      )}

      {info && (
        <details className="all-rules">
          <summary>All {info.count} rules</summary>
          <ul>
            {info.rules.map((r) => (
              <li key={r.id}>
                <code>{r.id}</code> {r.title} <SeverityTag severity={r.severity} />
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}
