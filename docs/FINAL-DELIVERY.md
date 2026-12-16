# Delivery Atlas final delivery

## Project II · 16 December 2026

Use the [final PDF](../presentaciones/final-2026-12-16/Delivery-Atlas-15-min.pdf) and [timed demonstration](PRESENTATION.md). The first 12 pages are slides, followed by the English script, controls and 20 questions.

## Earlier Project I delivery

The November archive and the original installation campaign have their own presentation and validation records. The following sections distinguish those materials from the December presentation.

## Presentation and rehearsal

The submission archive contains the [approved November presentation](../presentaciones/final-2026-11-11/Delivery-Atlas.html) and [original script](../presentaciones/final-2026-11-11/SCRIPT-EN.md).

For the 15-minute talk see the [English script](../presentaciones/final-2026-12-16/Fuentes/presentaciones/final/SCRIPT-EN.md) and [interactive presentation](../web/plan-b.html). The December 13 files are archived.

[DEFENCE-NOTES-EN.md](DEFENCE-NOTES-EN.md) gives terminology and evidence clarifications alongside the retained checkpoint wording. It does not replace or edit the approved script.

## Reproduce and understand Atlas

1. Follow [ATLAS-INSTALL.md](ATLAS-INSTALL.md) for the small local installation. Large public sources and AI are optional extensions. If using the extracted source instead of Git, skip the clone step and run commands from its root.
2. Read [DATABASE-STRUCTURE.md](DATABASE-STRUCTURE.md), the four applied `sql/atlas*.sql` files and [ATLAS-INFRASTRUCTURE.md](ATLAS-INFRASTRUCTURE.md) for the implemented data model and pipeline.
3. Use [FUNDAMENTALS.md](FUNDAMENTALS.md) and [APPLIED-THEORY.md](APPLIED-THEORY.md) for analytical storage, consistency, idempotency, availability and tradeoffs.
4. Follow [DEMO-GUIDE.md](DEMO-GUIDE.md) and [CLICKHOUSE-DASHBOARDS.md](CLICKHOUSE-DASHBOARDS.md) for the map, session funnel, physical/query metadata, public datasets and local CRUD.
5. Read [GPS-BENCHMARK.md](GPS-BENCHMARK.md), [SIMULATION-RUNS.md](SIMULATION-RUNS.md) and [HOST-STATUS-2026-11-15.md](HOST-STATUS-2026-11-15.md) for measured results, archived data and the dated host record.
6. See [TEAM-INSTALL-TESTS.md](TEAM-INSTALL-TESTS.md), [FINAL-VALIDATION.md](FINAL-VALIDATION.md), [ASSIGNMENT.md](ASSIGNMENT.md) and [AI-USE-AND-SOURCES.md](AI-USE-AND-SOURCES.md) for reproduction, validation, assignment mapping and attribution.

The November archive contains application/API code, web resources and Leaflet/license, SQL, Compose/Dockerfiles, scripts, tests, the isolated GPS lab, documentation and the approved deck. It omits private credentials, local environment files, Docker volumes, caches and massive datasets. The small received GPS evidence archive is included with its source hash; the large synthetic exports and public datasets remain linked inputs.

## Results and interpretation

The frozen GPS campaign compares latest positions from history with prepared state inside ClickHouse, using 4,371,300 positions, 150 couriers and a 2-CPU/2-GiB lab. At two readers, history client p95 is 1,625–1,969 ms and prepared state 266–281 ms. All 2,400 measured requests succeeded and match server log records. Preparing the repeated answer reduces read work under those conditions.

This is a latency-target boundary for a particular workload, not a universal engine limit. It does not compare database products, find the prepared design's maximum concurrency or separately measure its insertion/storage cost. Public catalog/advertising records, fictional event rows, physical states and query result rows have different meanings.

The [December head-to-head tests](../benchmarks/gps/CROSS-DATABASE.md) use the same million GPS positions in ClickHouse and PostgreSQL. At two readers, PostgreSQL served the latest-position query faster, while ClickHouse served the counts grouped by hour and courier faster. All 1,620 measured requests matched their references.

The dated host record reports 21 verified exports with 37,310,637 rows and 23,978,916 GPS positions in ClickHouse. All 21 per-run manifests and their detailed table are included. The [live inventory](INVENTORY-2026-11-15.md) has 37,310,669 logical rows: 32 browsing events without a run ID account for the difference from the archive total. The 50-million generation milestone was not reached.

## Runtime checks before the talk

The public connection was restored and checked on 15 November at 19:28 UTC: status, operations, Journey, Performance and datasets returned 200. The browser showed the Madrid map with 150 historical courier positions, selection and zoom. [The host record](HOST-STATUS-2026-11-15.md) separates the earlier failed tunnel from the successful reconnection. Shared access remains GET-only with the token server-side, and depends on keeping Anuar's host and tunnel running.

For the classroom presentation use [the Mac route](PRESENTATION.md). Check the remote endpoints separately before switching to a shared dashboard. A previous successful connection does not establish current availability.

The full timed four-person rehearsal and Echenique's additional installation/CRUD record still need confirmation. These are operating/rehearsal checks; the archive includes the code and instructions needed to perform them. This package is not automatically uploaded or submitted to the campus.

## Historical material

The original Flask/Grafana app, Clickstream Lab, earlier measurements and old slide files remain as project history. Their dates, datasets, speaker allocations and pending sections do not override the current guides. Start with [history/README.md](history/README.md) if that background is relevant. The current presentation is the 12-slide HTML linked above.
