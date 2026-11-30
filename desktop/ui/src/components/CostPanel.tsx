import type { Cost } from "../api";

function usd(value: number): string {
  return `$${value.toFixed(6)}`;
}

export function CostTable({ cost }: { cost: Cost }) {
  if (cost.rows.length === 0) {
    return <p className="muted">No model calls yet in this session.</p>;
  }
  return (
    <div className="table-wrap">
      <table className="cost-table">
        <thead>
          <tr>
            <th scope="col">Node</th>
            <th scope="col">Model</th>
            <th scope="col" className="num">Calls</th>
            <th scope="col" className="num">Tokens in</th>
            <th scope="col" className="num">Tokens out</th>
            <th scope="col" className="num">Cost</th>
            <th scope="col" className="num">Theoretical</th>
          </tr>
        </thead>
        <tbody>
          {cost.rows.map((row) => (
            <tr key={`${row.node}|${row.model}`}>
              <td>{row.node}</td>
              <td className="model">{row.model}</td>
              <td className="num">{row.calls}</td>
              <td className="num">{row.tokens_in}</td>
              <td className="num">{row.tokens_out}</td>
              <td className="num">{usd(row.cost_usd)}</td>
              <td className="num">{usd(row.theoretical_cost_usd)}</td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr>
            <th scope="row" colSpan={2}>
              Total
            </th>
            <td className="num">{cost.total.calls}</td>
            <td className="num">{cost.total.tokens_in}</td>
            <td className="num">{cost.total.tokens_out}</td>
            <td className="num">{usd(cost.total.cost_usd)}</td>
            <td className="num">{usd(cost.total.theoretical_cost_usd)}</td>
          </tr>
        </tfoot>
      </table>
    </div>
  );
}

export function CostPanel({
  taskCost,
  sessionCost,
  onShowSession,
  onHideSession,
}: {
  taskCost: Cost | null;
  sessionCost: Cost | null;
  onShowSession: () => void;
  onHideSession: () => void;
}) {
  return (
    <section className="card" aria-label="Cost and usage">
      <div className="card-head">
        <h2>Cost and usage</h2>
        <button
          type="button"
          className="btn btn-ghost"
          onClick={sessionCost ? onHideSession : onShowSession}
        >
          {sessionCost ? "Hide session table" : "Full session table"}
        </button>
      </div>
      {taskCost ? (
        <>
          <dl className="stats">
            <div>
              <dt>Cost</dt>
              <dd>{usd(taskCost.total.cost_usd)}</dd>
            </div>
            <div>
              <dt>Theoretical</dt>
              <dd>{usd(taskCost.total.theoretical_cost_usd)}</dd>
            </div>
            <div>
              <dt>Tokens in / out</dt>
              <dd>
                {taskCost.total.tokens_in} / {taskCost.total.tokens_out}
              </dd>
            </div>
            <div>
              <dt>Calls</dt>
              <dd>{taskCost.total.calls}</dd>
            </div>
          </dl>
          <h3 className="sub">Last task, by node and model</h3>
          <CostTable cost={taskCost} />
        </>
      ) : (
        <p className="muted">The cost of each task shows here when it ends.</p>
      )}
      {sessionCost && (
        <>
          <h3 className="sub">Whole session (same as /cost)</h3>
          <CostTable cost={sessionCost} />
        </>
      )}
    </section>
  );
}
