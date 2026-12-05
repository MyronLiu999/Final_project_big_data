import { useEffect, useState } from 'react';

import { allTrades, fetchLoss, fetchPerformance, fetchRegime, fetchStrategies, fetchTrades } from '../api.js';
import { EquityChart, RBarChart } from '../charts.jsx';
import {
  evidence, fmtCount, fmtMinutes, fmtNum, fmtPct, fmtR, fmtUsd, GROUP_DIMS, groupValueLabel, regimeLabel, splitName, SPLITS,
} from '../format.js';
import {
  Brand, EvidenceBadge, InstrumentPicker, LoadStatus, Panel, replaceRoute, Segmented, Stat, Timing, toneOf, useLoader,
} from '../ui.jsx';

const DEFAULTS = { sid: 'TFO', root: 'MES', split: 'all' };

// One sentence a non-quant can read: how many trades, the average, and whether it means anything.
function verdict(sid, m, meta) {
  if (!m || m.total_trades === 0) return `${sid} did not trade in this sample.`;
  const period = meta ? ` between ${meta.first_date} and ${meta.last_date}` : '';
  const avg = `${fmtR(m.expectancy_r)} per trade (${fmtUsd(m.expectancy_usd)})`;
  const tail = {
    insufficient: 'That is too few trades to conclude anything yet.',
    weak: `That is not statistically different from zero (t = ${fmtNum(m.t_stat)}), so it could be luck.`,
    'positive_t>=2': `That is statistically positive (t = ${fmtNum(m.t_stat)}) in this sample — evidence, not a promise.`,
    'negative_t<=-2': `That is a statistically reliable loss (t = ${fmtNum(m.t_stat)}); it should not be traded as is.`,
  }[m.evidence] ?? '';
  return `Over ${fmtCount(m.total_trades)} trades${period}, it averaged ${avg} after commissions and slippage. ${tail}`;
}

function StrategyForm({ strategies, initial, onSubmit, loading }) {
  const [sid, setSid] = useState(initial.sid);
  const [root, setRoot] = useState(initial.root);
  const [split, setSplit] = useState(initial.split);
  return (
    <form
      className="query-form"
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit({ sid, root, split });
      }}
    >
      <label className="field grow" htmlFor="sid">
        <span className="legend">Strategy</span>
        <select id="sid" value={sid} onChange={(e) => setSid(e.target.value)}>
          {strategies.map((s) => {
            const n = splitName(s.name);
            return (
              <option key={s.strategy_id} value={s.strategy_id}>
                {s.strategy_id} — {n.en}{n.zh ? ` (${n.zh})` : ''}
              </option>
            );
          })}
        </select>
      </label>
      <InstrumentPicker value={root} onChange={setRoot} />
      <Segmented label="Sample" name="split" options={SPLITS} value={split} onChange={setSplit} />
      <button type="submit" className="cta" disabled={loading}>
        {loading ? 'Analyzing…' : 'Analyze'}
      </button>
      <p className="hint">
        Train = the period the rules were tuned on; Test = later data the rules never saw. Trust Test more.
      </p>
    </form>
  );
}

