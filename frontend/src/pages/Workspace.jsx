import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { Activity, Code, FileText, History as HistoryIcon, MoreVertical, Shield, Sliders, User } from 'lucide-react';
import ErrorBoundary from '../components/ErrorBoundary.jsx';
import { Feedback, useAction } from '../components/ConsoleUI.jsx';
import ProfileAvatar from '../components/ProfileAvatar.jsx';
import WorkspaceMemory from '../components/WorkspaceMemory.jsx';
import { clockLabel, engineReady, isActiveRun, recordPoint, targetDraftForStatus, trafficFields } from '../lib/consoleState.js';
import { api } from '../lib/operatorApi.js';
import { sessionToken } from '../lib/supabaseClient.js';
import { watchRun } from '../lib/runMonitor.js';

const Dashboard = lazy(() => import('./workspace/DashboardView.jsx'));
const Target = lazy(() => import('./workspace/TargetView.jsx'));
const Traffic = lazy(() => import('./workspace/TrafficView.jsx'));
const Journey = lazy(() => import('./workspace/JourneyView.jsx'));
const History = lazy(() => import('./workspace/HistoryView.jsx'));
const Reports = lazy(() => import('./workspace/ReportsView.jsx'));
const Profile = lazy(() => import('./workspace/ProfileView.jsx'));
const EdgeDiagnostics = lazy(() => import('./workspace/EdgeDiagnosticsView.jsx'));

const routes = {
  dashboard: ['Dashboard', Activity, Dashboard],
  target: ['Verify Target', Shield, Target],
  traffic: ['Traffic Setup', Sliders, Traffic],
  journey: ['API Builder', Code, Journey],
  history: ['Test History', HistoryIcon, History],
  reports: ['Reports', FileText, Reports],
  profile: ['Profile', User, Profile],
};
const edgeRoute = ['WAF setup guide', Shield, EdgeDiagnostics];

function currentRoute() {
  const hash = location.hash.slice(1);
  return hash === 'edge-diagnostics' || Object.hasOwn(routes, hash) ? hash : 'dashboard';
}

