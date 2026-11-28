import { Component } from 'react';

export default class ErrorBoundary extends Component {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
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
