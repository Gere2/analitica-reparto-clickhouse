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

One Kafka record contains the immutable JSON lines for one accepted batch. Mixed purchases can therefore enter the log atomically. One ordered partition and one transactional writer serialize the synchronous duplicate/conflict checks. The consumer runs in the Atlas process and groups whole records for ClickHouse. Kafka delivery is at least once.

### Recovering a publication

* If ClickHouse acknowledges all writes but Kafka fails to confirm the offset, the running publisher retries only that checkpoint. It holds the batch and reads no further messages until the commit succeeds.
* If an INSERT response is lost, the next attempt checks the destination for those event UUIDs. After startup, the consumer makes the same check for records through the cumulative event count recovered from Kafka and the receipt index. This works even if polling groups the records differently. The checks run per destination table, in chunks of up to 4,000 IDs. Only missing rows are written. New batches beyond the recovery boundary skip the lookup.
* A stable ClickHouse query ID per Kafka topic protects the recovery read against a previous query still executing on the same server. An error during the lookup leaves the Kafka offset pending. Inspect physical counts without `FINAL` and compare against `uniqExact(event_id)` when auditing a run.

This assumes one owner per topic, stable routing of each immutable event ID and a single ClickHouse server shared by all attempts. There is no distributed transaction across Kafka, ClickHouse and materialized views. A different writer racing on the same ID, an inconsistent restore or a separate view failure requires independent checks. The recovery path leaves existing duplicates untouched. The direct ClickHouse Kafka consumers in the hybrid lab bypass this API publisher.

The LMDB receipt index stores the fingerprint of each accepted ID and the last indexed Kafka offset. It also stores the classroom and simulation metadata in the existing state volume. On a retriable Kafka commit error, Atlas retries the same transaction once. If its outcome is still uncertain, the next admission fences the previous producer and replays committed records before checking IDs. The same ID and content returns HTTP 200 on retry. Different content returns 409 and rejects the entire batch. If Kafka cannot confirm acceptance, the API returns 503 and the client retries with the original payload.

## Run and measure

```bash
docker compose -f compose.yaml --profile atlas up -d --build --wait
python3 scripts/stream_benchmark.py --events 2000000 --batch 5000
```

Open the dashboard at <http://127.0.0.1:8001/>. Check the accepted, published and pending **event** counts at <http://127.0.0.1:8001/api/status>. Kafka offsets count batch records and transaction markers. The producer and consumer communicate with the broker on the internal Compose network.

The command creates a new run ID and submits current-timestamp synthetic events through the normal HTTP API. The report times generation and encoding separately. HTTP acknowledgement includes Kafka commit and the receipt checkpoint. Independent SQL probes time visibility from each sampled HTTP send while subsequent batches continue. The end-to-end rate includes generation, submission, backlog drain and a final exact check of physical rows and distinct IDs. Use `--rate 5000` to pace the generator and `--workers 2` to overlap two HTTP batches. The JSON report defaults to `data/atlas/stream-<run-id>.json`. Set `--output` to choose another path.

### Measuring 20 million events in 15 minutes

The target needs about **22,222 events/s end to end**. Run on a local Atlas installation with Kafka, an empty queue, other generators paused and enough disk for the Kafka history, receipt index and ClickHouse data. The December Windows run used roughly 12.3 GiB of host free space during loading.

```bash
python3 scripts/stream_benchmark.py --events 20000000 --batch 5000 --workers 2 --output data/atlas/stream-20m-15min.json
```

Use `python` on Windows. The report sets `target_20m_in_15min_met` only when all 20 million distinct IDs are verified within 900 seconds, the publisher backlog is zero and the physical row count also equals 20 million. The benchmark accepts HTTP 200 on an identical retry and sends the same payload again after a transport failure. Each run uses fresh event IDs. These are synthetic app events. The order benchmark below measures the mixed checkout workload separately.

To compare larger requests on an isolated installation, set `ATLAS_EVENT_BATCH_SIZE` before restarting Atlas with Compose. The default is 5,000. Values up to 25,000 also raise the `/api/events` HTTP body limit to 12 MiB. Keep the 5,000-event setting for the first 20-million-event attempt.

### December throughput measurements

