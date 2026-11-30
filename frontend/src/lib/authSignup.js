export const MINIMAL_OAUTH_SCOPES = {
  google: 'openid email profile',
  github: 'read:user user:email',
};
const OAUTH_TERMS_KEY = 'pusher.oauth.terms_version';

export function signupOptions(fields, origin) {
  const firstName = String(fields.get('first_name') ?? '').trim();
  const lastName = String(fields.get('last_name') ?? '').trim();
  if (!firstName || !lastName || firstName.length > 50 || lastName.length > 50) {
    throw new Error('Enter your first and last names using up to 50 characters each.');
  }
  return {
    emailRedirectTo: new URL('/', origin).href,
    data: { first_name: firstName, last_name: lastName, terms_version: '1' },
  };
}

/** Build OAuth redirect options enforcing minimal identity scopes (Clause #57). */
export function oauthOptions(provider, origin, serverScopes = null) {
  const key = String(provider || '').toLowerCase();
  const scope = serverScopes?.[key] || MINIMAL_OAUTH_SCOPES[key];
  if (!scope) throw new Error('Unsupported OAuth provider.');
  return {
    redirectTo: new URL('/', origin).href,
    scopes: scope,
  };
}

export function savePendingOAuthTerms(version = '1') {
  try { sessionStorage.setItem(OAUTH_TERMS_KEY, String(version || '1')); } catch { /* Best-effort tab state. */ }
}

/** Persist accepted /terms version into Supabase user_metadata after an OAuth callback. */
export async function persistPendingOAuthConsent(
  authApi,
  session,
  readPending = () => { try { return sessionStorage.getItem(OAUTH_TERMS_KEY); } catch { return null; } },
  clearPending = () => { try { sessionStorage.removeItem(OAUTH_TERMS_KEY); } catch { /* Best-effort tab cleanup. */ } },
) {
  const version = readPending();
  if (!version) return false;
  if (session?.user?.user_metadata?.terms_version) {
    clearPending();
    return false;
  }
  if (!authApi?.updateUser) return false;
  const { error } = await authApi.updateUser({
    data: { terms_version: String(version), terms_accepted_at: new Date().toISOString() },
  });
  if (error) throw error;
  clearPending();
  return true;
}
