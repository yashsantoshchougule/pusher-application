import { useEffect, useRef, useState } from 'react';
import { Eye, EyeOff, Github } from 'lucide-react';
import AuthFrame from '../components/AuthFrame.jsx';
import { oauthOptions, savePendingOAuthTerms, signupOptions } from '../lib/authSignup.js';
import { signInWithDesktopBrowser } from '../lib/desktopOAuth.js';
import { createDesktopOAuthAuth, supabase } from '../lib/supabaseClient.js';

async function loadOAuthConfig(signal) {
  const response = await fetch('/api/auth/oauth/config', { cache: 'no-store', signal });
  if (!response.ok) throw new Error('RampPilot could not check sign-in settings. Try again.');
  return response.json();
}

function GoogleMark() {
  return <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true">
    <path fill="#4285f4" d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z" />
    <path fill="#34a853" d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z" />
    <path fill="#fbbc05" d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.06H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.94l2.81-2.19.85-.66z" />
    <path fill="#ea4335" d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.06l3.66 2.85c.87-2.6 3.3-4.53 6.16-4.53z" />
  </svg>;
}

export default function AuthPage({ state }) {
  const [signup, setSignup] = useState(() => new URLSearchParams(location.search).get('view') !== 'login');
  const [hasSwitched, setHasSwitched] = useState(false);
  const [consent, setConsent] = useState(false);
  const [oauthConfig, setOauthConfig] = useState(null);
  const [feedback, setFeedback] = useState(null);
  const [busy, setBusy] = useState(false);
  const [desktopStage, setDesktopStage] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const desktopAttempt = useRef(null);
  const factorId = state.factorId;

  useEffect(() => {
    if (!supabase) return undefined;
    const request = new AbortController();
    loadOAuthConfig(request.signal)
      .then(cfg => { if (!request.signal.aborted && cfg) setOauthConfig(cfg); })
      .catch(() => {});
    return () => {
      request.abort();
      desktopAttempt.current?.abort();
    };
  }, []);

  async function perform(action) {
    setBusy(true);
    setFeedback(null);
    try { await action(); } catch (error) { setFeedback({ error: error.message || 'Sign-in failed. Try again.' }); }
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
            ...credentials, options: signupOptions(data, location.origin),
          })
        : await supabase.auth.signInWithPassword(credentials);
      if (result.error) throw result.error;
      if (signup && !result.data.session) setFeedback({ message: 'Check your email for a confirmation link, then return to sign in.' });
    });
  }

  function oauth(provider) {
    if (busy || desktopAttempt.current) return;
    if (signup && !consent) {
      setFeedback({ error: 'Accept the terms before continuing with an OAuth provider.' });
      return;
    }
    void perform(async () => {
      const config = oauthConfig ?? await loadOAuthConfig(AbortSignal.timeout(5000));
      const termsVersion = consent ? config.terms_version || '1' : null;
      if (config.desktop_browser) {
        const attempt = new AbortController();
        desktopAttempt.current = attempt;
        if (provider !== 'google') setDesktopStage('waiting');
        try {
          await signInWithDesktopBrowser({
            createAuth: createDesktopOAuthAuth, sessionAuth: supabase.auth, origin: location.origin,
            provider, scopes: config.scopes, termsVersion, signal: attempt.signal,
            onCommit: () => { if (provider !== 'google') setDesktopStage('finishing'); },
          });
          if (provider !== 'google' && !attempt.signal.aborted) window.focus();
        } catch (error) {
          if (!attempt.signal.aborted) throw error;
        } finally {
          desktopAttempt.current = null;
          setDesktopStage('');
        }
        return;
      }
      if (termsVersion) savePendingOAuthTerms(termsVersion);
      const { error } = await supabase.auth.signInWithOAuth({
        provider,
        options: oauthOptions(provider, location.origin, config.scopes),
      });
      if (error) throw error;
    });
  }

  function changeMode(next) {
    if (next === signup) return;
    setSignup(next);
    setHasSwitched(true);
    setShowPassword(false);
    setConsent(false);
    setFeedback(null);
  }

  const tabs = supabase && !factorId && <div className="auth-tabs" data-mode={signup ? 'signup' : 'login'} role="group" aria-label="Account access">
    <button type="button" aria-pressed={!signup} disabled={busy} onClick={() => changeMode(false)}>Log In</button>
    <button type="button" aria-pressed={signup} disabled={busy} onClick={() => changeMode(true)}>Sign Up</button>
  </div>;
  const motion = hasSwitched ? (signup ? 'from-right' : 'from-left') : undefined;
  const banner = state.offline && !factorId && <div className="auth-local"><span>Local development session</span><button type="button" className="primary" onClick={state.continueOffline}>Continue offline</button></div>;
  return (
    <AuthFrame artwork={!factorId} banner={banner} tabs={tabs} motion={motion} title={factorId ? 'Verify your login' : signup ? 'Create an account' : 'Welcome back'}>
      {state.error && (
        <div className="stack">
          <p className="notice error" role="alert">{state.error}</p>
          <div className="actions"><button type="button" onClick={() => window.location.reload()}>Retry connection</button></div>
        </div>
      )}
      {feedback && <p className={feedback.error ? 'notice error' : 'notice'} role={feedback.error ? 'alert' : 'status'}>{feedback.error || feedback.message}</p>}
      {desktopStage && <div className="stack">
        <p className="notice" role="status">{desktopStage === 'waiting' ? 'Finish signing in in your browser, then return to RampPilot.' : 'Finishing sign-in…'}</p>
        {desktopStage === 'waiting' && <div className="actions"><button type="button" onClick={() => {
          desktopAttempt.current?.abort();
          setDesktopStage('');
          setFeedback({ message: 'Browser sign-in cancelled. You can try again.' });
        }}>Cancel browser sign-in</button></div>}
      </div>}
      {supabase ? (
        <>
          <form className={factorId ? 'stack' : 'auth-form'} onSubmit={submit}>
            {factorId ? (
              <label>Authenticator code<input name="code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" required /></label>
            ) : (
              <>
                {signup && <div className="form-grid auth-names">
                  <label><span className="sr-only">First name</span><input name="first_name" placeholder="First name" autoComplete="given-name" maxLength={50} required /></label>
                  <label><span className="sr-only">Last name</span><input name="last_name" placeholder="Last name" autoComplete="family-name" maxLength={50} required /></label>
                </div>}
                <label><span className="sr-only">Email address</span><input name="email" type="email" placeholder="Email" autoComplete="email" maxLength={254} required /></label>
                <div>
                  <label htmlFor="auth-password" className="sr-only">Password</label>
                  <div className="auth-password">
                    <input id="auth-password" name="password" placeholder="Enter your password" type={showPassword ? 'text' : 'password'} autoComplete={signup ? 'new-password' : 'current-password'} minLength={signup ? 8 : undefined} required />
                    <button type="button" aria-label={showPassword ? 'Hide password' : 'Show password'} aria-controls="auth-password" onClick={() => setShowPassword(!showPassword)}>
                      {showPassword ? <EyeOff size={20} aria-hidden="true" /> : <Eye size={20} aria-hidden="true" />}
                    </button>
                  </div>
                </div>
                {!signup && <a className="auth-forgot" href="/auth/forgot">Forgot password?</a>}
                {signup && <label className="check auth-consent"><input type="checkbox" checked={consent} onChange={event => setConsent(event.target.checked)} required /><span>I agree to the <a href="/terms" target="_blank" rel="noreferrer">Terms &amp; Conditions</a></span></label>}
              </>
            )}
            <button className="primary auth-submit" disabled={busy || (!factorId && signup && !consent)}>{busy ? 'Please wait…' : factorId ? 'Verify code' : signup ? 'Create account' : 'Log in'}</button>
          </form>
          {factorId ? (
            <button type="button" className="quiet" disabled={busy} onClick={() => perform(async () => {
              const { error } = await supabase.auth.signOut({ scope: 'local' });
              if (error) throw error;
            })}>Use another account</button>
          ) : (
            <>
              <p className="auth-switch">
                {signup ? 'Already have an account?' : 'New to Pusher?'}{' '}
                <button type="button" className="quiet" disabled={busy} onClick={() => changeMode(!signup)}>{signup ? 'Log in' : 'Sign up'}</button>
              </p>
              <div className="auth-providers">
                <p className="auth-provider-label">{signup ? 'Or register with' : 'Or log in with'}</p>
                <div className="auth-provider-buttons">
                  <button type="button" disabled={busy || (signup && !consent)} onClick={() => oauth('google')}><GoogleMark />Google</button>
                  <button type="button" disabled={busy || (signup && !consent)} onClick={() => oauth('github')}><Github size={18} aria-hidden="true" />GitHub</button>
                </div>
              </div>
            </>
          )}
        </>
      ) : <p className="notice" role="status">Cloud sign-in needs the public Supabase settings for this environment.</p>}
    </AuthFrame>
  );
}
