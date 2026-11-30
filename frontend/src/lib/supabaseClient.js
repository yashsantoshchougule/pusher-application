import { createClient } from '@supabase/supabase-js';

const env = import.meta.env ?? {};
export const recoveryCallback = typeof window !== 'undefined' && (
  window.location.pathname === '/auth/recovery' || new URLSearchParams(window.location.hash.slice(1)).get('type') === 'recovery'
);
const url = env.VITE_SUPABASE_URL?.trim();
const key = env.VITE_SUPABASE_ANON_KEY?.trim();
export const supabase = url && key ? buildClient() : null;

export function createDesktopOAuthAuth(attemptId, signal) {
  return createClient(url, key, {
    global: {
      fetch: (input, options = {}) => fetch(input, {
        ...options,
        signal: AbortSignal.any([signal, AbortSignal.timeout(15000), options.signal].filter(Boolean)),
      }),
    },
    auth: {
      flowType: 'pkce',
      persistSession: false,
      autoRefreshToken: false,
      detectSessionInUrl: false,
      storageKey: `ramppilot-desktop-oauth-${attemptId}`,
    },
  }).auth;
}

function buildClient() {
  try {
    return createClient(url, key, {
      auth: {
        persistSession: !recoveryCallback,
        autoRefreshToken: !recoveryCallback,
        detectSessionInUrl: true,
        storageKey: recoveryCallback ? 'pusher-recovery-session' : 'pusher-operator-session',
      },
    });
  } catch {
    return null;
  }
}

let recovery = { ready: false, checked: false, userId: null };
const listeners = new Set();
if (supabase && recoveryCallback) {
  supabase.auth.onAuthStateChange((event, session) => {
    if (event === 'PASSWORD_RECOVERY' && session?.user?.id) {
      recovery = { ready: true, checked: true, userId: session.user.id };
    } else if ((!recovery.ready && event === 'INITIAL_SESSION') || event === 'SIGNED_OUT') {
      recovery = { ready: false, checked: true, userId: null };
    } else {
      return;
    }
    for (const listener of listeners) listener();
  });
}

export function recoverySnapshot() {
  return recovery;
}

export function subscribeRecovery(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export async function sessionToken() {
  if (!supabase || recoveryCallback) return '';
  const { data, error } = await supabase.auth.getSession();
  if (error) throw error;
  return data.session?.access_token ?? '';
}
