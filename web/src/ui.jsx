import { useEffect, useState } from 'react';

import { evidence, fmtMs, ROOTS } from './format.js';

// ---------- Routing: #/page?key=value ----------
function readHash() {
  const [path, query = ''] = window.location.hash.replace(/^#\/?/, '').split('?');
  return { page: path || 'strategy', params: Object.fromEntries(new URLSearchParams(query)) };
}

export function useHashRoute() {
  const [route, setRoute] = useState(readHash);
  useEffect(() => {
    const onChange = () => setRoute(readHash());
    window.addEventListener('hashchange', onChange);
    return () => window.removeEventListener('hashchange', onChange);
  }, []);
  return route;
}

export function hrefFor(page, params = {}) {
  const query = new URLSearchParams(params).toString();
  return `#/${page}${query ? `?${query}` : ''}`;
}

// Update the URL without adding a history entry (used when a form is submitted).
export function replaceRoute(page, params) {
  window.history.replaceState(null, '', hrefFor(page, params));
}

// ---------- Async loading state ----------
// Runs `load` and keeps {status, data, error, ms}. Call run() again to reload.
export function useLoader() {
  const [state, setState] = useState({ status: 'idle' });
  async function run(load) {
    setState((s) => ({ ...s, status: 'loading' }));
    const started = performance.now();
    try {
      const data = await load();
      setState({ status: 'done', data, ms: performance.now() - started });
    } catch (err) {
      setState({ status: 'error', message: err.message });
    }
  }
  return [state, run];
}

// ---------- Layout ----------
const PAGES = [
  { key: 'strategy', label: 'Strategy' },
  { key: 'compare', label: 'Compare' },
  { key: 'day', label: 'Day review' },
  { key: 'live', label: 'Live' },
];

export function TopNav({ current }) {
  return (
    <nav className="topnav" aria-label="Pages">
      <div className="topnav-links">
        {PAGES.map((p) => (
          <a key={p.key} href={hrefFor(p.key)} aria-current={p.key === current ? 'page' : undefined}>
            {p.label}
          </a>
        ))}
      </div>
    </nav>
  );
}

export function Brand({ title, lede }) {
  return (
    <header className="brand">
      <span className="logo" aria-hidden="true">
        <svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <path d="M3 17l6-6 4 4 8-8" />
          <path d="M14 7h7v7" />
        </svg>
      </span>
      <div>
        <h1>{title}</h1>
        <p className="lede">{lede}</p>
      </div>
    </header>
  );
}

export function Panel({ title, note, children, className = '' }) {
  return (
    <section className={`panel ${className}`.trim()}>
      {title && <h3 className="panel-title">{title}</h3>}
      {children}
      {note && <p className="panel-note">{note}</p>}
    </section>
  );
}

// ---------- Form controls ----------
// A row of pill buttons that behaves like a radio group.
export function Segmented({ label, options, value, onChange, name }) {
  return (
    <fieldset className="field">
      <legend>{label}</legend>
      <div className="segmented" role="radiogroup" aria-label={label}>
        {options.map((o) => (
          <label key={o.key} className="seg" title={o.hint}>
            <input type="radio" name={name} value={o.key} checked={value === o.key} onChange={() => onChange(o.key)} />
            <span>{o.label}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

export function InstrumentPicker({ value, onChange }) {
  return (
    <Segmented
      label="Instrument"
      name="root"
      value={value}
      onChange={onChange}
      options={ROOTS.map((r) => ({ key: r.root, label: r.label, hint: r.hint }))}
    />
  );
}

// ---------- Results ----------
export function EvidenceBadge({ value }) {
  const e = evidence(value);
  return (
    <span className={`badge ${e.tone}`} title={e.help}>
      {e.label}
    </span>
  );
}

export function Stat({ label, value, sub, tone }) {
  return (
    <div className={`stat ${tone ?? ''}`.trim()}>
      <span className="stat-label">{label}</span>
      <span className="stat-value">{value}</span>
      {sub && <span className="stat-sub">{sub}</span>}
    </div>
  );
}

export function LoadStatus({ state, loadingText }) {
  if (state.status === 'loading' && !state.data) return <p className="status" role="status">{loadingText}</p>;
  if (state.status === 'error') return <p className="status error" role="alert">{state.message}</p>;
  return null;
}

export function Timing({ ms, hbaseMs }) {
  if (ms === undefined) return null;
  return (
    <p className="timing">
      Total time {fmtMs(ms)}
      {hbaseMs !== undefined && <> ({fmtMs(hbaseMs)} HBase health check)</>}
    </p>
  );
}

export const toneOf = (x) => (x > 0 ? 'good' : x < 0 ? 'bad' : undefined);
