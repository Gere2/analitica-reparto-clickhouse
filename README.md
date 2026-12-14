# Delivery Atlas · Project II

Advanced Databases, Universidad Francisco de Vitoria · 13 December 2026  
Geremi Contreras, Anuar Haddad, Yago Echenique and Juanro

Delivery Atlas extends our Project I food delivery application with live ingestion through Apache Kafka in KRaft mode and ClickHouse. This archive contains the Markdown documentation, executable demo source, SQL verification and the 15-minute presentation. The live path generates its own fictional data.

[Presentation and script PDF](presentaciones/final-2026-12-13/Delivery-Atlas-Presentation.pdf) · [Interactive slides](presentaciones/final-2026-12-13/Delivery-Atlas.html) · [Speaking order](docs/PRESENTATION.md) · [Demo guide](docs/DEMO-GUIDE.md)

## Use case and database choice

Customers search, open products, add items to their baskets and submit orders. A second simulator emits courier positions and order status changes. The system needs to make ongoing activity queryable and use event history to compare cities, count checkout activity and show the latest courier positions.

ClickHouse stores data by column and compresses values of the same type together. An analytical query can read the time, city, action and ID columns needed for an aggregation over the history, and MergeTree tables accept batches of events. Materialized views maintain daily counts and the latest observed courier and order states. In a separate warm-read comparison on one million GPS positions, PostgreSQL served the indexed latest-position query faster, while ClickHouse served the full count by hour and courier faster. The history aggregation is closer to our analytical workload. [Comparison methodology and results](benchmarks/gps/CROSS-DATABASE.md)

## Architecture

```text
Synthetic generator   Mini-app   Courier and order simulator
          \              |             /
                Python Atlas API
            validate + check event IDs
                         |
             transactional producer
                         |
           Apache Kafka 4.2 (KRaft)
                    atlas.events.v1
                         |
           consumer reads committed records
                         |
       ClickHouse detail tables and materialized views
                         |
            dashboard and analytical queries
```

| Component | Role | Source |
|---|---|---|
| Producer workload | Creates live synthetic traffic and sends batches to `POST /api/events`. The mini-app and fleet simulator also use Atlas admission. | `scripts/atlas.py`, `scripts/stream_benchmark.py`, `atlas/simulation.py` |
| Kafka producer | Validates and canonicalizes events, checks the receipt index and commits accepted rows as a single transaction per request. | `atlas/server.py`, `atlas/contract.py`, `atlas/kafka_store.py` |
| Kafka in KRaft mode | One combined broker/controller stores the log and metadata. The broker port is 9092, the controller port is 9093 and both stay inside the Docker network. | `compose.yaml` |
| Consumer and publisher | Reads committed records in order, groups whole records, writes to ClickHouse and commits the offset after all target inserts succeed. | `atlas/kafka_store.py`, `atlas/server.py`, `atlas/clickhouse.py` |
| ClickHouse | Stores app events, positions, customer activity, purchases and order snapshots. SQL defines detail tables and materialized views for repeated queries. | `sql/atlas.sql`, `sql/atlas_operations.sql`, `sql/atlas_agents.sql`, `sql/atlas_miniapp.sql` |

### Topic and format

- **Topic** `atlas.events.v1`, one ordered partition and replication factor 1. Atlas explicitly creates it through the Kafka admin client at startup. The broker has automatic topic creation disabled. The demo retains the topic history so the receipt index can replay committed messages.
- **Record key** The cumulative accepted event count, encoded as UTF-8 decimal text. Partition 0 provides a single ordered sequence the consumer and receipt recovery can verify.
- **Record value** UTF-8 JSON Lines. Each record contains every newly accepted row from one API batch. App events use schema version 1 and include UUID event and session IDs, a UTC timestamp, action, city, source and the synthetic run ID. Atlas adds `ingested_at`. Other supported streams include a route field `_stream`, which the publisher removes before insertion.
- **Timing and identity** Atlas returns HTTP 202 after the Kafka transaction and receipt checkpoint succeed. An identical retry returns HTTP 200. Conflicting content for an accepted ID returns HTTP 409. The receipt index persists fingerprints and its Kafka checkpoint in LMDB. The consumer reads with `read_committed` and offsets advance only after ClickHouse inserts succeed.

