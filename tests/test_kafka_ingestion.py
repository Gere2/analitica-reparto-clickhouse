"""Real broker tests. Each case owns a temporary topic, group, producer ID and receipt volume."""
import json
import os
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from atlas.contract import validate
from atlas.store import Conflict, Full, Store
from test_atlas import sample


@unittest.skipUnless(os.environ.get('ATLAS_TEST_KAFKA_BROKERS'), 'Requires a disposable Kafka broker')
class KafkaIngestionTests(unittest.TestCase):
    def setUp(self):
        from atlas.kafka_store import KafkaStore
        from confluent_kafka.admin import AdminClient

        brokers = os.environ['ATLAS_TEST_KAFKA_BROKERS']
        topic = 'atlas-test-' + uuid4().hex
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.open_store = lambda path=self.path: KafkaStore(path, brokers, max_pending=2, topic=topic)
        admin = AdminClient({'bootstrap.servers': brokers})
        self.addCleanup(lambda: admin.delete_topics([topic])[topic].result())
        self.store = None
        self.addCleanup(self.close_store)

    def close_store(self):
        if self.store is not None:
            self.store.close()
            self.store = None

    def read(self):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            rows = self.store.pending(5000)
            if rows:
                return rows
        self.fail('Expected a committed Kafka record')

    def test_concurrent_admission_conflict_capacity_and_replay(self):
        self.store = self.open_store()
        events = [validate(sample()), validate(sample())]
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.store.accept(events), range(4)))
        self.assertEqual(sum(r['accepted'] for r in results), 2)
        with self.assertRaises(Conflict):
            self.store.accept([validate(sample()), dict(events[0], city_id='changed')])
        with self.assertRaises(Full):
            self.store.accept([validate(sample())])
        rows = self.read()
        self.assertEqual(len(rows), 2)
        # A sink can have inserted the rows and lost its acknowledgement.
        self.assertEqual(self.read(), rows)
        self.close_store()
        # A missing receipt checkpoint forces recovery from Kafka's committed log.
        self.store = self.open_store(self.path / 'recovered')
        self.assertEqual(self.store.accept(events)['duplicates'], 2)
        self.assertEqual(self.store.status()['pending'], 2)
        self.assertEqual(self.read(), rows)
        self.store.published([seq for seq, _ in rows])
        self.close_store()
        self.store = self.open_store(self.path / 'recovered')
        self.assertEqual(self.store.status()['published'], 2)
        self.assertEqual(self.store.pending(5000), [])
        self.assertEqual(self.store.accept([events[0], events[0]])['duplicates'], 2)

    def test_migrate_published_pending_and_metadata_once(self):
        legacy = Store(self.path / 'outbox.sqlite')
        old, waiting = validate(sample()), validate(sample())
        legacy.accept([old, waiting])
        rows = legacy.pending(2)
        legacy.published([rows[0][0]])
        legacy.metadata('classroom', {'room': 'kept'})
        legacy.close()
        self.store = self.open_store()
        self.assertEqual(self.store.status()['published'], 1)
        self.assertEqual(self.store.accept([old, waiting])['duplicates'], 2)
        self.assertEqual(self.store.metadata('classroom'), {'room': 'kept'})
        pending = self.read()
        self.assertEqual([json.loads(p) for _, p in pending], [json.loads(rows[1][1])])
        self.store.published([seq for seq, _ in pending])
        self.close_store()
        self.store = self.open_store()
        self.assertEqual(self.store.status()['accepted'], 2)
        self.assertEqual(self.store.status()['pending'], 0)
        self.assertEqual(self.store.status()['requests'], 2)
