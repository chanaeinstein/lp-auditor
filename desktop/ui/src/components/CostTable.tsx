import type { Cost } from "../api";

export function usd(value: number, digits = 6): string {
  return `$${value.toFixed(digits)}`;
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
            <th scope="col">Node / model</th>
            <th scope="col" className="num">Calls</th>
            <th scope="col" className="num">Tokens in / out</th>
            <th scope="col" className="num">Cost</th>
          </tr>
        </thead>
        <tbody>
          {cost.rows.map((row) => (
            <tr key={`${row.node}|${row.model}`}>
              <td>
                <span className="node">{row.node}</span>
                <span className="model">{row.model}</span>
              </td>
              <td className="num">{row.calls}</td>
              <td className="num">
                {row.tokens_in} / {row.tokens_out}
              </td>
              <td className="num" title={`Theoretical: ${usd(row.theoretical_cost_usd)}`}>
                {usd(row.cost_usd)}
              </td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr>
            <th scope="row">
              Total
            </th>
            <td className="num">{cost.total.calls}</td>
            <td className="num">
              {cost.total.tokens_in} / {cost.total.tokens_out}
            </td>
            <td className="num">{usd(cost.total.cost_usd)}</td>
          </tr>
        </tfoot>
      </table>
      <p className="hint">
        Theoretical cost (paid prices for the same tokens):{" "}
        {usd(cost.total.theoretical_cost_usd)}
      </p>
    </div>
  );
}
