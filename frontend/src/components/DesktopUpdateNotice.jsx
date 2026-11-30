import { useEffect, useRef, useState } from 'react';
import { api } from '../lib/operatorApi.js';

const endpoint = '/api/desktop/update';
const applying = new Set(['downloading', 'waiting', 'restarting']);
const progress = {
  downloading: 'Downloading and verifying the update…',
  waiting: 'Waiting for active tests and reports to finish…',
  restarting: 'Installing the update and restarting RampPilot…',
};

export default function DesktopUpdateNotice() {
  const [status, setStatus] = useState(null);
  const [dismissed, setDismissed] = useState(null);
  const [dismissedError, setDismissedError] = useState(false);
  const [error, setError] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const previous = useRef(null);

  useEffect(() => {
    const abort = new AbortController();
    let timer;
    let failedPolls = 0;
    async function poll() {
      let delay = 1500;
      try {
        const next = await api(endpoint, { token: '', signal: AbortSignal.any([abort.signal, AbortSignal.timeout(4000)]) });
        if (abort.signal.aborted) return;
        if (previous.current && previous.current.installed_version !== next.installed_version) {
          window.location.reload();
          return;
        }
        previous.current = next;
        setStatus(next);
        if (failedPolls) setError('');
        failedPolls = 0;
        delay = ['current', 'check_failed', 'available'].includes(next.phase) ? 8000 : 1500;
      } catch (failure) {
        if (abort.signal.aborted || failure.status === 404) return;
        failedPolls += 1;
        if (applying.has(previous.current?.phase)) {
          setStatus({ ...previous.current, phase: 'restarting' });
          setError(failedPolls >= 80 ? 'RampPilot is taking longer than expected. Check again in a moment.' : '');
        }
      }
      if (!abort.signal.aborted) timer = window.setTimeout(poll, delay);
    }
    void poll();
    return () => { abort.abort(); window.clearTimeout(timer); };
  }, []);

  async function install() {
    setSubmitting(true);
    setError('');
    try {
      const next = await api(endpoint, { method: 'POST', token: '', body: { version: status.available_version } });
      previous.current = next;
      setStatus(next);
    } catch (failure) {
      setError(failure.message);
    } finally {
      setSubmitting(false);
    }
  }

  if (!status || (!['available', 'error'].includes(status.phase) && !applying.has(status.phase))
      || (status.phase === 'error' && !status.available_version && dismissedError)
      || (status.phase === 'available' && dismissed === status.available_version)) return null;

  const busy = submitting || applying.has(status.phase);
  return (
    <aside className="notice desktop-update-notice" aria-label="RampPilot update">
      <div role="status" aria-live="polite">
        <strong>{status.available_version ? `RampPilot v${status.available_version} is available` : 'RampPilot update'}</strong>
        {(error || status.message || progress[status.phase]) && <p>{error || status.message || progress[status.phase]}</p>}
      </div>
      {!busy && status.available_version && (
        <div className="actions">
          <button type="button" className="primary" onClick={install}>Update now</button>
          <button type="button" onClick={() => { setDismissed(status.available_version); setStatus(null); }}>Later</button>
        </div>
      )}
      {!busy && !status.available_version && <button type="button" onClick={() => setDismissedError(true)}>Dismiss</button>}
    </aside>
  );
}
