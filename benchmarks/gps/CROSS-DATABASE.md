# GPS query workloads in ClickHouse and PostgreSQL

On 13 December 2026, we loaded the first **1,000,000** GPS positions in archive order from the 4,371,300-position Madrid export. Both databases loaded the same projection of each row. It included courier ID, event ID, event time, latitude and longitude. The source run and city were validated throughout loading. The uncompressed projection and the expected 150 results had matching SHA-256 digests in both engines.

## Latest courier position

Times are client milliseconds, including transport and response decoding. Each cell reports the median of three p95 measurements. Each repetition ran 30 timed requests per reader after warmup. Both labs ran on the same Apple M1 with 2 CPUs and 1 GiB of RAM per container, one database at a time. ClickHouse used version 25.8.33.6 and PostgreSQL used 17.12. All 1,080 timed responses matched the reference positions, with zero errors.

| Query path | Concurrent readers | ClickHouse p95 (ms) | PostgreSQL p95 (ms) |
|---|---:|---:|---:|
| From history | 1 | 177.36 | 1.42 |
| From history | 2 | 384.17 | 2.08 |
| Prepared snapshot | 1 | 3.81 | 0.51 |
| Prepared snapshot | 2 | 4.41 | 0.66 |

The ClickHouse history query aggregated all 123 granules. The PostgreSQL plan did 150 B-tree lookups through a lateral query, one per courier. Both history queries used the same ordering for timestamp ties. The prepared queries read a 150-row snapshot. The PostgreSQL history p95 with two readers varied from 1.91 to 30.98 ms across repetitions. ClickHouse used 32.3 MiB for history and PostgreSQL used 119.6 MiB including its index.

This test measures warm latest-position reads. The snapshots are static. The comparison does not measure continuous view maintenance or the ingestion cost of keeping that index current.

## Hourly counts over the full history

The separate hourly test uses the same million positions. Each engine counts positions by UTC hour and courier, with no prepared snapshot or result cache. Both process the full history, and the runner checks every count against an independent reference built from the CSV. It uses the same CPU and memory budgets as the latest-position test, with memory-backed temporary storage for both containers to test warm query execution.

| Concurrent readers | ClickHouse p95 (ms) | PostgreSQL p95 (ms) |
|---:|---:|---:|
| 1 | 16.25 | 269.35 |
| 2 | 51.57 | 337.80 |

These are medians of three p95 measurements from 30 requests per reader and repetition. All 540 responses returned the same 300 hourly-courier counts and had zero errors. With two readers, repetition p95s ranged from 50.89 to 99.35 ms in ClickHouse and 310.53 to 478.86 ms in PostgreSQL. The input corpus hash is identical to the latest-position test. The hourly test measures scans and aggregation over static data.

## Reproduce

Use the tar export `2026-10-31_4f297d43.tar` identified by the [run manifest](../../docs/run-manifests/2026-10-31_4f297d43.json). The script streams the gzip member from the tar archive. It starts and stops its own loopback Docker containers. The lab uses the PostgreSQL 17 Alpine and ClickHouse 25.8 images recorded by digest in the report.

```bash
python3 -m pip install 'psycopg[binary]==3.3.10'
python3 scripts/gps_cross_database_benchmark.py PATH_TO_EXPORT.tar data/atlas/gps-comparison.json --rows 1000000
python3 scripts/gps_cross_database_benchmark.py PATH_TO_EXPORT.tar data/atlas/gps-hourly.json --rows 1000000 --hourly-only
```

[Latest-position timings, plans and corpus hashes](clickhouse-vs-postgresql-1m-2026-12-13.json) · [Hourly-count timings, plans and corpus hashes](clickhouse-vs-postgresql-hourly-1m-2026-12-13.json)
