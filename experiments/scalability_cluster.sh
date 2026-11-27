#!/usr/bin/env bash
# E1 scalability on the course cluster (YARN). Data = OANDA CFD 5m PROXY (2010-2020), NOT CME futures:
# used only for performance numbers; results are written to gold_proxy and never served.
# Usage (on the cluster master, in ~/mengyuan1_qe):  bash experiments/scalability_cluster.sh > e1.log 2>&1
set -u
Q=/tmp/mengyuan1/quantedge
STRATS="ORB_PLAIN TFO PB DT"
OUT=experiments/e1_cluster.tsv
echo -e "case\troots\tstart\tinput_bars\ttrades\twall_s" > $OUT

t0=$(date +%s.%N)
spark-submit --master yarn --py-files quantedge.zip batch/j1_normalize.py --bronze $Q/bronze_proxy \
  --silver $Q/silver_proxy/bars_5m --reports $Q/reports_proxy --roots MES MNQ MGC --source oanda_cfd_5m \
  --data-version proxy-oanda-v1 > e1_j1.log 2>&1
echo -e "J1_normalize_proxy\tMES MNQ MGC\t-\t$(grep -oP 'J1 silver rows: \K[0-9]+' e1_j1.log)\t-\t$(echo "$(date +%s.%N) - $t0" | bc)" >> $OUT

run() {  # case roots start
  local t=$(date +%s.%N)
  spark-submit --master yarn --py-files quantedge.zip --conf spark.sql.shuffle.partitions=96 batch/j2_backtest.py \
    --silver $Q/silver_proxy/bars_5m --gold $Q/gold_proxy --roots $2 --strategies $STRATS \
    --cutoff 2020-06-01T00:00:00 --start $3 --batch-version e1-$1 --partitions 96 > e1_$1.log 2>&1
  local w=$(echo "$(date +%s.%N) - $t" | bc)
  local line=$(grep "^J2 trades" e1_$1.log)
  echo -e "$1\t$2\t$3\t$(echo $line | grep -oP 'input_bars: \K[0-9]+')\t$(echo $line | grep -oP 'trades: \K[0-9]+')\t$w" >> $OUT
}
run S1 MES 2019-10-01
run S2 MES 2017-01-01
run S3 MES 2010-01-01
run S4 "MES MNQ MGC" 2010-01-01
cat $OUT
