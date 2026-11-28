import { useEffect, useState } from 'react';
import { Feedback, Heading, useAction, Verdict } from '../../components/ConsoleUI.jsx';
import { cloneTrafficFields, formatMetric, TRAFFIC_MODES } from '../../lib/consoleState.js';
import { api, downloadReport } from '../../lib/operatorApi.js';
import ReportDetail from './ReportDetail.jsx';

export default function HistoryView({ openReport, setTraffic, setTrafficDraft, setClonedTarget, navigate }) {
  const [q, setQ] = useState('');
  const [mode, setMode] = useState('');
  const [verdict, setVerdict] = useState('');
  const [page, setPage] = useState({ runs: [], next_cursor: null });
  const [selected, setSelected] = useState([]);
  const [expanded, setExpanded] = useState(null);
  const [archive, setArchive] = useState(false);
  const [version, setVersion] = useState(0);
  const [loading, setLoading] = useState(true);
  const [readError, setReadError] = useState('');
  const action = useAction();

  function history(cursor, signal) {
    const query = new URLSearchParams({ q, mode, verdict });
    if (cursor) query.set('cursor', cursor);
    return api(`/api/history?${query}`, { signal });
  }

  useEffect(() => {
    const request = new AbortController();
    setLoading(true);
    setPage({ runs: [], next_cursor: null });
    setReadError('');
    const timer = setTimeout(async () => {
      try {
        const result = await history(null, request.signal);
        if (!request.signal.aborted) setPage(result);
      } catch (error) {
        if (!request.signal.aborted) setReadError(error.message);
      } finally {
        if (!request.signal.aborted) setLoading(false);
      }
    }, q ? 330 : 0);
    return () => { clearTimeout(timer); request.abort(); };
  }, [q, mode, verdict, version]);

  function toggle(runId) {
    setSelected(current => current.includes(runId)
      ? current.filter(id => id !== runId)
      : current.length < 2 ? [...current, runId] : current);
  }

  function compare() {
    return action.run(async () => {
      const diff = await api('/api/reports/compare', {
        method: 'POST', body: { base_run_id: selected[0], candidate_run_id: selected[1] },
      });
      openReport(diff.after.run_id, diff);
    });
  }

  function showDetails(id) {
    if (expanded?.run_id === id) setExpanded(null);
    else action.run(async () => setExpanded(await api(`/api/reports/${encodeURIComponent(id)}`)));
  }

  return (
    <>
      <Heading title="Test history" description="Review completed, stopped, and circuit-breaker runs."><a className="button" href="#dashboard">← Back to dashboard</a></Heading>
      {archive && <div className="notice warning section-stack"><p>Archive all runs owned by this account?</p><div className="actions">
        <button type="button" onClick={() => setArchive(false)}>Cancel</button>
        <button type="button" className="danger" disabled={action.busy} onClick={() => action.run(async () => {
          await api('/api/history', { method: 'DELETE' });
          setExpanded(null);
          setSelected([]);
          setArchive(false);
          setVersion(current => current + 1);
        }, 'History archived.')}>Archive all runs</button>
      </div></div>}
      <div className="panel section-stack">
        <div className="form-grid history-filters">
          <label>Search<input value={q} onChange={event => setQ(event.target.value)} maxLength={120} placeholder="Project, target, or run ID" /></label>
          <div className="actions history-modes" role="group" aria-label="Traffic mode">
            {['', 'step_ramp', 'capacity_rush', 'steady_crowd'].map(id => <button key={id} type="button" className={mode === id ? 'primary' : ''} aria-pressed={mode === id} onClick={() => setMode(id)}>{TRAFFIC_MODES[id] || 'All'}</button>)}
            <select aria-label="Other traffic modes" value={['spike_test', 'stress_ladder', 'soak_run'].includes(mode) ? mode : ''} onChange={event => setMode(event.target.value)}>
              <option value="" disabled>Other modes</option>{['spike_test', 'stress_ladder', 'soak_run'].map(id => <option key={id} value={id}>{TRAFFIC_MODES[id]}</option>)}
            </select>
          </div>
          <label>Verdict<select value={verdict} onChange={event => setVerdict(event.target.value)}><option value="">All verdicts</option><option value="PASSED">Passed</option><option value="TRIPPED">Circuit breaker</option><option value="STOPPED">Stopped</option></select></label>
        </div>
        <div className="run-result divided-top">
          <span><strong>Compare staged</strong> · {selected.length} / 2 selected</span>
          <div className="actions"><button type="button" disabled={selected.length !== 2 || action.busy} onClick={compare}>Compare in Reports →</button><button type="button" disabled={!selected.length} onClick={() => setSelected([])}>Clear selection</button><button type="button" disabled={!page.runs.length || action.busy} onClick={() => setArchive(!archive)}>Archive history</button></div>
        </div>
        <Feedback error={readError || action.error} message={action.message} />
      </div>
      <section className="panel section-stack history-results">
        {loading && <p role="status">Loading history…</p>}
        {!loading && !readError && !page.runs.length && <p>There are no runs matching these filters.</p>}
        {page.runs.length > 0 && (
          <>
            {selected.length === 1 && <p className="muted">Baseline selected. Choose a follow-up run.</p>}
            <div className="table-scroll"><table>
              <thead><tr>{['Compare', 'Run ID', 'Timestamp', 'Target', 'Mode', 'VUs peak / target', 'Elapsed / duration', 'Requests', 'Peak RPS', 'P95', 'Errors', 'Knee', 'Verdict', 'Actions'].map(label => <th key={label} scope="col">{label}</th>)}</tr></thead>
              <tbody>{page.runs.map(run => (
                <tr key={run.run_id}>
                  <td><input type="checkbox" aria-label={`Compare run ${run.run_id}`} checked={selected.includes(run.run_id)} disabled={selected.length === 2 && !selected.includes(run.run_id)} onChange={() => toggle(run.run_id)} /></td>
                  <th scope="row"><button type="button" className="quiet history-id" title={run.run_id} onClick={() => openReport(run.run_id)}>{run.run_id}</button>{run.project_name && <small>{run.project_name}</small>}</th>
                  <td>{run.created_at ? new Date(run.created_at).toLocaleString() : '—'}</td>
                  <td><span className="history-target mono" title={run.target_url}>{run.target_url || '—'}</span></td>
                  <td>{TRAFFIC_MODES[run.mode] || run.mode}</td>
                  <td>{formatMetric(run.peak_vus)} / {formatMetric(run.target_vus)}</td>
                  <td>{formatMetric(run.elapsed_sec, 's')} / {formatMetric(run.duration_sec, 's')}</td>
                  <td>{formatMetric(run.total_requests)}</td><td>{formatMetric(run.peak_rps)}</td>
                  <td>{formatMetric(run.p95_ms, ' ms')}</td><td>{formatMetric(run.error_pct, '%')}</td><td>{formatMetric(run.knee_vus)}</td>
                  <td><Verdict value={run.verdict} /></td>
                  <td><div className="actions table-actions">
                    <button type="button" disabled={action.busy} aria-expanded={expanded?.run_id === run.run_id} onClick={() => showDetails(run.run_id)}>{expanded?.run_id === run.run_id ? 'Hide graph' : 'Graph'}</button>
                    <button type="button" onClick={() => openReport(run.run_id)}>Report</button>
                    <button type="button" className="primary pdf-action" disabled={action.busy} onClick={() => action.run(() => downloadReport(run.run_id, 'pdf'))}>PDF</button>
                    <button type="button" disabled={action.busy} onClick={() => action.run(async () => {
                      const [saved, staged] = await Promise.all([
                        api(`/api/reports/${encodeURIComponent(run.run_id)}/clone`),
                        api('/api/traffic/config'),
                      ]);
                      setTraffic(staged);
                      setTrafficDraft(cloneTrafficFields(staged, saved.traffic));
                      setClonedTarget(saved.target_url);
                      navigate('traffic');
                    })}>Clone</button>
                  </div></td>
                </tr>
              ))}</tbody>
            </table></div>
          </>
        )}
        {page.next_cursor && <div className="actions"><button type="button" disabled={action.busy} onClick={() => action.run(async () => {
          const cursor = page.next_cursor;
          const next = await history(cursor);
          setPage(current => current.next_cursor === cursor ? { runs: [...current.runs, ...next.runs], next_cursor: next.next_cursor } : current);
        })}>Load more runs</button></div>}
      </section>
      {expanded && <section aria-label="Run details" className="section-stack"><div className="actions"><button type="button" onClick={() => openReport(expanded.run_id)}>Open full report</button></div><ReportDetail report={expanded} /></section>}
    </>
  );
}