A synthetic input event before Atlas adds the ingestion timestamp:

```json
{
  "schema_version": 1,
  "event_id": "6209bf46-09dd-49a6-ad18-ad919e568e82",
  "session_id": "c666219b-5fa4-4a2c-bc87-0391caba76e4",
  "event_time": "2026-12-13T21:15:00.000+00:00",
  "event_type": "search",
  "section": "search",
  "city_id": "madrid",
  "source": "atlas-generator",
  "source_kind": "synthetic",
  "simulation_run_id": "7eb57a4c-44bd-430b-a80d-5b3e355d7920"
}
```

## Start from a clean machine

Use Docker with Compose v2 and Python 3.10 or later. Give Docker about 4 GB of RAM for the lab and allow several GB of disk for images and the demo data. The local demo uses ports 8001 and 8124 and binds them to loopback. On Windows, use `python` wherever the commands below say `python3`.

Extract the ZIP, open a terminal in the folder containing this README and run:

```bash
docker compose -f compose.yaml --profile atlas up -d --build --wait
docker compose -f compose.yaml --profile atlas ps
docker compose -f compose.yaml --profile atlas exec -T kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --describe --topic atlas.events.v1
```

Compose starts Kafka in KRaft mode and starts ClickHouse. After both are healthy, it starts Atlas from `Dockerfile.atlas`. Atlas initializes the ClickHouse schema, creates or verifies the Kafka topic and starts the consumer with the API. The topic description should show one partition, with partition 0 led by the broker. The broker log, ClickHouse tables and receipt index use separate named volumes. These commands use the `atlas` profile and need no public dataset, LLM or cloud credentials.

