export const ROOTS = [
  { root: 'MES', label: 'MES', hint: 'Micro S&P 500' },
  { root: 'MNQ', label: 'MNQ', hint: 'Micro Nasdaq-100' },
  { root: 'MGC', label: 'MGC', hint: 'Micro Gold' },
];

export const SPLITS = [
  { key: 'all', label: 'All' },
  { key: 'train', label: 'Train' },
  { key: 'validation', label: 'Validation' },
  { key: 'test', label: 'Test' },
];

export const DISPLAY_TZ = 'America/Chicago';

const num = (x) => (x === null || x === undefined || Number.isNaN(Number(x)) ? null : Number(x));

export function fmtR(x, digits = 2) {
  const v = num(x);
  if (v === null) return '—';
  return `${v > 0 ? '+' : v < 0 ? '−' : ''}${Math.abs(v).toFixed(digits)}R`;
}

export function fmtPct(x, digits = 1) {
  const v = num(x);
  return v === null ? '—' : `${(v * 100).toFixed(digits)}%`;
}

export function fmtUsd(x) {
  const v = num(x);
  if (v === null) return '—';
  const s = Math.abs(v).toLocaleString('en-US', { maximumFractionDigits: 0 });
  return `${v < 0 ? '−' : ''}$${s}`;
}

export function fmtNum(x, digits = 2) {
  const v = num(x);
  return v === null ? '—' : v.toFixed(digits);
}

export const fmtCount = (x) => (num(x) === null ? '—' : Number(x).toLocaleString('en-US'));

export function fmtMinutes(x) {
  const v = num(x);
  if (v === null) return '—';
  if (v < 90) return `${Math.round(v)} min`;
  if (v < 60 * 24) return `${(v / 60).toFixed(1)} h`;
  return `${(v / 60 / 24).toFixed(1)} days`;
}

export const fmtMs = (ms) => `${ms < 10 ? ms.toFixed(1) : Math.round(ms)} ms`;

// "2024-09-16 13:35:00" (UTC, no zone) or "2026-11-12T23:00:00Z" -> Date
export function parseUtc(s) {
  if (!s) return null;
  const iso = String(s).replace(' ', 'T');
  return new Date(/[zZ]|[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`);
}

const timeFmt = new Intl.DateTimeFormat('en-US', { timeZone: DISPLAY_TZ, hour: '2-digit', minute: '2-digit', hour12: false });
const dateTimeFmt = new Intl.DateTimeFormat('en-US', {
  timeZone: DISPLAY_TZ, month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false,
});

export const fmtTime = (s) => (parseUtc(s) ? timeFmt.format(parseUtc(s)) : '—');
export const fmtDateTime = (s) => (parseUtc(s) ? dateTimeFmt.format(parseUtc(s)) : '—');

// Evidence labels from the batch layer, in plain words. `tone` drives the badge color.
const EVIDENCE = {
  no_trades: { label: 'No trades', tone: 'muted', help: 'The strategy did not trade in this sample.' },
  insufficient: { label: 'Too few trades', tone: 'muted', help: 'Fewer than 30 trades: no conclusion either way.' },
  weak: { label: 'Not significant', tone: 'neutral', help: '|t| < 2: the average could easily be luck.' },
  'positive_t>=2': { label: 'Significant +', tone: 'good', help: 't ≥ 2: positive, unlikely to be pure luck (still not a promise).' },
  'negative_t<=-2': { label: 'Significant −', tone: 'bad', help: 't ≤ −2: reliably losing in this sample.' },
};

export const evidence = (key) => EVIDENCE[key] ?? { label: key ?? '—', tone: 'muted', help: '' };

const TREND = { bull: 'Uptrend', bear: 'Downtrend', range: 'Range' };
const VOL = { high: 'high vol', normal: 'normal vol', low: 'low vol' };

// "bear|high" -> "Downtrend · high vol"
export function regimeLabel(value) {
  const [t, v] = String(value).split('|');
  return `${TREND[t] ?? t}${v ? ` · ${VOL[v] ?? v}` : ''}`;
}

const GROUP_VALUES = {
  long: 'Long', short: 'Short',
  stop: 'Stopped out', target: 'Hit target', session_end: 'Closed at session end',
  'target½+breakeven': 'Half at target, rest at breakeven', 'target½+session_end': 'Half at target, rest at close',
  open_30m: 'First 30 min', first_2h: 'First 2 hours', midday: 'Midday', last_2h: 'Last 2 hours',
  bull: 'Uptrend', bear: 'Downtrend', range: 'Range',
  high: 'High', normal: 'Normal', low: 'Low',
  true: 'Yes', false: 'No',
};

export const groupValueLabel = (v) => GROUP_VALUES[v] ?? String(v).replaceAll('_', ' ');

// Loss-analysis dimensions, in the order the page shows them. The regime ones (trend, vol) are
// already covered by the regime chart, so they are left out here.
export const GROUP_DIMS = [
  { key: 'direction', label: 'Long vs short' },
  { key: 'exit', label: 'How trades ended' },
  { key: 'session', label: 'Time of day' },
  { key: 'year', label: 'By year' },
  { key: 'roll_window', label: 'Near a contract roll' },
];

// Strategy names come as "开盘趋势 Trend from the open": split the Chinese and English parts.
export function splitName(name = '') {
  const m = String(name).match(/^([^A-Za-z(]*?)\s*([A-Za-z].*)$/);
  return m ? { zh: m[1].trim(), en: m[2].trim() } : { zh: '', en: name };
}