The 20-million-event Windows baseline took 4,781.485 seconds. The publisher had zero pending events at 388 of 389 progress checks. That points to admission as the throughput limit in that run. On the Mac, the instrumented 120,000-event disk trial averaged 92 ms per batch in the serialized admission section. The Kafka transaction commit averaged 13 ms, LMDB write commit averaged 31 ms, and the ClickHouse insert averaged 29 ms. The latter runs in the publisher alongside admission.

Atlas now reuses the canonical event JSON when it sends a Kafka record. For app events, the ClickHouse publisher passes the queued JSON lines through without parsing and encoding them again. The receipt digest and transaction acknowledgement are preserved.

| Apple M1 trial | Events | End-to-end events/s | HTTP ack p95 | SQL visibility p95 |
|---|---:|---:|---:|---:|
| Main, disk volumes, 5,000 per batch, two HTTP workers | 80,000 | 23,227 | 464 ms | 537 ms |
| Optimized, disk volumes, 5,000 per batch, two HTTP workers | 80,000 | 27,935 | 524 ms | 550 ms |
| Optimized, disk volumes, 5,000 per batch, two HTTP workers, instrumented | 240,000 | 28,232 | 502 ms | 844 ms |
| Optimized, memory-backed storage, 5,000 per batch, two HTTP workers | 1,000,000 | 37,833 | 293 ms | 353 ms |

The matched disk trials improved throughput by 20.3%. The 240,000-event disk test finished in 8.501 seconds, and the memory-backed million-event test in 26.432 seconds. Exact SQL checks found zero physical duplicates, and both runs drained to zero pending. The 10,000- and 20,000-event requests had lower throughput in the disk trials. The 20-million-event HTTP deadline still needs a timed run with the optimized version on a host with enough space for the retained data. [Trial results and per-stage profile](../benchmarks/kafka/ingestion-speed-2026-12-13.json)

### Disk verification on 14 December

There are two distinct ingestion tests. The direct path is a separate benchmark. The classroom app continues to use the HTTP writer described above.

**Direct Kafka ingestion.** [The disk test](../benchmarks/kafka/native/README.md) verified 20,000,000 synthetic events in 129.514 seconds, including generation and exact counts. A second audit after replacing both containers read every Kafka message back and matched the four partition hashes. ClickHouse retained 20 million physical rows and 20 million distinct IDs. This profile uses a separate plain MergeTree table, four partitions and no HTTP receipt index. Its SQL visibility p95 was 710.93 ms across 100 samples.

**Atlas HTTP ingestion.** The server now reuses the normalized session ID, run ID and timestamp when they repeat in one request. It still validates each action and hashes each event independently. The generator shares session data across five related actions. The receipt encoder retains the existing sorted JSON representation. A [four-run comparison](../benchmarks/kafka/http-admission-2026-12-14.json) used the same updated client and fresh disk volumes per trial. Each trial sent 240,000 events in batches of 5,000 with two HTTP requests in flight.

| Server | Verified events/s per trial | Combined events/s | Time to SQL p95 per trial |
|---|---:|---:|---:|
| Before these changes | 22,134 and 31,676 | 26,059 | 843 and 417 ms |
| With request-local reuse | 27,593 and 34,791 | 30,777 | 1,082 and 445 ms |

Combining each pair by total events divided by total elapsed time gives an 18.1% throughput gain. The SQL p95 was worse in both pairs, each based on 16 probes. The small sample and trial-to-trial variation limit how far this comparison generalizes.

The [two-million-event HTTP run](../benchmarks/kafka/http-2m-2026-12-14.json) took 110.550 seconds, or 18,091 events/s. The first million took 40.619 seconds to acknowledge, and the next million took another 69.608 seconds. All nine progress checks saw zero pending events. The HTTP acknowledgement p95 was 1,002 ms and SQL visibility p95 was 717 ms. The consumer can publish the Kafka record while Atlas checkpoints receipts before returning HTTP 202. The [restart control](../benchmarks/kafka/http-restart-2026-12-14.json) used a separate event after this timed run. Atlas returned 202 once, 200 on an identical retry and 409 on a batch containing a new event and a conflicting copy. Both retry checks passed again after replacement of the API, broker and database containers. The control still had one row, and the original run still had two million unique rows.

