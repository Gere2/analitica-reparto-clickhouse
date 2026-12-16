"""Transport-independent checks for partial writes and ambiguous results."""
import json
import unittest
from unittest.mock import Mock, call
from uuid import uuid4

from atlas.clickhouse import ClickHouse
from atlas.server import Publisher


class PublisherRecoveryTests(unittest.TestCase):
    def test_failed_insert_and_failed_offset_are_different(self):
        store = Mock(spec=['pending', 'published'])
        store.pending.side_effect = [[(7, b'a')], [(7, b'a')], [(9, b'b')], []]
        store.published.side_effect = [TimeoutError(), TimeoutError(), None, None]
        sink = Mock()
        sink.publish.side_effect = [OSError('insert'), None, None]
        publisher = Publisher(store, sink)
        with self.assertRaisesRegex(OSError, 'insert'):
            publisher.once()
        store.published.assert_not_called()
        for _ in range(2):
            with self.assertRaises(TimeoutError):
                publisher.once()
        self.assertTrue(publisher.once())
        self.assertEqual(store.pending.call_count, 2)
        self.assertTrue(publisher.once())
        self.assertFalse(publisher.once())
        self.assertEqual(store.published.call_args_list, [call([7])] * 3 + [call([9])])
        self.assertEqual(sink.publish.call_args_list, [call([b'a']), call([b'a']), call([b'b'])])

    def test_only_replay_reads_existing_ids_and_only_inserts_missing_rows(self):
        ch = ClickHouse()
        ids = [str(uuid4()) for _ in range(3)]
        payloads = [json.dumps({'_stream': 'order_events', 'event_id': uid, 'city_id': 'El "río"'},
                               ensure_ascii=False, separators=(',', ':')).encode() for uid in ids]
        ch.execute = Mock()
        ch.query = Mock(return_value=[{'id': ids[0]}, {'id': ids[2]}])
        ch.publish(payloads, query_id='one')
        ch.query.assert_not_called()
        self.assertEqual(len(ch.execute.call_args.args[0].splitlines()), 4)
        ch.execute.reset_mock()
        ch.publish(payloads, reconcile=True, query_id='one')
        sql, options = ch.execute.call_args.args
        self.assertEqual(options, {'query_id': 'one', 'replace_running_query': '0'})
        self.assertEqual(ch.query.call_args.args[1], options)
        self.assertEqual([json.loads(s) for s in sql.splitlines()[1:]],
                         [{'event_id': ids[1], 'city_id': 'El "río"'}])
        ch.query.return_value = [{'id': uid} for uid in ids]
        ch.publish(payloads, reconcile=True, query_id='one')
        ch.execute.assert_called_once()

    def test_ambiguous_read_and_invalid_id_cannot_turn_into_inserts(self):
        ch = ClickHouse()
        ch.execute = Mock(return_value=b'{"data":[],"exception":"incomplete response"}')
        row = dict(_stream='courier_positions', event_id=str(uuid4()))
        with self.assertRaisesRegex(OSError, 'incomplete response'):
            ch.publish([json.dumps(row)], reconcile=True)
        ch.execute.assert_called_once()
        self.assertTrue(ch.execute.call_args.args[0].startswith('SELECT '))
        with self.assertRaises(ValueError):
            ch.publish([json.dumps(dict(row, event_id="not-a-uuid'"))], reconcile=True)
        ch.execute.assert_called_once()
