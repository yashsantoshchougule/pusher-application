import { useState } from 'react';
import { Feedback, Heading, useAction } from '../../components/ConsoleUI.jsx';
import { formatMetric as metric, isLocalPcRuntime, ramBudgetLimit, rampAdvisories, TRAFFIC_MODES, trafficDraftChanged, trafficFields, trafficSchedule, virtualUserLimit } from '../../lib/consoleState.js';
import { api } from '../../lib/operatorApi.js';
import './TrafficView.css';

const PRIMARY_MODES = ['step_ramp', 'capacity_rush', 'steady_crowd'];
const RAM_PRESETS = [250, 500, 1024, 2048, 4096];
const DURATION_PRESETS = [[30, 'Default'], [60, 'Quick'], [180, 'Standard'], [300, 'Soak']];
const ERROR_PRESETS = [[2, 'Strict'], [5, 'Standard'], [10, 'Relaxed'], [25, 'Max']];
const LATENCY_PRESETS = [1000, 1500, 2000, 5000];

export default function TrafficView({ target, sandbox, refreshTarget, traffic, setTraffic, trafficDraft, setTrafficDraft, isRunning, journey, verified, start, navigate, clonedTarget, setClonedTarget, engineAvailable = true }) {
  const action = useAction();
  const [project, setProject] = useState(null);
  const isSandbox = sandbox || target.is_sandbox;
  const name = project ?? (target.project_name || (isSandbox ? 'Pusher Sandbox' : ''));
  const autoName = project === null && isSandbox && name === 'Pusher Sandbox';

  const { capacity } = traffic;
  const { min: timeoutMin, max: timeoutMax } = capacity.request_timeout_bounds;
  const ramMax = ramBudgetLimit(capacity);
  const ramMin = capacity.min_ram_floor_mb;
  const hardwareSafe = capacity.hardware_safe_ram_mb ?? capacity.max_ram_budget_mb;
  const freeRam = capacity.psutil_available_ram_mb ?? capacity.max_safe_ram_mb;
  const localPc = isLocalPcRuntime(null, capacity);
  const usedPcRam = capacity.pc_used_ram_mb ?? Math.max(0, (capacity.total_system_ram_mb ?? 0) - freeRam);
  const ram = Number(trafficDraft.ram_limit_mb);
  const vus = Number(trafficDraft.virtual_users);
  const browserMode = Boolean(trafficDraft.browser_simulation);
  const vuCostMb = browserMode ? (capacity.browser_ram_per_vu_mb ?? capacity.ram_per_vu_mb) : capacity.ram_per_vu_mb;
  const vusMax = virtualUserLimit(capacity, ram, browserMode);
  const estimate = Math.ceil(capacity.base_engine_ram_mb + vus * vuCostMb);
  const validSize = Number.isInteger(ram) && ram >= ramMin && Number.isInteger(vus) && vus >= 1;
  let sizeStatus = 'Within host limit';
  if (!validSize) sizeStatus = 'Enter RAM and VUs';
  else if (ram > ramMax) sizeStatus = 'Above RAM limit';
  else if (estimate > ram) sizeStatus = 'Over RAM budget';
  else if (vus > vusMax) sizeStatus = 'Above VU cap';

  const schedule = trafficSchedule(trafficDraft, capacity.traffic_schedule);
  const breakerWindow = capacity.traffic_schedule.breaker_window_sec ?? 5;
  const breakerSustained = capacity.traffic_schedule.p95_sustained_sec ?? 3;
  const ramp = rampAdvisories(trafficDraft, schedule, breakerWindow);
  const modeLabel = trafficDraft.mode === 'step_ramp' ? 'Step-Ramp' : TRAFFIC_MODES[trafficDraft.mode];
  const disabled = action.busy || isRunning || ramMax < ramMin || vusMax < 1;

  function update(field, value) {
    setTrafficDraft(current => ({ ...current, [field]: value }));
  }

  function commitRam(value) {
    const budget = Number(value);
    if (!Number.isInteger(budget) || budget < ramMin || budget > ramMax) return;
    const cap = virtualUserLimit(capacity, budget, browserMode);
    setTrafficDraft(current => ({
      ...current,
      ram_limit_mb: budget,
      virtual_users: Number(current.virtual_users) > cap ? cap : current.virtual_users,
    }));
  }

  function toggleBrowserMode() {
    const nextBrowser = !browserMode;
    const cap = virtualUserLimit(capacity, ram, nextBrowser);
    setTrafficDraft(current => ({
      ...current,
      browser_simulation: nextBrowser,
      virtual_users: Number(current.virtual_users) > cap ? Math.max(1, cap) : current.virtual_users,
    }));
  }

  function number(field, min, max, step = 1, onBlur) {
    return <input type="number" min={min} max={max} step={step} value={trafficDraft[field]}
      onChange={event => update(field, event.target.value)} onBlur={onBlur} required />;
  }

  function choose(field, value, label, unavailable = false) {
    const selected = field === 'p95_ceiling_ms'
      ? !trafficDraft.p95_warn_only && String(trafficDraft[field]) === String(value)
      : String(trafficDraft[field]) === String(value);
    return (
      <button key={value} type="button" aria-pressed={selected} className={selected ? 'primary' : ''} disabled={unavailable}
        onClick={() => {
          if (field === 'ram_limit_mb') commitRam(value);
          else if (field === 'p95_ceiling_ms') setTrafficDraft(current => ({ ...current, p95_ceiling_ms: value, p95_warn_only: false }));
          else update(field, value);
        }}>
        {label}
      </button>
    );
  }

  function save(event) {
    event.preventDefault();
    const launch = event.nativeEvent.submitter?.value === 'launch';
    if (disabled || (launch && !verified)) return;
    void action.run(async () => {
      const result = await api('/api/traffic/config', { method: 'POST', body: trafficFields(trafficDraft) });
      setTraffic(result);
      setTrafficDraft(trafficFields(result));
      if (launch) await start(name, { runTraffic: result });
      else if (name.trim() !== (target.project_name || '')) {
        await api('/api/target/project-name', { method: 'PUT', body: { project_name: name.trim() } });
        await refreshTarget();
      }
      setClonedTarget('');
      navigate('dashboard');
    });
  }

  return (
    <div className="traffic-page">
      <Heading title="Traffic setup" description="Configure virtual user progression curves, safety limits, and resource budgeting.">
        <a className="button" href="#dashboard">← Back to dashboard</a>
      </Heading>
      <div className="traffic-next run-result">
        <span><strong>Next run</strong> {journey.use_journey ? `${journey.steps.length} journey steps` : 'Single URL'}</span>
        <a href="#journey">Open API Journey Builder</a>
      </div>
      {clonedTarget && <p className="notice word-break">Cloned traffic settings from {clonedTarget}. Review the draft and save it before using it with the current verified target.</p>}
      {!clonedTarget && trafficDraftChanged(trafficDraft, traffic) && <p className="notice warning" role="status">Traffic changes are staged. Save the profile or launch the load test to apply them.</p>}
      <form className="traffic-form" onSubmit={save} onInvalidCapture={event => {
        const details = event.target.closest('details');
        if (details) details.open = true;
      }}>
        <fieldset className="console-grid traffic-panels" aria-label="Traffic settings" disabled={action.busy}>
          <section className="panel traffic-column">
            <h2 className="divided">Traffic progression</h2>
            <div className="traffic-control">
              <h3>Mode:</h3>
              <div className="traffic-options traffic-modes" role="group" aria-label="Traffic mode presets">
                {PRIMARY_MODES.map(mode => choose('mode', mode, mode === 'step_ramp' ? 'Step-Ramp' : TRAFFIC_MODES[mode]))}
              </div>
            </div>
            <div className="traffic-box traffic-schedule">
              <div className="section-title"><h3>Traffic schedule</h3><strong>{modeLabel}</strong></div>
              {schedule.length > 0 ? (
                <>
                  {ramp && <p className="mono muted">{schedule.length} steps · {metric(ramp.step)}s/step · starts at Step 1 with {metric(schedule[0].vus, ' VUs')}</p>}
                  {ramp?.shortWindow && <p className="traffic-schedule-warning" role="status">Short step window ({metric(ramp.step)}s/step). Compare it with the {metric(breakerWindow)}s rolling breaker window and {metric(ramp.timeout)}s request timeout when interpreting results.</p>}
                  {ramp?.limitedTiers && <p className="traffic-schedule-warning" role="status">Fewer than three distinct concurrency levels are scheduled. This run cannot establish a capacity knee.</p>}
                  <dl className="split-rows mono">
                    {schedule.map(({ begin, end, vus: phaseVus, next }) => (
                      <div key={begin}><dt>{metric(begin)}–{metric(end)} s</dt><dd>{metric(phaseVus)}{next && next !== phaseVus ? ' → ' + metric(next) : ''} VUs</dd></div>
                    ))}
                  </dl>
                </>
              ) : <p className="muted">Enter a valid duration and virtual-user count to preview the schedule.</p>}
            </div>
            {isSandbox && vus > 50 && <p className="notice warning mono traffic-loopback"><strong>Loopback / single-host saturation warning</strong> · The sandbox shares CPU and event-loop time with the load engine.</p>}
            <div className="traffic-box traffic-ram">
              <div className="section-title">
                <h3>RAM budget &amp; hardware ceiling:</h3>
                <span className="traffic-cap">{ram ? metric(ram, ' MB') : '—'} ({metric(vusMax, ' max VUs')})</span>
              </div>
              <p className="muted">{!engineAvailable
                ? 'Local engine unavailable · PC RAM used, PC RAM available, and safe test budget cannot be sampled.'
                : localPc
                  ? `Source: This PC · PC RAM used ${metric(usedPcRam, ' MB')} · PC RAM available ${metric(freeRam, ' MB')} of ${metric(capacity.total_system_ram_mb, ' MB')} · Safe test budget max ${metric(ramMax, ' MB')}.`
                  : `System RAM: ${metric(capacity.total_system_ram_mb, ' MB')} total · ${metric(freeRam, ' MB')} free now · Safe unlock cap ${metric(ramMax, ' MB')}.`}</p>
              <div className="traffic-options traffic-options-four ram-presets" role="group" aria-label="RAM presets">
                {RAM_PRESETS.map(value => {
                  const lockedLabel = value > hardwareSafe
                    ? 'Above 75% host cap'
                    : value > freeRam
                      ? 'Needs free RAM'
                      : 'Above budget limit';
                  return choose('ram_limit_mb', value, <>
                    <span>{metric(value, ' MB')}</span>
                    <small>{value > ramMax ? lockedLabel : metric(virtualUserLimit(capacity, value, browserMode), ' max VUs')}</small>
                  </>, value > ramMax);
                })}
              </div>
              <div className="traffic-custom">
                <label className="traffic-number">Custom limit: {number('ram_limit_mb', ramMin, Math.max(ramMin, ramMax), 1, event => commitRam(event.target.value))} <span>MB</span></label>
                <small>Maximum {metric(ramMax, ' MB')}</small>
              </div>
            </div>
            <div className="traffic-box">
              <div className="section-title">
                <h3>Virtual users (concurrency):</h3>
                <div className="actions traffic-vu-values">
                  <label className="traffic-number">
                    <span className="sr-only">Virtual users (concurrency)</span>
                    {number('virtual_users', 1, Math.max(1, vusMax))} <span aria-hidden="true">VUs</span>
                  </label>
                  <span className="traffic-cap">Cap: {metric(vusMax)}</span>
                </div>
              </div>
              <input aria-label="Virtual users slider" type="range" min="1" max={Math.max(1, vusMax)}
                disabled={vusMax < 1} value={trafficDraft.virtual_users || 1} onChange={event => update('virtual_users', event.target.value)} />
            </div>
            <div className="traffic-control traffic-duration">
              <h3>Duration · {trafficDraft.duration_sec ? metric(Number(trafficDraft.duration_sec), ' s') : '—'}</h3>
              <div className="traffic-options traffic-options-four" role="group" aria-label="Duration presets">
                {DURATION_PRESETS.map(([value, label]) => choose('duration_sec', value, `${value} s (${label})`))}
              </div>
              <label className="traffic-number">Custom duration: {number('duration_sec', 5, 3600)} <span>sec (5–3,600)</span></label>
            </div>
          </section>

          <section className="panel traffic-column">
            <h2 className="divided">2. Safety circuit breakers &amp; guards</h2>
            <div className="traffic-control">
              <h3>Rolling error-rate threshold · {Number(trafficDraft.max_error_pct) > 0 ? metric(Math.min(Number(trafficDraft.max_error_pct), capacity.max_error_pct_cap), '%') : '—'}</h3>
              <p className="muted">Counts all failed requests (4xx, 5xx, timeouts, drops) once at least 20 complete in the last {metric(breakerWindow)} seconds. Hard cap {metric(capacity.max_error_pct_cap, '%')}.</p>
              <div className="traffic-options traffic-options-four" role="group" aria-label="Rolling error-rate presets">
                {ERROR_PRESETS.map(([value, label]) => choose('max_error_pct', value, `${value}% (${label})`, value > capacity.max_error_pct_cap))}
              </div>
            </div>
            <div className="traffic-box traffic-stops">
              <h3>Automatic stops are always on</h3>
              <p className="muted">Pusher stops on a detected firewall block, 3 rate-limit responses in 3 seconds, 5 consecutive server errors, excessive timeouts, sustained P95 latency (when a break ceiling is selected), or Guard expiry.</p>
            </div>
            <div className="traffic-control">
              <h3>P95 latency ceiling · {trafficDraft.p95_warn_only
                ? `Note only (${Number(trafficDraft.p95_ceiling_ms) > 0 ? metric(Math.min(Number(trafficDraft.p95_ceiling_ms), capacity.max_p95_ceiling_ms), ' ms') : '—'})`
                : (Number(trafficDraft.p95_ceiling_ms) > 0 ? metric(Math.min(Number(trafficDraft.p95_ceiling_ms), capacity.max_p95_ceiling_ms), ' ms') : '—')}</h3>
              <p className="muted">{trafficDraft.p95_warn_only
                ? `Default mode: notes P95 and marks high latency red above ${Number(trafficDraft.p95_ceiling_ms) > 0 ? metric(Math.min(Number(trafficDraft.p95_ceiling_ms), capacity.max_p95_ceiling_ms), ' ms') : '—'} without breaking the run.`
                : `Applies after at least 20 completed responses and trips when rolling P95 stays above the ceiling continuously for ${metric(breakerSustained)} seconds. Hard cap ${metric(capacity.max_p95_ceiling_ms, ' ms')}.`}</p>
              <div className="traffic-options traffic-options-five" role="group" aria-label="P95 latency presets">
                {LATENCY_PRESETS.map(value => choose('p95_ceiling_ms', value, metric(value, ' ms'), value > capacity.max_p95_ceiling_ms))}
                <button type="button" aria-pressed={Boolean(trafficDraft.p95_warn_only)}
                  className={trafficDraft.p95_warn_only ? 'primary' : ''}
                  title="Note high P95 latency without breaking the run (Default)"
                  onClick={() => update('p95_warn_only', true)}>
                  Note only
                </button>
              </div>
            </div>
            <div className="traffic-box traffic-cache">
              <div><h3>Dynamic cache-busting</h3><p className="muted">Adds a unique query value to measure uncached responses.</p></div>
              <button type="button" role="switch" aria-label="Dynamic cache-busting" aria-checked={trafficDraft.cache_bust}
                className={trafficDraft.cache_bust ? 'primary cache-on' : ''} onClick={() => update('cache_bust', !trafficDraft.cache_bust)}>
                {trafficDraft.cache_bust ? 'Enabled' : 'Disabled'}
              </button>
            </div>
            <div className="traffic-box traffic-cache">
              <div><h3>Browser-weight VUs</h3><p className="muted">Fetches same-origin CSS/JS/images (6x parallel per VU) with cookies and compression ({vuCostMb.toFixed(2)} MB / VU, zero disk storage).</p></div>
              <button type="button" role="switch" aria-label="Browser-weight VUs" aria-checked={browserMode}
                className={browserMode ? 'primary cache-on' : ''} onClick={toggleBrowserMode}>
                {browserMode ? 'Enabled' : 'Disabled'}
              </button>
            </div>
            <div className="traffic-box traffic-resource">
              <h3 className="divided">Resource consumption estimate:</h3>
              <dl className="split-rows">
                <div><dt>Est. Engine RAM:</dt><dd>{validSize ? `${metric(estimate, ' MB')} of ${metric(ram, ' MB')} budget` : '—'}</dd></div>
                <div><dt>Engine worker limit</dt><dd>{metric(capacity.max_worker_vus)}</dd></div>
                <div><dt>Streaming buffer model:</dt><dd>{browserMode ? '6x page assets + cookies' : '4 KB discard'} ({vuCostMb.toFixed(2)} MB / VU)</dd></div>
                <div><dt>Host safety ceiling:</dt><dd className={sizeStatus === 'Within host limit' ? 'traffic-fit' : ''}>{sizeStatus}</dd></div>
              </dl>
            </div>
            <details className="traffic-advanced">
              <summary>Advanced traffic settings</summary>
              <div className="traffic-box">
                <label>Traffic mode<select value={trafficDraft.mode} onChange={event => update('mode', event.target.value)}>
                  {Object.entries(TRAFFIC_MODES).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select></label>
                <label className="traffic-number">Rolling error-rate threshold (%) {number('max_error_pct', 0.1, capacity.max_error_pct_cap, 0.1)}</label>
                <label className="traffic-number">P95 latency ceiling (ms) {number('p95_ceiling_ms', 50, capacity.max_p95_ceiling_ms, 0.1)}</label>
                <label className="check"><input type="checkbox" checked={Boolean(trafficDraft.p95_warn_only)} onChange={event => update('p95_warn_only', event.target.checked)} />Note high P95 latency in red without stopping run</label>
                <label className="traffic-number">Request timeout (seconds) {number('request_timeout_sec', timeoutMin, timeoutMax, 0.1)}</label>
              </div>
            </details>
          </section>
        </fieldset>
        <section className="panel traffic-project">
          <label><span>Project name before launch: {name && <span className="traffic-name-source">{autoName ? 'Auto-detected' : 'Custom'}</span>}</span>
            <input className="mono" value={name} onChange={event => setProject(event.target.value)} maxLength={80} placeholder="Name your project" />
          </label>
        </section>
        {!engineAvailable && <p className="traffic-launch-status">Local RampPilot engine is unavailable. Launch is disabled on this PC with no hosted fallback.</p>}
        {!verified && <p className="traffic-launch-status">Verify the target before launching.</p>}
        {isRunning && <p className="traffic-launch-status">Wait for the active run to finish before saving a profile.</p>}
        <Feedback error={action.error} message={action.message} />
        <div className="traffic-save">
          <button type="submit" disabled={disabled || !engineAvailable}>Save profile &amp; return to dashboard</button>
          <button type="submit" className="primary" value="launch" disabled={disabled || !verified || !engineAvailable}>Save &amp; launch load test</button>
        </div>
      </form>
    </div>
  );
}
