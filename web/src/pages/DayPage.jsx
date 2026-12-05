import { useEffect, useState } from 'react';

import { allTrades, fetchBars, fetchStrategies, fetchTrades } from '../api.js';
import { DayChart } from '../charts.jsx';
import { DISPLAY_TZ, fmtCount, fmtR, fmtTime, groupValueLabel, parseUtc } from '../format.js';
import { Brand, InstrumentPicker, LoadStatus, Panel, replaceRoute, Timing, toneOf, useLoader } from '../ui.jsx';

const DEFAULTS = { root: 'MES', date: '2026-11-13', sids: 'TFO,ORB_PLAIN' };

// Index of the bar whose start is closest to `ts`.
function barIndex(bars, ts) {
  const target = parseUtc(ts)?.getTime();
  if (target === undefined) return -1;
  let best = -1;
  let bestGap = Infinity;
  bars.forEach((b, i) => {
    const gap = Math.abs(parseUtc(b.t).getTime() - target);
    if (gap < bestGap) [best, bestGap] = [i, gap];
  });
  return bestGap <= 10 * 60 * 1000 ? best : -1;
}

export default function DayPage({ params }) {
  const initial = { ...DEFAULTS, ...params };
  const [root, setRoot] = useState(initial.root);
  const [date, setDate] = useState(initial.date);
  const [sids, setSids] = useState(initial.sids.split(',').filter(Boolean));
  const [strategies, setStrategies] = useState([]);
  const [state, run] = useLoader();

  function load(q) {
    replaceRoute('day', { root: q.root, date: q.date, sids: q.sids.join(',') });
    run(async () => {
      const [barsResp, ...tradeResps] = await Promise.all([
        fetchBars(q.root, q.date),
        ...q.sids.map((sid) => fetchTrades(sid, q.root, { session_date: q.date })),
      ]);
      const trades = tradeResps.flatMap((resp, i) => allTrades(resp).map((t) => ({ ...t, strategy_id: q.sids[i] })));
      return { bars: barsResp.bars ?? [], trades, q };
    });
  }

  useEffect(() => {
    fetchStrategies().then(setStrategies).catch(() => {});
    load({ root, date, sids });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const toggle = (sid) => setSids((cur) => (cur.includes(sid) ? cur.filter((s) => s !== sid) : [...cur, sid]));

  const data = state.data;
  const markers = [];
  if (data) {
    for (const t of data.trades) {
      const dir = t.direction === 'long' ? 'long' : 'short';
      markers.push({ index: barIndex(data.bars, t.entry_ts), kind: 'entry', price: t.entry_price, short: dir === 'short',
        label: `${t.strategy_id} ${dir} entry @ ${t.entry_price}` });
      markers.push({ index: barIndex(data.bars, t.exit_ts), kind: 'exit', price: t.exit_price,
        label: `${t.strategy_id} exit @ ${t.exit_price} (${fmtR(t.pnl_r)})` });
    }
  }

  return (
    <>
      <Brand title="Replay a trading day" lede="Pick a day and some strategies. See where each one got in and out." />
      <form className="query-form" onSubmit={(e) => { e.preventDefault(); load({ root, date, sids }); }}>
        <InstrumentPicker value={root} onChange={setRoot} />
        <label className="field" htmlFor="date">
          <span className="legend">Session</span>
          <input id="date" type="date" value={date} min="2024-09-13" max="2026-11-13" onChange={(e) => setDate(e.target.value)} />
        </label>
        <button type="submit" className="cta" disabled={state.status === 'loading' || !date}>
          {state.status === 'loading' ? 'Loading…' : 'Show day'}
        </button>
        <fieldset className="field full">
          <legend>Strategies</legend>
          <div className="toggles">
            {strategies.map((s) => (
              <label key={s.strategy_id} className="toggle">
                <input type="checkbox" checked={sids.includes(s.strategy_id)} onChange={() => toggle(s.strategy_id)} />
                <span>{s.strategy_id}</span>
              </label>
            ))}
          </div>
        </fieldset>
        <p className="hint">Times are shown in Chicago time (exchange time). A session starts the evening before at 17:00.</p>
      </form>

      <LoadStatus state={state} loadingText="Loading bars and trades…" />

      {data && (
        <section className={`result ${state.status === 'loading' ? 'refreshing' : ''}`} aria-live="polite">
          {data.bars.length === 0 ? (
            <p className="status">No bars for {data.q.root} on {data.q.date} — probably a weekend or holiday.</p>
          ) : (
            <>
              <Panel title={`${data.q.root} on ${data.q.date}`}
                note={`${fmtCount(data.bars.length)} five-minute bars · contract ${data.bars[0].contract} · ▲ long entry, ▼ short entry, ✕ exit (hover for details)`}>
                <DayChart bars={data.bars} markers={markers} />
              </Panel>
              <Panel title="Trades that day">
                {data.trades.length === 0 ? (
                  <p className="empty-note">None of the selected strategies traded on this day.</p>
                ) : (
                  <div className="table-scroll">
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th scope="col">Strategy</th>
                          <th scope="col">Side</th>
                          <th scope="col" className="num">In ({DISPLAY_TZ.split('/')[1]})</th>
                          <th scope="col" className="num">Entry</th>
                          <th scope="col" className="num">Stop</th>
                          <th scope="col" className="num">Out</th>
                          <th scope="col" className="num">Exit</th>
                          <th scope="col" className="num">Result</th>
                          <th scope="col">Why it ended</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.trades
                          .slice()
                          .sort((a, b) => String(a.entry_ts).localeCompare(String(b.entry_ts)))
                          .map((t) => (
                            <tr key={`${t.strategy_id}-${t.trade_id}`}>
                              <th scope="row">{t.strategy_id}</th>
                              <td>{groupValueLabel(t.direction)}</td>
                              <td className="num">{fmtTime(t.entry_ts)}</td>
                              <td className="num">{t.entry_price}</td>
                              <td className="num">{t.stop_price}</td>
                              <td className="num">{fmtTime(t.exit_ts)}</td>
                              <td className="num">{t.exit_price}</td>
                              <td className={`num ${toneOf(t.pnl_r) ?? ''}`}>{fmtR(t.pnl_r)}</td>
                              <td>{groupValueLabel(t.exit_reason)}</td>
                            </tr>
                          ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </Panel>
            </>
          )}
          <Timing ms={state.ms} />
        </section>
      )}
    </>
  );
}
