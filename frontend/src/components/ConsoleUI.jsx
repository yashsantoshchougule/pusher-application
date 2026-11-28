import { useState } from 'react';

export function Heading({ title, description, children }) {
  return <header className="view-heading"><div className="console-heading-copy"><h1>{title}</h1>{description && <p>{description}</p>}</div>{children && <div className="actions">{children}</div>}</header>;
}

export function Feedback({ error, message }) {
  if (error) return <p className="notice error" role="alert">{error}</p>;
  if (message) return <p className="notice" role="status">{message}</p>;
  return null;
}

export function useAction() {
  const [state, setState] = useState({ busy: false, error: '', message: '' });
  async function run(action, success = '') {
    setState({ busy: true, error: '', message: '' });
    try {
      const result = await action();
      setState({ busy: false, error: '', message: typeof success === 'function' ? success(result) : success });
      return result;
    } catch (error) {
      setState({ busy: false, error: error.message || 'The request failed. Try again.', message: '' });
      return undefined;
    }
  }
  return { ...state, run };
}

export function Verdict({ value }) {
  const mode = ['PASSED', 'VERIFIED', 'ARMED', 'READY', 'IMPROVED'].includes(value) ? 'success' : ['TRIPPED', 'CIRCUIT_BREAKER', 'UNVERIFIED', 'REVOKED', 'REGRESSED'].includes(value) ? 'error' : ['STOPPING', 'STOPPED', 'ABORTED'].includes(value) ? 'warning' : '';
  const label = value === 'TRIPPED' ? 'circuit breaker' : value?.toLowerCase().replaceAll('_', ' ') || 'idle';
  return <span className={`badge ${mode}`}>{label}</span>;
}
