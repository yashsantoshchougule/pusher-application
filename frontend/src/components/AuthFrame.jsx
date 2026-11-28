import { Activity } from 'lucide-react';

export default function AuthFrame({ title, children }) {
  return (
    <main className="account-frame">
      <div className="account-content">
        <a className="brand" href="/" aria-label="Pusher home"><span className="brand-mark"><Activity size={19} /></span>Pusher</a>
        <section className="panel auth-panel">
          <h1>{title}</h1>
          {children}
        </section>
      </div>
    </main>
  );
}