function GroupTable({ rows }) {
  return (
    <table className="data-table">
      <thead>
        <tr>
          <th scope="col">Group</th>
          <th scope="col" className="num">Trades</th>
          <th scope="col" className="num">Win rate</th>
          <th scope="col" className="num">Avg / trade</th>
          <th scope="col">Evidence</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((g) => (
          <tr key={g.value} className={g.total_trades < 30 ? 'dim' : undefined}>
            <th scope="row">{g.label}</th>
            <td className="num">{fmtCount(g.total_trades)}</td>
            <td className="num">{fmtPct(g.win_rate)}</td>
            <td className={`num ${toneOf(g.expectancy_r) ?? ''}`}>{fmtR(g.expectancy_r)}</td>
            <td><EvidenceBadge value={g.evidence} /></td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Result({ data, ms, query }) {
  const { perf, regime, loss, trades, strategy } = data;
  const m = perf.merged ?? perf.batch;
  const meta = perf.meta ?? {};
  const path = meta.path_metrics_batch_only;
  const names = splitName(strategy?.name ?? meta.name);
  const ev = evidence(m?.evidence);

  const tradeRows = trades
    .filter((t) => query.split === 'all' || t.split === query.split)
    .sort((a, b) => String(a.entry_ts).localeCompare(String(b.entry_ts)));

  const regimeRows = (regime.regime ?? [])
    .map((g) => ({ ...g, label: regimeLabel(g.value) }))
    .sort((a, b) => b.total_trades - a.total_trades);

  return (
    <section className="result" aria-live="polite">
      <div className="result-head">
        <h2>
          <span className="code">{query.sid}</span>
          <span className="result-name">
            {names.en}
            {names.zh && <span className="zh"> {names.zh}</span>}
          </span>
        </h2>
        <div className="chips">
          <span className="chip">{query.root}</span>
          <span className="chip">{SPLITS.find((s) => s.key === query.split)?.label} sample</span>
          <EvidenceBadge value={m?.evidence} />
        </div>
      </div>

      <p className={`verdict ${ev.tone}`}>{verdict(query.sid, m, meta)}</p>

      {m && m.total_trades > 0 && (
        <div className="stats">
          <Stat label="Avg per trade" value={fmtR(m.expectancy_r)} tone={toneOf(m.expectancy_r)}
            sub={m.expectancy_r_ci95 ? `95% range ${fmtR(m.expectancy_r_ci95[0])} to ${fmtR(m.expectancy_r_ci95[1])}` : undefined} />
          <Stat label="Trades" value={fmtCount(m.total_trades)} sub={`${fmtCount(m.winning_trades)} won · ${fmtCount(m.losing_trades)} lost`} />
          <Stat label="Win rate" value={fmtPct(m.win_rate)} sub={`Avg win ${fmtR(m.avg_win_r)} · loss ${fmtR(m.avg_loss_r)}`} />
          <Stat label="Profit factor" value={fmtNum(m.profit_factor)} sub="Gross profit ÷ gross loss" />
          <Stat label="Net P&L (1 contract)" value={fmtUsd(m.net_profit_usd)} tone={toneOf(m.net_profit_usd)}
            sub={`Costs paid ${fmtUsd(m.transaction_cost_usd)}`} />
          {query.split === 'all' && path && (
            <Stat label="Worst drawdown" value={fmtUsd(path.max_drawdown_usd)} tone="bad"
              sub={`${path.max_consecutive_losses} losses in a row at worst`} />
          )}
          <Stat label="t-statistic" value={fmtNum(m.t_stat)} sub="|t| ≥ 2 ≈ unlikely to be luck" />
          <Stat label="Avg holding time" value={fmtMinutes(m.avg_holding_minutes)} />
        </div>
      )}

      {tradeRows.length > 1 && (
        <Panel title="Running total" note="Each point adds one trade's result. A steady climb matters more than the final number.">
          <EquityChart trades={tradeRows} />
        </Panel>
      )}

      {regimeRows.length > 0 && (
        <Panel
          title="When does it work?"
          note="Market condition when the signal fired. Gray bars have fewer than 30 trades — treat them as anecdotes, not filters."
        >
          <RBarChart rows={regimeRows.map((g) => ({ label: g.label, value: g.expectancy_r, n: g.total_trades }))} />
        </Panel>
      )}

      {GROUP_DIMS.filter((d) => loss.groups?.[d.key]?.length).map((d) => (
        <Panel key={d.key} title={d.label}>
          <GroupTable
            rows={loss.groups[d.key].map((g) => ({ ...g, label: groupValueLabel(g.value) }))}
          />
        </Panel>
      ))}

      <p className="footnote">
        {meta.source} · {meta.first_date} → {meta.last_date} · batch {perf.batch_version}
        {meta.costs && <> · costs ${meta.costs.commission_round_trip_usd} round trip + {meta.costs.slippage_ticks} tick slippage per side</>}
        {perf.speed_trades_after_cutoff > 0 && <> · includes {perf.speed_trades_after_cutoff} live-replay trades</>}
      </p>
      <Timing ms={ms} />
    </section>
  );
}

export default function StrategyPage({ params }) {
  const initial = { ...DEFAULTS, ...params };
  const [strategies, setStrategies] = useState(null);
  const [listError, setListError] = useState(null);
  const [query, setQuery] = useState(initial);
  const [state, run] = useLoader();

  function analyze(qry) {
    setQuery(qry);
    replaceRoute('strategy', qry);
    run(async () => {
      const [perf, regime, loss, tradesResp] = await Promise.all([
        fetchPerformance(qry.sid, qry.root, qry.split),
        fetchRegime(qry.sid, qry.root, qry.split),
        fetchLoss(qry.sid, qry.root, qry.split),
        fetchTrades(qry.sid, qry.root),
      ]);
      return { perf, regime, loss, trades: allTrades(tradesResp), qry };
    });
  }

  useEffect(() => {
    fetchStrategies().then(setStrategies).catch((e) => setListError(e.message));
    analyze(initial); // show the default strategy straight away
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const shown = state.data?.qry ?? query;
  return (
    <>
      <Brand title="How does a strategy hold up?" lede="Pick a strategy and a market. See its results after costs, and when it works." />
      {listError && <p className="status error" role="alert">{listError}</p>}
      {strategies && (
        <StrategyForm strategies={strategies} initial={initial} onSubmit={analyze} loading={state.status === 'loading'} />
      )}
      <LoadStatus state={state} loadingText="Reading the batch views…" />
      {state.data && (
        <div className={state.status === 'loading' ? 'refreshing' : undefined}>
          <Result
            data={{ ...state.data, strategy: strategies?.find((s) => s.strategy_id === shown.sid) }}
            ms={state.ms}
            query={shown}
          />
        </div>
      )}
    </>
  );
}
