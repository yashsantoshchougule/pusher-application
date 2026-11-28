import { useState, useSyncExternalStore } from 'react';
import AuthFrame from '../components/AuthFrame.jsx';
import { recoverySnapshot, subscribeRecovery, supabase } from '../lib/supabaseClient.js';

function Terms() {
  return (
    <AuthFrame title="Terms of use">
      <article className="prose">
        <h2>Authorized testing</h2>
        <p>Use the console only for systems you own or have explicit permission to test. Verify ownership, agree on test limits with the system owner, and stop a run if service health degrades.</p>
        <h2>Data handled by Pusher</h2>
        <p>Pusher retains operator profile data, saved settings, verification state, and run metrics. Raw journey credentials and target query strings stay in memory. Keep secrets out of project names and URL paths.</p>
        <h2>Your controls</h2>
        <p>Use Operator Profile to export your data or request account deletion. The safety revocation record for a burned Guard is retained to prevent reuse.</p>
        <a href="/">Back to sign-in</a>
      </article>
    </AuthFrame>
  );
}

export default function AccountPage({ path }) {
  const reset = path === '/auth/recovery';
  const recovery = useSyncExternalStore(subscribeRecovery, recoverySnapshot);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  if (path === '/terms') return <Terms />;

  async function submit(event) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    setBusy(true);
    setMessage('');
    try {
      if (reset) {
        const password = fields.get('password');
        if (password !== fields.get('confirm')) throw new Error('The passwords do not match.');
        const { data, error } = await supabase.auth.getUser();
        if (error || data.user?.id !== recovery.userId || recoverySnapshot() !== recovery) {
          throw new Error('This reset link has expired. Request a new link.');
        }
        const result = await supabase.auth.updateUser({ password });
        if (result.error) throw result.error;
        await supabase.auth.signOut({ scope: 'local' });
        location.replace('/');
      } else {
        const { error } = await supabase.auth.resetPasswordForEmail(fields.get('email').trim(), {
          redirectTo: new URL('/auth/recovery', location.origin).href,
        });
        if (error && error.code !== 'user_not_found') throw new Error('The reset request could not be sent. Try again shortly.');
        setMessage('If this address has an account, you’ll receive a reset email.');
      }
    } catch (error) {
      setMessage(error.message || 'Password recovery failed.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthFrame title={reset ? 'Set a new password' : 'Reset your password'}>
      {message && <p className="notice" role="status">{message}</p>}
      {!supabase && <p>Cloud password recovery is unavailable in this environment.</p>}
      {supabase && reset && !recovery.ready && <p role="status">{recovery.checked ? 'This reset link is unavailable.' : 'Checking your reset link…'}</p>}
      {supabase && (!reset || recovery.ready) && (
        <form className="stack" onSubmit={submit}>
          {reset ? (
            <>
              <label>New password<input type="password" name="password" autoComplete="new-password" minLength={8} required /></label>
              <label>Confirm password<input type="password" name="confirm" autoComplete="new-password" minLength={8} required /></label>
            </>
          ) : <label>Email address<input type="email" name="email" autoComplete="email" required /></label>}
          <button className="primary" disabled={busy}>{busy ? 'Please wait…' : reset ? 'Save password' : 'Send reset email'}</button>
        </form>
      )}
      <div className="auth-links"><a href="/">Back to sign-in</a>{reset && <a href="/auth/forgot">Request a new link</a>}</div>
    </AuthFrame>
  );
}
