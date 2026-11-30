import { formatMetric as metric } from '../lib/consoleState.js';

export default function JourneyStepMetrics({ rows }) {
  if (!rows?.length) return null;
  return <section className="inset-panel section-stack">
    <h3>API journey step performance</h3>
    <div className="table-scroll"><table aria-label="API journey step performance">
      <thead><tr>{['Step', 'Requests', 'Pass', 'Fail', 'Avg. latency', 'Last HTTP'].map(label => <th key={label} scope="col">{label}</th>)}</tr></thead>
      <tbody>{rows.map((step, index) => <tr key={step.step_order ?? index}>
        <th scope="row">{step.step_order ?? index + 1}. {step.name}<small>{step.method} {step.path}</small></th>
        <td>{metric(step.total)}</td>
        <td>{metric(Number.isFinite(step.total) && Number.isFinite(step.failed) ? step.total - step.failed : null)}</td>
        <td>{metric(step.failed)}</td><td>{metric(step.avg_ms, ' ms')}</td><td>{step.last_status ?? '—'}</td>
      </tr>)}</tbody>
    </table></div>
  </section>;
}
