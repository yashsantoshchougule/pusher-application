import { useEffect, useState } from 'react';
import { Activity } from 'lucide-react';
import landscape from '../assets/auth-landscape.jpg';
import { authArtworkPath } from '../lib/authArtwork.js';
import './AuthFrame.css';

export default function AuthFrame({ title, artwork = false, banner, tabs, motion, children }) {
  const [artSrc, setArtSrc] = useState(authArtworkPath);
  useEffect(() => {
    if (!artwork) return;
    const syncArtwork = () => setArtSrc(authArtworkPath());
    syncArtwork();
    const timer = setInterval(syncArtwork, 60000);
    document.addEventListener('visibilitychange', syncArtwork);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', syncArtwork);
    };
  }, [artwork]);

  const content = <><h1>{title}</h1>{children}</>;
  return (
    <main className={artwork ? 'account-frame auth-entry' : 'account-frame'}>
      <div className={artwork ? 'account-content auth-wide' : 'account-content'}>
        {!artwork && <header className="auth-header">
          <a className="brand" href="/?view=login" aria-label="Pusher sign-in"><Activity size={20} aria-hidden="true" />Pusher</a>
        </header>}
        {banner}
        <div className={artwork ? 'auth-card auth-split' : 'auth-card'}>
          {artwork && <div className="auth-art" aria-hidden="true">
            <img src={artSrc} alt="" fetchpriority="high" onError={event => {
              if (!event.currentTarget.src.endsWith(landscape)) event.currentTarget.src = landscape;
            }} />
          </div>}
          <section className="auth-panel">
            {tabs}
            {artwork ? <div className="auth-mode-content" data-motion={motion}>{content}</div> : content}
          </section>
        </div>
      </div>
    </main>
  );
}
