# Delivery Atlas

Delivery Atlas is a fictional food-delivery platform whose analytical events are stored and queried in ClickHouse. A Python API accepts customer actions, order snapshots and GPS positions into Apache Kafka, publishes committed batches to ClickHouse, and serves English dashboards with a real Madrid basemap and simulated couriers.

**[Final delivery index](docs/FINAL-DELIVERY.md)** · **[Installation](docs/ATLAS-INSTALL.md)** · **[Demo and rehearsal](docs/DEMO-GUIDE.md)** · **[Current database model](docs/DATABASE-STRUCTURE.md)**

## Presentation

**[View the 12 illustrated slides on GitHub](presentaciones/final-2026-12-16/02-Presentacion.pdf)** · [Slide overview](presentaciones/final-2026-12-16/Slides-preview.jpg) · [Slides and full script](presentaciones/final-2026-12-16/Delivery-Atlas-15-min.pdf) · [Script and 20 questions](presentaciones/final-2026-12-16/03-Guion-EN.pdf)

The slides, screenshots and measurements below can be reviewed directly on GitHub without running the demo.

- **GPS replay.** [Find the courier on the map](presentaciones/final-2026-12-16/Fuentes/Verificacion-16-dic/Illustrated-GPS.png) and [check the row counts](presentaciones/final-2026-12-16/Fuentes/Verificacion-16-dic/Illustrated-demo.json). The retry added zero events. ClickHouse returned 50,002 distinct GPS updates across 501 couriers.
- **Hybrid ingestion.** [View the 50,000-event demo](presentaciones/final-2026-12-16/Fuentes/Verificacion-16-dic/Illustrated-hybrid.png) and [inspect the separate audit of 200 million events](presentaciones/final-2026-12-16/Fuentes/benchmarks/200M-PC-v2/exact.json).
- **PostgreSQL and ClickHouse.** Compare the [latest position lookup](presentaciones/final-2026-12-16/Fuentes/benchmarks/gps/clickhouse-vs-postgresql-1m-2026-12-13.json) with [hourly counts](presentaciones/final-2026-12-16/Fuentes/benchmarks/gps/clickhouse-vs-postgresql-hourly-1m-2026-12-13.json) on the same million positions.

[Interactive HTML](web/presentacion.html) · [Timed route](docs/PRESENTATION.md) · [Practice by speaker and test results](presentaciones/final-2026-12-16/README.md)

