# Delivery Atlas · Direct Kafka to ClickHouse

## Disk test on 14 December 2026

**20,000,000 synthetic events took 129.514 seconds to generate, deliver and verify on the Mac.** Kafka and ClickHouse used named Docker volumes, with full Kafka retention. At 60.742 seconds, ClickHouse already exposed 9,957,000 of the first 10,000,000 submitted events. Each session contains five actions. The final count includes 4,000,000 simulated order submissions. The test measures application events and excludes the checkout, delivery state machine and GPS workload.

| Milestone from the start of generation | Elapsed |
|---|---:|
| Acknowledged all 20,000 Kafka records, 1,000 events per record | 124.672 s |
| Observed all 20,000,000 rows and all consumer offsets caught up | 124.786 s |
| Verified 20,000,000 distinct UUIDs, zero duplicate rows and the five action totals | 129.514 s |
| Completed a separate restart and replay check, including the time above | 155.048 s |

The verified rate was **154,423 events/s**. The delivery callback p50 and p95 were 11.66 and 33.94 ms over 20,000 messages. The SQL visibility p50 and p95 were 162.74 and 710.93 ms over 100 probes, 25 on each partition. All 100 returned before the last acknowledgement. The largest observed delay was 1,399.61 ms. The two distributions use different samples. The final drain interval is not a per-event latency.

The wrapper stopped ClickHouse and Kafka, then replaced both containers using their original volumes. The second check matched all 64 sets of counts, the action breakdown, 20 million physical rows and 20 million distinct event IDs. All partitions still spanned offsets 0 through 4,999 and all four consumer checkpoints were 5,000. A separate consumer read back the 20,000 messages from offset zero. For each partition it hashed the length and bytes of each original message in sequence. All four SHA-256 digests matched the producer. This checks a controlled service restart with one broker. It does not simulate power loss, disk failure or a mid-insert crash.

[Full disk evidence and restart results](disk-20m-2026-12-14.json)

### Choosing the settings

We compared two single runs of one million events on fresh volumes. Both used the same generator semantics, JSON size, Zstandard compression, producer digest checks and full retention. These are exploratory timings. The variants change several settings together.

| Disk profile | Generation to verified SQL | Verified events/s | Callback p95 | SQL visibility p95 |
|---|---:|---:|---:|---:|
| [Baseline](disk-baseline-1m-2026-12-14.json) | 10.916 s | 91,613 | 226.95 ms | 628.92 ms |
| [Balanced](disk-balanced-1m-2026-12-14.json) | 7.760 s | 128,862 | 17.15 ms | 369.97 ms |

The balanced profile reused session metadata across the five actions and a JSON encoder across the run. It waited for the first acknowledgement inside the timer to bound the queue while Kafka assigned a producer ID. It reduced the ClickHouse flush interval from 500 to 150 ms, used a 50 ms poll timeout, and set a lower index granularity. The UUID bucket now leads the sort key so verification can skip unrelated ranges. This layout is specific to the audit table. The dashboard tables retain their existing query-oriented keys.

The original RAM run below used LZ4, limited Kafka retention and a different producer and table layout. The change in time between RAM and disk cannot be attributed to the storage medium. The RAM test's uniform stride sampled only partition zero. The disk test rotates the sample across partitions.

### Reproduce the disk run

Run from the repository root with Bash, Docker and a Compose version supporting the `!reset` override in [disk.yaml](disk.yaml). Allow several GiB of free space. A fresh Compose project isolates each run. After the restart verification the wrapper removes its own test volumes. Redirect the JSON to a new file to retain it. Replaying a saved report performs no writes to Kafka.

```bash
bash benchmarks/kafka/native/benchmark.sh 20000000 disk balanced > disk-run.json
python3 benchmarks/kafka/native/check_report.py disk-run.json
python3 benchmarks/kafka/native/check_report.py benchmarks/kafka/native/disk-20m-2026-12-14.json --replay 10
```

For the short comparison, use 1000000 as the count and choose `baseline` or `balanced`. Pass `--expected-events 1000000` to the checker. The intermediate `tuned` variant isolates the faster generator, table and flush changes. The `interactive` variant adds the shorter poll timeout. Only `balanced` also waits for the first acknowledgement.

## Earlier memory-backed test

On 14 December 2026 in Madrid, the direct Kafka path processed **20,000,000 synthetic app events in 226.962 seconds** including generation and exact verification. This run reached 88,120 events/s. It tested the streaming pipeline in isolation. The separate [full HTTP run on Windows](../live-20m-2026-12-13.json) took 4,781.485 seconds through visibility. The two environments, storage policies and workloads differ, so their ratio cannot measure a single optimisation.

| Observation | Result |
|---|---:|
| At 10,000,000 submitted, 90.922 s | 9,965,000 visible |
| At 19,500,000 submitted, 187.495 s | 19,484,000 visible |
| All 20,000 Kafka records acknowledged | 193.649 s |
| All rows visible and consumer offsets caught up | 194.033 s |
| All 64 exact checks and final audit complete | 226.962 s |
| Physical rows / distinct UUIDs | 20,000,000 / 20,000,000 |
| Duplicate rows / pending Kafka records | 0 / 0 |
| Producer callback p50 / p95, 20,000 messages | 9.38 / 18.30 ms |
| SQL visibility p50 / p95, 100 sampled UUIDs | 382.70 / 626.05 ms |

