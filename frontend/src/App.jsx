import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { api } from './lib/operatorApi.js';
import { retainOperator } from './lib/operatorSession.js';
import { recoveryCallback, supabase } from './lib/supabaseClient.js';
import DesktopUpdateNotice from './components/DesktopUpdateNotice.jsx';

const AuthPage = lazy(() => import('./pages/AuthPage.jsx'));
const AccountPage = lazy(() => import('./pages/AccountPage.jsx'));
const Workspace = lazy(() => import('./pages/Workspace.jsx'));
const OFFLINE_KEY = 'pusher.offline';

function readOfflineChoice() {
  try { return sessionStorage.getItem(OFFLINE_KEY) === 'enabled'; } catch { return false; }
}

function saveOfflineChoice(enabled) {
  try {
    if (enabled) sessionStorage.setItem(OFFLINE_KEY, 'enabled');
    else sessionStorage.removeItem(OFFLINE_KEY);
  } catch { /* The active tab can still continue offline. */ }
}

function useOperator(enabled) {
  const [state, setState] = useState({ loading: enabled, operator: null, offline: null, factorId: null, error: '' });
  const invalidate = useRef(null);
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    let revision = 0;
    let retryTimer;
    invalidate.current = () => { revision += 1; clearTimeout(retryTimer); };
    async function reconcile(session) {
      clearTimeout(retryTimer);
      const current = ++revision;
      const subject = session?.user?.id ?? null;
      const next = { loading: false, operator: null, offline: null, factorId: null, error: '', subject };
      let failure;
      try {
        if (session?.access_token) {
          const { data, error } = await supabase.auth.mfa.getAuthenticatorAssuranceLevel();
          if (error) throw error;
          if (data.currentLevel === 'aal1' && data.nextLevel === 'aal2') {
            const factors = await supabase.auth.mfa.listFactors();
            if (factors.error) throw factors.error;
            next.factorId = factors.data.totp.find(factor => factor.status === 'verified')?.id;
            if (!next.factorId) throw new Error('This session needs an authenticator challenge.');
          } else {
            const operator = await api('/api/session', { token: session.access_token, signal: AbortSignal.timeout(5000) });
            if (active && current === revision) saveOfflineChoice(false);
            next.operator = operator;
          }
        } else {
          const localSession = await api('/api/session', { token: '', signal: AbortSignal.timeout(5000) });
          if (localSession.offline) {
            next.offline = localSession;
            if (readOfflineChoice()) next.operator = localSession;
          }
        }
      } catch (error) {
        failure = error;
        if (error?.code === 'local_engine_unavailable' || error?.name === 'TimeoutError' || error.status >= 500) {
          next.error = 'Reconnecting to the RampPilot service on this PC…';
          if (active && current === revision) retryTimer = setTimeout(() => void reconcile(session), 3000);
        } else if (session || error.status !== 401) {
          next.error = error.status ? error.message : 'Pusher could not check your session. Check the connection and retry.';
        }
      }
      if (active && current === revision) setState(previous => retainOperator(previous, next, subject, failure));
    }

    const subscription = supabase?.auth.onAuthStateChange((_event, session) => {
      invalidate.current?.();
      const eventRevision = revision;
      window.setTimeout(() => { if (active && eventRevision === revision) void reconcile(session); }, 0);
    });
    if (!supabase) void reconcile(null);
    return () => {
      active = false;
      invalidate.current?.();
      invalidate.current = null;
      subscription?.data.subscription.unsubscribe();
    };
  }, [enabled]);

  return {
    ...state,
    continueOffline() {
      saveOfflineChoice(true);
      setState(current => ({ ...current, operator: current.offline }));
    },
    async signOut(scope = 'local') {
      if (state.operator && !state.operator.offline && supabase) {
        const { error } = await supabase.auth.signOut({ scope });
        if (error && error.status !== 401 && error.status !== 403) throw error;
      }
      saveOfflineChoice(false);
      invalidate.current?.();
      setState(current => ({ ...current, operator: null, factorId: null, error: '' }));
    },
  };
}

export default function App() {
  const pathname = window.location.pathname;
  const state = useOperator(pathname === '/' && !recoveryCallback);
  let page;
  if (recoveryCallback || ['/auth/forgot', '/terms'].includes(pathname)) {
    page = <AccountPage path={recoveryCallback ? '/auth/recovery' : pathname} />;
  } else if (pathname !== '/') {
    page = <main className="account-frame"><section className="panel"><h1>Page unavailable</h1><a href="/">Open Pusher</a></section></main>;
  } else if (state.loading) {
    page = <main className="account-frame" role="status">Checking your session…</main>;
  } else if (state.operator) {
    page = <Workspace key={state.operator.user_id} operator={state.operator} signOut={state.signOut} sessionError={state.error} />;
  } else if (state.error.startsWith('Reconnecting')) {
    page = <main className="account-frame" role="status">{state.error}</main>;
  } else {
    page = <AuthPage state={state} />;
  }
  return (
    <>
      {pathname === '/' && !recoveryCallback && <DesktopUpdateNotice />}
      <Suspense fallback={<main className="account-frame" role="status">Loading Pusher…</main>}>{page}</Suspense>
    </>
  );
}
