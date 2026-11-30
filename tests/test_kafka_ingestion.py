"""Real broker tests. Each case owns a temporary topic, group, producer ID and receipt volume."""
import json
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
from atlas.store import Conflict, Full, Store, Unavailable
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

    def submit_group(self, batches):
        # Force one group with a known order for overlapping requests.
        with patch('atlas.kafka_store.GROUP_SIZE', len(batches)), \
             patch('atlas.kafka_store.GROUP_WAIT_SECONDS', 2), \
             ThreadPoolExecutor(max_workers=len(batches)) as pool:
            replies = []
            for index, batch in enumerate(batches, 1):
                replies.append(pool.submit(self.store.accept, batch))
                if index < len(batches):
                    deadline = time.monotonic() + 1.5
                    while time.monotonic() < deadline:
                        with self.store.admission_ready:
                            if len(self.store.admissions) == index:
                                break
                        time.sleep(.005)
                    else:
                        self.fail('Request did not enter the admission group')
            return replies

    def test_group_commits_records_and_receipts_once_without_mixing_request_outcomes(self):
        self.store = self.open_store(max_pending=10)
        first, second, rejected = (validate(sample()) for _ in range(3))
        producer = Mock(wraps=self.store.producer)
        self.store.producer = producer
        with patch.object(self.store, 'checkpoint', wraps=self.store.checkpoint) as checkpoint:
            replies = self.submit_group([[first], [rejected, dict(first, city_id='changed')], [first], [second]])
            checkpoint.assert_called_once()
        self.assertEqual(replies[0].result()['accepted'], 1)
        with self.assertRaises(Conflict):
            replies[1].result()
        self.assertEqual(replies[2].result()['duplicates'], 1)
        self.assertEqual(replies[3].result()['accepted'], 1)
        producer.commit_transaction.assert_called_once()
        self.assertEqual([call.kwargs['key'] for call in producer.produce.call_args_list], ['1', '2'])
        totals = self.store.status()
        self.assertEqual((totals['accepted'], totals['requests'], totals['duplicates']), (2, 3, 1))
        self.assertEqual(self.store.accept([rejected])['accepted'], 1)

    def test_recovers_all_records_when_a_group_checkpoint_fails(self):
        from atlas.kafka_store import KafkaStore

        self.store = self.open_store(max_pending=5)
        orders = [[validate(sample())], [validate(sample())]]
        with patch.object(self.store, 'checkpoint', side_effect=Unavailable('simulated receipt failure')) as checkpoint:
            replies = self.submit_group(orders)
            checkpoint.assert_called_once()
        for reply in replies:
            with self.assertRaises(Unavailable):
                reply.result()
        self.assertEqual(self.store.status()['accepted'], 0)
        self.close_store()
        with patch.object(KafkaStore, 'restore_receipts', autospec=True,
                          side_effect=KafkaStore.restore_receipts) as replay:
            self.store = self.open_store(max_pending=5)
            replay.assert_called_once()
            records = replay.call_args.args[1]
            self.assertEqual([total for total, _ in records], [1, 2])
        self.assertEqual(self.store.status()['accepted'], 2)
        for order in orders:
            self.assertEqual(self.store.accept(order)['duplicates'], 1)
        self.assertEqual(self.store.status()['pending'], 2)
        self.close_store()
        with patch.object(KafkaStore, 'restore_receipts', autospec=True,
                          side_effect=KafkaStore.restore_receipts) as replay:
            self.store = self.open_store(max_pending=5)
            replay.assert_not_called()
        self.assertEqual(self.store.status()['accepted'], 2)

    def test_replay_sequence_error_preserves_the_previous_checkpoint(self):
        from atlas.kafka_store import encode, receipt

        self.store = self.open_store()
        first, second = (validate(sample()) for _ in range(2))
        at = datetime.now(timezone.utc).isoformat()
        with self.store.db.begin() as tx:
            previous_offset = tx.get(b'offset')
        records = [(1, encode(dict(first, ingested_at=at))), (3, encode(dict(second, ingested_at=at)))]
        with self.assertRaisesRegex(RuntimeError, 'sequence differs'):
            self.store.restore_receipts(records, 10)
        with self.store.db.begin() as tx:
            self.assertEqual(tx.get(b'offset'), previous_offset)
            self.assertIsNone(tx.get(receipt(first)[0]))
            self.assertIsNone(tx.get(receipt(second)[0]))
        self.assertEqual(self.store.status()['accepted'], 0)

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

        def logical_rows():
            counts = []
            for event in events:
                table = event.get('_stream', 'app_events')
                rows = ch.query('SELECT count() AS n FROM delivery_atlas.' + table +
                                ' FINAL WHERE event_id={id:UUID}', {'param_id': event['event_id']})
                counts.append(int(rows[0]['n']))
            return counts

        with patch.object(ch, 'execute', side_effect=fail_order_insert):
            with self.assertRaisesRegex(OSError, 'last INSERT'):
                Publisher(self.store, ch).once()
        self.assertEqual(logical_rows(), [1, 1, 0])
        self.assertEqual(self.store.status()['pending'], 3)
        self.close_store()

        self.store = self.open_store(max_pending=3)
        self.read()
        self.assertTrue(Publisher(self.store, ch).once())
        self.assertEqual(logical_rows(), [1, 1, 1])
        self.assertEqual(self.store.status()['pending'], 0)
        self.assertEqual(self.store.accept(events)['duplicates'], 3)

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
