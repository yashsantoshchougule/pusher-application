import { useState } from 'react';
import ProjectHealthChart from '../../components/ProjectHealthChart.jsx';
import JourneyStepMetrics from '../../components/JourneyStepMetrics.jsx';
import { Verdict } from '../../components/ConsoleUI.jsx';
import { formatMetric as metric, isP95Exceeded, p95ExceededNote, TRAFFIC_MODES } from '../../lib/consoleState.js';

function PagedTable({ label, columns, rows, cells }) {
  const [page, setPage] = useState(0);
  const size = 50;
  const pages = Math.ceil(rows.length / size);
  const visible = rows.slice(page * size, (page + 1) * size);
  return (
    <section className="panel section-stack">
      <h2 className="divided">{label}</h2>
      {rows.length ? <div className="table-scroll"><table className="mono report-table" aria-label={label}>
        <thead><tr>{columns.map(value => <th key={value} scope="col">{value}</th>)}</tr></thead>
        <tbody>{visible.map((row, index) => <tr key={page * size + index}>{cells(row).map((cell, column) => <td key={column}>{cell}</td>)}</tr>)}</tbody>
      </table></div> : <p className="muted">No samples were recorded.</p>}
      {pages > 1 && <div className="actions"><button type="button" disabled={!page} onClick={() => setPage(page - 1)}>Previous samples</button><span>Page {page + 1} of {pages}</span><button type="button" disabled={page === pages - 1} onClick={() => setPage(page + 1)}>Next samples</button></div>}
    </section>
  );
}

export function RunHealthChart({ report, embedded = false }) {
  return <ProjectHealthChart points={report.timeline_points} projectName={report.project_name} latencyCeiling={report.effective_p95_ceiling_ms} failure={report.crash_summary.first_failure_second} embedded={embedded} />;
}

export function FailureDiagnosis({ report }) {
  const summary = report.crash_summary;
  const rows = report.failure_breakdown;
  const latencyCeiling = Number(report.effective_p95_ceiling_ms);
  const severityClass = summary.severity === 'ok' ? 'success' : summary.severity === 'critical' ? 'error' : summary.severity ? 'warning' : '';
  return <section className="inset-panel section-stack">
    <div className="section-title">
      <h3>Failure diagnosis</h3>
      <div className="actions">
        {summary.dominant_failure_mode && <span className="badge">{summary.dominant_failure_mode.replaceAll('_', ' ')}</span>}
        {summary.severity && <span className={`badge ${severityClass}`}>{summary.severity}</span>}
      </div>
    </div>
    <p>{summary.headline || report.status_label}</p>
    {summary.primary_cause && <p className="muted">{summary.primary_cause}</p>}
    {Number.isFinite(summary.first_failure_second) && <p className="word-break">
      First failure · {summary.first_failure_part || 'Endpoint unavailable'} · {metric(summary.first_failure_second, ' s')} · {metric(summary.first_failure_vus, ' VUs')}
    </p>}
    {summary.evidence?.length > 0 && <div className="stack">
      <strong>Observed signals</strong>
      <ul className="muted word-break">{summary.evidence.map((item, idx) => <li key={idx}>{item}</li>)}</ul>
    </div>}
    {summary.recommendations?.length > 0 && <div className="stack">
      <strong>Next steps</strong>
      <ul className="muted word-break">{summary.recommendations.map((item, idx) => <li key={idx}>{item}</li>)}</ul>
    </div>}
    {rows.length ? <div className="table-scroll"><table aria-label="Endpoint failure breakdown">
      <thead><tr>{['Endpoint', 'Requests', 'Failed', 'Error rate', 'Avg. latency', 'P95', 'First failure', 'Error codes', 'Health', 'What happened'].map(label => <th scope="col" key={label}>{label}</th>)}</tr></thead>
      <tbody>{rows.map((item, index) => <tr key={index}>
        <th scope="row">{item.name || item.path}<small>{item.method} {item.path}</small></th>
        <td>{metric(item.total)}</td><td>{metric(item.failed)}</td><td>{metric(item.error_pct, '%')}</td>
        <td>{metric(item.avg_ms, ' ms')}</td><td className={latencyCeiling > 0 && item.p95_ms > latencyCeiling ? 'metric-text-danger' : undefined}>{metric(item.p95_ms, ' ms')}</td>
        <td>{Number.isFinite(item.first_err_sec) ? metric(item.first_err_vus, ' VUs') + ' at ' + metric(item.first_err_sec, ' s') : '—'}</td>
        <td>{Object.entries(item.error_codes).map(([code, count]) => <div className="mono" key={code}>{code.replace(/^http_/, 'HTTP ')} · {metric(count)}</div>)}{Object.keys(item.error_codes).length === 0 && '—'}</td>
        <td>{item.health || 'Unavailable'}</td><td>{item.reason || '—'}</td>
      </tr>)}</tbody>
    </table></div> : <p className="muted">No endpoint breakdown was recorded.</p>}
  </section>;
}

