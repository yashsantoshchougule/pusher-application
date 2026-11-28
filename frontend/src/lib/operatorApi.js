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

export async function operatorRequest(path, { body, token, headers: provided, ...options } = {}) {
  const headers = new Headers(provided);
  const bearer = token === undefined ? await sessionToken() : token;
  if (bearer) headers.set('Authorization', `Bearer ${bearer}`);
  headers.set('X-Pusher-Device-ID', getDeviceId());
  if (body !== undefined) headers.set('Content-Type', 'application/json');
  const response = await fetch(path, { ...options, headers, cache: 'no-store', body: body === undefined ? undefined : JSON.stringify(body) });
  if (response.ok) return response;
  const payload = await response.json().catch(() => null);
  const detail = payload?.detail?.detail ?? payload?.detail;
  const message = typeof detail === 'string' && detail
    ? detail
    : Array.isArray(detail) && detail[0]?.loc?.[1]
      ? `Check the ${String(detail[0].loc[1]).replaceAll('_', ' ')} field.`
      : `Request failed (HTTP ${response.status}).`;
  const error = new Error(message);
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

export async function downloadReport(runId, type) {
  const suffix = type === 'pdf' ? 'pdf' : 'export';
  const response = await operatorRequest(`/api/reports/${encodeURIComponent(runId)}/${suffix}`);
  const filename = response.headers.get('Content-Disposition')?.match(/filename="([A-Za-z0-9_.-]+)"/)?.[1];
  downloadBlob(await response.blob(), filename || `pusher-report.${type}`);
}