export default function Workspace({ operator, signOut, sessionError }) {
  const [view, setView] = useState(currentRoute);
  const [target, setTarget] = useState(null);
  const [targetDraft, setTargetDraft] = useState('');
  const [sandbox, setSandbox] = useState(false);
  const [traffic, setTraffic] = useState(null);
  const [trafficDraft, setTrafficDraft] = useState(null);
  const [journey, setJourney] = useState({ use_journey: false, steps: [] });
  const [snapshot, setSnapshot] = useState(null);
  const [latestObservedRun, setLatestObservedRun] = useState(null);
  const [points, setPoints] = useState([]);
  const [connection, setConnection] = useState('Connecting');
  const [selectedRun, setSelectedRun] = useState(null);
  const [selectedDiff, setSelectedDiff] = useState(null);
  const [clonedTarget, setClonedTarget] = useState('');
  const [profile, setProfile] = useState(null);
  const [profileError, setProfileError] = useState('');
  const [monochrome, setMonochrome] = useState(() => {
    try { return localStorage.getItem('pusher.console.metrics') === 'monochrome'; } catch { return false; }
  });
  const [dark, setDark] = useState(() => {
    try { return localStorage.getItem('pusher.console.theme') === 'dark'; } catch { return false; }
  });
  const [checkedAt, setCheckedAt] = useState(Date.now);
  const [now, setNow] = useState(Date.now);
  const monitor = useRef(null);
  const monitoredRun = useRef(null);
  const options = useRef(null);
  const boot = useAction();

  function applyTarget(status, { hydrate = false } = {}) {
    setTarget(status);
    setCheckedAt(Date.now());
    if (hydrate) {
      setTargetDraft(draft => targetDraftForStatus(draft, status));
      setSandbox(status.is_sandbox);
    }
  }

  async function refreshTarget(options) {
    const status = await api('/api/target/status');
    applyTarget(status, options);
    return status;
  }

  function loadWorkspace(signal) {
    return boot.run(async () => {
      const [status, savedTraffic, savedJourney] = await Promise.all([
        api('/api/target/status', { signal }),
        api('/api/traffic/config', { signal }),
        api('/api/journey', { signal }),
      ]);
      if (signal?.aborted) return;
      applyTarget(status, { hydrate: true });
      setTraffic(savedTraffic);
      setTrafficDraft(trafficFields(savedTraffic));
      setJourney(savedJourney);
    });
  }

  async function loadProfile(signal) {
    setProfileError('');
    try {
      const result = await api('/api/profile', { signal });
      if (!signal?.aborted) setProfile(result);
    } catch (error) {
      if (!signal?.aborted) setProfileError(error.message);
    }
  }

  useEffect(() => {
    const controller = new AbortController();
    void loadWorkspace(controller.signal);
    void loadProfile(controller.signal);
    const routeChanged = () => setView(currentRoute());
    window.addEventListener('hashchange', routeChanged);
    return () => {
      controller.abort();
      window.removeEventListener('hashchange', routeChanged);
    };
  }, []);

  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  function changeTheme(value) {
    try { localStorage.setItem('pusher.console.theme', value ? 'dark' : 'light'); } catch { /* Apply for this tab. */ }
    setDark(value);
  }

  useEffect(() => {
    monitor.current = watchRun({
      request: api,
      token: sessionToken,
      offline: operator.offline,
      onConnection: setConnection,
      onSnapshot(next) {
        if (!next) {
          monitoredRun.current = null;
          setSnapshot(null);
          setPoints([]);
          return;
        }
        const previous = monitoredRun.current;
        monitoredRun.current = next.run_id;
        setSnapshot(next);
        setLatestObservedRun(next);
        setPoints(current => recordPoint(previous === next.run_id ? current : [], next));
      },
    });
    return () => monitor.current.close();
  }, [operator.offline]);

  function openReport(runId, comparison = null) {
    setSelectedRun(runId);
    setSelectedDiff(comparison);
    setView('reports');
    location.hash = 'reports';
  }

  async function start(projectName, { runTraffic = traffic, runJourney = journey } = {}) {
    if (!engineAvailable) throw new Error('Local RampPilot service is unavailable. Execution runs only on this PC with no hosted fallback.');
    if (!verified) throw new Error('Verify your target before starting a run.');
    if (projectName.trim() !== (target.project_name || '')) {
      const result = await api('/api/target/project-name', { method: 'PUT', body: { project_name: projectName.trim() } });
      setTarget(current => ({ ...current, project_name: result.project_name }));
    }
    const result = await api('/api/load/start', {
      method: 'POST',
      body: {
        ...trafficFields(runTraffic),
        guard_id: target.guard_id,
        target_url: targetDraft || target.target_url,
        is_sandbox: target.is_sandbox,
        use_journey: runJourney.use_journey,
        ...(runJourney.use_journey ? { steps: runJourney.steps } : {}),
      },
    });
    monitor.current.accept(result.telemetry);
  }

  async function stop() {
    const result = await api('/api/load/stop', { method: 'POST' });
    await monitor.current.refresh();
    return result.stopped ? 'Run stopped.' : 'Stopping the run…';
  }

  const [viewLabel, , Panel] = view === 'edge-diagnostics' ? edgeRoute : routes[view];
  const guardSeconds = Math.max(0, (target?.remaining_seconds || 0) - Math.max(0, Math.floor((now - checkedAt) / 1000)));
  const verified = Boolean(target?.is_verified && guardSeconds);
  useEffect(() => {
    if (target?.remaining_seconds > 0 && guardSeconds === 0) void refreshTarget().catch(() => {});
  }, [guardSeconds, target?.remaining_seconds]);
  useEffect(() => {
    if (view !== 'traffic') return undefined;
    const controller = new AbortController();
    api('/api/system/limits', { signal: controller.signal })
      .then(limits => {
        if (!controller.signal.aborted) {
          setTraffic(current => current ? { ...current, capacity: limits } : current);
        }
      })
      .catch(() => {});
    return () => controller.abort();
  }, [view]);
  const identity = profile?.full_name || profile?.username || (operator.offline ? 'Local operator' : operator.email || 'Operator');
  const isRunning = isActiveRun(snapshot);
  const engineAvailable = !sessionError && engineReady(connection);
  const engineDown = !!sessionError || connection === 'Unavailable' || connection === 'Reconnecting';
  const workspaceError = sessionError || (engineDown ? 'Reconnecting to the RampPilot service on this PC…' : boot.error);
  const props = {
    operator, signOut, profile, setProfile, profileError, loadProfile,
    target, setTarget, targetDraft, setTargetDraft, sandbox, setSandbox, refreshTarget,
    traffic, setTraffic, trafficDraft, setTrafficDraft, journey, setJourney,
    snapshot, latestObservedRun, points, start, stop, openReport, selectedRun, selectedDiff, clonedTarget, setClonedTarget,
    navigate: name => { location.hash = name; },
    isRunning, guardSeconds, verified, dark, changeTheme, engineAvailable, connection,
  };

  return (
    <div className="app-shell" data-theme={dark ? 'dark' : 'light'} data-metrics={monochrome ? 'monochrome' : 'color'}>
      <a className="skip-link" href="#workspace-content" onClick={event => { event.preventDefault(); document.getElementById('workspace-content').focus(); }}>Skip to workspace</a>
      <header className="workspace-bar">
        <a className="brand" href="#dashboard"><Activity size={20} aria-hidden="true" />Pusher</a>
        <WorkspaceMemory snapshot={snapshot} connection={connection} capacity={traffic?.capacity} />
        <div className="actions">
          <span className="connection" title={engineDown ? 'Reconnecting' : connection} role="status"><span aria-hidden="true" className={!engineDown && connection === 'Live' ? 'connection-dot live' : 'connection-dot'} /><span>{engineDown ? 'Reconnecting' : connection}</span></span>
          <a className="operator-link" href="#profile" title={identity}>
            <ProfileAvatar key={profile?.avatar_url} url={profile?.avatar_url} name={identity} className="operator-initial" />
            <span>{identity}</span>
          </a>
          <details ref={options} className="operator-options" onKeyDown={event => {
            if (event.key === 'Escape' && options.current.open) {
              options.current.open = false;
              options.current.querySelector('summary').focus();
            }
          }}>
            <summary aria-label="Options menu"><MoreVertical size={20} aria-hidden="true" /></summary>
            <div className="option-items">
              <a href="#edge-diagnostics" className="button" onClick={() => {
                options.current.open = false;
                options.current.querySelector('summary').focus();
              }}><Shield size={15} aria-hidden="true" />WAF setup guide</a>
              <button type="button" aria-label={monochrome ? 'Color metrics' : 'Monochrome metrics'} onClick={() => {
                try { localStorage.setItem('pusher.console.metrics', monochrome ? 'color' : 'monochrome'); } catch { /* Apply for this tab. */ }
                setMonochrome(!monochrome);
                options.current.open = false;
                options.current.querySelector('summary').focus();
              }}>{monochrome ? 'Color metrics' : 'Monochrome metrics'}</button>
            </div>
          </details>
        </div>
      </header>
      <aside className="sidebar">
        <nav aria-label="Operator workspace">
          {Object.entries(routes).map(([name, [label, Icon]]) => (
            <a className="nav-link" key={name} href={`#${name}`} aria-current={view === name ? 'page' : undefined}>
              <Icon size={18} aria-hidden="true" /><span>{label}</span>
            </a>
          ))}
        </nav>
        <div className="sidebar-status">
          <strong>{engineDown ? 'Local engine unavailable' : isRunning ? 'Test running' : 'Load engine idle'}</strong>
          <p className="word-break">{target?.target_url || 'No target selected'}</p>
          <dl>
            <div><dt>Target</dt><dd>{verified ? 'Verified' : 'Unverified'}</dd></div>
            <div><dt>Guard expires in</dt><dd>{guardSeconds ? clockLabel(guardSeconds) : '—'}</dd></div>
            <div><dt>Guard quota</dt><dd>{target ? `${target.daily_generations_remaining} / ${target.daily_generations_max}` : '—'}</dd></div>
          </dl>
        </div>
      </aside>
      <div className="workspace">
        <main id="workspace-content" className="workspace-content" tabIndex={-1}>
          {workspaceError && (
            <div className="stack">
              <Feedback error={workspaceError} />
              <div className="actions">
                {target && traffic
                  ? <button type="button" onClick={() => monitor.current?.refresh()}>Retry connection</button>
                  : <button type="button" onClick={() => loadWorkspace()} disabled={boot.busy}>Retry connection</button>}
              </div>
            </div>
          )}
          {target && traffic ? (
            <ErrorBoundary key={view} view={view}>
              <Suspense fallback={<p role="status">Loading {viewLabel}…</p>}><Panel key={view === 'reports' ? JSON.stringify([selectedRun, selectedDiff?.before.run_id, selectedDiff?.after.run_id]) : view} {...props} /></Suspense>
            </ErrorBoundary>
          ) : !workspaceError && <p role="status">Loading workspace…</p>}
        </main>
      </div>
    </div>
  );
}