export default function ReportDetail({ report }) {
  const latencyCeiling = Number(report.effective_p95_ceiling_ms);
  const p95Exceeded = isP95Exceeded(report);
  const p95Over = value => latencyCeiling > 0 && Number.isFinite(value) && value > latencyCeiling;
  const p95Cell = value => p95Over(value) ? <span className="metric-text-danger">{metric(value, ' ms')}</span> : metric(value, ' ms');
  const profile = [
    ['Target', report.target_url], ['Mode', TRAFFIC_MODES[report.mode] || report.mode],
    ['Peak / target VUs', metric(report.peak_vus) + ' / ' + metric(report.target_vus)],
    ['Elapsed / duration', metric(report.elapsed_sec, 's') + ' / ' + metric(report.duration_sec, 's')],
    ['Avg throughput', metric(report.avg_rps, ' RPS')],
    ['P95 ceiling', report.p95_warn_only ? `Note only (${metric(report.effective_p95_ceiling_ms, ' ms')})` : metric(report.effective_p95_ceiling_ms, ' ms')],
    ['Error limit', metric(report.effective_max_error_pct, '%')], ['RAM budget', metric(report.ram_limit_mb, ' MB')],
    ['Reported engine RAM', metric(report.ram_mb, ' MB')], ['Discarded stream', metric(report.bytes_discarded_mb, ' MB')],
    ['Request timeout', metric(report.request_timeout_sec, ' s')],
    ['Run type', report.use_journey === null ? 'Unavailable' : (report.use_journey ? 'API journey' : 'Single endpoint') + (report.browser_simulation ? ' · Browser-weight' : '')],
  ];
  const counts = [
    ['2xx OK', report.status_2xx], ['429 rate limited', report.status_429], ['5xx server error', report.status_5xx],
    ['Timeouts', report.timeout_count], ['Network errors', report.network_error_count],
    ['Other HTTP status', (report.status_3xx ?? 0) + Math.max(0, (report.status_4xx ?? 0) - (report.status_429 ?? 0)) + (report.status_other ?? 0)],
  ];
  return (
    <div className="section-stack">
      <RunHealthChart report={report} />
      <div className="metric-grid report-kpis">
        <div className="metric-card">
          <span>Recommended load</span>
          <strong>{metric(report.knee_vus, ' VUs')}</strong>
          <small>Capacity estimate</small>
          <small>Peak {metric(report.peak_vus, ' VUs')} · Target {metric(report.target_vus, ' VUs')}</small>
        </div>
        <div className="metric-card"><span>Peak throughput</span><strong>{metric(report.peak_rps, ' RPS')}</strong><small>{metric(report.total_requests)} requests · {metric(report.avg_rps, ' avg RPS')}</small></div>
        <div className={'metric-card' + (p95Exceeded ? ' metric-danger' : '')}><span>P95 latency</span><strong>{metric(report.p95_ms, ' ms')}</strong>{p95Exceeded && <small>{p95ExceededNote(report)}</small>}</div>
        <div className="metric-card"><span>Verdict</span><div><Verdict value={report.verdict} /></div><small>Error rate {metric(report.error_pct, '%')}</small></div>
      </div>
      <div className="console-grid">
        <section className="panel section-stack">
          <h2 className="divided">Execution profile and limits</h2>
          <dl className="form-grid">{profile.map(([label, value]) => <div key={label}><dt>{label}</dt><dd className="word-break mono">{value || 'Unavailable'}</dd></div>)}</dl>
        </section>
        <section className="panel section-stack start-stack">
          <h2 className="divided">Request and failure breakdown</h2>
          <div className="metric-grid report-breakdown">{counts.map(([label, value]) => <div className="metric-card" key={label}><span>{label}</span><strong>{metric(value)}</strong></div>)}</div>
        </section>
      </div>
      <PagedTable key={report.run_id + '-timeline'} label="Run timeline" rows={report.timeline_points}
        columns={['Elapsed', 'Virtual users', 'Throughput', 'P95 latency', 'Error rate']}
        cells={point => [metric(point.sec, ' s'), metric(point.active_vus, ' VUs'), metric(point.rps, ' RPS'), p95Cell(point.p95_ms), metric(point.error_pct, '%')]} />
      <JourneyStepMetrics rows={report.step_metrics} />
      <section className="panel section-stack">
        <div className="section-title divided"><h2>Capacity analysis</h2><span className="badge">Peak VUs · {metric(report.peak_vus)}</span></div>
        {report.capacity_reason && <p className="muted">{report.capacity_reason}</p>}
        <dl className="data-list">
          {report.optimal_point && <div><dt>Best observed point</dt><dd>{report.optimal_point}</dd></div>}
          {report.linear_range && <div><dt>Observed range</dt><dd>{report.linear_range}</dd></div>}
          {report.cliff_point && <div><dt>First threshold breach</dt><dd>{report.cliff_point}</dd></div>}
        </dl>
        {report.cdn_cache_warning && <p className="notice warning">{metric(report.cache_hit_pct, '%')} of requests hit an edge cache.</p>}
        <FailureDiagnosis report={report} />
      </section>
      <div className="console-grid">
        <section className="panel section-stack start-stack"><h2 className="divided">Latency percentile breakdown</h2><dl className="split-rows mono">{[['P50 (Median)', 'p50_ms'], ['P90', 'p90_ms'], ['P95', 'p95_ms'], ['P99', 'p99_ms'], ['Max recorded', 'max_ms']].map(([label, key]) => <div key={key}><dt>{label}</dt><dd className={key === 'p95_ms' && (p95Exceeded || p95Over(report.latency_breakdown[key])) ? 'metric-text-danger' : undefined}>{metric(report.latency_breakdown[key], ' ms')}</dd></div>)}</dl></section>
        <PagedTable key={report.run_id + '-stages'} label="Observed VU progression" rows={report.vu_progression || []}
          columns={['Sample span', 'VUs', 'Avg. sample RPS', 'Max sample P95', 'Max sample errors']}
          cells={point => [point.first_sec === point.last_sec ? metric(point.first_sec, ' s') : point.first_sec + '–' + point.last_sec + ' s', metric(point.active_vus), metric(point.mean_sample_rps), p95Cell(point.max_sample_p95_ms), metric(point.max_sample_error_pct, '%')]} />
      </div>
    </div>
  );
}
