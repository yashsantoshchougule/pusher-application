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
  };
}

export function ramBudgetLimit(capacity) {
  return Math.min(capacity.max_safe_ram_mb, capacity.per_tenant_max_ram_mb, capacity.max_ram_budget_mb);
}

export function virtualUserLimit(capacity, ram) {
  const memoryCap = Math.floor((Number(ram) - capacity.base_engine_ram_mb) / capacity.ram_per_vu_mb);
  return Math.max(0, Math.min(memoryCap, capacity.per_tenant_max_vus, capacity.max_worker_vus));
}

export function cloneTrafficFields(staged, cloned) {
  const { capacity } = staged;
  const fields = trafficFields({ ...staged, ...cloned });
  fields.mode = Object.hasOwn(TRAFFIC_MODES, fields.mode) ? fields.mode : staged.mode;
  fields.ram_limit_mb = Math.max(51, Math.min(fields.ram_limit_mb, ramBudgetLimit(capacity)));
  fields.virtual_users = Math.max(1, Math.min(fields.virtual_users, virtualUserLimit(capacity, fields.ram_limit_mb)));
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

export function recordPoint(points, snapshot) {
  if (!snapshot?.run_id) return points;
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

export function clockLabel(seconds, withHours = true) {
  const whole = Math.max(0, Math.floor(seconds || 0));
  const hours = Math.floor(whole / 3600);
  const minutes = Math.floor(whole / 60);
  const text = [withHours ? minutes % 60 : minutes, whole % 60];
  if (withHours) text.unshift(hours);
  return text.map(value => String(value).padStart(2, '0')).join(':');
}

export function trafficSchedule({ mode, virtual_users, duration_sec }, schedule) {
  const vus = Number(virtual_users);
  const end = Number(duration_sec);
  if (!schedule || !Number.isInteger(vus) || vus < 1 || !Number.isInteger(end) || end < 5 || end > 3600) return [];
  const phase = (begin, end, vus, next) => ({ begin, end, vus, next });
  if (mode === 'steady_crowd') return [phase(0, end, vus)];
  if (mode === 'soak_run') return [phase(0, end, Math.ceil(vus * 0.8))];
  if (mode === 'stress_ladder') return [phase(0, end, Math.ceil(vus * 0.1), vus)];
  if (mode === 'spike_test') {
    const base = Math.ceil(vus * 0.25);
    return [phase(0, end * 0.3, base), phase(end * 0.3, end * 0.7, vus), phase(end * 0.7, end, base)];
  }
  if (mode === 'capacity_rush') {
    const warmup = schedule.rush_warmup_seconds;
    const start = Math.min(vus, Math.max(schedule.rush_warmup_min_vus, Math.ceil(vus * schedule.rush_warmup_ratio)));
    return [phase(0, warmup, start), phase(warmup, end, start, vus)];
  }
  const step = Math.max(schedule.step_min_seconds, end / schedule.step_ratios.length);
  return schedule.step_ratios.map((ratio, index) => phase(index * step, Math.min(end, (index + 1) * step), Math.ceil(vus * ratio)))
    .filter(({ begin, end }) => begin < end);
}