**Two HTTP writers on disk.** The [parallel test](../benchmarks/kafka/http-parallel-2m-2026-12-14.json) sent one million events per API, with one client process per writer, one outstanding request each and batches of 5,000. Both shared Kafka and ClickHouse. Each owned a separate topic and receipt index. The combined clock included both clients, their individual checks, final status and one exact SQL count across the two run IDs. It took 80.712 seconds to verify 2,000,000 physical rows and 2,000,000 distinct IDs, with both queues empty. The SQL p95 was 506 ms and 498 ms respectively, with 20 samples per writer.

The combined rate of 24,780 events/s exceeded the single-writer run by 37% and the 15-minute target rate by 11.5%. The producer process count also changed. The trial covered a tenth of the target volume. It used disjoint IDs and kept each retry on its original writer. A retry sent to the other writer could bypass the first writer's receipt index. Do not put these instances behind round-robin routing.

#### Can ordered event IDs reduce receipt costs?

The HTTP writer checks each incoming event ID in LMDB and checkpoints its 32-byte digest. The [isolated receipt experiment](../benchmarks/kafka/receipt-locality-2026-12-14.json) ran UUIDv5, UUIDv7, UUIDv7, UUIDv5 in that order. Each trial used a fresh memory-backed LMDB environment and 50 batches of 5,000 IDs. We looked up each key and wrote the same number of receipts, using a fixed-size hash of the key as a stand-in for the payload digest. Each run checked 250,000 distinct keys and read back the last 5,000 receipts.

| Event ID | Lookup and checkpoint time, two trials | Mean data file length |
|---|---:|---:|
| UUIDv5 | 439 and 432 ms | 50.04 MB |
| UUIDv7 | 80 and 82 ms | 30.11 MB |

The average time for these index operations fell by 81.4% and the mean file length fell by 39.8%. Generation, hashing, disk sync costs on physical storage, HTTP and both streaming services were outside this measurement. The test only supports a hypothesis about index performance. It cannot establish the gain for a live API.

To reproduce the isolated test, use Python 3.14 on the host and the Atlas image. The container reads raw IDs from standard input with no network access.

```bash
docker build -f Dockerfile.atlas -t atlas-receipt-lab:local .
set -o pipefail
python3.14 -B benchmarks/kafka/receipt_locality.py generate | \
  docker run --rm --network none --read-only --tmpfs /scratch:size=64m -i \
  -v "$PWD/benchmarks/kafka/receipt_locality.py:/opt/experiment.py:ro" \
  atlas-receipt-lab:local python -B /opt/experiment.py consume
```

The live client now has an optional [Python UUIDv7](https://docs.python.org/3.14/library/uuid.html#uuid.uuid7) mode. It replaces only the event IDs before encoding a batch. Retries reuse identical request bytes. A new execution creates new IDs. Default generation and deterministic replay retain UUIDv5. The ordered mode still pays the original generator cost.

The next comparison should run each command with the same Python version, on a fresh isolated Atlas stack each time, using its local API and matching ClickHouse URL. The disk reserve stopped the first UUIDv7 attempt before submission. There is no end-to-end UUIDv7 result yet.

```bash
python3.14 scripts/stream_benchmark.py --events 2000000 --batch 5000 --workers 2 --event-ids uuid5 --output trial-v5.json
python3.14 scripts/stream_benchmark.py --events 2000000 --batch 5000 --workers 2 --event-ids uuid7 --output trial-v7.json
```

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

Run these commands on a disposable local test installation. The first starts isolated Kafka topics. It checks receipt recovery and transient commit timeouts, replays a checkout after two table writes and kills a child publisher after a 5,000-row insert. It counts inserts before merges and verifies a restart with an empty receipt directory, a lost ClickHouse reply and a failed consumer commit. The second stops ClickHouse, submits an event, restarts Atlas and Kafka, then verifies the event in ClickHouse and retries the same ID. Stop other generators first.

```bash
docker compose -f compose.yaml run --rm --no-deps -v ./tests:/workspace/tests:ro -e ATLAS_TEST_KAFKA_BROKERS=kafka:9092 -e ATLAS_TEST_CLICKHOUSE_URL=http://clickhouse:8123/ atlas python -m unittest discover -s tests -p test_kafka_ingestion.py -v
python3 scripts/recover_atlas.py
```
