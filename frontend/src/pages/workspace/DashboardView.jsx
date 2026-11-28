import { useEffect, useState } from 'react';
import { ArrowRight, Play, Square, Zap } from 'lucide-react';
import { Feedback, Heading, useAction, Verdict } from '../../components/ConsoleUI.jsx';
import ProjectHealthChart from '../../components/ProjectHealthChart.jsx';
import { clockLabel, formatMetric as metric, TRAFFIC_MODES } from '../../lib/consoleState.js';
import { api } from '../../lib/operatorApi.js';

export default function DashboardView({ target, traffic, journey, snapshot, points, start, stop, isRunning, openReport, guardSeconds, verified }) {
  const [project, setProject] = useState(null);
  const [last, setLast] = useState(null);
  const action = useAction();
  const stopAction = useAction();
  const name = project ?? (target.project_name || (target.sandbox_url ? 'Pusher Sandbox' : ''));
  const estimate = Math.ceil(traffic.capacity.base_engine_ram_mb + traffic.capacity.ram_per_vu_mb * traffic.virtual_users);
  const isSandbox = target.is_sandbox || (!target.target_url && Boolean(target.sandbox_url));
  const canSimulate = snapshot?.is_sandbox && snapshot.status === 'RUNNING';
  const elapsed = snapshot?.elapsed_sec || 0;
  const duration = snapshot?.duration_sec || traffic.duration_sec;
  const latencyCeiling = snapshot?.effective_p95_ceiling_ms ?? traffic.effective_p95_ceiling_ms;

  useEffect(() => {
    const request = new AbortController();
    api('/api/history?limit=1', { signal: request.signal })
      .then(result => { if (!request.signal.aborted) setLast(result.runs[0] || null); })
      .catch(() => {});
    return () => request.abort();
  }, [snapshot?.report_saved]);

  const counters = [
    ['Current VUs', metric(snapshot?.active_vus ?? 0), 'Target: ' + metric(snapshot?.target_vus || traffic.virtual_users)],
    ['Live RPS', metric(snapshot?.current_rps ?? 0), 'Requests per second'],
    ['P95 latency', metric(snapshot?.p95_ms ?? 0, ' ms'), 'Ceiling: ' + metric(latencyCeiling, ' ms')],
    ['Error rate', metric(snapshot?.error_pct ?? 0, '%'), 'All request errors'],
    ['Circuit breaker', <Verdict value={snapshot?.verdict === 'TRIPPED' || snapshot?.trip_reason?.startsWith('TRIPPED') ? 'TRIPPED' : 'ARMED'} />, 'Automatic safety stops'],
    ['Discarded stream', metric(snapshot?.bytes_discarded_mb ?? 0, ' MB'), '4 KB chunks'],
  ];

  return (
    <>
      <Heading title="Dashboard" description="Target readiness, run status, and live performance.">
        <span className="summary-pill">Est. RAM: {estimate} / {traffic.ram_limit_mb} MB · Worker limit: {metric(traffic.capacity.max_worker_vus)}</span>
      </Heading>
      <div className="console-grid">
        <section className="panel section-stack summary-card">
          <div className="section-title divided"><h2>Target status</h2><Verdict value={verified ? 'VERIFIED' : 'UNVERIFIED'} /></div>
          <dl className="status-rows mono">
            <div><dt>Active domain</dt><dd title={target.target_url || target.sandbox_url}>{target.target_url || target.sandbox_url || 'No target selected'}</dd></div>
            <div><dt>Guard ID</dt><dd title={target.guard_id || undefined}>{target.guard_id || 'None issued'}</dd></div>
            <div><dt>Destination check</dt><dd>{verified ? <Verdict value="PASSED" /> : target.sandbox_url ? 'Sandbox available' : 'Pending verification'}</dd></div>
          </dl>
          <div className="inset-panel timer-panel"><h3>Guard expires in</h3><strong>{guardSeconds ? clockLabel(guardSeconds) : '—'}</strong><small>{guardSeconds ? 'Time remaining in the current Guard window.' : 'Verify a target to start its Guard timer.'}</small></div>
          <div className="summary-footer"><a className="button" href="#target">Manage target in Verify Target <ArrowRight size={16} /></a></div>
        </section>
        <section className="panel section-stack summary-card">
          <div className="section-title divided"><h2>Capacity and next run</h2>{last && <Verdict value={last.verdict} />}</div>
          <div className="metric-grid capacity-grid">
            {[
              ['Recommended load', metric(last?.knee_vus, ' VUs'), last?.capacity_reason],
              ['Peak RPS', metric(last?.peak_rps, ' RPS'), last && 'Max throughput'],
              ['P95 latency', metric(last?.p95_ms, ' ms')],
            ].map(([label, value, help]) => <div className="metric-card" key={label}><span>{label}</span><strong>{last ? value : '—'}</strong>{help && <small>{help}</small>}</div>)}
          </div>
          {last && <div className="summary-pill run-result">
            <div className="actions"><Verdict value={last.verdict} /><button type="button" className="quiet word-break mono" onClick={() => openReport(last.run_id)} title="Open last run report">{last.run_id}</button></div>
            <span>{metric(last.error_pct, '%')} errors · {last.elapsed_sec}s elapsed</span>
          </div>}
          <div className="inset-panel stack">
            <div className="section-title divided"><h3>Staged traffic profile</h3><Verdict value="READY" /></div>
            <dl className="staged-profile">
              <div><dt>Mode</dt><dd>{TRAFFIC_MODES[traffic.mode]}</dd></div><div><dt>Concurrency</dt><dd>{metric(traffic.virtual_users, ' VUs')}</dd></div>
              <div><dt>Duration</dt><dd>{traffic.duration_sec}s</dd></div><div><dt>Estimated RAM</dt><dd>{estimate} MB</dd></div>
              <div><dt>P95 ceiling</dt><dd>{metric(traffic.effective_p95_ceiling_ms, ' ms')}</dd></div><div><dt>Error limit</dt><dd>{metric(traffic.effective_max_error_pct, '%')}</dd></div>
              <div><dt>Next run</dt><dd>{journey.use_journey ? journey.steps.length + ' journey steps' : 'Single endpoint'}</dd></div>
            </dl>
            {isSandbox && traffic.virtual_users > 50 && <p className="notice warning mono">Sandbox traffic and the load engine share this machine’s resources.</p>}
          </div>
          <div className="summary-footer actions"><a className="button" href="#traffic">Adjust traffic profile <ArrowRight size={16} /></a><a className="button primary" href="#reports">Reports</a></div>
        </section>
      </div>
      <section className="panel section-stack">
        <div className="section-title divided"><div className="console-heading-copy"><h2>Live telemetry</h2><p>Tracks run progress, response times, and automatic safety stops.</p></div><span className="summary-pill mono">Elapsed {clockLabel(elapsed, false)} / {clockLabel(duration, false)}</span></div>
        <div className="metric-grid live-grid">{counters.map(([label, value, help]) => <div className="metric-card" key={label}><span>{label}</span><strong>{value}</strong><small>{help}</small></div>)}</div>
        {snapshot?.cdn_cache_warning && <p className="notice warning" role="status">Most responses came from an edge cache.</p>}
        {snapshot?.status === 'COMPLETED' && <div className="notice run-result" role="status"><span>{snapshot.status_label} · {metric(snapshot.total_requests)} requests</span>{snapshot.report_saved && <button type="button" onClick={() => openReport(snapshot.run_id)}>View report</button>}</div>}
        <ProjectHealthChart points={points} projectName={snapshot?.project_name || target.project_name} latencyCeiling={latencyCeiling} embedded />
        <form className="run-bar" onSubmit={event => { event.preventDefault(); void action.run(() => start(name), 'Run started.'); }}>
          <label><span className="section-title">Project name{project === null && isSandbox && name === 'Pusher Sandbox' && <span className="badge">Auto</span>}</span><input value={name} maxLength={80} onChange={event => setProject(event.target.value)} disabled={isRunning} placeholder="Name this project" /></label>
          {isRunning ? <button type="button" className="danger" disabled={stopAction.busy || snapshot.status === 'STOPPING'} onClick={() => stopAction.run(stop, result => result)}><Square size={16} />{snapshot.status === 'STOPPING' ? 'Stopping…' : 'Emergency stop'}</button> : <button className="primary" disabled={!verified || action.busy}><Play size={16} />{action.busy ? 'Starting…' : 'Start load test now'}</button>}
          {(isSandbox || canSimulate) && <button type="button" disabled={!canSimulate || stopAction.busy} onClick={() => stopAction.run(() => api('/api/load/simulate-spike', { method: 'POST' }), 'Sandbox safety stop requested.')}><Zap size={16} />Simulate safety stop (sandbox)</button>}
        </form>
        <Feedback error={action.error || stopAction.error} message={stopAction.message || action.message} />
      </section>
    </>
  );
}
