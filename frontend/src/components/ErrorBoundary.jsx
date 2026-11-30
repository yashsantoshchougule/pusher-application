import { Component } from 'react';
import { operatorRequest } from '../lib/operatorApi.js';

export default class ErrorBoundary extends Component {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch() {
    const { view } = this.props;
    if (view) void operatorRequest('/api/system/frontend-failure', { method: 'POST', body: { view } }).catch(() => {});
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <section className="panel recovery-error" role="alert">
        <h2>This view could not load</h2>
        <p>Reload Pusher to reconnect to your session.</p>
        <button type="button" className="primary" onClick={() => window.location.reload()}>Reload console</button>
      </section>
    );
  }
}
