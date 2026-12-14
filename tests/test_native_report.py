"""Offline regression checks for the recorded Kafka lab evidence."""
import json
import unittest
from pathlib import Path

from benchmarks.kafka.native.check_report import audit

LAB = Path(__file__).resolve().parents[1] / 'benchmarks/kafka/native'


def load(name):
    return json.loads((LAB / (name + '-2026-12-14.json')).read_text(encoding='utf-8'))


class NativeReportTests(unittest.TestCase):
    def test_disk_and_original_memory_run(self):
        for run in ('direct-20m', 'disk-20m'):
            self.assertLess(audit(load(run)), 900)

    def test_short_pilot_needs_explicit_size(self):
        for key in ('disk-balanced-1m', 'disk-baseline-1m'):
            report = load(key)
            with self.assertRaises(ValueError):
                audit(report)
            self.assertGreater(audit(report, 1_000_000), 0)

    def test_restart_and_digest_are_required_for_disk(self):
        for key in ('partition_sha256', 'after_recreate', 'probe_partitions'):
            report = load('disk-20m')
            del report[key]
            with self.subTest(key=key), self.assertRaises(ValueError):
                audit(report)
        report = load('disk-20m')
        report['after_recreate']['partition_sha256'][0] = 'a' * 64
        with self.assertRaises(ValueError):
            audit(report)

    def test_reject_corrupt_evidence(self):
        mutations = [
            lambda r: r['exact_checks_by_uuid_hash_bucket'][0].update(distinct_ids=1),
            lambda r: r['after_recreate'].update(physical_rows=19_999_999),
            lambda r: r['consumer_offsets'].__setitem__(1, 4999),
            lambda r: r.update(verified_events_per_second=140_000),
            lambda r: r.update(probe_ms=[0] * 100),
            lambda r: r.update(probe_partitions=[0] * 100),
            lambda r: r.update(progress=[]),
        ]
        for change in mutations:
            report = load('disk-20m')
            change(report)
            with self.subTest(change=change), self.assertRaises(ValueError):
                audit(report)