The [raw run](direct-20m-2026-12-14.json) includes the 39 intermediate checkpoints, 100 probe times, offsets, code hashes and exact bucket counts. A [second SQL check](audit-2026-12-14.json) outside the timer found 20 million rows in 54 active parts. A read-only control repeated one UUID with UNION ALL and returned two rows and one distinct ID.

To replay the recorded checkpoints at ten times their original speed, run the following command from the repository root. This offline reader checks the saved counters. It generates no traffic.

```bash
python3 benchmarks/kafka/native/check_report.py benchmarks/kafka/native/direct-20m-2026-12-14.json --replay 10
```

### Memory test setup

A Python producer calls the project's `scripts.atlas.event` generator for each new action. Every session has five events, from search through order submission. The generator assigns UUIDs and current timestamps while the clock is running. It sends full JSON lines in LZ4-compressed records of 1,000 events. The producer rotates across four partitions on a single Kafka 4.2 broker. ClickHouse 25.8 reads the topic with [four Kafka engine consumers and a materialized view](https://clickhouse.com/docs/reference/engines/table-engines/integrations/kafka) and stores every event in a plain MergeTree table. The table retains duplicates during merges so they can be counted.

This is an isolated throughput experiment. The Apple M1 host had 8 GiB of RAM and OrbStack exposed 8 CPUs and 1.93 GiB of RAM. Both services used temporary memory-backed storage. The [Kafka retention budget](https://kafka.apache.org/42/configuration/topic-configs/#retention.bytes) was 16 MiB per partition. ClickHouse kept every row through the audit. The original broker history aged out. This experiment excludes the Atlas HTTP receipt, the LMDB index, transactional admission, application rollups, restart recovery and map rendering. It provides no durability or general exactly-once guarantee. An order submission event represents a synthetic click in a session. A complete delivery uses a separate workload.

### Evidence and timing

The stopwatch starts immediately before generating the first event, after the broker and consumer group are ready. It includes generation, encoding, publishing, polling, draining and the exact SQL checks. Start-up and teardown are excluded. The Kafka latency measures the interval from the producer call until Python observes its delivery callback. This includes polling delay. The visibility latency uses a separate query for the last UUID of each sampled batch, launched around the produce call and polled every 50 ms. The two distributions use different sample sizes. Subtracting their p95s would not measure the consumer's latency.

Every 500,000 submissions the producer queries ClickHouse while further batches remain. The counters are sampled sequentially. A producer callback can still be waiting for the next poll when a row is already visible. The final check compares consumer offsets with broker high watermarks on each partition, validates all five action totals and verifies the run ID.

An exact global UUID set can take substantial memory. The table stores a bucket computed from the UUID. Identical UUIDs always enter the same bucket. Different UUIDs that share a bucket are still counted separately by [uniqExact](https://clickhouse.com/docs/reference/functions/aggregate-functions/uniqExact). Summing 64 disjoint counts gives the global distinct count. The check runs with no other writers, after the final offset commit. The count includes physical rows without FINAL.

### Reproduce the memory test

From the repository root with Docker Compose and Bash, run one of these commands. The first is a smoke test. The second runs the full experiment. The wrapper builds a dedicated image if missing. It creates a fresh Compose project, exposes no host ports, and removes that project on exit. Use a fresh output filename for each experiment.

```bash
bash benchmarks/kafka/native/benchmark.sh 120000 > smoke.json
bash benchmarks/kafka/native/benchmark.sh 20000000 > run-20m.json
python3 benchmarks/kafka/native/check_report.py run-20m.json
```

The memory profile waits 34 seconds after the services become healthy. On the first attempt the broker ran out of its 158 MiB temporary allocation while ClickHouse held 2,372,000 rows. The broker logged a 30-second delay before its [initial cleanup task](https://github.com/apache/kafka/blob/4.2.0/core/src/main/scala/kafka/log/LogManager.scala#L553-L559). The fresh run waited through that delay, raised Kafka's temporary limit to 256 MiB and set its default segment deletion delay to one second. No partial counts carried over.

## The HTTP route

The [120,000-event pilot](http-pilot-2026-12-13.json) compared two concurrent HTTP requests to a single Atlas process with one request per process across two Atlas instances. Both configurations used 5,000 events per HTTP request and shared Kafka and ClickHouse in memory. Each instance had its own topic and LMDB index. The tests recorded 22,680 and 38,499 verified events/s respectively. These were consecutive short trials, one per configuration, with different generator process counts. Startup, cache warmth and generation can affect the difference.

On disk, [two isolated HTTP writers](../http-parallel-2m-2026-12-14.json) verified two million events in 80.712 seconds, or 24,780 events/s. The run split events evenly between writers and ended with both queues empty and two million distinct IDs across both runs. The [single writer](../http-2m-2026-12-14.json) verified the same total at 18,091 events/s. Each writer owns an independent receipt index. Cross-writer retries could admit the same ID twice. This trial also used two independent client processes and covered only a tenth of the full target volume. See [the HTTP measurements](../../../docs/KAFKA.md#disk-verification-on-14-december) for latency and retry controls.
