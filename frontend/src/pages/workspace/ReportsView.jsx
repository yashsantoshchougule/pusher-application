import { useEffect, useState } from 'react';
import { Download } from 'lucide-react';
import { Feedback, Heading, useAction, Verdict } from '../../components/ConsoleUI.jsx';
import { formatMetric } from '../../lib/consoleState.js';
import { api, downloadReport } from '../../lib/operatorApi.js';
import ReportDetail from './ReportDetail.jsx';

function CompareTable({ diff }) {
  const signed = (value, unit) => (value > 0 ? '+' : '') + formatMetric(value, unit);
  return (
    <section className="panel section-stack">
      <div className="section-title divided"><h2>Before and after</h2><Verdict value={diff.overall_verdict} /></div>
      <p className="muted word-break">{diff.before.project_name || diff.before.run_id} → {diff.after.project_name || diff.after.run_id}</p>
      {diff.comparability_warnings?.length > 0 && <div className="notice warning"><ul>{diff.comparability_warnings.map(text => <li key={text}>{text}</li>)}</ul></div>}
      <div className="table-scroll"><table>
        <thead><tr><th scope="col">Metric</th><th scope="col">Before</th><th scope="col">After</th><th scope="col">Change</th></tr></thead>
        <tbody>{[['knee_vus', 'Recommended load', ' VUs'], ['peak_rps', 'Peak throughput', ' RPS'], ['p95_ms', 'p95 latency', ' ms'], ['error_pct', 'Error rate', '%']].map(([key, label, unit]) => (
          <tr key={key}><th scope="row">{label}</th><td>{formatMetric(diff.before[key], unit)}</td><td>{formatMetric(diff.after[key], unit)}</td>
            <td>{signed(diff.delta[key], key === 'error_pct' ? ' pp' : unit)}{Number.isFinite(diff.relative_change_pct?.[key]) && <small>{signed(diff.relative_change_pct[key], '%')}</small>}</td></tr>
        ))}</tbody>
      </table></div>
    </section>
  );
}

export default function ReportsView({ selectedRun, selectedDiff }) {
  const [report, setReport] = useState(null);
  const [runs, setRuns] = useState([]);
  const [runId, setRunId] = useState(selectedRun || '');
  const [tab, setTab] = useState(selectedDiff ? 'compare' : 'scorecard');
  const [baseline, setBaseline] = useState(selectedDiff?.before.run_id || '');
  const [candidate, setCandidate] = useState(selectedDiff?.after.run_id || '');
  const [comparison, setComparison] = useState(selectedDiff);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const action = useAction();
  useEffect(() => {
    const request = new AbortController();
    api('/api/history?limit=25', { signal: request.signal }).then(result => {
      if (request.signal.aborted) return;
      setRuns(result.runs);
      setRunId(current => current || result.runs[0]?.run_id || '');
    }).catch(error => { if (!request.signal.aborted) setError(error.message); });
    return () => request.abort();
  }, []);

  useEffect(() => {
    if (!runId) { setLoading(false); return; }
    const request = new AbortController();
    setLoading(true);
    setError('');
    setReport(null);
    (async () => {
      try {
        const next = await api(`/api/reports/${encodeURIComponent(runId)}`, { signal: request.signal });
        if (!request.signal.aborted) setReport(next);
      } catch (error) {
        if (!request.signal.aborted) setError(error.message);
      } finally {
        if (!request.signal.aborted) setLoading(false);
      }
    })();
    return () => request.abort();
  }, [runId]);

  function options(extra, placeholder) {
    return <><option value="" disabled>{placeholder}</option>{extra && !runs.some(run => run.run_id === extra) && <option value={extra}>{extra}</option>}{runs.map(run => <option key={run.run_id} value={run.run_id}>{run.project_name ? `${run.project_name} · ` : ''}{run.run_id}</option>)}</>;
  }

  return (
    <>
      <Heading title="Reports" description="Inspect capacity and compare runs against a baseline.">
        <a className="button" href="#history">← Test history</a><a className="button" href="#dashboard">← Dashboard</a>
      </Heading>
      <div className="actions divided" aria-label="Report views"><button type="button" className={tab === 'scorecard' ? 'primary' : ''} aria-pressed={tab === 'scorecard'} onClick={() => setTab('scorecard')}>Single-run capacity scorecard</button><button type="button" className={tab === 'compare' ? 'primary' : ''} aria-pressed={tab === 'compare'} onClick={() => setTab('compare')}>Before vs. after baseline comparison</button></div>
      <Feedback error={error || action.error} />
      {tab === 'scorecard' ? <>
        <div className="panel run-result report-controls">
          <label>Select run to inspect<select disabled={!runs.length && !runId} value={runId} onChange={event => setRunId(event.target.value)}>{options(runId, 'Select a recent run')}</select></label>
          <div className="actions"><button type="button" className="primary pdf-action" disabled={!report || action.busy} onClick={() => action.run(() => downloadReport(report.run_id, 'pdf'))}><Download size={16} />Download PDF report</button><button type="button" disabled={!report || action.busy} onClick={() => action.run(() => downloadReport(report.run_id, 'json'))}>Export JSON scorecard</button></div>
        </div>
        {loading ? <p role="status">Loading report…</p> : report ? <ReportDetail report={report} /> : !error && <section className="panel"><p>Finish a test run to see its report.</p></section>}
      </> : <>
        <form className="panel inline-form" onSubmit={event => {
          event.preventDefault();
          void action.run(async () => setComparison(await api('/api/reports/compare', { method: 'POST', body: { base_run_id: baseline, candidate_run_id: candidate } })));
        }}>
          <label>Baseline run<select value={baseline} onChange={event => { setBaseline(event.target.value); setComparison(null); }} required>{options(baseline, 'Select baseline')}</select></label>
          <label>Follow-up run<select value={candidate} onChange={event => { setCandidate(event.target.value); setComparison(null); }} required>{options(candidate, 'Select follow-up')}</select></label>
          <button className="primary" disabled={!baseline || !candidate || baseline === candidate || action.busy}>Compare runs</button>
        </form>
        {comparison && <CompareTable diff={comparison} />}
      </>}
    </>
  );
}
