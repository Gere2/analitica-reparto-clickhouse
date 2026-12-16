"""Real broker tests. Each case owns a temporary topic, group, producer ID and receipt volume."""
import json
import multiprocessing
import os
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from unittest.mock import Mock, patch

from atlas.contract import validate
from atlas.store import Conflict, Full, Store
from test_atlas import sample


def crash_before_commit(path, topic):
    """Only invoked by the child process in the restart test."""
    from atlas.clickhouse import ClickHouse
    from atlas.kafka_store import KafkaStore
    from atlas.server import Publisher

    ch = ClickHouse()
    ch.url = os.environ['ATLAS_TEST_CLICKHOUSE_URL'].rstrip('/')
    store = KafkaStore(path, os.environ['ATLAS_TEST_KAFKA_BROKERS'], topic=topic)
    store.published = lambda seqs: os._exit(73)
    publisher = Publisher(store, ch)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        publisher.once()
    raise TimeoutError('No batch reached the checkpoint')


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
        self.topic = topic
        self.open_store = lambda path=self.path, max_pending=2: KafkaStore(path, brokers, max_pending=max_pending, topic=topic)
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

    def test_transient_commit_timeout_resumes_the_same_transaction(self):
        from confluent_kafka import KafkaError, KafkaException
        self.store = self.open_store()
        producer = self.store.producer
        client = Mock(wraps=producer)
        timeout = KafkaException(KafkaError(KafkaError._TIMED_OUT, retriable=True))
        def commit(timeout_seconds):
            if client.commit_transaction.call_count == 1:
                raise timeout
            return producer.commit_transaction(timeout_seconds)
        client.commit_transaction.side_effect = commit
        self.store.producer = client

        event = validate(sample())
        self.assertEqual(self.store.accept([event])['accepted'], 1)
        client.begin_transaction.assert_called_once()
        client.produce.assert_called_once()
        self.assertEqual(client.commit_transaction.call_count, 2)
        rows = self.read()
        self.assertEqual([json.loads(raw)['event_id'] for _, raw in rows], [event['event_id']])
        self.store.published([seq for seq, _ in rows])
        self.assertEqual(self.store.accept([event])['duplicates'], 1)
        self.assertEqual(self.store.status()['published'], 1)

    @unittest.skipUnless(os.environ.get('ATLAS_TEST_CLICKHOUSE_URL'), 'Requires a disposable ClickHouse instance')
    def test_manual_checkout_recovers_after_two_destination_tables_were_written(self):
        from atlas.clickhouse import ClickHouse
        from atlas.commerce import CommerceEngine
        from atlas.server import Publisher
        from test_miniapp import catalog, request

        ch = ClickHouse()
        ch.url = os.environ['ATLAS_TEST_CLICKHOUSE_URL'].rstrip('/')
        ch.init()
        at = datetime.now(timezone.utc)
        engine = CommerceEngine(str(uuid4()), at, 1, 1, 42, catalog(), 'policy')
        body = request()
        events = engine.manual_checkout(body, at)
        self.store = self.open_store(max_pending=3)
        self.assertEqual(self.store.accept(events)['accepted'], 3)
        self.read()
        execute = ch.execute

        def fail_order_insert(sql, params=None):
            if sql.startswith('INSERT INTO delivery_atlas.order_events '):
                raise OSError('simulated failure on the last INSERT')
            return execute(sql, params)

        def physical_rows():
            counts = []
            for event in events:
                table = event.get('_stream', 'app_events')
                rows = ch.query('SELECT count() AS n FROM delivery_atlas.' + table +
                                ' WHERE event_id={id:UUID}', {'param_id': event['event_id']})
                counts.append(int(rows[0]['n']))
            return counts

        with patch.object(ch, 'execute', side_effect=fail_order_insert):
            with self.assertRaisesRegex(OSError, 'last INSERT'):
                Publisher(self.store, ch).once()
        self.assertEqual(physical_rows(), [1, 1, 0])
        self.assertEqual(self.store.status()['pending'], 3)
        self.close_store()

        self.store = self.open_store(max_pending=3)
        self.read()
        with patch.object(ch, 'execute', wraps=execute) as calls:
            self.assertTrue(Publisher(self.store, ch).once())
        inserts = [c.args[0] for c in calls.call_args_list if c.args[0].startswith('INSERT INTO ')]
        self.assertEqual(len(inserts), 1)
        self.assertTrue(inserts[0].startswith('INSERT INTO delivery_atlas.order_events '))
        self.assertEqual(physical_rows(), [1, 1, 1])
        self.assertEqual(self.store.status()['pending'], 0)
        self.assertEqual(self.store.accept(events)['duplicates'], 3)

    @unittest.skipUnless(os.environ.get('ATLAS_TEST_CLICKHOUSE_URL'), 'Requires a disposable ClickHouse instance')
    def test_orders_survive_lost_insert_response_commit_failure_and_process_exit(self):
        from atlas.clickhouse import ClickHouse
        from atlas.server import Publisher
        from atlas.simulation import Scenario

        ch = ClickHouse()
        ch.url = os.environ['ATLAS_TEST_CLICKHOUSE_URL'].rstrip('/')
        ch.init()
        run = str(uuid4())
        at = datetime.now(timezone.utc)
        template = Scenario(run, at, 1).sample(at)[1][0]
        events = [dict(template, event_id=str(uuid4()), order_id=str(uuid4()), status='delivered')
                  for _ in range(5002)]
        # Count inserts before background merges can conceal a duplicate.
        audit = 'delivery_atlas.test_written_' + uuid4().hex
        ch.execute(f"CREATE MATERIALIZED VIEW {audit} ENGINE=Memory AS "
                   f"SELECT count() AS n FROM delivery_atlas.order_events WHERE simulation_run_id='{run}'")
        self.addCleanup(ch.execute, 'DROP VIEW IF EXISTS ' + audit)

        def check(expected):
            row = ch.query("SELECT count() AS n,uniqExact(event_id) AS ids FROM delivery_atlas.order_events "
                           "WHERE simulation_run_id={run:UUID}", {'param_run': run})[0]
            self.assertEqual((int(row['n']), int(row['ids'])), (expected, expected))
            self.assertEqual(int(ch.query(f'SELECT sum(n) AS n FROM {audit}')[0]['n']), expected)

        self.store = self.open_store(max_pending=len(events))
        self.store.accept(events[:5000])
        self.close_store()
        child = multiprocessing.get_context('spawn').Process(target=crash_before_commit,
                                                              args=(self.path, self.topic))
        child.start()
        try:
            child.join(75)
            self.assertEqual(child.exitcode, 73)
        finally:
            if child.is_alive():
                child.kill()
                child.join()
        check(5000)

        # Rebuild receipts from Kafka in an empty directory as well. A retry
        # can now include a new record in the old batch.
        self.store = self.open_store(self.path / 'recovered', max_pending=len(events))
        self.assertEqual(self.store.status()['pending'], 5000)
        self.assertEqual(self.store.accept(events[:5000])['duplicates'], 5000)
        self.store.accept(events[5000:5001])
        publisher = Publisher(self.store, ch, batch_size=10000)
        while self.store.status()['pending']:
            self.read()
            self.assertTrue(publisher.once())
        check(5001)

        self.store.accept(events[-1:])
        self.read()
        execute = ch.execute

        def lose_response(sql, params=None):
            result = execute(sql, params)
            if sql.startswith('INSERT INTO delivery_atlas.order_events '):
                raise TimeoutError('Lost ClickHouse response')
            return result

        with patch.object(ch, 'execute', side_effect=lose_response):
            with self.assertRaisesRegex(TimeoutError, 'Lost ClickHouse'):
                publisher.once()
        check(5002)
        with patch.object(self.store, 'published', side_effect=TimeoutError('Kafka commit')):
            with self.assertRaisesRegex(TimeoutError, 'Kafka commit'):
                publisher.once()
        self.assertEqual(self.store.status()['pending'], 1)
        with patch.object(ch, 'publish', side_effect=AssertionError('Repeated INSERT')):
            self.assertTrue(publisher.once())
        self.assertEqual(self.store.status()['pending'], 0)
        check(5002)
        self.close_store()
        self.store = self.open_store(self.path / 'recovered', max_pending=len(events))
        self.assertEqual(self.store.status()['published'], 5002)
        self.assertEqual(self.store.pending(5000), [])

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
