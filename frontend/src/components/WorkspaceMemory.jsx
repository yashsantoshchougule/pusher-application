import { useEffect, useState } from 'react';
import { deriveMemoryReadout, engineReady } from '../lib/consoleState.js';
import { api } from '../lib/operatorApi.js';

const formatter = new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 });

function ram(value, unavailable = false) {
  if (Number.isFinite(value)) return `${formatter.format(value)} MB`;
  return unavailable ? 'Unavailable' : '—';
}

export default function WorkspaceMemory({ snapshot, connection, capacity }) {
  const [memory, setMemory] = useState(null);
  const [memoryError, setMemoryError] = useState(false);
  const ready = engineReady(connection);
  const runKey = `${snapshot?.run_id || ''}:${snapshot?.status || ''}`;

  useEffect(() => {
    if (!ready && connection !== 'Connecting') {
      setMemory(null);
      setMemoryError(true);
    }
  }, [ready, connection]);

  useEffect(() => {
    const controller = new AbortController();
    let nextSample;

    async function sample() {
      if (!document.hidden) {
        try {
          const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(4000)]);
          const result = await api('/api/system/memory', { signal });
          if (!controller.signal.aborted) {
            setMemory(result);
            setMemoryError(false);
          }
        } catch {
          if (!controller.signal.aborted) {
            setMemory(null);
            setMemoryError(true);
          }
        }
      }
      if (!controller.signal.aborted) nextSample = setTimeout(sample, 15000);
    }

    void sample();
    return () => {
      controller.abort();
      clearTimeout(nextSample);
    };
  }, [ready, runKey]);

  const readout = deriveMemoryReadout({ snapshot, connection, memory, capacity, memoryError });

  return (
    <dl className="workspace-memory" aria-label={`Memory usage (${readout.sourceLabel})`}>
      <div className="memory-source">
        <dt>Execution host</dt>
        <dd>{readout.serviceLost ? 'Unavailable' : readout.sourceLabel}</dd>
      </div>
      <div>
        <dt>Test RAM</dt>
        <dd>{ram(readout.testRam, readout.serviceLost)} {readout.estimated && <small>est.</small>}</dd>
      </div>
      <div>
        <dt>{readout.usedLabel}</dt>
        <dd>{ram(readout.usedMb, readout.serviceLost)} {Number.isFinite(readout.totalMb) && <small>/ {ram(readout.totalMb)}</small>}</dd>
      </div>
      <div>
        <dt>{readout.availableLabel}</dt>
        <dd>{ram(readout.availableMb, readout.serviceLost)}</dd>
      </div>
    </dl>
  );
}
