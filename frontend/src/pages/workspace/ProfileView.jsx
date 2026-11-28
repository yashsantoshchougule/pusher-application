import { useState } from 'react';
import { Feedback, Heading, useAction } from '../../components/ConsoleUI.jsx';
import ProfileAvatar from '../../components/ProfileAvatar.jsx';
import { api, downloadBlob, getDeviceId } from '../../lib/operatorApi.js';
import { supabase } from '../../lib/supabaseClient.js';

function AuthenticatorSettings() {
  const [factor, setFactor] = useState(null);
  const action = useAction();
  return (
    <section className="panel section-stack">
      <h2>Authenticator</h2>
      {factor ? (
        <form className="stack" onSubmit={event => {
          event.preventDefault();
          const code = new FormData(event.currentTarget).get('code');
          action.run(async () => {
            const checked = await supabase.auth.mfa.challengeAndVerify({ factorId: factor.id, code });
            if (checked.error) throw checked.error;
            setFactor(null);
          }, 'Authenticator verified.');
        }}>
          <p>Scan the QR code with your authenticator app, then enter its six-digit code.</p>
          <img className="otp-qr" src={factor.totp.qr_code} alt="Scan this QR code with your authenticator app" />
          <details><summary>Enter setup key manually</summary><code>{factor.totp.secret}</code></details>
          <label>Authenticator code<input name="code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" required /></label>
          <div className="actions">
            <button className="primary" disabled={action.busy}>Verify setup</button>
            <button type="button" disabled={action.busy} onClick={() => action.run(async () => {
              const result = await supabase.auth.mfa.unenroll({ factorId: factor.id });
              if (result.error) throw result.error;
              setFactor(null);
            })}>Cancel setup</button>
          </div>
        </form>
      ) : (
        <div className="actions"><button type="button" disabled={action.busy} onClick={() => action.run(async () => {
          const result = await supabase.auth.mfa.enroll({ factorType: 'totp' });
          if (result.error) throw result.error;
          setFactor(result.data);
        })}>Set up authenticator</button></div>
      )}
      <Feedback error={action.error} message={action.message} />
    </section>
  );
}

const PROFILE_FIELDS = [
  ['full_name', 'Full name', 100], ['username', 'Username', 50], ['organization', 'Organization', 100],
  ['role_title', 'Role title', 80], ['github_username', 'GitHub username', 60],
];


