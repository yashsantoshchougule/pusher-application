import { useState } from 'react';
import { Feedback, useAction } from './ConsoleUI.jsx';
import { api } from '../lib/operatorApi.js';

export default function PersistenceQueue() {
  const [state, setState] = useState('pending');
  const [entries, setEntries] = useState(null);
  const action = useAction();

  async function refresh(filter) {
    const result = await api('/api/admin/dlq?' + new URLSearchParams({ state: filter }));
    setEntries(result.entries);
  }

  return <details className="panel account-data">
    <summary>Failed persistence queue</summary>
    <div className="section-stack">
      <div className="actions">
        <label>Status <select value={state} disabled={action.busy} onChange={event => {
          const next = event.target.value;
          setState(next);
          setEntries(null);
          void action.run(() => refresh(next));
        }}><option value="pending">Pending</option><option value="dead">Dead</option><option value="replayed">Replayed</option></select></label>
        <button type="button" disabled={action.busy} onClick={() => action.run(() => refresh(state))}>Refresh</button>
      </div>
      <Feedback error={action.error} message={action.message} />
      {entries && (entries.length ? <div className="table-scroll"><table>
        <thead><tr>{['Entry', 'Type', 'Attempts', 'Last retry', 'Action'].map(label => <th key={label} scope="col">{label}</th>)}</tr></thead>
        <tbody>{entries.map(entry => <tr key={entry.id}>
          <th scope="row">{entry.id}</th><td>{entry.entity_type}</td><td>{entry.retry_count}</td>
          <td>{entry.last_retry_at ? new Date(entry.last_retry_at).toLocaleString() : '—'}</td>
          <td>{entry.status !== 'replayed' && <button type="button" disabled={action.busy} onClick={() => action.run(async () => {
            const result = await api(`/api/admin/dlq/${entry.id}/retry`, { method: 'POST' });
            await refresh(state);
            return result;
          }, result => `Retry status: ${result.status}.`)}>Retry entry {entry.id}</button>}</td>
        </tr>)}</tbody>
      </table></div> : <p>No entries match this status.</p>)}
    </div>
  </details>;
}
