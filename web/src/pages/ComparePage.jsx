import { useEffect, useState } from 'react';

import { fetchDashboard } from '../api.js';
import { RBarChart } from '../charts.jsx';
import { fmtCount, fmtNum, fmtPct, fmtR, splitName } from '../format.js';
import { Brand, EvidenceBadge, hrefFor, InstrumentPicker, LoadStatus, Panel, replaceRoute, Timing, toneOf, useLoader } from '../ui.jsx';

export default function ComparePage({ params }) {
  const [root, setRoot] = useState(params.root ?? 'MES');
  const [state, run] = useLoader();

  function load(r) {
    setRoot(r);
    replaceRoute('compare', { root: r });
    run(() => fetchDashboard(r));
  }

  useEffect(() => {
    load(root);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const rows = (state.data?.rows ?? [])
    .map((r) => ({ ...r, m: r.merged ?? r.all, names: splitName(r.name) }))
    .sort((a, b) => (b.m?.expectancy_r ?? -99) - (a.m?.expectancy_r ?? -99));

  return (
    <>
      <Brand title="Which strategies hold up?" lede="All 14 strategies on one market, ranked by average result per trade after costs." />
      <form className="query-form" onSubmit={(e) => e.preventDefault()}>
        <InstrumentPicker value={root} onChange={load} />
        <p className="hint">The baseline (plain opening-range breakout) is the bar to beat: a filter only helps if it does better.</p>
      </form>
      <LoadStatus state={state} loadingText="Reading the batch views…" />

      {rows.length > 0 && (
        <section className={`result ${state.status === 'loading' ? 'refreshing' : ''}`} aria-live="polite">
          <Panel title={`Average result per trade — ${root}, whole sample`}
            note="Gray bars have fewer than 30 trades. Ranking by average alone ignores luck: check the evidence column.">
            <RBarChart rows={rows.map((r) => ({
              label: `${r.strategy_id}${r.is_baseline ? ' (baseline)' : ''}`,
              value: r.m?.expectancy_r ?? 0,
              n: r.m?.total_trades ?? 0,
            }))} />
          </Panel>

          <Panel title="Side by side" note="Test = the most recent data, never used to tune the rules. Click a strategy for details.">
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Strategy</th>
                    <th scope="col" className="num">Trades</th>
                    <th scope="col" className="num">Win rate</th>
                    <th scope="col" className="num">Avg / trade</th>
                    <th scope="col" className="num">Profit factor</th>
                    <th scope="col">Evidence</th>
                    <th scope="col" className="num">Test avg (trades)</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.strategy_id} className={`clickable ${r.is_baseline ? 'baseline' : ''}`}
                      onClick={() => { window.location.hash = hrefFor('strategy', { sid: r.strategy_id, root, split: 'all' }); }}>
                      <th scope="row">
                        <a href={hrefFor('strategy', { sid: r.strategy_id, root, split: 'all' })}>{r.strategy_id}</a>
                        <span className="row-sub">{r.names.en}{r.names.zh ? ` · ${r.names.zh}` : ''}</span>
                      </th>
                      <td className="num">{fmtCount(r.m?.total_trades)}</td>
                      <td className="num">{fmtPct(r.m?.win_rate)}</td>
                      <td className={`num ${toneOf(r.m?.expectancy_r) ?? ''}`}>{fmtR(r.m?.expectancy_r)}</td>
                      <td className="num">{fmtNum(r.m?.profit_factor)}</td>
                      <td><EvidenceBadge value={r.m?.evidence} /></td>
                      <td className={`num ${toneOf(r.test?.expectancy_r) ?? ''}`}>
                        {r.test?.total_trades ? `${fmtR(r.test.expectancy_r)} (${r.test.total_trades})` : '—'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>
          <p className="footnote">
            Batch {state.data.active_batch?.batch_version} · cutoff {state.data.active_batch?.cutoff} UTC · net of commissions and slippage
          </p>
          <Timing ms={state.ms} />
        </section>
      )}
    </>
  );
}
