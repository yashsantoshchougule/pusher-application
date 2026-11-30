export function acceptSnapshot(previous, next) {
  if (!next?.run_id || !Number.isSafeInteger(next.status_revision) || !Number.isFinite(next.started_at)) return previous;
  if (previous?.run_id === next.run_id && next.status_revision <= previous.status_revision) return previous;
  if (previous && next.started_at < previous.started_at) return previous;
  return next;
}

export function socketSettings(location, token) {
  const protocol = location.protocol === 'https:' ? 'wss' : 'ws';
  return { url: `${protocol}://${location.host}/api/load/ws`, protocols: token ? ['bearer', token] : [] };
}

export function watchRun({ request, token, onSnapshot, onConnection, offline }) {
  let closed = false;
  let latest = null;
  let socket;
  let pollTimer;
  let retryTimer;
  let inFlight;
  let lastFrameAt = 0;
  let needsTimeline = true;

  function accept(next) {
    const accepted = acceptSnapshot(latest, next);
    if (accepted && accepted !== latest) {
      latest = accepted;
      onSnapshot(accepted);
    }
  }

  async function refresh() {
    if (closed || inFlight) return;
    const controller = new AbortController();
    const atRead = latest;
    inFlight = controller;
    const timeout = setTimeout(() => controller.abort(), 4000);
    try {
      const path = needsTimeline ? '/api/load/status?include_timeline=true' : '/api/load/status';
      const result = await request(path, { signal: controller.signal });
      if (!closed) {
        accept(result.telemetry);
        needsTimeline = !result.telemetry;
        if (!result.telemetry && latest && latest === atRead) {
          latest = null;
          onSnapshot(null);
        }
        if (Date.now() - lastFrameAt >= 2500) onConnection('Polling');
      }
    } catch {
      if (!closed && Date.now() - lastFrameAt >= 2500) onConnection('Unavailable');
    } finally {
      clearTimeout(timeout);
      inFlight = null;
    }
  }

  async function poll() {
    if (Date.now() - lastFrameAt >= 2500) await refresh();
    if (!closed) pollTimer = setTimeout(poll, 1000);
  }

  async function connect() {
    try {
      const bearer = offline ? '' : await token();
      if (closed) return;
      if (!offline && !bearer) throw new Error('Session unavailable');
      const { url, protocols } = socketSettings(window.location, bearer);
      let opened = false;
      const current = socket = new WebSocket(url, protocols);
      current.onopen = () => {
        if (closed || current !== socket) return;
        opened = true;
      };
      current.onmessage = ({ data }) => {
        if (closed || current !== socket) return;
        try {
          const frame = JSON.parse(data);
          if (frame.type === 'auth_expired' || frame.type === 'account_deletion') {
            current.close();
            return;
          }
          lastFrameAt = Date.now();
          onConnection('Live');
          accept(frame);
        } catch { /* Ignore malformed telemetry. */ }
      };
      current.onclose = () => {
        if (closed || current !== socket) return;
        lastFrameAt = 0;
        needsTimeline = true;
        onConnection(opened ? 'Polling' : 'Unavailable');
        void refresh();
        retryTimer = setTimeout(connect, 2000);
      };
      current.onerror = () => current.close();
    } catch {
      if (!closed) {
        onConnection('Unavailable');
        retryTimer = setTimeout(connect, 2000);
      }
    }
  }

  void poll();
  void connect();
  return {
    accept, refresh,
    close() {
      closed = true;
      clearTimeout(pollTimer);
      clearTimeout(retryTimer);
      inFlight?.abort();
      socket?.close();
    },
  };
}
