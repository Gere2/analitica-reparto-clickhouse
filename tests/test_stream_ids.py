"""Event ID experiments must leave synthetic replay and HTTP retries intact."""
import io
import json
import sys
import unittest
import uuid
from datetime import datetime, timezone
from unittest.mock import patch

from scripts import stream_benchmark as benchmark
from scripts.atlas import event_batch


class LiveIdentityTests(unittest.TestCase):
    def setUp(self):
        self.run = uuid.uuid4()
        self.now = datetime.now(timezone.utc)

    def test_default_and_only_event_identity_changes(self):
        expected = list(event_batch(3, 10, self.run, self.now, 42,
                                    event_time=self.now.isoformat(timespec='milliseconds')))
        self.assertEqual(benchmark.live_batch(3, 10, self.run, self.now), expected)
        factory = getattr(uuid, 'uuid7', uuid.uuid4)
        actual = benchmark.live_batch(3, 10, self.run, self.now, factory)
        ids = [uuid.UUID(row['event_id']) for row in actual]
        self.assertEqual(len(set(ids)), len(expected))
        if hasattr(uuid, 'uuid7'):
            self.assertEqual(ids, sorted(ids))
            self.assertEqual({value.version for value in ids}, {7})
        for row, original in zip(actual, expected):
            self.assertNotEqual(row['event_id'], original['event_id'])
            self.assertEqual(dict(row, event_id=original['event_id']), original)

    def test_retry_resends_same_bytes_after_missing_response(self):
        rows = benchmark.live_batch(1, 5, self.run, self.now, getattr(uuid, 'uuid7', uuid.uuid4))
        payload = json.dumps({'events': rows}).encode()
        attempts = []

        def send(request, timeout):
            attempts.append(request.data)
            if len(attempts) == 1:
                raise TimeoutError('Lost response')
            response = io.BytesIO(b'{"accepted":0,"duplicates":5}')
            response.status = 200
            return response

        with patch.object(benchmark, 'urlopen', send), patch.object(benchmark.time, 'sleep'):
            result = benchmark.submit('http://localhost', payload, 5, None)
        self.assertEqual(result[:3], (0, 5, 1))
        self.assertEqual(attempts, [payload, payload])

    def test_missing_uuid7_fails_before_network(self):
        with patch.object(sys, 'argv', ['benchmark', '--event-ids', 'uuid7']), \
                patch.object(benchmark, 'uuid', object()), patch.object(benchmark, 'call') as call, \
                patch.object(sys, 'stderr', io.StringIO()) as err, self.assertRaises(SystemExit):
            benchmark.main()
        call.assert_not_called()
        self.assertIn('3.14', err.getvalue())
