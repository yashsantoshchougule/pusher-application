import { oauthOptions, persistPendingOAuthConsent } from './authSignup.js';

const HANDOFF_PATH = '/api/desktop/oauth';

async function handoff(path, method, payload, signal) {
  const timeout = AbortSignal.timeout(5000);
  const response = await fetch(HANDOFF_PATH + path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
    cache: 'no-store',
    keepalive: path === '/complete',
  });
  if (response.status === 204) return null;
  const result = await response.json();
  if (!response.ok) {
    throw new Error(typeof result.detail === 'string' ? result.detail : 'RampPilot could not connect to its local sign-in service. Try again.');
  }
  return result;
}

export async function signInWithDesktopBrowser({
  createAuth, sessionAuth, origin, provider, scopes, termsVersion, signal, onCommit,
}) {
  const nonce = crypto.randomUUID().replaceAll('-', '');
  const key = crypto.randomUUID().replaceAll('-', '');
  const auth = createAuth(nonce, signal);
  let launchRequested = false;
  let receivedResult = false;
  let completionRequested = false;
  try {
    const { data, error } = await auth.signInWithOAuth({
      provider,
      options: {
        ...oauthOptions(provider, origin, scopes),
        redirectTo: `${origin}${HANDOFF_PATH}/callback/${nonce}`,
        queryParams: { prompt: 'select_account' },
        skipBrowserRedirect: true,
      },
    });
    if (error) throw error;
    signal.throwIfAborted();
    launchRequested = true;
    await handoff('', 'POST', { nonce, key, url: data.url });

    while (true) {
      signal.throwIfAborted();
      const result = await handoff('/status', 'POST', { key }, signal);
      if (result.status === 'waiting') {
        await new Promise(resolve => setTimeout(resolve, 750));
        continue;
      }
      receivedResult = true;
      if (result.status === 'closed') throw new Error('The Google sign-in window closed. Select Google to try again.');
      if (result.status !== 'ready' || !result.code) throw new Error('Sign-in did not finish in the browser. Try again.');
      const exchanged = await auth.exchangeCodeForSession(result.code, { flowId: data.flowId });
      if (exchanged.error || !exchanged.data.session) {
        throw new Error('RampPilot could not finish browser sign-in. Try again in RampPilot.');
      }
      signal.throwIfAborted();
      const session = exchanged.data.session;
      if (termsVersion) {
        await persistPendingOAuthConsent(auth, session, () => termsVersion, () => {});
      }
      const existing = await sessionAuth.getSession();
      if (existing.error) throw existing.error;
      signal.throwIfAborted();
      if (existing.data.session) return;
      onCommit();
      const accepted = await sessionAuth.setSession({
        access_token: session.access_token,
        refresh_token: session.refresh_token,
      });
      if (accepted.error) throw accepted.error;
      if (provider === 'google') {
        if (!accepted.data?.session) throw new Error('RampPilot could not finish Google sign-in. Try again.');
        completionRequested = true;
        void handoff('/complete', 'POST', { key }).catch(() => {});
      }
      return;
    }
  } finally {
    if (launchRequested && (provider === 'google' ? !completionRequested : !receivedResult)) {
      void handoff('', 'DELETE', { key }).catch(() => {});
    }
    await auth.dispose();
  }
}
