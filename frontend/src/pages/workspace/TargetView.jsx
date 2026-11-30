import { useEffect, useRef, useState } from 'react';
import { AlertOctagon, AlertTriangle, Check, CheckCircle2, Clock, Copy, Download, Flame, Laptop, Save, ShieldCheck } from 'lucide-react';
import { Feedback, Heading, useAction } from '../../components/ConsoleUI.jsx';
import { api, copyText, downloadBlob, getDeviceId, saveBlobAs } from '../../lib/operatorApi.js';
import { clockLabel, GUARD_IMPORT_SNIPPET, targetDraftForStatus } from '../../lib/consoleState.js';
import './TargetView.css';

const REVOCATION_LABELS = {
  EXPIRED_48H: 'Security expiration — 48-hour window expired',
  MANUAL_USER_KILL: 'Revocation notice — manually revoked',
  DEVICE_MISMATCH_VIOLATION: 'Security tripwire — device binding failed',
  SUPERSEDED: 'Revocation notice — replaced by a newer Guard',
};

const EMPTY_CHECK = { status: 'EMPTY', message: 'Enter a target website or API endpoint to check DNS and destination policy.' };
const PENDING_CHECK = { status: 'CHECKING', message: 'Checking URL and DNS…' };

function TargetDnsStatus({ result, retry }) {
  const failed = result.ready === false || result.retry;
  const style = result.ready ? 'passed' : failed ? 'failed' : 'pending';
  const Icon = result.ready ? CheckCircle2 : failed ? AlertTriangle : Clock;
  return (
    <div className={'target-dns mono ' + style} role="status">
      <span className="target-icon-label"><Icon size={15} aria-hidden="true" />{result.message}</span>
      <div className="actions">
        {result.retry && <button type="button" className="quiet" onClick={retry}>Retry check</button>}
        <span className="target-tag filled">{result.ready ? 'PASSED' : result.status}</span>
      </div>
    </div>
  );
}