Visit [the dashboard](http://127.0.0.1:8001/?tour=off&view=simulated#tracking) and [the status endpoint](http://127.0.0.1:8001/api/status). Status should show Kafka as the transport. Start a paced stream in a terminal:

```bash
python3 scripts/stream_benchmark.py --events 60000 --batch 5000 --workers 2 --rate 3000 --output data/atlas/canvas-smoke.json
```

The client prints a new run ID and periodic acknowledgements. Refresh status while it runs to see the accepted, published and pending event counters. The script queries live ClickHouse samples while sending later batches. At the end `physical` and `distinct_ids` should both equal 60,000, `physical_duplicate_rows` should equal zero and `final_status.pending` should equal zero. The report records p95 HTTP acknowledgement latency, p95 SQL visibility latency and total time through the exact count. Run this with the dashboard simulator paused so the queue counters describe the benchmark.

To see continuous courier and order activity, stop the benchmark first. In the dashboard open **Live customers and delivery**, select **Traffic simulator** and choose **Start customers and delivery**. The map and order counters update as the simulator publishes rows. Use the dashboard's **Stop** control to end that run.

When finished, stop the local services while keeping the data volumes:

```bash
docker compose -f compose.yaml --profile atlas stop
```

## Live presentation demo

With Kafka and ClickHouse running locally, pause other generators and wait for the queue to drain. Run the trace from the archive root.

```bash
python3 scripts/trace_gps_event.py
```

Open the map URL printed by the script. It prepares a simulated courier and freezes its initial position. Press Enter to send one GPS update. The identical retry receives HTTP 200 after the first request receives HTTP 202. The script confirms one physical row and one distinct event ID in ClickHouse, then checks that the same courier's latest coordinates reach the map. The [live demo guide](docs/DEMO-GUIDE.md) and [speaking order](docs/PRESENTATION.md) split the live trace and the SQL explanation.

## Inspect and query the stored data

The ClickHouse SQL editor is at [127.0.0.1:8124/play](http://127.0.0.1:8124/play). This loopback demo uses `demo` for both username and password. The following file has the exact-count query plus two analytical queries. Replace `RUN_UUID` with the run ID printed by the benchmark:

```bash
docker compose -f compose.yaml --profile atlas exec -T clickhouse clickhouse-client --user demo --password demo --param_run RUN_UUID --multiquery < sql/project_ii_demo.sql
```

In Windows PowerShell, use:

```powershell
Get-Content -Raw sql/project_ii_demo.sql | docker compose -f compose.yaml --profile atlas exec -T clickhouse clickhouse-client --user demo --password demo --param_run RUN_UUID --multiquery
```

1. **Verify the run.** Count physical rows and distinct event IDs. The difference counts physical duplicates.
2. **Compare activity by city and time.** Group events into ten-second buckets and count checkout actions per city. This shows activity as the stream grows.
3. **Compare customer journey stages by city.** Count distinct sessions that reached search, product view, basket and checkout. These are counts of simulated stages and illustrate the query structure.

## Implementation and reflection

The same event could be submitted twice after a network interruption, and Kafka may confirm a transaction even if the API times out waiting for the result. The producer fences the old writer and replays its committed messages before taking new writes when the earlier outcome is uncertain. Kafka-to-ClickHouse delivery is at least once. If acknowledgement of an insert or offset is lost, the consumer can replay the batch. The detail tables use replacement keys and the rollup stores exact event-ID states to avoid inflating logical counts.

The original 20-million-event Windows run completed in **79 min 41 s**, with 20 million physical rows, 20 million distinct IDs and zero pending. Its original runner marked the HTTP check failed after idempotent retry receipts, so the exact SQL counts and the HTTP status are both retained in the evidence. The queue was empty at 388 of 389 progress samples, pointing to time spent admitting batches rather than a growing ClickHouse backlog.

The optimized producer reuses the event serialization, and the ClickHouse publisher passes app-event JSON through without decoding and serializing each row again. With 5,000 events per batch and two HTTP workers, matched disk-backed trials improved from **23,227 to 27,935 events/s**. The optimized 240,000-event disk trial reached **28,232 events/s** in **8.501 s**, with **502 ms** HTTP p95 and **844 ms** SQL visibility p95. A separate million-event test in memory-backed storage reached **37,833 events/s** in **26.432 s**. Both had zero physical duplicates and zero remaining backlog. These are app events. The optional order benchmark sends a checkout action, a purchase and an initial status for each synthetic order.

Ingesting and verifying 20 million events within 15 minutes requires about **22,222 events/s** for the full run. The shorter optimized trials exceeded that rate. The full-volume timing with the optimized version remains to be measured. Keeping the log and receipt index makes recovery possible and increases disk use. One ordered partition simplifies identity checks and atomic mixed-stream batches. Higher sustained rates may require partitioning by an ownership key and redesigning receipt indexing and ordering around those partitions. The single-node lab does not provide replication or failover.

- [Kafka configuration, recovery and detailed results](docs/KAFKA.md)
- [Recorded 20-million run](benchmarks/kafka/live-20m-2026-12-13.json)
- [Optimized trial results and profiling](benchmarks/kafka/ingestion-speed-2026-12-13.json)
- [Offline presentation](presentaciones/final-2026-12-13/Delivery-Atlas.html) · [English speaker script](presentaciones/final-2026-12-13/SCRIPT-EN.md)

## Check the code

Run the contract and mini-app tests without a live broker:

```bash
python3 -m unittest discover -s tests -p test_atlas.py
python3 -m unittest discover -s tests -p test_miniapp.py
```

The ClickHouse-dependent mini-app test is skipped unless `ATLAS_TEST_CLICKHOUSE_URL` is set. The packaged Kafka integration tests can be run on a disposable Compose installation:

```bash
docker compose -f compose.yaml --profile atlas run --rm --no-deps -v ./tests:/workspace/tests:ro -e ATLAS_TEST_KAFKA_BROKERS=kafka:9092 -e ATLAS_TEST_CLICKHOUSE_URL=http://clickhouse:8123/ atlas python -m unittest discover -s tests -p test_kafka_ingestion.py -v
```

The course package snapshots the Delivery Atlas source based on main at `0dfd5eb` and the optimized ingestion changes identified by checksum in the included benchmark report. The project used Codex/ChatGPT and Claude assistance for implementation, documentation and validation. The tests and dated run outputs are included so the results can be checked.
