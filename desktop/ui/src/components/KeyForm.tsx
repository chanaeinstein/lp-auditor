import { useState, type FormEvent } from "react";
import { api, ApiError } from "../api";

export function KeyForm({ onSaved, reason }: { onSaved: () => void; reason: string }) {
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!key.trim()) return;
    setBusy(true);
    setError("");
    try {
      await api.setKey(key.trim());
      setKey("");
      onSaved();
    } catch (exc) {
      setError(exc instanceof ApiError ? exc.message : "Could not save the key - try again");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card key-form" onSubmit={submit} aria-label="OpenRouter API key">
      <h2>OpenRouter API key</h2>
      <p className="muted">{reason}</p>
      <label htmlFor="api-key">API key</label>
      <div className="row">
        <input
          id="api-key"
          type="password"
          autoComplete="off"
          spellCheck={false}
          placeholder="sk-or-v1-..."
          value={key}
          onChange={(e) => setKey(e.target.value)}
          aria-describedby="key-note"
          aria-invalid={error ? true : undefined}
        />
        <button type="submit" className="btn btn-primary" disabled={busy || !key.trim()}>
          {busy ? "Checking..." : "Use key"}
        </button>
      </div>
      <p id="key-note" className="hint">
        The key is checked with OpenRouter and kept in memory only. It is never written to
        disk. To keep it, add <code>OPENROUTER_API_KEY</code> to <code>.env</code> next to
        the app.
      </p>
      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
    </form>
  );
}
