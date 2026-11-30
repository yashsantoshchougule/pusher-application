import { Activity, ArrowLeft, Database, ShieldCheck, SlidersHorizontal } from 'lucide-react';
import { authArtworkPath } from '../lib/authArtwork.js';
import './TermsPage.css';

const sections = [
  {
    id: 'authorized-testing', title: 'Authorized testing', icon: ShieldCheck,
    text: 'Use the console only for systems you own or have explicit permission to test. Verify ownership, agree on test limits with the system owner, and stop a run if service health degrades.',
  },
  {
    id: 'data-handled-by-pusher', title: 'Data handled by Pusher', icon: Database,
    text: 'Pusher retains operator profile data, saved settings, verification state, and run metrics. Raw journey credentials and target query strings stay in memory. Keep secrets out of project names and URL paths.',
  },
  {
    id: 'your-controls', title: 'Your controls', icon: SlidersHorizontal,
    text: 'Use Operator Profile to export your data or request account deletion. The safety revocation record for a burned Guard is retained to prevent reuse.',
  },
];

export default function TermsPage() {
  return (
    <main className="terms-entry" aria-labelledby="terms-title">
      <div className="terms-sheet">
        <header className="terms-header">
          <div className="terms-bar">
            <span className="brand"><Activity size={21} aria-hidden="true" />Pusher</span>
            <a className="terms-back" href="/?view=login"><ArrowLeft size={16} aria-hidden="true" />Back to sign-in</a>
          </div>
          <div className="terms-intro">
            <h1 id="terms-title">Terms &amp;<br />Conditions</h1>
            <img src={authArtworkPath()} alt="" />
          </div>
        </header>
        <div className="terms-body">
          <nav className="terms-nav" aria-labelledby="terms-index">
            <h2 id="terms-index">On this page</h2>
            <ul>
              {sections.map(({ id, title }) => <li key={id}><a href={`#${id}`}>{title}</a></li>)}
            </ul>
          </nav>
          <article className="terms-article" aria-labelledby="terms-title">
            {sections.map(({ id, title, icon: Icon, text }) => (
              <section key={id} id={id} className="terms-section" aria-labelledby={`${id}-title`} tabIndex={-1}>
                <span className="terms-icon"><Icon size={19} aria-hidden="true" /></span>
                <div>
                  <h2 id={`${id}-title`}>{title}</h2>
                  <p>{text}</p>
                </div>
              </section>
            ))}
          </article>
        </div>
      </div>
    </main>
  );
}
