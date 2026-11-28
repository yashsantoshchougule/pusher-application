import { useState } from 'react';
import AuthFrame from '../components/AuthFrame.jsx';
import { supabase } from '../lib/supabaseClient.js';

export default function AuthPage({ state }) {
  const [signup, setSignup] = useState(false);
  const [consent, setConsent] = useState(false);
  const [feedback, setFeedback] = useState('');
  const [busy, setBusy] = useState(false);
  const factorId = state.factorId;

  async function perform(action) {
    setBusy(true);
    setFeedback('');
    try { await action(); } catch (error) { setFeedback(error.message || 'Sign-in failed. Try again.'); }
    finally { setBusy(false); }
  }

  function submit(event) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    void perform(async () => {
      if (factorId) {
        const { error } = await supabase.auth.mfa.challengeAndVerify({ factorId, code: data.get('code') });
        if (error) throw error;
        return;
      }
      const credentials = { email: data.get('email').trim(), password: data.get('password') };
      const result = signup
        ? await supabase.auth.signUp({
            ...credentials, options: { emailRedirectTo: new URL('/', location.origin).href, data: { terms_version: '1' } },
          })
        : await supabase.auth.signInWithPassword(credentials);
      if (result.error) throw result.error;
      if (signup && !result.data.session) setFeedback('Check your email for a confirmation link, then return to sign in.');
    });
  }

  function oauth(provider) {
    if (!consent) {
      setFeedback('Accept the terms before continuing with an OAuth provider.');
      return;
    }
    void perform(async () => {
      const { error } = await supabase.auth.signInWithOAuth({ provider, options: { redirectTo: new URL('/', location.origin).href } });
      if (error) throw error;
    });
  }

  return (
    <AuthFrame title={factorId ? 'Verify your login' : signup ? 'Create your account' : 'Sign in to Pusher'}>
      {state.error && (
        <div className="stack">
          <p className="notice error" role="alert">{state.error}</p>
          <div className="actions"><button type="button" onClick={() => window.location.reload()}>Retry connection</button></div>
        </div>
      )}
      {feedback && <p className="notice" role="status">{feedback}</p>}
      {supabase ? (
        <>
          <form className="stack" onSubmit={submit}>
            {factorId ? (
              <label>Authenticator code<input name="code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" required /></label>
            ) : (
              <>
                <label>Email address<input name="email" type="email" autoComplete="email" maxLength={254} required /></label>
                <label>Password<input name="password" type="password" autoComplete={signup ? 'new-password' : 'current-password'} minLength={signup ? 8 : undefined} required /></label>
                {signup && <label className="check"><input type="checkbox" checked={consent} onChange={event => setConsent(event.target.checked)} required />I accept the <a href="/terms" target="_blank" rel="noreferrer">terms of use</a>.</label>}
              </>
            )}
            <button className="primary" disabled={busy}>{busy ? 'Please wait…' : factorId ? 'Verify code' : signup ? 'Create account' : 'Sign in'}</button>
          </form>
          {factorId ? (
            <button type="button" className="quiet" disabled={busy} onClick={() => perform(async () => {
              const { error } = await supabase.auth.signOut({ scope: 'local' });
              if (error) throw error;
            })}>Use another account</button>
          ) : (
            <>
              <div className="auth-links">
                <button type="button" className="quiet" onClick={() => { setSignup(!signup); setFeedback(''); }}>{signup ? 'Use an existing account' : 'Create an account'}</button>
                <a href="/auth/forgot">Forgot password?</a>
              </div>
              <div className="auth-providers">
                {!signup && <label className="check"><input type="checkbox" checked={consent} onChange={event => setConsent(event.target.checked)} />I accept the <a href="/terms" target="_blank" rel="noreferrer">terms of use</a> for OAuth.</label>}
                <div className="actions">
                  <button type="button" disabled={busy} onClick={() => oauth('google')}>Google</button>
                  <button type="button" disabled={busy} onClick={() => oauth('github')}>GitHub</button>
                </div>
              </div>
            </>
          )}
        </>
      ) : <p className="muted">Cloud sign-in needs the public Supabase settings for this environment.</p>}
      {state.offline && !factorId && <button type="button" className="offline-button" onClick={state.continueOffline}>Continue offline</button>}
      {!supabase && <a className="terms-link" href="/terms">Terms of use</a>}
    </AuthFrame>
  );
}