export default function ProfileView({ operator, signOut, dark, changeTheme, traffic, setTraffic, setTrafficDraft, profile, setProfile, profileError, loadProfile }) {
  const [edits, setEdits] = useState(null);
  const draft = edits ?? profile;
  const [deleteText, setDeleteText] = useState('');
  const action = useAction();

  function update(field, value) {
    setEdits(current => ({ ...(current ?? profile), [field]: value }));
  }

  function save(event) {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(event.currentTarget));
    void action.run(async () => {
      const next = await api('/api/profile', {
        method: 'PUT', body: { ...data, default_ram_ceiling_mb: Number(draft.default_ram_ceiling_mb) },
      });
      setProfile(next);
      setEdits(null);
      if (!traffic.is_staged) {
        const freshTraffic = await api('/api/traffic/config').catch(() => null);
        if (freshTraffic && !freshTraffic.is_staged) {
          setTraffic(freshTraffic);
          setTrafficDraft(current => ({ ...current, ram_limit_mb: freshTraffic.ram_limit_mb, virtual_users: freshTraffic.virtual_users }));
        }
      }
    }, 'Profile saved.');
  }

  const displayName = profile?.full_name || profile?.username || (operator.offline ? 'Local operator' : 'Pusher operator');
  const github = profile?.github_username?.trim().replace(/^@/, '');
  const githubLink = /^[a-z\d](?:[a-z\d]|-(?=[a-z\d])){0,38}$/i.test(github || '');

  return (
    <>
      <Heading title="Profile" description="Manage your account, appearance, and default run settings.">
        <label className="check summary-pill"><input type="checkbox" role="switch" checked={dark} onChange={event => changeTheme(event.target.checked)} />Dark mode</label>
        <a className="button" href="#dashboard">← Back to dashboard</a>
      </Heading>
      <Feedback error={profileError || action.error} message={action.message} />
      {!profile && (profileError ? <button type="button" onClick={() => loadProfile()}>Retry loading profile</button> : <p role="status">Loading profile…</p>)}
      {profile && draft && <div className="console-grid profile-grid">
        <div className="section-stack start-stack">
          <section className="panel section-stack">
            <div className="profile-identity divided">
              <ProfileAvatar key={profile.avatar_url} url={profile.avatar_url} name={displayName} />
              <div className="stack"><h2 className="word-break">{displayName}</h2>{profile.username && <span className="muted word-break">@{profile.username}</span>}{profile.role_title && <span className="badge">{profile.role_title}</span>}</div>
            </div>
            {profile.bio_notes && <div className="inset-panel"><h3>Operator bio</h3><p className="word-break">{profile.bio_notes}</p></div>}
            <dl className="profile-fields">
              <div><dt>Email</dt><dd>{operator.email || '—'}</dd></div>
              <div><dt>Organization</dt><dd>{profile.organization || '—'}</dd></div>
              <div><dt>GitHub</dt><dd>{githubLink ? <a href={`https://github.com/${github}`} target="_blank" rel="noreferrer">@{github}</a> : profile.github_username || '—'}</dd></div>
              <div><dt>Default RAM</dt><dd>{profile.default_ram_ceiling_mb} MB</dd></div>
              <div><dt>Device ID</dt><dd className="mono">{getDeviceId()}</dd></div>
            </dl>
            {profile.updated_at && <small>Saved {new Date(profile.updated_at).toLocaleString()}</small>}
          </section>
          <section className="panel section-stack">
            <div className="section-title divided"><h2>Account session and access</h2><span className="badge success">{operator.offline ? 'Local sandbox' : 'Authenticated'}</span></div>
            <dl className="profile-fields">
              <div><dt>Signed in as</dt><dd>{operator.email || 'Local operator'}</dd></div>
              <div><dt>User ID</dt><dd className="mono account-id" title={operator.user_id}>{operator.user_id}</dd></div>
              {!operator.offline && <div><dt>Session assurance</dt><dd>{operator.mfa_verified ? 'Authenticator verified' : 'Single-factor sign-in'}</dd></div>}
            </dl>
            <button type="button" className="danger" disabled={action.busy} onClick={() => action.run(() => signOut())}>Sign out</button>
            {!operator.offline && <>
              <button type="button" disabled={action.busy} onClick={() => action.run(() => signOut())}>Log in with another account →</button>
              <button type="button" disabled={action.busy} onClick={() => action.run(() => signOut('global'))}>Sign out all devices</button>
            </>}
          </section>
          <section className="panel section-stack"><h2 className="divided">Engine resource model</h2><dl className="profile-fields"><div><dt>Base engine RAM</dt><dd>{traffic.capacity.base_engine_ram_mb} MB</dd></div><div><dt>RAM per virtual user</dt><dd>{traffic.capacity.ram_per_vu_mb} MB</dd></div></dl></section>
        </div>
        <form className="panel section-stack start-stack" onSubmit={save}>
          <div className="section-title divided"><h2>Edit profile information</h2><span className="muted">Saved to your operator profile</span></div>
          <div className="form-grid">
            {PROFILE_FIELDS.map(([field, label, limit]) => <label key={field}>{label}<input name={field} maxLength={limit} value={draft[field] || ''} onChange={event => update(field, event.target.value)} /></label>)}
            <label>Sign-in email<input readOnly type="email" value={operator.email || ''} placeholder={operator.offline ? 'Local sandbox session' : 'Unavailable'} /></label>
          </div>
          <label>Avatar image URL<input name="avatar_url" type="url" maxLength={300} value={draft.avatar_url || ''} onChange={event => update('avatar_url', event.target.value)} placeholder="https://…" /><small>Optional. Use an HTTPS image URL.</small></label>
          <div className="inset-panel stack">
            <div className="section-title"><h3>Default RAM limit</h3><span className="badge">{draft.default_ram_ceiling_mb || '—'} MB</span></div>
            <input aria-label="Default RAM slider" type="range" min="51" max="4096" value={draft.default_ram_ceiling_mb || 51} onChange={event => update('default_ram_ceiling_mb', event.target.value)} />
            <div className="run-result"><small>51 MB minimum</small><small>4,096 MB maximum</small></div>
            <label className="inline-number">Default RAM ceiling (MB)<input type="number" min="51" max="4096" value={draft.default_ram_ceiling_mb} onChange={event => update('default_ram_ceiling_mb', event.target.value)} required /></label>
            <small>Used before the first traffic profile is staged. The host capacity still applies when launching a test.</small>
          </div>
          <label>Workstation notes / operator bio<textarea name="bio_notes" value={draft.bio_notes || ''} maxLength={1000} rows={4} onChange={event => update('bio_notes', event.target.value)} /></label>
          <div className="run-result divided-top"><button type="button" disabled={action.busy || draft === profile} onClick={() => setEdits(null)}>Revert changes</button><button className="primary" disabled={action.busy || draft === profile}>Save profile</button></div>
        </form>
      </div>}
      {!operator.offline && supabase && <AuthenticatorSettings />}
      <details className="panel account-data">
        <summary>Operator data</summary>
        <div className="section-stack">
          <div className="actions"><button type="button" disabled={action.busy} onClick={() => action.run(async () => {
            const data = await api('/api/profile/export');
            downloadBlob(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }), 'pusher-operator-data.json');
          })}>Export operator data</button></div>
          <h2>{operator.offline ? 'Clear local operator data' : 'Delete account'}</h2>
          <form className="inline-form" onSubmit={event => {
            event.preventDefault();
            if (deleteText === 'DELETE') void action.run(async () => {
              await api('/api/profile', { method: 'DELETE' });
              await signOut();
            });
          }}>
            <label>Type DELETE to confirm<input value={deleteText} onChange={event => setDeleteText(event.target.value)} autoComplete="off" /></label>
            <button className="danger" disabled={action.busy || deleteText !== 'DELETE'}>{operator.offline ? 'Clear local data' : 'Delete account'}</button>
          </form>
        </div>
      </details>
    </>
  );
}

