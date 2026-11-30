import { useState } from 'react';
import { ArrowDown, ArrowUp, Play, Plus, RefreshCw, Trash2 } from 'lucide-react';
import { Feedback, Heading, useAction } from '../../components/ConsoleUI.jsx';
import { api } from '../../lib/operatorApi.js';
import { formatMetric as metric } from '../../lib/consoleState.js';
import { editableStep, retainRuntimeInputs, submittedStep } from '../../lib/journeyInputs.js';
import './JourneyView.css';

const METHODS = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD'];

export default function JourneyView({ target, targetDraft, journey, setJourney, verified, isRunning, start, navigate, engineAvailable = true }) {
  const [steps, setSteps] = useState(() => journey.steps.map(editableStep));
  const [enabled, setEnabled] = useState(journey.use_journey);
  const [results, setResults] = useState(null);
  const saveAction = useAction();
  const testAction = useAction();
  const stopAction = useAction();
  const edit = (index, field, value) => setSteps(current => current.map((item, i) => i === index ? { ...item, [field]: value } : item));
  const sandboxAvailable = target.sandbox_url
    && (target.is_sandbox || !target.target_url || target.target_url === target.sandbox_url);
  const journeyStaged = journey.use_journey && journey.steps.length > 0;
  const busy = saveAction.busy || testAction.busy;
  const canSave = engineAvailable && !busy && (steps.length > 0 || (!enabled && journey.steps.length > 0));
  const canLaunch = engineAvailable && !busy && !isRunning && verified && enabled && steps.length > 0;
  const log = results?.steps || journey.last_dry_run;
  const extracted = [...new Set(log?.filter(step => step.extracted_key_found).map(step => step.extracted_key) || [])];

  function moveStep(index, offset) {
    setSteps(current => {
      const other = index + offset;
      if (other < 0 || other >= current.length) return current;
      const reordered = [...current];
      [reordered[index], reordered[other]] = [reordered[other], reordered[index]];
      return reordered;
    });
  }

  function save(event) {
    event.preventDefault();
    const launch = event.nativeEvent.submitter?.value === 'launch';
    if (launch ? !canLaunch : !canSave) return;
    void saveAction.run(async () => {
      const config = steps.map(submittedStep);
      const saved = await api('/api/journey/save', { method: 'POST', body: { use_journey: enabled, steps: config } });
      const runtime = retainRuntimeInputs(saved.steps, config);
      const runJourney = { ...saved, steps: runtime };
      setJourney(runJourney);
      setSteps(runtime.map(editableStep));
      if (launch) {
        await start(target.project_name || (target.is_sandbox ? 'Pusher Sandbox' : ''), { runJourney });
        navigate('dashboard');
      }
    }, 'Journey saved. Runtime inputs stay in this tab.');
  }

  function dryRun() {
    return testAction.run(async () => {
      const payload = steps.map(submittedStep);
      setResults(null);
      const result = await api('/api/journey/dry-run', {
        method: 'POST',
        body: { target_url: targetDraft || target.target_url, is_sandbox: target.is_sandbox, steps: payload },
      });
      setResults({ ...result, requested: payload.length });
      setJourney(current => ({ ...current, last_dry_run: result.steps.map(({ error, ...step }) => step) }));
    });
  }

  return (
    <div className="journey-page">
      <Heading title="API Builder" description="Build sequential synthetic user journeys with token chaining, first-chunk variable extraction, and response status assertions.">
        <a className="button" href="#dashboard">← Back to dashboard</a>
      </Heading>
      <form className="journey-form" onSubmit={save}>
        <section className="panel journey-builder" aria-label="Journey configuration">
          <div className="section-title journey-toolbar">
            <div className="actions">
              <label className="check"><input type="checkbox" checked={enabled} disabled={busy} onChange={event => setEnabled(event.target.checked)} />Enable multi-step journey in load engine</label>
              <span className={journeyStaged ? 'journey-mode success' : 'journey-mode'}>{journeyStaged ? 'Active in load runs' : 'Inactive (single URL mode)'}</span>
            </div>
            <div className="actions">
              {sandboxAvailable && <button type="button" disabled={isRunning || busy} onClick={() => saveAction.run(async () => {
                const demo = await api('/api/journey/sandbox-defaults', { method: 'POST' });
                setJourney(demo);
                setSteps(demo.steps.map(editableStep));
                setEnabled(demo.use_journey);
                setResults(null);
              }, 'Sandbox journey loaded.')}><RefreshCw size={13} aria-hidden="true" />Reset sandbox defaults</button>}
              <button type="button" className="primary journey-dry" disabled={!engineAvailable || !verified || !steps.length || isRunning || busy} onClick={dryRun}>
                <Play size={13} aria-hidden="true" />{testAction.busy ? 'Running steps…' : 'Dry run steps once'}
              </button>
              {testAction.busy && <button type="button" className="danger" disabled={stopAction.busy} onClick={() => stopAction.run(() => api('/api/journey/dry-run/stop', { method: 'POST' }))}>Stop dry run</button>}
            </div>
          </div>
          {!engineAvailable && <p className="notice warning" role="status">Local RampPilot engine is unavailable. Dry runs and launches require the local PC service (no hosted fallback).</p>}
          {verified ? <p>Dry runs send requests to <code className="word-break">{target.target_url}</code>. Write steps can change target data.</p> : <p>Verify the target to run these steps.</p>}
          {enabled !== journey.use_journey && <p className="muted">Save to apply the mode change.</p>}
          {testAction.busy && <p role="status">Running one journey…</p>}
          {!testAction.busy && log?.length > 0 && <section className="inset-panel section-stack journey-log" aria-label="Dry-run result">
            <div className="section-title divided"><h2>{results ? '1-VU dry-run execution log' : 'Last saved dry-run steps'}</h2>
              {results && <span className={'badge ' + (results.aborted_reason ? 'warning' : results.passed ? 'success' : 'error')}>{results.aborted_reason ? 'Dry run cancelled' : results.passed ? 'Chain verified' : 'Chain failed'}</span>}
            </div>
            {results && <dl className="form-grid">
              <div><dt>Elapsed</dt><dd>{metric(results.elapsed_ms, ' ms')}</dd></div>
              <div><dt>Steps passed</dt><dd>{log.filter(step => step.ok).length} / {results.requested}</dd></div>
              <div><dt>Extracted variables</dt><dd className="mono">{extracted.map(name => '{{' + name + '}}').join(', ') || 'None'}</dd></div>
            </dl>}
            <ol className="result-list">
              {log.map((step, index) => <li key={index}>
                <div className="stack"><strong>{step.name}</strong><code className="word-break">{step.method} {step.path}</code>
                  {step.error && <span className="journey-step-error">{step.error.replaceAll('_', ' ')}</span>}
                </div>
                <div className="actions mono">
                  <span>{step.status_code ? 'HTTP ' + step.status_code : 'No HTTP response'}</span>
                  <span>{metric(step.latency_ms, ' ms')}</span>
                  <span className={'badge ' + (step.ok ? 'success' : 'error')}>{step.ok ? 'Pass' : 'Fail'}</span>
                </div>
              </li>)}
            </ol>
          </section>}
          {steps.length > 0 && <details className="journey-help">
            <summary>How to use variables in steps</summary>
            <p className="muted">Steps run in order on the verified origin. Use a JSON key such as <code>token</code> to capture a value, then reuse it as <code>{'{{token}}'}</code>. Keep credentials out of step names and URL paths.</p>
          </details>}
          {steps.map((step, index) => (
            <fieldset key={index} disabled={busy} className="panel section-stack journey-step">
              <legend className="sr-only">Step {index + 1}</legend>
              <div className="journey-step-head divided">
                <span className="journey-mode" aria-hidden="true">Step {index + 1}</span>
                <label>Step name<input value={step.name} maxLength={80} onChange={event => edit(index, 'name', event.target.value)} required /></label>
                <label>Method<select value={step.method} onChange={event => edit(index, 'method', event.target.value)}>{METHODS.map(method => <option key={method}>{method}</option>)}</select></label>
                <div className="actions">
                  <button type="button" disabled={index === 0} aria-label={`Move step ${index + 1} up`} onClick={() => moveStep(index, -1)}><ArrowUp size={15} aria-hidden="true" /></button>
                  <button type="button" disabled={index === steps.length - 1} aria-label={`Move step ${index + 1} down`} onClick={() => moveStep(index, 1)}><ArrowDown size={15} aria-hidden="true" /></button>
                  <button type="button" aria-label={`Remove step ${index + 1}`} onClick={() => setSteps(current => current.filter((_, i) => i !== index))}><Trash2 size={15} aria-hidden="true" /></button>
                </div>
              </div>
              <div className="form-grid">
                <label>Path and optional query<input value={step.path} onChange={event => edit(index, 'path', event.target.value)} placeholder="/api/items" maxLength={1024} required spellCheck={false} /></label>
                <label>Expected HTTP status<input type="number" min="100" max="599" value={step.expected_status} onChange={event => edit(index, 'expected_status', event.target.value)} required /></label>
                <label>Headers (JSON)<textarea value={step.headersText} onChange={event => edit(index, 'headersText', event.target.value)} placeholder={'{"Content-Type":"application/json"}'} spellCheck={false} rows={3} /></label>
                <label>Request body<textarea value={step.body} onChange={event => edit(index, 'body', event.target.value)} maxLength={4096} spellCheck={false} rows={3} /></label>
                <label>Extract JSON key<input value={step.extract_json_key} onChange={event => edit(index, 'extract_json_key', event.target.value)} maxLength={128} placeholder="data.token" spellCheck={false} /></label>
              </div>
              {[
                ['requires_query', step.requires_query && 'a query', false],
                ['requires_body', step.requires_body && 'a request body', false],
                ['required_headers', step.required_headers?.length > 0 && step.required_headers.join(', '), []],
              ].filter(([, label]) => label).map(([field, label, reset]) => (
                <div className="actions" key={field}><small>Saved step requires {label}.</small><button type="button" onClick={() => edit(index, field, reset)}>Remove requirement</button></div>
              ))}
            </fieldset>
          ))}
          <button className={steps.length ? 'add-step' : 'add-step empty'} type="button" disabled={busy || steps.length >= 10}
            onClick={() => setSteps(current => [...current, editableStep()])}><Plus size={16} aria-hidden="true" />Add step ({steps.length}/10)</button>
        </section>
        {!steps.length && (enabled || !journey.steps.length) && <p className="journey-empty-message">Add at least one step before saving.</p>}
        <div className="journey-save">
          <button type="submit" disabled={!canSave}>Save journey configuration</button>
          <button type="submit" className="primary journey-launch" value="launch" disabled={!canLaunch}>Save &amp; launch journey run now →</button>
        </div>
      </form>
      <Feedback error={saveAction.error || testAction.error || stopAction.error} message={saveAction.message} />
    </div>
  );
}