export default function TargetView({ target, setTarget, targetDraft, setTargetDraft, sandbox, setSandbox, refreshTarget, guardSeconds, verified }) {
  const [guardFile, setGuardFile] = useState(null);
  const [project, setProject] = useState(null);
  const [metadata, setMetadata] = useState(null);
  const [checkedTarget, setCheckedTarget] = useState(null);
  const [retryCount, setRetryCount] = useState(0);
  const [confirmRevoke, setConfirmRevoke] = useState(false);
  const [copied, setCopied] = useState('');
  const externalDraft = useRef('');
  const action = useAction();
  const nameAction = useAction();

  const targetUrl = targetDraft.trim();
  const payload = { target_url: targetUrl, is_sandbox: sandbox };
  const matchesActive = Boolean(target.target_url && sandbox === target.is_sandbox
    && targetDraftForStatus(targetUrl, target) === targetUrl);
  const verifiedDraft = verified && matchesActive;
  const builtInSandbox = Boolean(target.sandbox_url && targetUrl === target.sandbox_url);
  const currentCheck = checkedTarget?.url === targetUrl && checkedTarget.sandbox === sandbox ? checkedTarget.result : null;
  const detected = metadata?.url === targetUrl && !sandbox ? metadata.name : currentCheck?.detected_project_name;
  const detectedName = detected || (builtInSandbox ? 'Pusher Sandbox' : '');
  const projectName = project ?? (target.project_name || detectedName);
  const autoDetected = project === null && Boolean(detectedName) && projectName === detectedName;
  const deviceId = getDeviceId();
  const remaining = target.daily_generations_remaining;
  const quotaDepleted = remaining === 0;
  const canGenerate = currentCheck?.ready && !quotaDepleted && !action.busy;
  const sandboxBlocked = sandbox && Boolean(target.guard_id && !target.is_sandbox);
  const canVerify = currentCheck?.ready && !action.busy && (sandbox
    ? !sandboxBlocked
    : Boolean(target.guard_id && !target.is_sandbox && !target.needs_guard_replacement));
  const installLabel = quotaDepleted ? 'Daily Guard quota reached'
    : currentCheck?.ready ? 'Download pusher_guard.py'
    : targetUrl && !currentCheck ? 'Checking target DNS…' : 'Enter a URL with valid DNS to unlock';

  useEffect(() => {
    if (!targetUrl) return;
    const request = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const result = await api('/api/target/validate-url', {
          method: 'POST', signal: request.signal,
          body: { target_url: targetUrl, is_sandbox: sandbox, include_metadata: false },
        });
        if (!request.signal.aborted) setCheckedTarget({ url: targetUrl, sandbox, result });
      } catch (error) {
        if (!request.signal.aborted) setCheckedTarget({
          url: targetUrl, sandbox,
          result: { status: 'CHECK UNAVAILABLE', message: error.message || 'The DNS check could not finish.', retry: true },
        });
      }
    }, 600);
    return () => { clearTimeout(timer); request.abort(); };
  }, [targetUrl, sandbox, retryCount]);

  function toggleSandbox(event) {
    const enabled = event.target.checked;
    setCheckedTarget(null);
    if (enabled) externalDraft.current = targetDraft;
    setSandbox(enabled);
    setTargetDraft(enabled ? target.sandbox_url : externalDraft.current);
  }

  function saveProjectName() {
    if (project === null || nameAction.busy) return;
    const value = project.trim();
    if (value === (target.project_name || '')) return;
    void nameAction.run(async () => {
      const saved = await api('/api/target/project-name', { method: 'PUT', body: { project_name: value } });
      setTarget(current => ({ ...current, project_name: saved.project_name }));
      setProject(current => current === project ? saved.project_name : current);
    }, 'Project name saved.');
  }

  const showSetupHelp = Boolean(target.guard_id && !target.is_sandbox);

  useEffect(() => {
    if (!copied) return undefined;
    const timer = setTimeout(() => setCopied(''), 2000);
    return () => clearTimeout(timer);
  }, [copied]);

  function downloadGuard(file) {
    downloadBlob(new Blob([file.content], { type: 'text/plain' }), 'pusher_guard.py');
  }

  function replaceGuard(file) {
    return action.run(
      () => saveBlobAs(new Blob([file.content], { type: 'text/plain' }), 'pusher_guard.py'),
      result => result === 'picked' ? 'Saved pusher_guard.py cleanly.' : result === 'downloaded' ? 'Downloaded pusher_guard.py.' : '',
    );
  }

  function copyGuardValue(value, kind, successLabel) {
    return action.run(async () => {
      await copyText(value);
      setCopied(kind);
    }, successLabel);
  }

  function generate() {
    return action.run(async () => {
      const file = await api('/api/target/generate-guard', { method: 'POST', body: payload });
      const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(file.content));
      const checksum = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('');
      await refreshTarget();
      if (checksum !== file.checksum_sha256) throw new Error('The Guard checksum did not match. Revoke this Guard and retry.');
      setGuardFile(file);
      downloadGuard(file);
    }, 'Guard created and downloaded.');
  }

  function verify() {
    return action.run(async () => {
      try {
        await api('/api/target/verify', { method: 'POST', body: { ...payload, guard_id: sandbox ? null : target.guard_id } });
      } catch (error) {
        await refreshTarget().catch(() => {});
        throw error;
      }
      const status = await refreshTarget({ hydrate: true });
      if (!sandbox && !project && !status.project_name) {
        const detected = await api('/api/target/detect-name', {
          method: 'POST', body: { target_url: status.target_url, is_sandbox: false },
        }).catch(() => null);
        if (detected?.project_name) setMetadata({ url: status.target_url, name: detected.project_name });
      }
    }, 'Target verified.');
  }

  function kill() {
    return action.run(async () => {
      try { await api('/api/target/kill', { method: 'POST' }); }
      finally {
        setGuardFile(null);
        setConfirmRevoke(false);
        await refreshTarget();
      }
    }, 'Guard revoked.');
  }

  return (
    <div className="target-page">
      <Heading title="Verify target" description="Verify target ownership with pusher_guard.py before starting a test.">
        <a className="button" href="#dashboard">← Back to dashboard</a>
      </Heading>
      <div className="panel target-ribbon">
        <div className="actions">
          <div className="target-quota">
            <strong className="target-icon-label"><Clock size={15} aria-hidden="true" />Daily Guard quota</strong>
            <span className={'target-tag filled ' + (quotaDepleted ? 'failed' : 'passed')}>{remaining} / {target.daily_generations_max} remaining (24h limit)</span>
          </div>
          <span className="target-device mono"><Laptop size={14} aria-hidden="true" /><strong>Device lock</strong><span className="word-break">{deviceId}</span></span>
        </div>
        <div className="target-registry mono"><span className="target-icon-label"><Flame size={14} aria-hidden="true" />Burn registry</span><span className="target-tag">{target.revoked_count} issued IDs burned</span></div>
      </div>
      {!verified && target.last_burn_reason && (
        <div className="notice error target-revocation" role="status">
          <strong className="target-icon-label"><AlertOctagon size={16} aria-hidden="true" />{REVOCATION_LABELS[target.last_burn_reason] || 'Guard permanently revoked'}</strong>
          <p>{target.last_revoked_guard_id ? <>Guard ID <code>{target.last_revoked_guard_id}</code></> : 'The previous Guard'} has been permanently revoked. Its 48-hour session timer is stopped at <strong>00:00:00</strong>. The revoked ID stays in the burn registry and cannot be reused.</p>
        </div>
      )}
      {quotaDepleted && !sandbox && <p className="notice warning" role="status">The rolling 24-hour Guard generation limit has been reached.</p>}
      <div className="console-grid target-grid">
        <section className="panel target-wizard">
          <div className="section-title divided">
            <h2>{sandbox ? 'Local sandbox' : 'Domain ownership verification'}</h2>
            <span className={'target-tag target-verification-state ' + (verifiedDraft ? 'passed' : 'failed')}>Status: {verifiedDraft ? 'verified' : 'unverified'}</span>
          </div>
          <label className="target-field">Target root URL:
            <input type="url" className="mono" value={targetDraft} onChange={event => {
              setTargetDraft(event.target.value);
              if (event.target.value.trim() !== targetUrl) setCheckedTarget(null);
            }} disabled={action.busy} maxLength={2048} placeholder="https://api.your-app.example/health" spellCheck={false} />
          </label>
          <form onSubmit={event => { event.preventDefault(); saveProjectName(); }}>
            <label className="target-field">
              <span className="section-title">Project name:{projectName && <span className={'target-tag ' + (autoDetected ? 'passed' : '')}>{autoDetected ? 'Auto-detected' : 'Custom'}</span>}</span>
              <input className="mono" value={projectName} maxLength={80} onChange={event => setProject(event.target.value)}
                onBlur={saveProjectName} disabled={nameAction.busy} placeholder="Name your project" />
            </label>
          </form>
          <TargetDnsStatus result={currentCheck || (targetUrl ? PENDING_CHECK : EMPTY_CHECK)} retry={() => {
            setCheckedTarget(null);
            setRetryCount(count => count + 1);
          }} />
          {matchesActive && target.requires_target_query && <p className="muted">Enter the target query to run a single-endpoint test.</p>}
          {target.sandbox_url && (
            <label className="target-sandbox-toggle">
              Sandbox simulation target
              <input type="checkbox" checked={sandbox} disabled={action.busy} onChange={toggleSandbox} />
            </label>
          )}
          {!sandbox && (
            <section className="target-step">
              <div className="section-title">
                <h3>2. Install ownership Guard</h3>
                <span className="target-tag word-break">Active ID: {target.guard_id || 'None'}</span>
              </div>
              <p>One Guard file is allowed at a time. Revoke the active ID before downloading a replacement <code>pusher_guard.py</code>.</p>
              {target.checksum_sha256 && <p className="mono word-break">File SHA-256 · {target.checksum_sha256}</p>}
              {target.needs_guard_replacement && <p className="notice warning">Revoke this older Guard and download a replacement.</p>}
              {guardFile && guardFile.guard_id === target.guard_id ? (
                <div className="actions target-guard-actions">
                  <button type="button" className="target-download" onClick={() => downloadGuard(guardFile)}><Download size={15} aria-hidden="true" />Download Guard again</button>
                  <button type="button" className="target-guard-secondary" disabled={action.busy} onClick={() => replaceGuard(guardFile)}><Save size={15} aria-hidden="true" />Save / replace file</button>
                  <button type="button" className="target-guard-secondary" disabled={action.busy} onClick={() => copyGuardValue(guardFile.content, 'code', 'Guard code copied.')}>
                    {copied === 'code' ? <Check size={15} aria-hidden="true" /> : <Copy size={15} aria-hidden="true" />}
                    {copied === 'code' ? 'Copied code' : 'Copy Guard code'}
                  </button>
                </div>
              ) : (
                <button type="button" className="target-download" disabled={Boolean(target.guard_id) || !canGenerate} onClick={generate}>
                  <Download size={15} aria-hidden="true" />{target.guard_id ? 'Revoke the active ID to download a replacement' : installLabel}
                </button>
              )}
              {showSetupHelp && (
                <div className="target-snippet-box">
                  <div className="section-title">
                    <strong>Add to your Python app (FastAPI / Starlette / Flask)</strong>
                    <button type="button" className="target-copy-snippet" disabled={action.busy} onClick={() => copyGuardValue(GUARD_IMPORT_SNIPPET, 'snippet', 'Setup snippet copied.')}>
                      {copied === 'snippet' ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
                      {copied === 'snippet' ? 'Copied' : 'Copy snippet'}
                    </button>
                  </div>
                  <p>Place the file in your project folder as <code>pusher_guard.py</code> (if your browser added <code>(1)</code> or <code>(12)</code>, rename it back to <code>pusher_guard.py</code>), then add:</p>
                  <pre className="mono target-snippet-code"><code>{GUARD_IMPORT_SNIPPET}</code></pre>
                </div>
              )}
            </section>
          )}
          <section className="target-step">
            <div className="section-title">
              <h3>{sandbox ? 'Verify local sandbox' : '3. Execute live cryptographic handshake'}</h3>
              <span className={'target-tag ' + (verifiedDraft ? 'passed' : '')}>{verifiedDraft ? 'Verified' : 'Pending'}</span>
            </div>
            <p>{sandbox ? 'The built-in sandbox verifies directly. No Guard file is required.' : <>Pusher sends a cryptographic challenge to your target at <code>/__pusher_verify</code> to confirm ownership.</>}</p>
            {sandboxBlocked && <p className="notice warning">Revoke the current ownership Guard before verifying the sandbox.</p>}
            <div className="actions target-step-actions">
              <button type="button" className="primary target-verify" disabled={!canVerify} onClick={verify}><ShieldCheck size={15} />{sandbox ? 'Verify sandbox' : 'Verify target now'}</button>
              {target.guard_id && <button type="button" className="danger target-kill" disabled={action.busy} onClick={() => setConfirmRevoke(true)}><Flame size={15} />Kill ID (permanent)</button>}
            </div>
            {confirmRevoke && <div className="notice warning stack"><p>Permanently revoke this Guard ID?</p><div className="actions"><button type="button" className="danger" disabled={action.busy} onClick={kill}>Confirm revocation</button><button type="button" onClick={() => setConfirmRevoke(false)}>Cancel</button></div></div>}
          </section>
          <Feedback error={action.error || nameAction.error} message={action.message || nameAction.message} />
        </section>
        <div className="target-aside">
          <section className="panel target-timer">
            <div className="section-title"><h2>48-hour active session timer:</h2><span className={'target-tag ' + (guardSeconds ? 'passed' : '')}>{guardSeconds ? 'Ticking' : 'Locked'}</span></div>
            <strong className="target-clock">{clockLabel(guardSeconds)}</strong>
            <small>Target verification is sealed for 48 hours. Pusher automatically blocks tests when the window expires.</small>
          </section>
          <section className="panel target-diagnostics">
            <h2>Target verification</h2>
            {!sandbox && <p>Install the current ownership Guard and verify it from Pusher. The target’s usual security checks still apply.</p>}
            <a className="target-guide-link" href="#edge-diagnostics">View edge diagnostics</a>
          </section>
          {!sandbox && (
            <section className="panel target-invariants mono">
              <h2 className="divided">Enforced security invariants:</h2>
              <ul>
                <li>Rate limit: Maximum {target.daily_generations_max} Guard generations per 24 hours.</li>
                <li>Revoke the current Guard before generating a replacement.</li>
                <li>Network policy: Private and loopback addresses are blocked for external targets.</li>
                <li>Integrity: SHA-256 file digest and HMAC verification.</li>
                <li>Device binding: Use the original browser to verify the Guard.</li>
              </ul>
            </section>
          )}
        </div>
      </div>
    </div>
  );
}
