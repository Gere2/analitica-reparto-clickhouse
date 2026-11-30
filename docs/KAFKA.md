# Live ingestion with Kafka

Every Atlas writer uses the same admission path. The mini-app and load generator send browsing events to the API, and the simulator also submits GPS samples, order updates and customer activity. The historical Criteo and Glovo loaders keep their separate bulk-import paths.

```text
Client / simulator → validate IDs and content → Kafka transaction → HTTP 202
                                               atlas.events.v1
                                                     ↓ read_committed
                                    ClickHouse detail tables and views
                                                     ↓ successful inserts
                                         commit Kafka consumer offset
```

One Kafka record contains the immutable JSON lines for one accepted request batch. The writer can group up to four concurrent requests in one Kafka transaction and persist their receipt IDs and checkpoint in one synchronous LMDB write. The group can form during the first four milliseconds the oldest request spends in the queue. Each request keeps its own acceptance, retry or conflict result, returned after the group's checkpoint succeeds. One ordered partition keeps the log replayable across restarts. Recovery indexes missing receipts in bounded batches and advances the saved Kafka offset in the same LMDB transaction. The consumer runs in the Atlas process and groups whole records for ClickHouse. Delivery to ClickHouse is at least once. If an insert succeeds and its acknowledgement is lost, the consumer can replay that insert. The detail tables’ replacement keys and exact-ID aggregates handle immutable copies on read.

The LMDB receipt index stores the fingerprint of each accepted ID and the last indexed Kafka offset. It also stores the classroom and simulation metadata in the existing state volume. On a retriable Kafka commit error, Atlas retries the same transaction once. If its outcome is still uncertain, the next admission fences the previous producer and replays committed records before checking IDs. The same ID and content returns HTTP 200 on retry. Different content returns 409 and rejects the entire batch. If Kafka cannot confirm acceptance, the API returns 503 and the client retries with the original payload.

## Run and measure

```bash
docker compose -f compose.yaml --profile atlas up -d --build --wait
python3 scripts/stream_benchmark.py --events 2000000 --batch 5000
```

Open the dashboard at <http://127.0.0.1:8001/>. Check the accepted, published and pending **event** counts at <http://127.0.0.1:8001/api/status>. Kafka offsets count batch records and transaction markers. The producer and consumer communicate with the broker on the internal Compose network.

The command creates a new run ID. It generates synthetic events with current timestamps, submits them through the normal HTTP API, and periodically queries ClickHouse for a specific event from the current batch. Each visibility measurement includes generation, HTTP, Kafka, ClickHouse and polling. The final SQL query counts physical rows and distinct IDs for this run. The reported rate divides the total events by the elapsed time through that final verification. Use `--rate 5000` to pace the generator. The JSON report is written to `data/atlas/stream-<run-id>.json`.

### Benchmark synthetic purchases

Use a local Atlas installation with test data and enough free disk. Enable the benchmark endpoint on that installation and run the load generator:

```bash
ATLAS_ENABLE_ORDER_BENCHMARK=1 docker compose -f compose.yaml --profile atlas up -d --build --wait
python3 scripts/order_benchmark.py --orders 10000 --batch 1000 --rate 1800
```

Each order contributes a checkout click, a purchase and an initial `created` state in one Kafka transaction per batch. The workload uses fictional catalog prices, stable IDs and its own run ID. The generator samples visible purchases while it submits later batches and checks all three ClickHouse tables after the queue drains. Find the samples, throughput and final counts in `data/atlas/order-benchmark-<run-id>.json`. Omit `--rate` for a maximum-rate run.

The report measures checkout ingestion. Delivery timings and courier positions come from the separate fleet simulator. The benchmark route is disabled by default and is outside the shared gateway and Vercel proxy. Restart Atlas with the default Compose configuration after running the benchmark.

## Measured on 29 November 2026

The local run on an Apple M1 with OrbStack (8 visible CPUs, 1.93 GiB of Docker memory) submitted 400 HTTP batches of 5000 current-timestamp events. ClickHouse returned **2,000,000 physical rows and 2,000,000 distinct IDs** for the run. End-to-end verification took **188.458 s**, averaging **10,612.4 events/s**. All requests succeeded on their first attempt. Across 20 probes during submission, the nearest-rank p95 time to observe the sampled row was **1.494 s** and the maximum was **2.107 s**. This measures local synthetic traffic through one broker and one ClickHouse node. The report includes the individual samples and final backlog. [Raw benchmark report](../benchmarks/kafka/live-2m-2026-11-29.json)

In a separate recovery run, Kafka accepted one event while ClickHouse was stopped. After restarting the API, broker and database, the SQL query found one logical event, the HTTP retry returned one duplicate, and the backlog returned to zero. [Recovery report](../benchmarks/kafka/recovery-2026-11-29.json)

A local client also submitted a manual order through the mini-app checkout API. ClickHouse linked the checkout click, purchase and five delivery states to the same order. One simulated courier produced 49 GPS samples. A repeated request returned HTTP 200, changing the basket under the same order ID returned 409, and the original amount remained EUR 17.56. [Checkout and delivery report](../benchmarks/kafka/manual-checkout-2026-11-29.json)

## Upgrade an existing installation

1. Stop traffic and the old API as described in the [host update guide](DEMO-GUIDE.md). Keep the same Compose project and its existing `atlas_queue` and `clickhouse_data` volumes.
2. Update the existing checkout to the latest `main` (`git switch main` and `git pull --ff-only origin main`) and start it with the Compose command above. On first startup, Atlas reads `/state/outbox.sqlite`. It imports published IDs, digests, counters and metadata, and sends pending rows to Kafka with their original receipt timestamps. Published rows already in ClickHouse stay there. The migration checkpoints the published-ID scan and recognises pending rows retried after interruption.
3. Check `/api/status` for `transport=kafka`, the prior accepted count and a draining backlog. Preserve `kafka_data`, `atlas_queue` and `clickhouse_data` together. A fresh Compose project starts with its own data volumes.

A second independently managed simulation API requires its own state volume and its own `ATLAS_KAFKA_TOPIC` (for example `atlas.second.events.v1`). Each topic has its own receipt history, transactional producer ID and ClickHouse consumer group. Use distinct run IDs across these instances.

This local setup has one broker, one API writer and one ClickHouse node. The topic retains its full history so receipts can be recovered, and disk use grows with the run. The default backlog limit is 200,000 pending events. Once that limit is reached, requests with new events return 503 until the consumer catches up. An outage of the host disk requires a backup.

## Recovery checks

Run these commands on a local test installation. The first starts isolated test topics and checks receipt recovery and transient commit timeouts. When `ATLAS_TEST_CLICKHOUSE_URL` names a disposable ClickHouse instance, it also replays a checkout after two of its three table inserts succeeded and checks all three logical counts. The second stops ClickHouse, submits an event, restarts Atlas and Kafka, then verifies the event in ClickHouse and retries the same ID. Stop other generators first.

```bash
docker compose -f compose.yaml run --rm --no-deps -v ./tests:/workspace/tests:ro -e ATLAS_TEST_KAFKA_BROKERS=kafka:9092 atlas python -m unittest discover -s tests -p test_kafka_ingestion.py -v
python3 scripts/recover_atlas.py
```
