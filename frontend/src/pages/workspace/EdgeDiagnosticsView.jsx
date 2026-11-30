import { useState } from 'react';
import { Feedback, Heading, useAction, Verdict } from '../../components/ConsoleUI.jsx';
import { clockLabel, edgeProbeUrl, formatMetric as metric } from '../../lib/consoleState.js';
import { api } from '../../lib/operatorApi.js';

export default function EdgeDiagnosticsView({ target, verified, guardSeconds }) {
  const [probe, setProbe] = useState(null);
  const [draft, setDraft] = useState(null);
  const action = useAction();
  const defaultPath = target.target_url ? new URL(target.target_url).pathname : '/';
  const path = draft && draft.guardId === target.guard_id ? draft.path : defaultPath;
  const result = verified && probe && probe.guardId === target.guard_id && probe.path === path ? probe.result : null;

  function runProbe(event) {
    event.preventDefault();
    if (!verified || action.busy) return;
    void action.run(async () => {
      setProbe(null);
      const response = await api('/api/target/waf-probe', {
        method: 'POST', body: { target_url: edgeProbeUrl(target.target_url, path), is_sandbox: target.is_sandbox },
      });
      setProbe({ guardId: target.guard_id, path, result: response });
    });
  }

  return <div className="diagnostic-summary section-stack">
    <Heading title="WAF setup guide" description="Inspect the verified target’s edge and review blocks or rate limits.">
      <a className="button" href="#dashboard">← Back to dashboard</a>
    </Heading>
    <section className="panel section-stack">
      <div className="section-title divided"><h2>HTTP reachability probe</h2><Verdict value={verified ? 'VERIFIED' : 'UNVERIFIED'} /></div>
      <p>Sends one HEAD request to the verified target. Check the target and edge logs for the source of any rejection.</p>
      <dl className="status-rows mono">
        <div><dt>Target endpoint</dt><dd className="word-break">{target.target_url || 'No target selected'}</dd></div>
        <div><dt>Active Guard</dt><dd className="word-break">{target.guard_id || 'None'}</dd></div>
        <div><dt>Guard remaining</dt><dd>{verified ? clockLabel(guardSeconds) : '—'}</dd></div>
      </dl>
      <form className="stack" onSubmit={runProbe}>
        <label>Endpoint path<input className="mono" value={path} maxLength={500} required disabled={!verified || action.busy}
          onChange={event => { setProbe(null); setDraft({ guardId: target.guard_id, path: event.target.value }); }} /></label>
        <div className="actions">
          <button className="primary" disabled={!verified || action.busy}>{action.busy ? 'Probing edge…' : 'Run probe'}</button>
          <a className="button" href="#target">Open Verify Target</a>
        </div>
      </form>
      <Feedback error={action.error} />
      {result && <div className="inset-panel section-stack" role="status">
        <h3>{result.simulated ? 'Sandbox simulation' : 'Probe result'}</h3>
        <dl className="status-rows mono">
          <div><dt>HTTP status</dt><dd>{result.status_code || 'No HTTP response'}</dd></div>
          <div><dt>Elapsed</dt><dd>{metric(result.latency_ms, ' ms')}</dd></div>
          <div><dt>Edge provider</dt><dd>{result.edge_hint || 'Unavailable'}</dd></div>
          <div><dt>Inspected endpoint</dt><dd className="word-break">{result.probe_endpoint}</dd></div>
        </dl>
        <p>{result.recommendation}</p>
      </div>}
    </section>
    <section className="panel stack">
      <h2 className="divided">Security and expiry</h2>
      <p>Keep the target’s usual firewall and rate limits in place. Review its event logs when a request is blocked. Use an approved testing environment and traffic budget for capacity checks.</p>
      <p>Guard verification expires after 48 hours. Tests stop if the active Guard expires or is revoked.</p>
    </section>
  </div>;
}