Start Docker and open **Abrir Atlas.command** on the Mac. From another platform run `./scripts/start_presentation.sh` with Docker Compose and open [the local deck](http://127.0.0.1:18416/plan-b.html). The talk takes 13:45 plus 1:15 for transitions. The Mac runs its own Kafka, Atlas and ClickHouse stack. The [public slides](https://delivery-atlas-demo.vercel.app/presentacion) and [mobile script](https://delivery-atlas-demo.vercel.app/ensayo) work independently of the remote live dashboard.

The [completed PC run](presentaciones/final-2026-12-16/Fuentes/benchmarks/200M-PC-v2/resultado.json) made **200,000,000 events** visible after 49:20. The [exact audit](presentaciones/final-2026-12-16/Fuentes/benchmarks/200M-PC-v2/exact.json) finished at 55:52 with zero duplicate IDs. These are elapsed times from the same start. The earlier HTTP-only and native experiments below used different workloads.

[Project II as delivered](https://github.com/Gere2/analitica-reparto-clickhouse/tree/0e96db1faaf6d7670f241ab6a0cdab23fb9e274f) preserves the 126 files in the 13 December package, including the original project README. The current branch adds the UTC check and faster map refresh. The November Project I material remains available under [earlier deliveries](docs/FINAL-DELIVERY.md).

## Start a small local installation

Install Docker with Compose, Git and Python 3.10 or newer. From the repository root:

```bash
docker compose -f compose.yaml --profile atlas up -d --build --wait
python3 -m unittest discover -s tests
python3 scripts/check_atlas.py
```

On Windows use `python` instead of `python3`. Open the dashboard at <http://127.0.0.1:8001/>, analytics at <http://127.0.0.1:8001/analytics.html>, and the mini-app at <http://127.0.0.1:8001/delivery.html>. Start a traffic simulation from the host dashboard. The [installation guide](docs/ATLAS-INSTALL.md) explains expected integration-test skips, optional AI, public datasets and common problems. Large source downloads are optional.

Updating an existing host requires the pause, queue-drain, export and volume-preservation steps in [DEMO-GUIDE.md](docs/DEMO-GUIDE.md). A second checkout can select a different Compose project and volumes; do not use it as a shortcut to replace the demo host.

## Live Kafka ingestion

Start the Atlas profile above and run the following from the repository root. The generator timestamps synthetic events as it sends them, samples their visibility during the run and verifies distinct IDs in ClickHouse. The report includes the measured rate and end-to-end elapsed time.

```bash
python3 scripts/stream_benchmark.py --events 60000 --batch 5000 --workers 2 --rate 3000 --output data/atlas/canvas-smoke.json
python3 scripts/trace_gps_event.py
```

For the trace, stop the simulator first and wait for an empty queue. Open the printed link, verify the baseline and press Enter. Match the courier, coordinates and UTC time including milliseconds. The [demo guide](docs/DEMO-GUIDE.md#trace-one-gps-update) explains the 202 and 200 receipts. Use the load generator's run ID for the [three SQL checks](sql/project_ii_demo.sql).

The [20-million-event HTTP run](benchmarks/kafka/live-20m-2026-12-13.json) reached visibility in 79 min 41 s. The [direct Kafka experiment](benchmarks/kafka/native/README.md) verified 20 million synthetic events in 129.514 s using a separate table and bypassing HTTP admission. The 15-minute goal for the full Atlas API still needs a measured run. These figures count app events, including five actions per complete synthetic session.

The [local run on 29 November](benchmarks/kafka/live-2m-2026-11-29.json) verified 2,000,000 distinct events in 188.458 seconds (10,612 events/s). Kafka retains each validated batch. Atlas acknowledges the HTTP request after the Kafka transaction commits. The ClickHouse consumer commits its offset after all destination tables accept the batch. See the [streaming architecture, migration and recovery checks](docs/KAFKA.md).

## ClickHouse in the project

| View or path | Analytical work |
|---|---|
| Operations and Madrid map | Latest courier/order state from `argMaxState` and `argMaxMerge`; recorded GPS history and position age |
| Customer Journey | Unique session cohort and ordered 30-minute `windowFunnel` over one run, with replacement copies removed |
| ClickHouse Performance | Engines, sort keys, active parts, compression and completed query families from `system.query_log` |
| Criteo and Glovo explorers | Fixed analytical SQL over separate public advertising and catalog tables |
| Isolated GPS experiment | Equal-position verification, frozen input, repeated bounded reader concurrency and query-log evidence |

Dashboard definitions and cache/measurement boundaries are in [CLICKHOUSE-DASHBOARDS.md](docs/CLICKHOUSE-DASHBOARDS.md). Public access is read-only: simulation controls, checkout, SQL and CRUD stay on the local host.

## Data and evidence

Atlas simulation and manual actions retain explicit provenance. Local AI contributes bounded decisions; rule-based traffic generates most of the volume. Public datasets remain separate by population and meaning: a catalog product is not an observed order.

[The host record dated 15 November](docs/HOST-STATUS-2026-11-15.md) reports Anuar's 21 verified exports with **37,310,637 rows**, and **23,978,916 GPS positions** in ClickHouse. All 21 [committed manifests and their run log](docs/SIMULATION-RUNS.md) are included. The [inventory](docs/INVENTORY-2026-11-15.md) has 37,310,669 logical event rows in ClickHouse, including 32 browsing events without a run ID that are outside the run archives. Neither inventory total is the timed benchmark's corpus.

The [GPS comparison](docs/GPS-BENCHMARK.md) uses **4,371,300 positions and 150 couriers** in a separate 2-CPU/2-GiB lab. With two concurrent readers, history client p95 is **1,625–1,969 ms**, compared with **266–281 ms** for prepared state. The received campaign has 2,400 successful measured requests and complete server-log joins. This campaign compared two designs inside ClickHouse under a one-second target. A [separate comparison with PostgreSQL](benchmarks/gps/CROSS-DATABASE.md) covers warm latest-position reads and hourly counts on one million GPS points. The cost of maintaining the views under load remains unmeasured.

## Documentation and delivery

- [Fundamentals and limitations](docs/FUNDAMENTALS.md), [applied theory](docs/APPLIED-THEORY.md) and [current schema](docs/DATABASE-STRUCTURE.md).
- [Architecture and ingestion](docs/ATLAS-INFRASTRUCTURE.md), [AI customers](docs/AI-CUSTOMERS.md), [mini-app](docs/MINIAPP.md) and [sharing](docs/SHARING-VERCEL.md).
- [Requirements and completion record](docs/ASSIGNMENT.md), [installation records](docs/TEAM-INSTALL-TESTS.md), [sources and AI assistance](docs/AI-USE-AND-SOURCES.md).
- [Repository map](docs/REPOSITORY-MAP.md) and [project decisions](docs/PROJECT-DECISIONS.md).

The public site is <https://delivery-atlas-demo.vercel.app>. Availability depends on Anuar's host, authenticated gateway and current tunnel origin. The dated host record distinguishes his local checks from the public connection; a READY frontend deployment alone does not prove data access.

## Earlier work

The repository retains the first Flask/Grafana app and the larger Clickstream Lab. They explain the project's evolution and historical measurements; they are not required for the small Atlas installation or the prepared talk. OTTO, REES46 and Ele.me are optional legacy sources and are not loaded on Anuar's current host.

See [historical material](docs/history/README.md), [legacy installation](docs/INSTALLATION.md), [legacy demo](docs/DEMO.md), [legacy measurements](docs/RESULTS.md) and the separate [one-million-event Atlas benchmark](docs/ATLAS-RESULTS.md). Historical row meanings and machine-specific timings must retain their dates and conditions.
