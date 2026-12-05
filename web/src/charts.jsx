import { useState } from 'react';
import {
  BarElement, CategoryScale, Chart as ChartJS, Filler, LinearScale, LineElement, PointElement, Tooltip,
} from 'chart.js';
import { Bar, Line } from 'react-chartjs-2';

import { fmtCount, fmtR, fmtTime, fmtUsd } from './format.js';

ChartJS.register(BarElement, CategoryScale, LinearScale, LineElement, PointElement, Filler, Tooltip);

// Chart.js draws on canvas, so it can't use CSS variables directly; read their values once.
const TOKENS = ['--good', '--bad', '--muted-bar', '--text-primary', '--text-secondary', '--grid', '--surface-1', '--accent'];

function useTokens() {
  const [t] = useState(() => {
    const style = getComputedStyle(document.documentElement);
    return Object.fromEntries(TOKENS.map((k) => [k, style.getPropertyValue(k).trim()]));
  });
  return t;
}

const tooltipStyle = (t) => ({
  backgroundColor: t['--surface-1'],
  titleColor: t['--text-primary'],
  bodyColor: t['--text-secondary'],
  borderColor: t['--grid'],
  borderWidth: 1,
  padding: 10,
  displayColors: false,
});

// Horizontal bars of average R per trade. Green above zero, red below; groups with too few
// trades to say anything are drawn gray so they don't read as a finding.
// rows: [{label, value, n, insufficient}]
export function RBarChart({ rows, caption, minTrades = 30 }) {
  const t = useTokens();
  const colors = rows.map((r) =>
    r.n < minTrades ? t['--muted-bar'] : r.value >= 0 ? t['--good'] : t['--bad'],
  );
  const data = {
    labels: rows.map((r) => r.label),
    datasets: [{
      data: rows.map((r) => r.value),
      backgroundColor: colors,
      hoverBackgroundColor: colors,
      borderRadius: 4,
      borderSkipped: false,
      maxBarThickness: 22,
    }],
  };
  const options = {
    indexAxis: 'y',
    responsive: true,
    maintainAspectRatio: false,
    animation: false,
    interaction: { mode: 'index', axis: 'y', intersect: false },
    plugins: {
      legend: { display: false },
      tooltip: {
        ...tooltipStyle(t),
        callbacks: {
          label: (ctx) => {
            const r = rows[ctx.dataIndex];
            const lines = [`${fmtR(r.value)} per trade`, `${fmtCount(r.n)} trades`];
            if (r.n < minTrades) lines.push('Too few trades to draw a conclusion');
            return lines;
          },
        },
      },
    },
    scales: {
      x: {
        title: { display: true, text: 'Average result per trade (R, after costs)', color: t['--text-secondary'] },
        ticks: { color: t['--text-secondary'], callback: (v) => `${v}R` },
        grid: { color: (ctx) => (ctx.tick.value === 0 ? t['--text-secondary'] : t['--grid']) },
        border: { display: false },
      },
      y: {
        ticks: { color: t['--text-primary'], font: { size: 13 } },
        grid: { display: false },
        border: { display: false },
      },
    },
  };
  return (
    <figure className="chart">
      {caption && <figcaption>{caption}</figcaption>}
      <div className="chart-box" style={{ height: `${rows.length * 34 + 60}px` }}>
        <Bar data={data} options={options} role="img" aria-label={caption ?? 'Average R per trade'} />
      </div>
    </figure>
  );
}

