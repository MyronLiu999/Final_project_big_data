import { useEffect, useState } from 'react';

import { fetchSignals, fetchSystem } from '../api.js';
import { fmtCount, fmtDateTime, fmtR, groupValueLabel, regimeLabel, splitName } from '../format.js';
import { Brand, InstrumentPicker, LoadStatus, Panel, replaceRoute, Stat, Timing, toneOf, useLoader } from '../ui.jsx';

const ago = (s) => {
  if (s === undefined || s === null) return '—';
  const v = Number(s);
  if (v < 120) return `${Math.round(v)} s ago`;
  if (v < 7200) return `${Math.round(v / 60)} min ago`;
  if (v < 172800) return `${Math.round(v / 3600)} h ago`;
  return `${Math.round(v / 86400)} days ago`;
};

export default function LivePage({ params }) {
  const [root, setRoot] = useState(params.root ?? 'MES');
  const [state, run] = useLoader();

  function load(r) {
    setRoot(r);
    replaceRoute('live', { root: r });
    run(async () => {
      const [signals, system] = await Promise.all([fetchSignals(r), fetchSystem()]);
      return { signals, system };
    });
  }

  useEffect(() => {
    load(root);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const d = state.data;
  const st = d?.signals?.state ?? {};
  const batch = d?.system?.batch_version_record ?? {};
  const active = d?.system?.active_batch ?? {};
  const stream = d?.system?.stream_latest_batch ?? {};
  const replay = d?.system?.replay_status ?? {};

  return (
    <>
      <Brand title="What is the market doing now?" lede="The newest bar the streaming layer processed, and each strategy's latest signal." />
      <form className="query-form" onSubmit={(e) => { e.preventDefault(); load(root); }}>
        <InstrumentPicker value={root} onChange={load} />
        <button type="submit" className="cta" disabled={state.status === 'loading'}>
          {state.status === 'loading' ? 'Refreshing…' : 'Refresh'}
        </button>
      </form>
      <LoadStatus state={state} loadingText="Reading the speed-layer views…" />

      {d && (
        <section className={`result ${state.status === 'loading' ? 'refreshing' : ''}`} aria-live="polite">
          {d.signals.data_stale ? (
            <p className="banner warn" role="status">
              <strong>Not live right now.</strong> The streaming job is stopped, so these are the last values it wrote
              ({ago(st.seconds_since_processed)}). Start the replay to see it update — nothing here should be acted on.
            </p>
          ) : (
            <p className="banner ok" role="status"><strong>Live.</strong> Last bar processed {ago(st.seconds_since_processed)}.</p>
          )}

          <div className="stats">
            <Stat label={`${root} last price`} value={st.price ?? '—'} sub={st.contract} />
            <Stat label="Market condition" value={st.trend ? regimeLabel(`${st.trend}|${st.vol}`) : '—'} />
            <Stat label="Last bar (Chicago)" value={fmtDateTime(st.bar_start_utc)} sub={`mode: ${st.data_mode ?? '—'}`} />
          </div>

          <Panel title="Latest signal per strategy"
            note="Closed = the most recent completed trade; Active = still in the trade; Confirmed = signal bar closed, entry order working.">
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Strategy</th>
                    <th scope="col">Status</th>
                    <th scope="col">Side</th>
                    <th scope="col">Signal (Chicago)</th>
                    <th scope="col" className="num">Entry</th>
                    <th scope="col" className="num">Stop</th>
                    <th scope="col" className="num">Exit</th>
                    <th scope="col" className="num">Result</th>
                  </tr>
                </thead>
                <tbody>
                  {(d.signals.signals ?? []).map((s) => (
                    <tr key={s.signal_id}>
                      <th scope="row">
                        {s.strategy_id}
                        <span className="row-sub">{splitName(s.strategy_name).en}</span>
                      </th>
                      <td><span className={`badge ${s.signal_status === 'Active' ? 'good' : 'neutral'}`}>{s.signal_status}</span></td>
                      <td>{groupValueLabel(s.direction)}</td>
                      <td>{fmtDateTime(s.signal_ts)}</td>
                      <td className="num">{s.entry_reference}</td>
                      <td className="num">{s.stop_loss}</td>
                      <td className="num">{s.exit_price ?? '—'}</td>
                      <td className={`num ${toneOf(s.pnl_r) ?? ''}`}>{s.pnl_r !== undefined ? fmtR(s.pnl_r) : '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>

          <Panel title="Behind the scenes" note="Batch layer = full recomputation from HDFS; speed layer = Kafka → Spark Structured Streaming. The API merges them at the batch cutoff.">
            <div className="stats compact">
              <Stat label="Active batch view" value={active['b:batch_version'] ?? '—'} sub={`cutoff ${active['b:cutoff'] ?? '—'} UTC`} />
              <Stat label="Batch check" value={batch['b:status'] ?? '—'} sub={`${fmtCount(batch['b:check']?.trades)} trades`} />
              <Stat label="Last micro-batch" value={`${fmtCount(stream.rows)} bars`} sub={`${stream.dead_letter ?? 0} rejected · lag ${stream.max_lag_s ?? '—'} s`} />
              <Stat label="Replay" value={replay['c:state'] ?? '—'} sub={`${fmtCount(replay['c:stats']?.sent)} bars sent`} />
            </div>
          </Panel>
          <Timing ms={state.ms} />
        </section>
      )}
    </>
  );
}
