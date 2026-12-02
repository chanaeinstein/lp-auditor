// UI flow tests: fetch and EventSource are replaced by fakes, no server is needed.
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";

type Handler = (event: MessageEvent<string>) => void;

class FakeEventSource {
  static last: FakeEventSource | null = null;
  static CLOSED = 2;
  readyState = 1;
  url: string;
  onerror: (() => void) | null = null;
  private handlers = new Map<string, Handler>();

  constructor(url: string) {
    this.url = url;
    FakeEventSource.last = this;
  }

  addEventListener(type: string, handler: Handler) {
    this.handlers.set(type, handler);
  }

  close() {
    this.readyState = FakeEventSource.CLOSED;
  }

  send(event: Record<string, unknown>) {
    const handler = this.handlers.get(event.type as string);
    act(() => handler?.({ data: JSON.stringify(event) } as MessageEvent<string>));
  }
}

const HEALTH = {
  status: "ok",
  version: "1.1.0-desktop",
  key_configured: true,
  key_source: "env",
  session_ready: true,
  profile: "free",
  tracing: false,
};
const MODELS = {
  profile: "free",
  roles: [{ role: "guard", model: "a/guard:free", fallbacks: [] }],
  judge: "",
  text: "",
};
const RAG = { method: "BM25", count: 1, rules: [] };
const COST = {
  rows: [
    {
      node: "write_report",
      model: "a/writer:free",
      calls: 1,
      tokens_in: 3000,
      tokens_out: 1500,
      cost_usd: 0,
      theoretical_cost_usd: 0.001,
    },
  ],
  total: { calls: 1, tokens_in: 3000, tokens_out: 1500, cost_usd: 0, theoretical_cost_usd: 0.001 },
  line: "[COST] ...",
  table: "",
};

type Route = (init?: RequestInit) => { status?: number; body: unknown };

function mockServer(routes: Record<string, Route>) {
  const calls: { url: string; init?: RequestInit }[] = [];
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    const key = `${init?.method ?? "GET"} ${url.split("?")[0]}`;
    const route = routes[key];
    if (!route) throw new Error(`unexpected ${key}`);
    const { status = 200, body } = route(init);
    return new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  });
  vi.stubGlobal("fetch", fetchMock);
  return calls;
}

// Download links the app clicks by itself (jsdom cannot navigate).
let clicks: { href: string; download: string }[] = [];

beforeEach(() => {
  vi.stubGlobal("EventSource", FakeEventSource);
  clicks = [];
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    clicks.push({ href: this.getAttribute("href") ?? "", download: this.download });
  });
});

afterEach(() => {
  vi.restoreAllMocks();
  cleanup();
  vi.unstubAllGlobals();
  FakeEventSource.last = null;
});

const BASE: Record<string, Route> = {
  "GET /api/health": () => ({ body: HEALTH }),
  "GET /api/models": () => ({ body: MODELS }),
  "GET /api/rag": () => ({ body: RAG }),
};

