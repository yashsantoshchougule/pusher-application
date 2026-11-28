import assert from 'node:assert/strict';
import { once } from 'node:events';
import { createServer as createHttpServer } from 'node:http';
import { fileURLToPath } from 'node:url';
import { createServer as createViteServer } from '../../../frontend/node_modules/vite/dist/node/index.js';

const host = '127.0.0.1';
const frontend = fileURLToPath(new URL('../../../frontend/', import.meta.url));
process.chdir(frontend);
const backend = createHttpServer((request, response) => {
  const failed = request.url === '/api/fixture-error';
  response.writeHead(failed ? 500 : 200, {
    'Content-Type': 'application/json',
    'X-Request-ID': 'fixture-request',
  });
  response.end(JSON.stringify(failed ? { detail: 'Fixture backend error.' } : { status: 'ready' }));
});

async function listenOn(port) {
  const started = once(backend, 'listening');
  backend.listen(port, host);
  await started;
  return backend.address().port;
}

function closeBackend() {
  if (!backend.listening) return Promise.resolve();
  return new Promise((resolve, reject) => backend.close(error => error ? reject(error) : resolve()));
}

const backendPort = await listenOn(0);
await closeBackend();
process.env.PUSHER_DEV_API_ORIGIN = `http://${host}:${backendPort}`;
const vite = await createViteServer({
  root: frontend,
  configFile: fileURLToPath(new URL('../../../frontend/vite.config.js', import.meta.url)),
  logLevel: 'silent',
  server: { host, port: 0, strictPort: true },
});

try {
  await vite.listen();
  const origin = `http://${host}:${vite.httpServer.address().port}`;
  const request = path => fetch(origin + path, { signal: AbortSignal.timeout(3000) });
  assert.equal((await request('/')).status, 200);
  for (const route of ['/api/history', '/healthz', '/readyz']) {
    const unavailable = await request(route);
    assert.equal(unavailable.status, 503);
    assert.equal(unavailable.headers.get('cache-control'), 'no-store');
    assert.equal((await unavailable.json()).error, 'backend_unavailable');
  }

  await listenOn(backendPort);
  const recovered = await request('/api/history');
  assert.equal(recovered.status, 200);
  assert.equal(recovered.headers.get('x-request-id'), 'fixture-request');
  assert.deepEqual(await recovered.json(), { status: 'ready' });
  const realFailure = await request('/api/fixture-error');
  assert.equal(realFailure.status, 500);
  assert.equal(realFailure.headers.get('x-request-id'), 'fixture-request');
  assert.deepEqual(await realFailure.json(), { detail: 'Fixture backend error.' });
  console.log('Verified proxy outage, recovery, and genuine backend 500 handling.');
} finally {
  await vite.close();
  await closeBackend();
}