// Cumulative R over the trades, in time order.
export function EquityChart({ trades }) {
  const t = useTokens();
  let sum = 0;
  const points = trades.map((tr) => {
    sum += Number(tr.pnl_r);
    return { date: String(tr.session_date), r: sum, usd: tr.net_pnl, one: Number(tr.pnl_r) };
  });
  const last = points.length ? points[points.length - 1].r : 0;
  const color = last >= 0 ? t['--good'] : t['--bad'];
  const data = {
    labels: points.map((p) => p.date),
    datasets: [{
      data: points.map((p) => p.r),
      borderColor: color,
      backgroundColor: `${color}22`,
      fill: 'origin',
      borderWidth: 2,
      pointRadius: 0,
      pointHoverRadius: 4,
      tension: 0.15,
    }],
  };
  const options = {
    responsive: true,
    maintainAspectRatio: false,
    animation: false,
    interaction: { mode: 'index', intersect: false },
    plugins: {
      legend: { display: false },
      tooltip: {
        ...tooltipStyle(t),
        callbacks: {
          title: (items) => `Trade ${items[0].dataIndex + 1} · ${points[items[0].dataIndex].date}`,
          label: (ctx) => {
            const p = points[ctx.dataIndex];
            return [`Running total ${fmtR(p.r)}`, `This trade ${fmtR(p.one)} (${fmtUsd(p.usd)})`];
          },
        },
      },
    },
    scales: {
      x: {
        ticks: { color: t['--text-secondary'], maxTicksLimit: 6, maxRotation: 0 },
        grid: { display: false },
      },
      y: {
        title: { display: true, text: 'Cumulative R', color: t['--text-secondary'] },
        ticks: { color: t['--text-secondary'], callback: (v) => `${v}R` },
        grid: { color: (ctx) => (ctx.tick.value === 0 ? t['--text-secondary'] : t['--grid']) },
        border: { display: false },
      },
    },
  };
  return (
    <div className="chart-box" style={{ height: '240px' }}>
      <Line data={data} options={options} role="img" aria-label="Cumulative R over time" />
    </div>
  );
}

// One session's closes with entry and exit markers. `markers`: [{index, kind: 'entry'|'exit', label}]
export function DayChart({ bars, markers }) {
  const t = useTokens();
  const n = bars.length;
  const entry = Array(n).fill(null);
  const exit = Array(n).fill(null);
  const rotation = Array(n).fill(0); // ▲ long entry, ▼ short entry
  const notes = {};
  for (const m of markers) {
    if (m.index < 0 || m.index >= n) continue;
    (m.kind === 'entry' ? entry : exit)[m.index] = m.price;
    if (m.kind === 'entry' && m.short) rotation[m.index] = 180;
    (notes[m.index] ??= []).push(m.label);
  }
  const data = {
    labels: bars.map((b) => fmtTime(b.t)),
    datasets: [
      {
        label: 'Close',
        data: bars.map((b) => b.c),
        borderColor: t['--accent'],
        borderWidth: 1.5,
        pointRadius: 0,
        pointHoverRadius: 3,
        tension: 0,
        order: 3,
      },
      {
        label: 'Entry',
        data: entry,
        showLine: false,
        pointStyle: 'triangle',
        rotation,
        pointRadius: 8,
        pointHoverRadius: 10,
        backgroundColor: t['--text-primary'],
        borderColor: t['--text-primary'],
        order: 1,
      },
      {
        label: 'Exit',
        data: exit,
        showLine: false,
        pointStyle: 'crossRot',
        pointRadius: 8,
        pointHoverRadius: 10,
        borderWidth: 3,
        borderColor: t['--bad'],
        order: 2,
      },
    ],
  };
  const options = {
    responsive: true,
    maintainAspectRatio: false,
    animation: false,
    interaction: { mode: 'index', intersect: false },
    plugins: {
      legend: { display: false },
      tooltip: {
        ...tooltipStyle(t),
        filter: (item) => item.raw !== null,
        callbacks: {
          label: (ctx) => (ctx.datasetIndex === 0 ? `Close ${ctx.raw}` : null),
          afterBody: (items) => notes[items[0].dataIndex] ?? [],
        },
      },
    },
    scales: {
      x: { ticks: { color: t['--text-secondary'], maxTicksLimit: 10, maxRotation: 0 }, grid: { display: false } },
      y: { ticks: { color: t['--text-secondary'] }, grid: { color: t['--grid'] }, border: { display: false } },
    },
  };
  return (
    <div className="chart-box" style={{ height: '320px' }}>
      <Line data={data} options={options} role="img" aria-label="Price during the session with trade entries and exits" />
    </div>
  );
}
