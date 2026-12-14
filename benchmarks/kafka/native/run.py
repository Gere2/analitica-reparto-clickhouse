"""One isolated synthetic Kafka -> ClickHouse run. Use the companion Compose file."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import partial
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import sys
import time
from uuid import uuid4

import confluent_kafka
from confluent_kafka import Consumer, Producer, TopicPartition
from confluent_kafka.admin import AdminClient, NewTopic

from atlas.clickhouse import ClickHouse
from scripts.atlas import event, event_batch

DISK = os.environ.get("ATLAS_LAB_STORAGE") == "disk"
PACED_START = "--balanced" in sys.argv
FAST_POLL = PACED_START or "--interactive" in sys.argv
TUNED = FAST_POLL or "--tuned" in sys.argv
CODEC = "zstd" if DISK else "lz4"
BROKER = "kafka:9092"
PARTITIONS = 4
BATCH = 1000
BUCKETS = 64
COLUMNS = """schema_version UInt16, event_id UUID, session_id UUID,
        event_time DateTime64(3, 'UTC'), ingested_at DateTime64(3, 'UTC'),
        event_type String, section String, city_id String,
        restaurant_id Nullable(String), product_id Nullable(String), source String,
        source_kind String, simulation_run_id UUID"""


def log(*args):
    print(*args, file=sys.stderr, flush=True)


def wait_until(read, limit=60, interval=0.05):
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        result = read()
        if result:
            return result
        time.sleep(interval)
    raise RuntimeError(f"Timed out waiting for {read.__name__}")


def metrics(items):
    values = sorted(items)
    def pct(fraction):
        return round(values[math.ceil(fraction * len(values)) - 1], 2)
    return dict(n=len(items), p50_ms=pct(.5), p95_ms=pct(.95), max_ms=pct(1))


def setup(ch, topic, group):
    # Plain MergeTree retains repeated rows even after background merges.
    columns = COLUMNS
    ordering = "event_time,session_id,event_id"
    if TUNED:
        ordering = "bucket," + ordering
        columns = columns.replace(" String", " LowCardinality(String)")
    ch.execute(f"""CREATE TABLE lab.events (
        {columns},
        bucket UInt8 MATERIALIZED sipHash64(event_id) % {BUCKETS}
    ) ENGINE=MergeTree ORDER BY ({ordering})
    SETTINGS index_granularity={1024 if TUNED else 8192}, old_parts_lifetime=1, cleanup_delay_period=1, cleanup_delay_period_random_add=1,
             max_bytes_to_merge_at_max_space_in_pool=16777216,
             max_bytes_to_merge_at_min_space_in_pool=1048576""")
    admin = AdminClient({"bootstrap.servers": BROKER})
    config = {
        "cleanup.policy": "delete", "retention.bytes": "16777216",
        "segment.bytes": "2097152", "file.delete.delay.ms": "1000",
        "segment.index.bytes": "262144"}
    if DISK:
        config.update({"retention.bytes": "-1", "retention.ms": "-1", "segment.bytes": "67108864"})
    spec = NewTopic(topic, num_partitions=PARTITIONS, replication_factor=1, config=config)
    admin.create_topics([spec], request_timeout=15)[topic].result()
    poll_settings = "kafka_poll_timeout_ms=50," if FAST_POLL else ""
    ch.execute(f"""CREATE TABLE lab.queue ({COLUMNS})
        ENGINE=Kafka SETTINGS kafka_broker_list='{BROKER}', kafka_topic_list='{topic}',
        kafka_group_name='{group}', kafka_format='JSONEachRow',
        kafka_num_consumers={PARTITIONS}, kafka_thread_per_consumer=1,
        {poll_settings} kafka_poll_max_batch_size=16, kafka_max_block_size=10000,
        kafka_flush_interval_ms={150 if TUNED else 500}, kafka_skip_broken_messages=0""")
    ch.execute("""CREATE MATERIALIZED VIEW lab.capture TO lab.events AS SELECT * FROM lab.queue""")

    def ready():
        rows = ch.query("""SELECT assignments.partition_id AS parts FROM system.kafka_consumers
            WHERE database='lab' AND table='queue'""")
        return sorted(int(p) for row in rows for p in row["parts"]) == list(range(PARTITIONS))
    wait_until(ready, interval=.2)


def observe(ch, at, event_id, sent):
    match = f"bucket=sipHash64({{id:UUID}}) % {BUCKETS} AND " if TUNED else ""
    def visible():
        return ch.query("SELECT 1 FROM lab.events WHERE " + match + """event_time=toDateTime64({at:String},3,'UTC') AND event_id={id:UUID} LIMIT 1""",
            {"param_at": at, "param_id": event_id})
    wait_until(visible)
    return time.monotonic(), (time.monotonic() - sent) * 1000


def exact_audit(ch, run):
    # Identical UUIDs necessarily land in the same bucket. Count full UUIDs, never hashes.
    checks = []
    for bucket in range(BUCKETS):
        row = ch.query(f"""SELECT count() AS physical, uniqExact(event_id) AS distinct_ids,
            countIf(simulation_run_id != {{run:UUID}} OR source_kind != 'synthetic') AS wrong_run
            FROM lab.events PREWHERE bucket={bucket} SETTINGS max_threads=1""", {"param_run": str(run)})[0]
        checks.append({key: int(value) for key, value in row.items()})
    physical = sum(item["physical"] for item in checks)
    unique = sum(item["distinct_ids"] for item in checks)
    wrong = sum(item["wrong_run"] for item in checks)
    breakdown = {r["event_type"]: int(r["n"]) for r in ch.query(
        "SELECT event_type, count() AS n FROM lab.events GROUP BY event_type ORDER BY event_type")}
    return checks, physical, unique, wrong, breakdown


def update_digest(digest, payload):
    digest.update(len(payload).to_bytes(8, "big"))
    digest.update(payload)


def replay_history(consumer, topic, offsets):
    """Read each retained partition from zero, without writing any group offsets."""
    consumer.assign([TopicPartition(topic, p, 0) for p in range(PARTITIONS)])
    seen = [0] * PARTITIONS
    hashes = [sha256() for _ in seen]
    deadline = time.monotonic() + 180
    while seen != offsets:
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Kafka readback stalled at {seen}")
        msg = consumer.poll(1)
        if msg is None:
            continue
        if msg.error():
            raise RuntimeError(msg.error())
        p = msg.partition()
        if seen[p] != msg.offset() or seen[p] >= offsets[p]:
            raise RuntimeError(f"Unexpected offset during readback on partition {p}")
        update_digest(hashes[p], msg.value())
        seen[p] += 1
    return [h.hexdigest() for h in hashes]


def verify_restart(report):
    """Read the re-created services without producing any further messages."""
    if not DISK or report.get("storage") != "disk" or not report["integrity_passed"]:
        raise ValueError("A successful disk run is required")
    ch = ClickHouse()
    topic = report["topic"]
    consumer = Consumer({"bootstrap.servers": BROKER, "group.id": topic + ".capture",
                         "enable.auto.commit": False, "allow.auto.create.topics": False})
    partitions = [TopicPartition(topic, p) for p in range(PARTITIONS)]
    def assigned():
        items = ch.query("""SELECT assignments.partition_id AS parts FROM system.kafka_consumers
            WHERE database='lab' AND table='queue'""")
        return sorted(int(p) for row in items for p in row["parts"]) == list(range(PARTITIONS))
    started = time.monotonic()
    try:
        wait_until(assigned, limit=90, interval=.25)
        checks, physical, unique, wrong, actions = exact_audit(ch, report["run_id"])
        bounds = [list(consumer.get_watermark_offsets(p, timeout=10)) for p in partitions]
        offsets = [p.offset for p in sorted(consumer.committed(partitions, timeout=10), key=lambda x:x.partition)]
        count = int(ch.query("SELECT count() AS n FROM lab.events")[0]["n"])
        if not (checks == report["exact_checks_by_uuid_hash_bucket"]
                and count == physical == unique == report["events"] and wrong == 0
                and actions == report["rows_by_event_type"] and bounds == report["broker_watermarks_low_high"]
                and offsets == report["consumer_offsets"] == [b[1] for b in bounds]
                and all(b[0] == 0 for b in bounds)):
            raise RuntimeError("Data or offsets changed after container replacement")
        # A separate read-only consumer cannot change the sink checkpoint.
        replay = Consumer({"bootstrap.servers": BROKER, "group.id": topic + ".audit",
                           "enable.auto.commit": False, "enable.auto.offset.store": False,
                           "auto.offset.reset": "error", "allow.auto.create.topics": False})
        try:
            hashes = replay_history(replay, topic, offsets)
        finally:
            replay.close()
        if hashes != report["partition_sha256"]:
            raise RuntimeError("Kafka payloads changed after container replacement")
        report["after_recreate"] = dict(replayed_messages=sum(offsets), partition_sha256=hashes,
            physical_rows=physical, distinct_event_ids=unique,
            physical_duplicates=physical-unique, broker_watermarks_low_high=bounds,
            consumer_offsets=offsets, pending_kafka_messages=0, matched_uuid_buckets=len(checks),
            verified_utc=datetime.now(timezone.utc).isoformat(),
            recheck_seconds=round(time.monotonic() - started, 3))
    finally:
        consumer.close()
    print(json.dumps(report, indent=2))


def main(rows):
    if not 4000 <= rows <= 20_000_000 or rows % (BATCH * PARTITIONS):
        raise SystemExit("Use a multiple of 4000, up to 20000000")
    run = uuid4()
    topic = "atlas.lab." + run.hex
    group = topic + ".capture"
    ch = ClickHouse()
    setup(ch, topic, group)
    producer = Producer({"bootstrap.servers": BROKER, "enable.idempotence": True, "acks": "all",
                         "linger.ms": 5, "compression.type": CODEC, "queue.buffering.max.kbytes": 32768})
    consumer = Consumer({"bootstrap.servers": BROKER, "group.id": group, "enable.auto.commit": False})
    offsets = [0] * PARTITIONS
    acks, probes, errors, samples = [], [], [], []
    def delivered(sent, error, message):
        if error:
            errors.append(str(error))
            return
        acks.append((time.monotonic() - sent) * 1000)
        p = message.partition()
        if message.offset() != offsets[p]:
            errors.append(f"Unexpected offset on partition {p}: {message.offset()} vs {offsets[p]}")
        offsets[p] = message.offset() + 1

    def count():
        return int(ch.query("SELECT count() AS n FROM lab.events")[0]["n"])

    def drained():
        nonlocal committed
        result = consumer.committed([TopicPartition(topic, p) for p in range(PARTITIONS)], timeout=5)
        committed = [item.offset for item in sorted(result, key=lambda x: x.partition)]
        return committed == offsets and count() == rows

    messages = rows // BATCH
    committed = []
    log(f"Ready. Generating {rows:,} synthetic events with run_id={run}")
    encoded_bytes = 0
    hashes = [sha256() for _ in offsets]
    step = max(1, messages // 100)
    # Rotate through all four partitions even when the sampling stride is divisible by four.
    sample_at = {i + n % min(PARTITIONS, step) for n, i in enumerate(range(0, messages, step))}
    probe_partitions = []
    started_utc = datetime.now(timezone.utc).isoformat()
    start = time.monotonic()
    encoder = json.JSONEncoder(separators=(",", ":")).encode
    with ThreadPoolExecutor(max_workers=2) as pool:
        for index in range(messages):
            now = datetime.now(timezone.utc)
            at = now.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
            first = index * BATCH
            if TUNED:
                data = list(event_batch(first, BATCH, run, now, 42, event_time=at))
                for row in data:
                    row["ingested_at"] = at
                payload = "\n".join(map(encoder, data)).encode()
            else:
                data = [dict(event(i, run, now, 42, event_time=at), ingested_at=at)
                        for i in range(first, first + BATCH)]
                payload = "\n".join(json.dumps(row, separators=(",", ":")) for row in data).encode()
            encoded_bytes += len(payload)
            if DISK:
                update_digest(hashes[index % PARTITIONS], payload)
            sent = time.monotonic()
            while True:
                try:
                    producer.produce(topic, partition=index % PARTITIONS, value=payload,
                                     on_delivery=partial(delivered, sent))
                    break
                except BufferError:
                    if time.monotonic() - sent >= 30:
                        raise
                    producer.poll(.05)
            producer.poll(0)
            if index in sample_at:
                probe_partitions.append(index % PARTITIONS)
                probes.append(pool.submit(observe, ch, at, data[-1]["event_id"], sent))
            # Keep the cold-start backlog to one record while Kafka allocates a producer ID.
            if PACED_START and index == 0 and producer.flush(15):
                raise TimeoutError("First Kafka record was not acknowledged")
            if errors:
                raise RuntimeError(errors)
            if (index + 1) % max(1, messages // 40) == 0 and index + 1 < messages:
                visible = count()
                passed = time.monotonic() - start
                sample = dict(seconds=round(passed, 3), submitted=first + BATCH,
                              callbacks_observed=len(acks) * BATCH, visible_rows=visible)
                samples.append(sample)
                log(sample)
        if producer.flush(30) or errors or len(acks) != messages:
            raise RuntimeError(f"Kafka delivery failure: {errors}, acknowledged={len(acks)}")
        ack_done = time.monotonic()
        wait_until(drained)
        live_done = time.monotonic()
        seen = [f.result() for f in probes]
    log("Drained. Checking all UUIDs in disjoint buckets.")
    checks, physical, unique, wrong, breakdown = exact_audit(ch, run)
    watermarks = [consumer.get_watermark_offsets(TopicPartition(topic, p), timeout=5)
                  for p in range(PARTITIONS)]
    pending = sum(high - offset for (_, high), offset in zip(watermarks, committed))
    valid = (drained() and physical == unique == rows and wrong == pending == 0
             and [pair[1] for pair in watermarks] == offsets
             and (not DISK or all(low == 0 for low, _ in watermarks))
             and breakdown == {k: rows // 5 for k in ("search", "restaurant_opened",
                 "product_opened", "cart_added", "order_submitted")})
    end = time.monotonic()
    checked_utc = datetime.now(timezone.utc).isoformat()
    consumer.close()
    report = {
        "workload": "synthetic Atlas app events; direct producer -> Kafka -> ClickHouse Kafka engine -> plain MergeTree",
        "scope": "One broker. Direct producer, no HTTP receipt, LMDB or application rollups.",
        "storage": "disk" if DISK else "tmpfs",
        "retention": "full" if DISK else "16 MiB per partition",
        "tuned": TUNED, "fast_poll": FAST_POLL, "flush_interval_ms": 150 if TUNED else 500,
        "run_id": str(run), "started_utc": started_utc, "checked_utc": checked_utc,
        "topic": topic, "partitions": PARTITIONS, "consumers": PARTITIONS, "events": rows,
        "wait_first_ack": PACED_START, "probe_partitions": probe_partitions,
        "partition_sha256": [h.hexdigest() for h in hashes] if DISK else None,
        "events_per_kafka_message": BATCH, "kafka_acks": "all", "producer_idempotent": True,
        "codec": CODEC, "json_bytes_before_compression": encoded_bytes,
        "kafka_client": confluent_kafka.__version__,
        "clickhouse": ch.query("SELECT version() AS v")[0]["v"],
        "sha256": {p: sha256(Path(p).read_bytes()).hexdigest() for p in
                   ("scripts/atlas.py", "atlas/clickhouse.py", "run.py")},
        "acknowledged_messages": len(acks), "broker_watermarks_low_high": watermarks,
        "consumer_offsets": committed, "pending_kafka_messages": pending,
        "physical_rows": physical, "distinct_event_ids": unique, "physical_duplicates": physical - unique,
        "rows_outside_run": wrong, "rows_by_event_type": breakdown,
        "seconds_to_all_acks_including_generation": round(ack_done - start, 3),
        "seconds_to_observed_drain_including_generation": round(live_done - start, 3),
        "seconds_including_exact_verification": round(end - start, 3),
        "verified_events_per_second": round(rows / (end - start), 1),
        "kafka_produce_to_delivery_callback": metrics(acks),
        "produce_to_sql_probe": metrics([ms for _, ms in seen]),
        "probes_seen_before_all_acks": sum(t < ack_done for t, _ in seen),
        "probe_ms": [round(ms, 2) for _, ms in seen],
        "progress": samples, "exact_checks_by_uuid_hash_bucket": checks,
        "integrity_passed": valid, "native_20m_under_900s": valid and rows == 20_000_000 and end-start <= 900,
    }
    print(json.dumps(report, indent=2))
    if not valid:
        raise SystemExit("Verification failed")


if __name__ == "__main__":
    if sys.argv[1:] == ["--verify-restart"]:
        verify_restart(json.load(sys.stdin))
    else:
        main(int(sys.argv[1]) if len(sys.argv) > 1 else 120000)
