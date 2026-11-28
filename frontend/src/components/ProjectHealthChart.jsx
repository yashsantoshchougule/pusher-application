import { Activity } from 'lucide-react';
import { formatMetric } from '../lib/consoleState.js';

const METRICS = [
  ['active_vus', 'Active users', ' VUs', 'vus'],
  ['p95_ms', 'P95 latency', ' ms', 'latency'],
  ['error_pct', 'Error rate', '%', 'errors'],
  ['rps', 'Throughput', ' RPS', 'throughput'],
];
const LEFT = 80;
const RIGHT = 900;
const TOP = 24;
const BOTTOM = 222;
const TICKS = [0, 0.5, 1];

export default function ProjectHealthChart({ points, projectName, latencyCeiling, failure, embedded = false }) {
  const first = points[0]?.sec ?? 0;
  const last = points.at(-1)?.sec ?? 0;
  const hasCeiling = Number.isFinite(latencyCeiling) && latencyCeiling > 0;
  const x = sec => LEFT + (RIGHT - LEFT) * (sec - first) / Math.max(1, last - first);
  const y = ratio => BOTTOM - (BOTTOM - TOP) * ratio;
  const series = METRICS.map(([key, label, unit, style]) => {
    const values = points.map(point => Number(point[key]) || 0);
    const max = values.reduce((highest, value) => Math.max(highest, value), 0);
    const ceilingInRange = hasCeiling && latencyCeiling <= max * 2;
    const scale = style === 'latency' ? Math.max(max, ceilingInRange ? latencyCeiling * 1.15 : 1)
      : style === 'errors' ? Math.min(100, Math.max(10, Math.ceil(max / 10) * 10)) : max || 1;
    const line = points.map((point, index) => [x(point.sec), y(values[index] / scale)]);
    return { label, unit, style, max, scale, line };
  });
  const [users, latency, errors] = series;
  const showCeiling = hasCeiling && latencyCeiling <= latency.scale;
  const ceilingY = showCeiling ? y(latencyCeiling / latency.scale) : TOP;
  const showFailure = Number.isFinite(failure) && failure >= first && failure <= last;

  return (
    <section className={embedded ? 'inset-panel chart-panel' : 'panel chart-panel'}>
      <div className="section-title divided">
        <h2 className="chart-title"><Activity size={18} aria-hidden="true" /><span className="word-break">{projectName ? projectName + ' · ' : ''}Project performance health over time</span></h2>
        <ul className="chart-legend">{series.map(item => <li key={item.style}><span className={'legend-line ' + item.style} />{item.label}{points.length > 0 && <span className="muted">max {formatMetric(item.max, item.unit)}</span>}</li>)}</ul>
      </div>
      {points.length ? <div className="health-plot">
        <svg viewBox="0 0 980 250" role="img" aria-label={`Timeline from ${first} to ${last} seconds. P95 latency is on the left axis and error rate is on the right. Virtual users and throughput use separate scales shown in the legend.`}>
          {showCeiling && <rect className="chart-ceiling-area" x={LEFT} y={TOP} width={RIGHT - LEFT} height={ceilingY - TOP} />}
          {TICKS.map(tick => <g key={tick} className="chart-tick">
            <path className="chart-grid" d={`M${LEFT} ${y(tick)}H${RIGHT}`} />
            <text x={LEFT - 6} y={y(tick) + 4} textAnchor="end">{formatMetric(Math.round(latency.scale * tick), ' ms')}</text>
            <text x={RIGHT + 6} y={y(tick) + 4}>{formatMetric(errors.scale * tick, '%')}</text>
          </g>)}
          {series.map(({ style, line }) => (
            <g key={style} className={'plot-series ' + style}>
              {style === 'vus' && <polygon className="plot-area" points={`${LEFT},${BOTTOM} ${line.join(' ')} ${x(last)},${BOTTOM}`} />}
              <polyline className="plot-trace" points={line.join(' ')} />
              {line.length === 1 && <circle cx={line[0][0]} cy={line[0][1]} r="4" />}
            </g>
          ))}
          {showCeiling && <g className="chart-tick">
            <path className="chart-ceiling" d={`M${LEFT} ${ceilingY}H${RIGHT}`} />
            <text x={LEFT + 8} y={ceilingY - 6}>Above the P95 ceiling</text>
          </g>}
          {showFailure && <path className="chart-trip" d={`M${x(failure)} ${TOP}V${BOTTOM}`} />}
          <g className="chart-tick">
            <text x={LEFT} y={BOTTOM + 20}>{first}s</text>
            {last - first > 1 && <text x={(LEFT + RIGHT) / 2} y={BOTTOM + 20} textAnchor="middle">{formatMetric((first + last) / 2, 's')}</text>}
            {last > first && <text x={RIGHT} y={BOTTOM + 20} textAnchor="end">{last}s</text>}
          </g>
        </svg>
        <p className="chart-summary">Peak {formatMetric(users.max, ' VUs')} · Max sampled P95 {formatMetric(latency.max, ' ms')} · Max errors {formatMetric(errors.max, '%')}{hasCeiling && <> · P95 ceiling {formatMetric(latencyCeiling, ' ms')}</>}</p>
      </div> : <div className="chart-empty"><p>No timeline samples yet. Start a verified test to record them.</p></div>}
      {Number.isFinite(failure) && <p className="notice warning">First endpoint failure at {failure}s.</p>}
    </section>
  );
}
