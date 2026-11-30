import { sessionToken } from './supabaseClient.js';

let deviceId;
export function getDeviceId() {
  if (deviceId) return deviceId;
  try {
    deviceId = window.localStorage.getItem('pusher.operator-device');
  } catch { /* Private browsing may restrict storage. */ }
  if (!deviceId) {
    deviceId = 'DEV-' + Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('');
    try { window.localStorage.setItem('pusher.operator-device', deviceId); } catch { /* Tab lifetime applies. */ }
  }
  return deviceId;
}

export function assertLocalApiPath(path) {
  const value = String(path ?? '');
  if (!value.startsWith('/') || value.startsWith('//') || value.includes('\\')) {
    const error = new Error('Local RampPilot requests must target the same loopback origin.');
    error.code = 'non_local_target_rejected';
    throw error;
  }
  return value;
}

export async function operatorRequest(path, { body, token, headers: provided, ...options } = {}) {
  const localPath = assertLocalApiPath(path);
  const headers = new Headers(provided);
  const bearer = token === undefined ? await sessionToken() : token;
  if (bearer) headers.set('Authorization', `Bearer ${bearer}`);
  headers.set('X-Pusher-Device-ID', getDeviceId());
  if (body !== undefined) headers.set('Content-Type', 'application/json');
  let response;
  try {
    response = await fetch(localPath, { ...options, headers, cache: 'no-store', body: body === undefined ? undefined : JSON.stringify(body) });
  } catch (cause) {
    if (cause?.name === 'AbortError') throw cause;
    const error = new Error('Local RampPilot service is unavailable. Execution stays on this PC with no hosted fallback.');
    error.code = 'local_engine_unavailable';
    throw error;
  }
  if (response.ok) return response;
  const payload = await response.json().catch(() => null);
  if (response.status === 503 && payload?.error === 'backend_unavailable') {
    const error = new Error(payload?.detail || 'Local RampPilot service is unavailable. Start the local service and retry.');
    error.status = 503;
    error.code = 'local_engine_unavailable';
    throw error;
  }
  const detail = payload?.detail?.detail ?? payload?.detail;
  const message = typeof detail === 'string' && detail
    ? detail
    : Array.isArray(detail) && detail[0]?.loc?.[1]
      ? `Check the ${String(detail[0].loc[1]).replaceAll('_', ' ')} field.`
      : `Request failed (HTTP ${response.status}).`;
  const retryAt = payload?.code === 'load_test_quota_exceeded' && Number.isFinite(payload.retry_at)
    ? new Date(payload.retry_at * 1000)
    : null;
  const error = new Error(retryAt ? `${message} Next slot opens ${retryAt.toLocaleString()}.` : message);
  error.status = response.status;
  throw error;
}

export async function api(path, options) {
  return (await operatorRequest(path, options)).json();
}

export function downloadBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Copy plain text via the browser clipboard API, surfacing a clear error if blocked. */
export async function copyText(text) {
  if (!navigator?.clipboard?.writeText) {
    throw new Error('Clipboard access is unavailable in this browser.');
  }
  await navigator.clipboard.writeText(String(text));
}

/** Save a blob via overwrite-capable Save Picker when available, falling back to browser download. */
export async function saveBlobAs(blob, name) {
  if (typeof window !== 'undefined' && typeof window.showSaveFilePicker === 'function') {
    try {
      const handle = await window.showSaveFilePicker({
        suggestedName: name,
        types: [{ description: 'Python file', accept: { 'text/x-python': ['.py'] } }],
      });
      const writable = await handle.createWritable();
      await writable.write(blob);
      await writable.close();
      return 'picked';
    } catch (error) {
      if (error?.name === 'AbortError') return 'cancelled';
    }
  }
  downloadBlob(blob, name);
  return 'downloaded';
}

export async function downloadReport(runId, type) {
  const suffix = type === 'pdf' ? 'pdf' : 'export';
  const response = await operatorRequest(`/api/reports/${encodeURIComponent(runId)}/${suffix}`);
  const filename = response.headers.get('Content-Disposition')?.match(/filename="([A-Za-z0-9_.-]+)"/)?.[1];
  downloadBlob(await response.blob(), filename || `pusher-report.${type}`);
}