describe("App", () => {
  it("asks for an API key when none is configured", async () => {
    const calls = mockServer({
      ...BASE,
      "GET /api/health": () => ({ body: { ...HEALTH, key_configured: false, key_source: "" } }),
      "POST /api/key": () => ({ status: 401, body: { error: { code: "key_invalid", message: "OpenRouter rejected the API key (401)" } } }),
    });
    render(<App />);
    const field = await screen.findByLabelText("API key");
    expect(screen.getByRole("button", { name: "Audit" })).toBeDisabled();
    fireEvent.change(field, { target: { value: "sk-or-v1-wrongwrong" } });
    fireEvent.click(screen.getByRole("button", { name: "Use key" }));
    expect(await screen.findByText("OpenRouter rejected the API key (401)")).toBeInTheDocument();
    const keyCall = calls.find((c) => c.url === "/api/key")!;
    expect((keyCall.init?.headers as Record<string, string>)["X-LP-Auditor"]).toBe("1");
  });

  it("runs an audit: live steps, save dialog, report, cost", async () => {
    const calls = mockServer({
      ...BASE,
      "POST /api/audit": () => ({ status: 202, body: { task_id: "t1", status: "running" } }),
      "POST /api/tasks/t1/resume": () => ({ body: { task_id: "t1", status: "running" } }),
    });
    render(<App />);
    const box = await screen.findByLabelText("Message");
    fireEvent.change(box, { target: { value: "audit C:\\pages\\a.html" } });
    fireEvent.click(screen.getByRole("button", { name: "Audit" }));

    await waitFor(() => expect(FakeEventSource.last?.url).toBe("/api/tasks/t1/events"));
    const es = FakeEventSource.last!;
    es.send({ type: "node", seq: 0, node: "input_guard", line: "[INFO] Entering Node: input_guard" });
    expect(screen.getByText("Check the request").closest("li")).toHaveClass("step-active");

    es.send({ type: "node_done", seq: 1, node: "input_guard" });
    es.send({ type: "node", seq: 2, node: "load_page", line: "" });
    es.send({ type: "rules", seq: 3, ids: ["SEO-01"] });
    // The RAG panel updates as soon as retrieval ran, before the Save answer.
    expect(screen.getByText("Retrieved for the last audit")).toBeInTheDocument();
    expect(screen.getByText("SEO-01", { selector: ".chips code" })).toBeInTheDocument();
    es.send({ type: "node", seq: 4, node: "confirm_save", line: "" });
    es.send({
      type: "interrupt",
      seq: 5,
      question: "Save report to C:\\pages\\a.report.md? [Y/N]",
      report: "# Landing Page Audit: a.html\n\n### [high] SEO-01 - Missing page title",
      summary: "",
    });
    expect(screen.getByRole("alertdialog", { name: "Save the report?" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Landing Page Audit: a.html" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/tasks/t1/resume")).toBe(true));
    const resume = calls.find((c) => c.url === "/api/tasks/t1/resume")!;
    expect(JSON.parse(resume.init!.body as string)).toEqual({ approve: true });

    es.send({ type: "answer", seq: 6, approved: true });
    es.send({
      type: "done",
      seq: 7,
      result: {
        id: "t1",
        kind: "audit",
        status: "done",
        report: "# Landing Page Audit: a.html",
        reply: "Report saved to C:\\pages\\a.report.md",
        saved_path: "C:\\pages\\a.report.md",
        source: "path",
        outcome: "audited",
        answer: "",
        download_url: "/api/tasks/t1/download",
        download_name: "a.report.md",
        retrieved_rules: ["SEO-01"],
        in_scope: true,
        error: null,
        cost: COST,
      },
    });
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.getByText("Report saved to C:\\pages\\a.report.md")).toBeInTheDocument();
    // A local path is saved next to the page; the download is offered, not forced.
    expect(clicks).toHaveLength(0);
    const links = screen.getAllByRole("link", { name: "Download a.report.md" });
    expect(links[0]).toHaveAttribute("href", "/api/tasks/t1/download");
    expect(screen.getByText("a/writer:free")).toBeInTheDocument();
    expect(screen.getByText("SEO-01", { selector: ".chips code" })).toBeInTheDocument();
    expect(es.readyState).toBe(FakeEventSource.CLOSED);
  });

  it("answers a question as Markdown with the Context line and updates the RAG panel", async () => {
    const calls = mockServer({
      ...BASE,
      "POST /api/audit": () => ({ status: 202, body: { task_id: "q1", status: "running" } }),
    });
    render(<App />);
    fireEvent.change(await screen.findByLabelText("Message"), {
      target: { value: "why does alt text matter?" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    await waitFor(() => expect(FakeEventSource.last?.url).toBe("/api/tasks/q1/events"));
    const sent = calls.find((c) => c.url === "/api/audit")!;
    expect(JSON.parse(sent.init!.body as string)).toEqual({ message: "why does alt text matter?" });

    const es = FakeEventSource.last!;
    expect(screen.getByRole("heading", { name: "Question steps" })).toBeInTheDocument();
    es.send({ type: "node", seq: 0, node: "input_guard", line: "" });
    es.send({ type: "node", seq: 1, node: "retrieve_rules", line: "" });
    es.send({ type: "rules", seq: 2, ids: ["A11Y-01", "PERF-02"] });
    es.send({ type: "node", seq: 3, node: "answer_question", line: "" });
    es.send({
      type: "done",
      seq: 4,
      result: {
        id: "q1",
        kind: "audit",
        status: "done",
        intent: "question",
        outcome: "answered",
        report: "",
        reply: "...",
        answer: "**Alt text** describes an image. Change <img src=a> to `<img alt=\"x\">` (A11Y-01).",
        context: "Context: rules A11Y-01, PERF-02",
        download_url: "",
        retrieved_rules: ["A11Y-01", "PERF-02"],
        error: null,
        cost: COST,
      },
    });
    const card = screen.getByRole("region", { name: "Answer" });
    expect(card.querySelector("strong")).toHaveTextContent("Alt text");
    expect(card).toHaveTextContent("Change <img src=a> to");
    expect(screen.getByText("Context: rules A11Y-01, PERF-02")).toBeInTheDocument();
    expect(screen.getByText("Retrieved for the last question")).toBeInTheDocument();
    expect(screen.getByText("PERF-02", { selector: ".chips code" })).toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument(); // no duplicate banner
  });

  it("downloads the report of an uploaded page after Save", async () => {
    mockServer({
      ...BASE,
      "POST /api/audit/upload": () => ({
        status: 202,
        body: { task_id: "u1", status: "running", page_path: "C:\\Temp\\lp-auditor\\uploads\\x\\promo.html" },
      }),
      "POST /api/tasks/u1/resume": () => ({ body: { task_id: "u1", status: "running" } }),
    });
    render(<App />);
    const box = await screen.findByLabelText("Message");
    const file = new File(["<html></html>"], "promo.html", { type: "text/html" });
    fireEvent.drop(box.closest("form")!, { dataTransfer: { files: [file] } });
    fireEvent.click(await screen.findByRole("button", { name: "Audit" }));
    await waitFor(() => expect(FakeEventSource.last?.url).toBe("/api/tasks/u1/events"));
    const es = FakeEventSource.last!;
    es.send({ type: "node", seq: 0, node: "confirm_save", line: "" });
    es.send({
      type: "interrupt",
      seq: 1,
      question: "Save the report as promo.report.md (download)? [Y/N]",
      report: "# Landing Page Audit: promo.html",
      summary: "",
    });
    expect(screen.getByText(/hands the report to your browser/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    es.send({ type: "answer", seq: 2, approved: true });
    es.send({
      type: "done",
      seq: 3,
      result: {
        id: "u1",
        kind: "audit",
        status: "done",
        outcome: "audited",
        source: "upload",
        report: "# Landing Page Audit: promo.html",
        reply: "Report approved - handed to the app, not written next to the page.",
        answer: "",
        saved_path: "",
        download_url: "/api/tasks/u1/download",
        download_name: "promo.report.md",
        retrieved_rules: [],
        error: null,
        cost: COST,
      },
    });
    expect(clicks).toEqual([{ href: "/api/tasks/u1/download", download: "promo.report.md" }]);
  });

  it("shows the elapsed time next to the running step", async () => {
    mockServer({
      ...BASE,
      "POST /api/audit": () => ({ status: 202, body: { task_id: "t2", status: "running" } }),
    });
    render(<App />);
    fireEvent.change(await screen.findByLabelText("Message"), { target: { value: "audit C:\\a.html" } });
    fireEvent.click(screen.getByRole("button", { name: "Audit" }));
    await waitFor(() => expect(FakeEventSource.last?.url).toBe("/api/tasks/t2/events"));
    const es = FakeEventSource.last!;
    const start = Date.now() / 1000 - 3; // entered three seconds ago
    es.send({ type: "node", seq: 0, ts: start, node: "input_guard", line: "" });
    expect(screen.getByTestId("time-input_guard").textContent).toMatch(/^3\.\ds$/);
    es.send({ type: "node", seq: 1, ts: start + 1.2, node: "load_page", line: "" });
    expect(screen.getByTestId("time-input_guard")).toHaveTextContent("1.2s");
    expect(screen.getByTestId("time-load_page")).toHaveClass("step-time-live");
  });

  it("shows a clear error when the file is missing", async () => {
    mockServer({
      ...BASE,
      "POST /api/audit": () => ({
        status: 404,
        body: { error: { code: "file_not_found", message: "File not found: C:\\x.html - check the path and try again" } },
      }),
    });
    render(<App />);
    fireEvent.change(await screen.findByLabelText("Message"), { target: { value: "audit C:\\x.html" } });
    fireEvent.click(screen.getByRole("button", { name: "Audit" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("File not found");
    expect(alert).toHaveTextContent("HTTP 404");
  });

  it("rejects a dropped file that is not HTML without calling the server", async () => {
    const calls = mockServer(BASE);
    render(<App />);
    const box = await screen.findByLabelText("Message");
    const file = new File(["x"], "notes.txt", { type: "text/plain" });
    fireEvent.drop(box.closest("form")!, { dataTransfer: { files: [file] } });
    expect(await screen.findByRole("alert")).toHaveTextContent("Not an HTML file: notes.txt");
    expect(calls.some((c) => c.url.startsWith("/api/audit"))).toBe(false);
  });

  it("opens the help guide", async () => {
    mockServer(BASE);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: "Help" }));
    expect(screen.getByRole("dialog", { name: "How to use LP Auditor" })).toBeInTheDocument();
  });

  it("says when the server is not running", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new TypeError("Failed to fetch"))));
    render(<App />);
    expect(await screen.findByText(/python -m agent.api/)).toBeInTheDocument();
  });
});
