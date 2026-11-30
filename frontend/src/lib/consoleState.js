export const TRAFFIC_MODES = {
  step_ramp: 'Step Ramp',
  steady_crowd: 'Steady Crowd',
  capacity_rush: 'Sudden Rush',
  spike_test: 'Spike Test',
  stress_ladder: 'Stress Ladder',
  soak_run: 'Soak Run',
};

export function isActiveRun(snapshot) {
  return snapshot?.status === 'RUNNING' || snapshot?.status === 'STOPPING';
}

export function dashboardRunOutcome(currentRun, latestSaved) {
  if (!currentRun) return latestSaved?.verdict !== 'PASSED' ? latestSaved : null;
  if (currentRun.status === 'COMPLETED') return currentRun;
  return latestSaved?.run_id === currentRun.run_id ? latestSaved : null;
}

export function engineReady(connection) {
  return connection === 'Live' || connection === 'Polling';
}

export function isLocalPcRuntime(memory, capacity) {
  return memory?.scope === 'pc' || memory?.execution_location === 'local_pc' || capacity?.execution_location === 'local_pc';
}

export function deriveMemoryReadout({ snapshot, connection, memory, capacity, memoryError }) {
  const ready = engineReady(connection);
  const serviceLost = connection === 'Unavailable' || connection === 'Reconnecting' || Boolean(memoryError);
  const sampleReady = ready && !serviceLost && memory !== null;
  const localPc = isLocalPcRuntime(memory, capacity);
  const scope = localPc ? 'PC' : memory?.scope === 'container' ? 'Container' : 'Server';
  const sourceLabel = localPc ? 'This PC' : memory?.source_label || scope;
  const active = isActiveRun(snapshot);
  const testRam = sampleReady ? (active ? snapshot.ram_mb : 0) : null;
  const estimated = Boolean(sampleReady && active && Number.isFinite(testRam) && snapshot.ram_measurement !== 'worker_rss');
  return {
    localPc,
    scope,
    sourceLabel,
    serviceLost,
    sampleReady,
    testRam,
    estimated,
    usedLabel: localPc ? 'PC RAM used' : `${scope} RAM used`,
    availableLabel: localPc ? 'PC RAM available' : `${scope} RAM free`,
    usedMb: sampleReady ? memory?.used_mb : null,
    totalMb: sampleReady ? memory?.total_mb : null,
    availableMb: sampleReady ? memory?.available_mb : null,
  };
}

export function trafficFields(input) {
  return {
    mode: input.mode,
    virtual_users: Number(input.virtual_users),
    duration_sec: Number(input.duration_sec),
    ram_limit_mb: Number(input.ram_limit_mb),
    max_error_pct: Number(input.max_error_pct),
    p95_ceiling_ms: Number(input.p95_ceiling_ms),
    request_timeout_sec: Number(input.request_timeout_sec),
    cache_bust: Boolean(input.cache_bust),
    browser_simulation: Boolean(input.browser_simulation),
    p95_warn_only: Boolean(input.p95_warn_only ?? true),
  };
}

export function ramBudgetLimit(capacity) {
  return Math.min(capacity.max_safe_ram_mb, capacity.per_tenant_max_ram_mb, capacity.max_ram_budget_mb);
}

export function trafficDraftChanged(draft, saved) {
  const current = trafficFields(draft);
  const previous = trafficFields(saved);
  return Object.keys(current).some(field => !Object.is(current[field], previous[field]));
}

export function recentComparisonPair(runs) {
  return runs.length >= 2 ? { base_run_id: runs[1].run_id, candidate_run_id: runs[0].run_id } : null;
}

export function virtualUserLimit(capacity, ram, browserSimulation = false) {
  const perVu = browserSimulation ? (capacity.browser_ram_per_vu_mb ?? capacity.ram_per_vu_mb) : capacity.ram_per_vu_mb;
  const memoryCap = Math.floor((Number(ram) - capacity.base_engine_ram_mb) / perVu);
  return Math.max(0, Math.min(memoryCap, capacity.per_tenant_max_vus, capacity.max_worker_vus));
}

export function cloneTrafficFields(staged, cloned) {
  const { capacity } = staged;
  const fields = trafficFields({ ...staged, ...cloned });
  fields.mode = Object.hasOwn(TRAFFIC_MODES, fields.mode) ? fields.mode : staged.mode;
  fields.ram_limit_mb = Math.max(51, Math.min(fields.ram_limit_mb, ramBudgetLimit(capacity)));
  fields.virtual_users = Math.max(1, Math.min(fields.virtual_users, virtualUserLimit(capacity, fields.ram_limit_mb, fields.browser_simulation)));
  fields.duration_sec = Math.max(5, Math.min(3600, fields.duration_sec));
  fields.max_error_pct = Math.max(0.1, Math.min(fields.max_error_pct, capacity.max_error_pct_cap));
  fields.p95_ceiling_ms = Math.max(50, Math.min(fields.p95_ceiling_ms, capacity.max_p95_ceiling_ms));
  fields.request_timeout_sec = Math.max(2, Math.min(10, fields.request_timeout_sec));
  return fields;
}

