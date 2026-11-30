import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

const LOOPBACK_HOSTS = new Set(['127.0.0.1', 'localhost', '::1', '[::1]']);

function assertLoopbackOrigin(raw) {
  let parsed;
  try {
    parsed = new URL(raw);
  } catch {
    throw new Error(`Invalid PUSHER_DEV_API_ORIGIN: ${raw}`);
  }
  const host = parsed.hostname.toLowerCase();
  if (!['http:', 'https:'].includes(parsed.protocol) || !LOOPBACK_HOSTS.has(host)) {
    throw new Error(`PUSHER_DEV_API_ORIGIN must point to loopback (127.0.0.1, localhost, or ::1); got ${raw}`);
  }
  return parsed.origin;
}

const apiOrigin = assertLoopbackOrigin(process.env.PUSHER_DEV_API_ORIGIN || 'http://127.0.0.1:8000');

function backendProxy(ws = false) {
  return {
    target: apiOrigin,
    ws,
    configure(proxy) {
      proxy.on('error', (_error, _request, response) => {
        if (typeof response?.writeHead !== 'function' || response.headersSent || response.writableEnded) return;
        response.writeHead(503, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
        response.end(JSON.stringify({
          error: 'backend_unavailable',
          detail: 'Pusher cannot reach the local backend. Start the backend and retry.',
        }));
      });
    },
  };
}

export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 3000,
    strictPort: true,
    watch: { ignored: ['**/.pusher-app-profile/**'] },
    proxy: {
      '/api': backendProxy(true),
      '/healthz': backendProxy(),
      '/readyz': backendProxy(),
    },
  },
  build: {
    rollupOptions: { output: { manualChunks: { supabase: ['@supabase/supabase-js'] } } },
    chunkSizeWarningLimit: 500,
  },
});
