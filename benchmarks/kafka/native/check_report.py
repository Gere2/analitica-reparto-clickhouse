"""Audit the recorded counters offline. Optionally replay only measured checkpoints."""
import argparse
import json
from pathlib import Path
import sys
import time


def require(condition, description):
    if not condition:
        raise ValueError(description)


def audit(report, expected_events=20_000_000):
    total = report["events"]
    require(total == expected_events and total in {1_000_000, 20_000_000}, "Unexpected run size")
    require(report.get("storage", "tmpfs") in {"tmpfs", "disk"}, "Unknown storage mode")
    require(report["events_per_kafka_message"] == 1000 and report["kafka_acks"] == "all"
            and report["producer_idempotent"], "Unexpected producer settings")
    require(report["acknowledged_messages"] * report["events_per_kafka_message"] == total,
            "Acknowledged message count does not cover the expected events")
    offsets = report["consumer_offsets"]
    limits = report["broker_watermarks_low_high"]
    require(len(limits) == len(offsets) == report["partitions"] == report["consumers"] == 4,
            "Missing partition")
    require(all(0 <= low <= high == offset for (low, high), offset in zip(limits, offsets))
            and sum(offsets) == report["acknowledged_messages"] and report["pending_kafka_messages"] == 0,
            "Unconsumed records or inconsistent broker offsets")
    if report.get("storage") == "disk":
        after = report.get("after_recreate", {})
        require(report["retention"] == "full" and all(low == 0 for low, _ in limits),
                "Kafka lost part of the retained history")
        require(after.get("matched_uuid_buckets") == 64 and
                all(after.get(key) == report[key] for key in
                    ("physical_rows", "distinct_event_ids", "physical_duplicates",
                     "broker_watermarks_low_high", "consumer_offsets", "pending_kafka_messages")),
                "Missing or inconsistent check after container recreation")
        hashes = report.get("partition_sha256") or []
        require(len(hashes) == 4 and all(len(h) == 64 for h in hashes)
                and after.get("partition_sha256") == hashes
                and after.get("replayed_messages") == report["acknowledged_messages"],
                "Kafka payloads not verified after container replacement")
        partitions = report.get("probe_partitions", [])
        require(len(partitions) == 100 and all(partitions.count(p) == 25 for p in range(4)),
                "SQL probes did not cover all partitions evenly")
    buckets = report["exact_checks_by_uuid_hash_bucket"]
    require(len(buckets) == 64, "Incomplete bucket coverage")
    require(all(b["physical"] == b["distinct_ids"] and b["wrong_run"] == 0 for b in buckets),
            "Detected duplicate IDs or an unexpected run")
    require(sum(b["physical"] for b in buckets) == total == report["physical_rows"]
            == report["distinct_event_ids"] and report["physical_duplicates"] == report["rows_outside_run"] == 0,
            "Physical or distinct totals do not match")
    actions = ("search", "restaurant_opened", "product_opened", "cart_added", "order_submitted")
    require(report["rows_by_event_type"] == {name: total // 5 for name in actions},
            "Unexpected event mix")
    elapsed = report["seconds_including_exact_verification"]
    drain = report["seconds_to_observed_drain_including_generation"]
    ack = report["seconds_to_all_acks_including_generation"]
    # Elapsed is rounded to a millisecond and throughput to a tenth of an event/s.
    rate = report["verified_events_per_second"]
    require(0 < ack <= drain <= elapsed and rate > 0
            and (elapsed - .0005) * (rate - .05) <= total <= (elapsed + .0005) * (rate + .05),
            "Clock or rate mismatch")
    require(report["native_20m_under_900s"] == (total == 20_000_000 and elapsed <= 900) and report["integrity_passed"],
            "Outcome does not match the counters")
    checkpoints = report["progress"]
    require(len(checkpoints) == 39, "Expected 39 in-flight checkpoints")
    prior = 0
    for i, sample in enumerate(checkpoints, start=1):
        require(prior < sample["seconds"] < ack and 0 <= sample["visible_rows"] <= sample["submitted"]
                == i * (total // 40) and 0 <= sample["callbacks_observed"] <= sample["submitted"],
                "Unexpected checkpoint")
        prior = sample["seconds"]
    require(any(s["visible_rows"] > 0 for s in checkpoints), "No observed in-flight visibility")
    values = sorted(report["probe_ms"])
    require(len(values) == report["produce_to_sql_probe"]["n"] == 100
            and values[94] == report["produce_to_sql_probe"]["p95_ms"], "SQL probe p95 mismatch")
    return elapsed


def replay(report, speed):
    storage = "disk" if report.get("storage") == "disk" else "RAM"
    print(f"RECORDED RUN  /  Kafka to ClickHouse ({storage})  /  Synthetic events")
    print("  Elapsed      Submitted    Kafka callbacks    Visible in SQL")
    last = 0
    for point in report["progress"]:
        elapsed = point["seconds"]
        time.sleep((elapsed - last) / speed)
        print(f'{elapsed:8.3f}s  {point["submitted"]:13,}  {point["callbacks_observed"]:17,}'
              f'  {point["visible_rows"]:16,}', flush=True)
        last = elapsed
    drain = report["seconds_to_observed_drain_including_generation"]
    time.sleep((drain - last) / speed)
    print(f'{drain:8.3f}s  {report["events"]:13,}  {report["acknowledged_messages"] * report["events_per_kafka_message"]:17,}'
          f'  {report["physical_rows"]:16,}', flush=True)
    time.sleep((report["seconds_including_exact_verification"] - drain) / speed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("json", type=Path)
    parser.add_argument("--expected-events", type=int, default=20_000_000, choices=[1_000_000, 20_000_000])
    parser.add_argument("--replay", type=float, default=0, metavar="SPEED",
                        help="Play the recorded samples at SPEED times the measured rate")
    args = parser.parse_args()
    if args.replay < 0:
        parser.error("Replay speed must be positive")
    data = json.loads(args.json.read_text(encoding="utf-8"))
    try:
        elapsed = audit(data, args.expected_events)
    except (ValueError, KeyError, TypeError, IndexError) as error:
        sys.exit(f"Report failed the consistency check • {error}")
    if args.replay:
        replay(data, args.replay)
    print(f'Checked report • {elapsed:.3f}s • {data["distinct_event_ids"]:,} distinct event IDs'
          f' • {data["physical_duplicates"]} duplicate rows • {data["pending_kafka_messages"]} pending messages')


if __name__ == "__main__":
    main()