export function targetDraftForStatus(previous, status) {
  if (!status?.target_url) return previous;
  const clean = value => value.split(/[?#]/, 1)[0].replace(/[/]$/, '');
  if (previous && clean(previous) === clean(status.target_url)) return previous;
  return status.target_url;
}

export function edgeProbeUrl(target, path) {
  if (!path.startsWith('/') || path.startsWith('//') || /[?#\\\s]/u.test(path)) {
    throw new Error('Enter a path on the verified origin, such as /health.');
  }
  const url = new URL(target);
  url.pathname = path;
  url.search = '';
  url.hash = '';
  return url.href;
}

export function recordPoint(points, snapshot) {
  if (!snapshot?.run_id) return points;
  if (Array.isArray(snapshot.timeline_points)) return snapshot.timeline_points.slice(-120);
  if ('timeline_point' in snapshot) {
    const sample = snapshot.timeline_point;
    if (!sample || sample.sec <= (points.at(-1)?.sec ?? -1)) return points;
    return [...points.slice(-119), sample];
  }
  const sec = Math.floor(snapshot.elapsed_sec || 0);
  const point = {
    sec, active_vus: snapshot.active_vus, rps: snapshot.current_rps, p95_ms: snapshot.p95_ms, error_pct: snapshot.error_pct,
  };
  if (points.at(-1)?.sec === sec) {
    if (!isActiveRun(snapshot)) return points;
    return [...points.slice(0, -1), point];
  }
  if (!isActiveRun(snapshot)) return points;
  return [...points.slice(-119), point];
}

export function formatMetric(value, unit = '') {
  return Number.isFinite(value) ? `${new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 }).format(value)}${unit}` : 'Unavailable';
}

export function isP95Exceeded(record, fallbackCeiling = null) {
  if (!record) return false;
  if (record.p95_sla_exceeded) return true;
  const ceiling = Number(record.effective_p95_ceiling_ms ?? fallbackCeiling);
  if (!(ceiling > 0)) return false;
  if (Number.isFinite(record.p95_ms) && record.p95_ms > ceiling) return true;
  if (Number.isFinite(record.latency_breakdown?.p95_ms) && record.latency_breakdown.p95_ms > ceiling) return true;
  return Boolean(record.timeline_points?.some(point => Number(point?.p95_ms) > ceiling));
}

export function p95ExceededNote(record, fallbackCeiling = null) {
  const ceiling = Number(record?.effective_p95_ceiling_ms ?? fallbackCeiling);
  if (ceiling > 0) {
    return record?.p95_warn_only
      ? `Over ${formatMetric(ceiling, ' ms')} · Noted only`
      : `Over ${formatMetric(ceiling, ' ms')} SLA`;
  }
  return 'Over P95 SLA';
}

export function clockLabel(seconds, withHours = true) {
  const whole = Math.max(0, Math.floor(seconds || 0));
  const hours = Math.floor(whole / 3600);
  const minutes = Math.floor(whole / 60);
  const text = [withHours ? minutes % 60 : minutes, whole % 60];
  if (withHours) text.unshift(hours);
  return text.map(value => String(value).padStart(2, '0')).join(':');
}

export function rampAdvisories(config, phases, breakerWindow) {
  if (config.mode !== 'step_ramp' || !phases.length) return null;
  const step = phases[0].end - phases[0].begin;
  const timeout = Number(config.request_timeout_sec);
  return {
    step, timeout,
    shortWindow: step <= Math.max(breakerWindow, timeout || 0),
    limitedTiers: new Set(phases.map(phase => phase.vus)).size < 3,
  };
}

export function trafficSchedule({ mode, virtual_users, duration_sec }, schedule) {
  const vus = Number(virtual_users);
  const end = Number(duration_sec);
  if (!schedule || !Number.isInteger(vus) || vus < 1 || !Number.isInteger(end) || end < 5 || end > 3600) return [];
  const phase = (begin, end, vus, next) => ({ begin, end, vus, next });
  if (mode === 'steady_crowd') return [phase(0, end, vus)];
  if (mode === 'soak_run') return [phase(0, end, Math.ceil(vus * (schedule.soak_ratio ?? 0.8)))];
  if (mode === 'stress_ladder') return [phase(0, end, Math.ceil(vus * (schedule.stress_start_ratio ?? 0.1)), vus)];
  if (mode === 'spike_test') {
    const base = Math.ceil(vus * (schedule.spike_base_ratio ?? 0.25));
    const startP = schedule.spike_start_progress ?? 0.3;
    const endP = schedule.spike_end_progress ?? 0.7;
    return [phase(0, end * startP, base), phase(end * startP, end * endP, vus), phase(end * endP, end, base)];
  }
  if (mode === 'capacity_rush') {
    const warmup = schedule.rush_warmup_seconds;
    const start = Math.min(vus, Math.max(schedule.rush_warmup_min_vus, Math.ceil(vus * schedule.rush_warmup_ratio)));
    return end <= warmup ? [phase(0, end, vus)] : [phase(0, warmup, start), phase(warmup, end, vus)];
  }
  const step = Math.max(schedule.step_min_seconds, end / schedule.step_ratios.length);
  return schedule.step_ratios.map((ratio, index) => phase(index * step, Math.min(end, (index + 1) * step), Math.ceil(vus * ratio)))
    .filter(({ begin, end }) => begin < end);
}

export const GUARD_IMPORT_SNIPPET = 'from pusher_guard import setup_pusher_guard\nsetup_pusher_guard(app)';
