import { useEffect, useState } from 'react';
import { ArrowRight, Play, Square, Zap } from 'lucide-react';
import { Feedback, Heading, useAction, Verdict } from '../../components/ConsoleUI.jsx';
import ProjectHealthChart from '../../components/ProjectHealthChart.jsx';
import JourneyStepMetrics from '../../components/JourneyStepMetrics.jsx';
import { clockLabel, dashboardRunOutcome, formatMetric as metric, isLocalPcRuntime, isP95Exceeded, p95ExceededNote, ramBudgetLimit, TRAFFIC_MODES } from '../../lib/consoleState.js';
import { api } from '../../lib/operatorApi.js';

export default function DashboardView({ target, traffic, journey, snapshot, latestObservedRun, points, start, stop, isRunning, openReport, guardSeconds, verified, engineAvailable = true }) {
  const [project, setProject] = useState(null);
  const [last, setLast] = useState(null);
  const [passing, setPassing] = useState(null);
  const [dismissedRun, setDismissedRun] = useState(null);
  const [historyState, setHistoryState] = useState('loading');
  const action = useAction();
  const stopAction = useAction();
  const name = project ?? (target.project_name || (target.sandbox_url ? 'Pusher Sandbox' : ''));
  const perVuMb = traffic.browser_simulation ? (traffic.capacity.browser_ram_per_vu_mb ?? traffic.capacity.ram_per_vu_mb) : traffic.capacity.ram_per_vu_mb;
  const estimate = Math.ceil(traffic.capacity.base_engine_ram_mb + perVuMb * traffic.virtual_users);
  const localPc = isLocalPcRuntime(null, traffic.capacity);
  const ramMax = ramBudgetLimit(traffic.capacity);
  const pcAvailableMb = traffic.capacity.psutil_available_ram_mb ?? traffic.capacity.max_safe_ram_mb;
  const isSandbox = target.is_sandbox || (!target.target_url && Boolean(target.sandbox_url));
  const canSimulate = snapshot?.is_sandbox && snapshot.status === 'RUNNING';
  const elapsed = snapshot?.elapsed_sec || 0;
  const duration = snapshot?.duration_sec || traffic.duration_sec;
  const latencyCeiling = snapshot?.effective_p95_ceiling_ms ?? traffic.effective_p95_ceiling_ms;

  useEffect(() => {
    const request = new AbortController();
    api('/api/dashboard/scorecard', { signal: request.signal })
      .then(result => {
        if (request.signal.aborted) return;
        setLast(result.latest);
        setPassing(result.scorecard);
        setHistoryState('ready');
      })
      .catch(() => { if (!request.signal.aborted) setHistoryState('error'); });
    return () => request.abort();
  }, [snapshot?.run_id, snapshot?.report_saved]);

  const scorecard = passing ?? last;
  const outcome = isRunning ? null : dashboardRunOutcome(latestObservedRun, last);
  const showOutcome = outcome && outcome.run_id !== dismissedRun;
  const unsuccessful = outcome?.verdict !== 'PASSED';
  const outcomeSaved = outcome && (outcome.report_saved || last?.run_id === outcome.run_id);
  const otherResponses = (snapshot?.status_3xx ?? 0) + Math.max(0, (snapshot?.status_4xx ?? 0) - (snapshot?.status_429 ?? 0))
    + (snapshot?.status_other ?? 0) + (snapshot?.network_error_count ?? 0);
  const p95OverCeiling = Boolean(snapshot?.total_requests > 0 && isP95Exceeded(snapshot, latencyCeiling));
  const p95WarnMode = snapshot?.p95_warn_only ?? traffic.p95_warn_only;
  const p95Help = p95WarnMode
    ? (p95OverCeiling ? p95ExceededNote({ ...snapshot, p95_warn_only: true }, latencyCeiling) : `Note only · SLA ${metric(latencyCeiling, ' ms')}`)
    : (isRunning && snapshot?.p95_breach_sec > 0
      ? `Above ${metric(latencyCeiling, ' ms')} (${snapshot.p95_breach_sec.toFixed(1)}s / ${metric(snapshot.p95_sustained_sec ?? 3, 's')})`
      : 'Ceiling: ' + metric(latencyCeiling, ' ms'));
  const counters = [
    ['Current VUs', metric(snapshot?.active_vus ?? 0), 'Target: ' + metric(snapshot?.target_vus || traffic.virtual_users)],
    ['Live RPS', metric(snapshot?.current_rps ?? 0), 'Requests per second'],
    ['P95 latency', metric(snapshot?.p95_ms ?? 0, ' ms'), p95Help, p95OverCeiling],
    ['Error rate', metric(snapshot?.error_pct ?? 0, '%'), 'All request errors'],
    ['Circuit breaker', <Verdict value={snapshot?.verdict === 'TRIPPED' || snapshot?.trip_reason?.startsWith('TRIPPED') ? 'TRIPPED' : 'ARMED'} />, 'Automatic safety stops'],
    ['Discarded stream', metric(snapshot?.bytes_discarded_mb ?? 0, ' MB'), '4 KB chunks'],
  ];

  return (
    <>
      <Heading title="Dashboard" description="Target readiness, run status, and live performance.">
        <span className="summary-pill">{!engineAvailable
          ? 'Local engine unavailable · Tests stay on This PC'
          : `${localPc ? 'This PC · ' : ''}${isRunning && snapshot.ram_measurement === 'worker_rss' ? 'Worker RSS' : 'Est. Test RAM'}: ${metric(isRunning ? snapshot.ram_mb ?? estimate : estimate)} / ${traffic.ram_limit_mb} MB budget · Worker limit: ${metric(traffic.capacity.max_worker_vus)}`}</span>
      </Heading>
      <div className="console-grid">
        <section className="panel section-stack summary-card">
          <div className="section-title divided"><h2>Target status</h2><Verdict value={verified ? 'VERIFIED' : 'UNVERIFIED'} /></div>
          {verified ? <dl className="status-rows mono">
            <div><dt>Active domain</dt><dd title={target.target_url}>{target.target_url}</dd></div>
            <div><dt>Guard ID</dt><dd title={target.guard_id || undefined}>{target.guard_id || 'None issued'}</dd></div>
            <div><dt>Destination check</dt><dd><Verdict value="PASSED" /></dd></div>
          </dl> : <div className="dashboard-empty"><strong>No verified target</strong><p>Choose a target in Verify Target to get started.</p></div>}
          <div className="inset-panel timer-panel"><h3>Guard expires in</h3><strong>{guardSeconds ? clockLabel(guardSeconds) : '—'}</strong><small>{guardSeconds ? 'Time remaining in the current Guard window.' : 'Verify a target to start its Guard timer.'}</small></div>
          <div className="summary-footer"><a className="button" href="#target">Manage target in Verify Target <ArrowRight size={16} /></a></div>
        </section>
        <section className="panel section-stack summary-card">
          <div className="section-title divided"><h2>Capacity and next run</h2><Verdict value={scorecard?.verdict || 'ARMED'} /></div>
          {scorecard ? <div className="metric-grid capacity-grid">
            {[
              ['Recommended load', metric(scorecard.knee_vus, ' VUs'), scorecard.capacity_reason],
              ['Peak RPS', metric(scorecard.peak_rps, ' RPS'), 'Max throughput'],
              ['P95 latency', metric(scorecard.p95_ms, ' ms'), isP95Exceeded(scorecard) ? p95ExceededNote(scorecard) : undefined, isP95Exceeded(scorecard)],
            ].map(([label, value, help, danger]) => <div className={'metric-card' + (danger ? ' metric-danger' : '')} key={label}><span>{label}</span><strong>{value}</strong>{help && <small>{help}</small>}</div>)}
          </div> : <div className="dashboard-empty" role="status">
            <strong>{historyState === 'loading' ? 'Loading run history…' : historyState === 'error' ? 'Run history unavailable' : 'No completed runs'}</strong>
            {historyState === 'ready' && <p>Run a load test to generate a scorecard.</p>}
          </div>}
          {passing && passing.run_id !== last?.run_id && <p className="muted">Latest passing scorecard · <button type="button" className="quiet" onClick={() => openReport(passing.run_id)}>{passing.run_id}</button></p>}
          {last && <div className="summary-pill run-result">
            <div className="actions"><Verdict value={last.verdict} /><button type="button" className="quiet word-break mono" onClick={() => openReport(last.run_id)} title="Open last run report">{last.run_id}</button></div>
            <span>{metric(last.error_pct, '%')} errors · {last.elapsed_sec}s elapsed</span>
          </div>}
          <div className="inset-panel stack">
            <div className="section-title divided"><h3>Staged traffic profile</h3><Verdict value="READY" /></div>
            <dl className="staged-profile">
              {localPc && <div><dt>Execution</dt><dd>This PC</dd></div>}
              <div><dt>Mode</dt><dd>{TRAFFIC_MODES[traffic.mode]}</dd></div><div><dt>Concurrency</dt><dd>{metric(traffic.virtual_users, ' VUs')}</dd></div>
              <div><dt>Duration</dt><dd>{traffic.duration_sec}s</dd></div><div><dt>Safe test budget</dt><dd>{estimate} / {traffic.ram_limit_mb} MB</dd></div>
              {localPc && <div><dt>PC RAM available</dt><dd>{engineAvailable ? `${metric(pcAvailableMb, ' MB')} · Budget max ${metric(ramMax, ' MB')}` : 'Unavailable'}</dd></div>}
              <div><dt>P95 ceiling</dt><dd>{traffic.p95_warn_only ? `Note only (${metric(traffic.effective_p95_ceiling_ms, ' ms')})` : metric(traffic.effective_p95_ceiling_ms, ' ms')}</dd></div><div><dt>Error limit</dt><dd>{metric(traffic.effective_max_error_pct, '%')}</dd></div>
              <div><dt>Next run</dt><dd>{(journey.use_journey ? journey.steps.length + ' journey steps' : 'Single endpoint') + (traffic.browser_simulation ? ' · Browser-weight' : '')}</dd></div>
            </dl>
            {isSandbox && traffic.virtual_users > 50 && <p className="notice warning mono">Sandbox traffic and the load engine share this machine’s resources.</p>}
          </div>
          <div className="summary-footer actions"><a className="button" href="#traffic">Adjust traffic profile <ArrowRight size={16} /></a><a className="button primary" href="#reports">Reports</a></div>
        </section>
      </div>
      <section className="panel section-stack">
        <div className="section-title divided"><div className="console-heading-copy"><h2>Live telemetry</h2><p>Tracks run progress, response times, and automatic safety stops.</p></div><span className="summary-pill mono">Elapsed {clockLabel(elapsed, false)} / {clockLabel(duration, false)}</span></div>
        <div className="metric-grid live-grid">{counters.map(([label, value, help, danger]) => <div className={'metric-card' + (danger ? ' metric-danger' : '')} key={label}><span>{label}</span><strong>{value}</strong><small>{help}</small></div>)}</div>
        {snapshot?.total_requests > 0 && <p className="muted mono">Requests {metric(snapshot.total_requests)} · 2xx {metric(snapshot.status_2xx)} · 429 {metric(snapshot.status_429)} · 5xx {metric(snapshot.status_5xx)} · Timeouts {metric(snapshot.timeout_count)} · Network / other {metric(otherResponses)}</p>}
        {snapshot?.cdn_cache_warning && <p className="notice warning" role="status">{metric(snapshot.cache_hit_pct, '%')} of requests hit an edge cache.</p>}
        {showOutcome && <div className={'notice run-result' + (unsuccessful ? ' warning' : '')} role="status">
            <span>{outcome.trip_reason || outcome.status_label} · {metric(outcome.total_requests)} requests</span>
            <div className="actions">
              {outcomeSaved ? <button type="button" onClick={() => openReport(outcome.run_id)}>View report</button> : <span>{outcome.report_save_failed ? 'Report could not be saved' : 'Saving report…'}</span>}
              {unsuccessful && <button type="button" onClick={() => setDismissedRun(outcome.run_id)}>Dismiss</button>}
            </div>
          </div>}
        <ProjectHealthChart points={points} projectName={snapshot?.project_name || target.project_name} latencyCeiling={latencyCeiling} failure={snapshot?.first_failure_second} embedded />
        <JourneyStepMetrics rows={snapshot?.step_metrics} />
        <form className="run-bar" onSubmit={event => { event.preventDefault(); void action.run(() => start(name), 'Run started.'); }}>
          <label><span className="section-title">Project name{project === null && isSandbox && name === 'Pusher Sandbox' && <span className="badge">Auto</span>}</span><input value={name} maxLength={80} onChange={event => setProject(event.target.value)} disabled={isRunning} placeholder="Name this project" /></label>
          {isRunning ? <button type="button" className="danger" disabled={stopAction.busy || snapshot.status === 'STOPPING' || !engineAvailable} onClick={() => stopAction.run(stop, result => result)}><Square size={16} />{snapshot.status === 'STOPPING' ? 'Stopping…' : 'Emergency stop'}</button> : <button className="primary" disabled={!verified || action.busy || !engineAvailable}><Play size={16} />{action.busy ? 'Starting…' : 'Start load test now'}</button>}
          {(isSandbox || canSimulate) && <button type="button" disabled={!canSimulate || stopAction.busy || !engineAvailable} onClick={() => stopAction.run(() => api('/api/load/simulate-spike', { method: 'POST' }), 'Sandbox safety stop requested.')}><Zap size={16} />Simulate safety stop (sandbox)</button>}
        </form>
        {!engineAvailable && <p className="notice warning" role="status">Local RampPilot engine is unavailable. Launch the local service to run tests on this PC (no hosted fallback).</p>}
        <Feedback error={action.error || stopAction.error} message={stopAction.message || action.message} />
      </section>
    </>
  );
}
