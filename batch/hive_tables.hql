-- Hive external tables over the QuantEdge data lake (Parquet written by the Spark jobs). CNetID-prefixed.
-- beeline -u jdbc:hive2://localhost:10000/default -n hadoop -f batch/hive_tables.hql

CREATE EXTERNAL TABLE IF NOT EXISTS mengyuan1_qe_bars_5m (
  event_id STRING, contract_symbol STRING, timeframe STRING,
  bar_start_utc TIMESTAMP, bar_end_utc TIMESTAMP, session_date DATE,
  open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE, volume BIGINT,
  is_roll_window BOOLEAN, source STRING, data_version STRING, quality_flag STRING)
PARTITIONED BY (root STRING, year INT, month INT)
STORED AS PARQUET
LOCATION '/tmp/mengyuan1/quantedge/silver/bars_5m';
MSCK REPAIR TABLE mengyuan1_qe_bars_5m;

CREATE EXTERNAL TABLE IF NOT EXISTS mengyuan1_qe_trades (
  trade_id STRING, signal_id STRING, run_id STRING, strategy_version STRING, contract_symbol STRING,
  timeframe STRING, direction STRING, kind STRING, signal_ts TIMESTAMP, entry_ts TIMESTAMP, exit_ts TIMESTAMP,
  entry_price DOUBLE, exit_price DOUBLE, stop_price DOUBLE, initial_risk_points DOUBLE, qty INT,
  commission DOUBLE, slippage_ticks DOUBLE, gross_pnl DOUBLE, net_pnl DOUBLE, pnl_r DOUBLE, mae_r DOUBLE,
  mfe_r DOUBLE, hold_minutes DOUBLE, exit_reason STRING, trend_regime STRING, vol_regime STRING,
  strong_trend BOOLEAN, session_bucket STRING, on_roll_window BOOLEAN, session_date DATE, split STRING,
  data_version STRING, chunk_id STRING)
PARTITIONED BY (batch_version STRING, root STRING, strategy_id STRING)
STORED AS PARQUET
LOCATION '/tmp/mengyuan1/quantedge/gold/trades';
MSCK REPAIR TABLE mengyuan1_qe_trades;

-- Example: out-of-sample expectancy per strategy in the active batch
SELECT root, strategy_id, COUNT(*) AS n, ROUND(AVG(pnl_r), 4) AS exp_r, ROUND(SUM(net_pnl), 2) AS net_usd
FROM mengyuan1_qe_trades
WHERE batch_version = 'b2-20261114' AND split = 'test'
GROUP BY root, strategy_id ORDER BY root, exp_r DESC;
