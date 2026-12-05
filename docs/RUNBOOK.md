# QuantEdge runbook (reproducible commands)

Course cluster: `hadoop@ec2-18-222-123-32.us-east-2.compute.amazonaws.com` (key `~/.ssh/hadoop_key`), working dir
`~/mengyuan1_qe`, HDFS root `/tmp/mengyuan1/quantedge`, HBase tables `mengyuan1_qe_*`, Kafka topics `mengyuan1.*`.
Cluster runtime (checked 2026-11-26): Spark 3.5.8-amzn, PySpark driver/executors Python 3.11 + pandas 3.0.5 + pyarrow 25
(no pyyaml → configs are packaged as JSON), system python3 3.9 + pandas 2.3.3, HBase 2.6.4 (REST on :8070), Hive 3.1.3, MSK (IAM).

## 0. Local setup (Windows)
```powershell
uv venv --python 3.9 .venv ; uv pip install --python .venv\Scripts\python.exe pandas pyarrow pyyaml pytest fastapi uvicorn httpx streamlit requests plotly
.venv\Scripts\python -m pytest -q                       # 14 unit tests
uv venv --python 3.11 .venv311 ; uv pip install --python .venv311\Scripts\python.exe pandas==3.0.5 numpy==1.26.4 pyarrow==21.0.0 pyyaml pytest
.venv311\Scripts\python -m pytest -q                    # same tests on the cluster's pandas 3
```

## 1. Local reference pipeline (single process)
```powershell
.venv\Scripts\python scripts\local_pipeline.py --roots MES --src "D:/Uchicago Courses/Trading/TraingReviewAgent/data/history"
```
Bronze copy + manifest → Silver Parquet → DQ report (`data/reports/dq_local.json`) → all 14 strategies → `data/gold/trades_local.parquet`.

## 2. Package and upload
```bash
python scripts/build_zip.py                                   # dist/quantedge.zip (+ configs as JSON)
scp -i ~/.ssh/hadoop_key dist/quantedge.zip batch/*.py streaming/*.py experiments/* hadoop@<cluster>:mengyuan1_qe/...
hdfs dfs -put <bronze csv> /tmp/mengyuan1/quantedge/bronze/source=ibkr_csv_stitched_5m/root=MES/
```

## 3. Batch layer (on the cluster)
```bash
Q=/tmp/mengyuan1/quantedge; HB=http://$(hostname -f):8070
spark-submit --master yarn --py-files quantedge.zip batch/j1_normalize.py --bronze $Q/bronze --silver $Q/silver/bars_5m --reports $Q/reports --roots MES MNQ MGC
spark-submit --master yarn --py-files quantedge.zip batch/j2_backtest.py --silver $Q/silver/bars_5m --gold $Q/gold --roots MES MNQ MGC --cutoff 2026-11-14T00:00:00 --batch-version b2-20261114
spark-submit --master yarn --py-files quantedge.zip batch/j3_serve.py --gold $Q/gold --silver $Q/silver/bars_5m --batch-version b2-20261114 --cutoff 2026-11-14T00:00:00 --hbase $HB --roots MES MNQ MGC
beeline -u jdbc:hive2://localhost:10000/default -n hadoop -f batch/hive_tables.hql
```

## 4. Speed layer (on the cluster)
```bash
K=~/kafka_2.12-3.9.2/bin
$K/kafka-topics.sh --bootstrap-server $BS --command-config ~/client.properties --create --if-not-exists --topic mengyuan1.market.raw.bars --partitions 3 --replication-factor 2
nohup spark-submit --master yarn --packages org.apache.spark:spark-sql-kafka-0-10_2.12:3.5.8 --py-files quantedge.zip \
  streaming/stream_job.py --hbase $HB --silver $Q/silver/bars_5m --bootstrap "$BS" --checkpoint $Q/checkpoints/stream_v2 > stream.log 2>&1 &
hdfs dfs -get $Q/silver/bars_5m silver_cache
cd streaming && cp ../quantedge.zip . && python3 replay_producer.py --silver ../silver_cache --roots MES MNQ MGC --start 2026-11-01 --speed 100
#   fault injection: --dup-rate 0.05 --ooo-rate 0.03 --delay-rate 0.01 --delay-bars 60 --drop-rate 0.0 --seed 11
```
The speed layer reads the active batch cutoff at start-up; start it after the batch switch it should complement.

## 5. API + web app (local, through an SSH tunnel)
```powershell
ssh -i $HOME\.ssh\hadoop_key -N -L 8070:localhost:8070 hadoop@ec2-18-222-123-32.us-east-2.compute.amazonaws.com
.venv\Scripts\python -m uvicorn api.main:app --port 8000          # http://127.0.0.1:8000/docs
.venv\Scripts\python -m streamlit run frontend\app.py              # http://127.0.0.1:8501
```
Use `127.0.0.1`, not `localhost`, on Windows (an IPv6 fallback added ~2 s per request in our measurements).

Main web app (React + Vite, `web/`; proxies `/api` to the FastAPI server on :8000):
```powershell
cd web ; npm install ; npm run dev                                 # http://localhost:5173
```
Pages: Strategy (one strategy's results after costs, running total, when it works), Compare (all strategies on one
market), Day review (one session with entries/exits), Live (speed-layer state and latest signals). The Streamlit app
above is kept as the original prototype.

## 6. Experiments
| Experiment | Command | Output |
|---|---|---|
| E1 cluster scaling | `bash experiments/scalability_cluster.sh` (cluster) | `experiments/e1_cluster.tsv` |
| E1 single process | `python experiments/scalability_local.py --src ...` | `experiments/results/e1_local.json` |
| E1 API latency | see docs/REPORT.md §5 | `experiments/results/e1_api_latency_via_tunnel.json` |
| E2 fault tolerance | `experiments/speed_snapshot.py dump/reset` + replay with faults + `yarn application -kill` + restart | REPORT §6 |
| E3 batch/speed consistency | compare `gold/trades/batch_version=b2-*` with `speed_snapshot.py dump` | REPORT §7 |

## 7. Clean up shared resources
```bash
yarn application -list | grep mengyuan1_qe_stream     # kill a running stream job: yarn application -kill <id>
hdfs dfs -rm -r -skipTrash /tmp/mengyuan1/quantedge/gold_proxy /tmp/mengyuan1/quantedge/silver_proxy /tmp/mengyuan1/quantedge/bronze_proxy
```

## 8. Demo mode for the speed layer
The active view is `b2-20261114` (cutoff 2026-11-14), so replaying November adds nothing to the merged statistics
(all of it is already in the batch view). To demo batch + speed merging, point the active view back to `b1-20261101`
(one put — the same atomic switch J3 performs), start the stream job, then replay from 2026-11-01:
```bash
curl -s -X PUT -H "Content-Type: application/json" localhost:8070/mengyuan1_qe_batch_metadata/active -d \
 '{"Row":[{"key":"YWN0aXZl","Cell":[{"column":"YjpiYXRjaF92ZXJzaW9u","$":"'$(echo -n b1-20261101|base64)'"},{"column":"YjpjdXRvZmY=","$":"'$(echo -n 2026-11-01T00:00:00|base64)'"}]}]}'
```
Switch back by re-running J3 for b2 (or the same put with b2 values).
