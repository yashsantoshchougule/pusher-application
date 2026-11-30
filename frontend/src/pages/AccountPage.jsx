import { useState, useSyncExternalStore } from 'react';
import AuthFrame from '../components/AuthFrame.jsx';
import { resetRecoveryPassword } from '../lib/authRecovery.js';
import { recoverySnapshot, subscribeRecovery, supabase } from '../lib/supabaseClient.js';
import TermsPage from './TermsPage.jsx';

export default function AccountPage({ path }) {
  const reset = path === '/auth/recovery';
  const recovery = useSyncExternalStore(subscribeRecovery, recoverySnapshot);
  const [message, setMessage] = useState('');
  const [feedbackError, setFeedbackError] = useState('');
  const [busy, setBusy] = useState(false);
  if (path === '/terms') return <TermsPage />;

  async function submit(event) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    setBusy(true);
    setMessage('');
    setFeedbackError('');
    try {
      if (reset) {
        if (!await resetRecoveryPassword(supabase.auth, recoverySnapshot, fields.get('password'), fields.get('confirm'))) {
          // Navigation disposes the recovery-only client when sign-out is unavailable.
          location.replace('/?view=login');
          return;
        }
        setMessage('Password updated. Log in with your new password.');
      } else {
        const { error } = await supabase.auth.resetPasswordForEmail(fields.get('email').trim(), {
          redirectTo: new URL('/auth/recovery', location.origin).href,
        });
        if (error && error.code !== 'user_not_found') throw new Error('The reset request could not be sent. Try again shortly.');
        setMessage('If this address has an account, you’ll receive a reset email.');
      }
    } catch (error) {
      setFeedbackError(error.message || 'Password recovery failed.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthFrame title={reset ? 'Choose a new password' : 'Reset your password'}>
      {message && <p className="notice" role="status">{message}</p>}
      {feedbackError && <p className="notice error" role="alert">{feedbackError}</p>}
      {!supabase && <p>Cloud password recovery is unavailable in this environment.</p>}
      {supabase && reset && !message && !busy && !recovery.ready && (recovery.checked
        ? <p className="notice error" role="alert">This reset link is invalid or has expired.</p>
        : <p role="status">Checking your reset link…</p>)}
      {supabase && !message && (!reset || recovery.ready) && (
        <form className="stack" onSubmit={submit}>
          {reset ? (
            <>
              <label>New password<input type="password" name="password" autoComplete="new-password" minLength={8} required /></label>
              <label>Confirm password<input type="password" name="confirm" autoComplete="new-password" minLength={8} required /></label>
            </>
          ) : <label>Email address<input type="email" name="email" autoComplete="email" required /></label>}
          <button className="primary" disabled={busy}>{busy ? 'Please wait…' : reset ? 'Save new password' : 'Send reset link'}</button>
        </form>
      )}
      <div className="auth-links"><a href="/?view=login">Back to sign-in</a>{reset && !message && <a href="/auth/forgot">Request a new link</a>}</div>
    </AuthFrame>
  );
}
