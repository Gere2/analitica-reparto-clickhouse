"""The batch path must preserve the identity, canonical payload and validation of every action."""
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from uuid import uuid4

from atlas.contract import validate, validate_batch
from scripts.atlas import event, event_batch


class EventBatchTests(TestCase):
    def setUp(self):
        self.run = uuid4()
        self.start = datetime.now(timezone.utc) - timedelta(hours=1)

    def test_partial_sessions_and_seed(self):
        for first, count in [(0, 0), (2, 1), (4, 8), (9, 17), (56, 83), (501, 5000)]:
            for stamp in (None, self.start.isoformat(timespec='milliseconds')):
                rows = list(event_batch(first, count, self.run, self.start, 17, event_time=stamp))
                expected = [event(i, self.run, self.start, 17, event_time=stamp)
                            for i in range(first, first + count)]
                self.assertEqual(rows, expected)
                self.assertEqual(len({r['event_id'] for r in rows}), count)

    def test_same_normalization_without_mutating_sources(self):
        at = self.start.astimezone(timezone(timedelta(hours=2))).isoformat()
        rows = list(event_batch(1, 200, self.run, self.start, 42, event_time=at))
        rows[0]['session_id'] = rows[0]['session_id'].upper()
        rows[2]['order_id'] = self.run.hex
        original = [dict(row) for row in rows]
        result = validate_batch(rows)
        self.assertEqual(result, [validate(row) for row in rows])
        self.assertEqual(rows, original)
        self.assertNotIn('order_id', result[0])
        self.assertEqual(result[2]['order_id'], str(self.run))
        self.assertEqual(result[0]['event_time'], self.start.isoformat(timespec='milliseconds'))

    def test_cache_never_skips_an_invalid_later_row(self):
        first = event(2, self.run, self.start, 42)
        for override in ({'event_id': 'bad'}, {'session_id': 'bad'}, {'order_id': 'bad'},
                         {'simulation_run_id': None}, {'event_time': '2001-01-01'}, {'product_id': None},
                         {'schema_version': True}, {'extra': True}, {'source': 'bad\x00name'}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                validate_batch([first, dict(first, **override)])
