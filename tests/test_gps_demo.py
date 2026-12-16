import unittest
from unittest.mock import Mock, patch

from atlas.gps_demo import GPSDemo
from atlas.store import Unavailable


class GPSDemoTest(unittest.TestCase):
    def setUp(self):
        self.store, self.ch = Mock(), Mock()
        self.store.status.return_value = {'transport': 'kafka'}
        self.demo = GPSDemo(self.store, self.ch)
        code, result = self.demo.manage('open')
        self.assertEqual(code, 201)
        self.key = result['key']
        self.ch.couriers.return_value = [self.demo.base]

    def call(self, action):
        return self.demo.command({'key': self.key, 'action': action})

    def test_isolated_scope_expiry_and_replacement(self):
        for data in ({}, {'action': 'open', 'key': self.key},
                     {'action': 'send', 'key': self.key, 'latitude': 0}):
            self.assertEqual(self.demo.command(data)[0], 400)
        self.assertEqual(self.call('send')[0], 409)
        self.assertEqual(self.call('retry')[0], 409)
        with patch('atlas.gps_demo.time.monotonic',return_value=self.demo.expires+1):
            self.assertEqual(self.call('inspect')[0], 403)
        self.demo.manage('open')
        self.assertEqual(self.call('inspect')[0], 403)
        self.key = self.demo.key
        self.demo.manage('close')
        self.assertEqual(self.call('send')[0], 403)
        self.assertEqual(self.store.accept.call_count, 2)

    def test_double_click_and_deliberate_retry(self):
        self.call('inspect')
        self.store.accept.side_effect = [{'accepted': 1, 'duplicates': 0}, {'accepted': 0, 'duplicates': 1}]
        receipt = self.call('send')
        self.assertEqual(receipt[0], 202)
        self.assertEqual(self.call('send'), receipt)
        retry = self.call('retry')
        self.assertEqual(retry[0], 200)
        self.assertEqual(receipt[1]['event_id'], retry[1]['event_id'])
        self.assertEqual(self.call('retry'), retry)
        self.assertEqual(self.store.accept.call_count, 3)
        self.assertEqual(self.store.accept.call_args_list[-1], self.store.accept.call_args_list[-2])
        self.ch.query.return_value = [{'physical': '2', 'distinct_ids': '1', 'matches': '2', 'samples': [], 'checked_at': '2026-12-16 12:00:00.000'}]
        self.assertEqual(self.call('inspect')[1]['counts']['physical'], 2)
        sql, params = self.ch.query.call_args.args
        self.assertNotIn('FINAL',sql)
        self.assertEqual(params['param_event'], receipt[1]['event_id'])

    def test_uncertain_reply_reuses_original_payload(self):
        self.call('inspect')
        self.store.accept.side_effect = [Unavailable('lost receipt'), {'accepted':0, 'duplicates':1}]
        with self.assertRaises(Unavailable):
            self.call('send')
        self.assertEqual(self.call('send')[0],200)
        self.assertEqual(self.store.accept.call_args_list[-1], self.store.accept.call_args_list[-2])

    def test_fleet_requires_the_verified_retry(self):
        for action in ('fleet_tick', 'fleet_view'):
            self.assertEqual(self.call(action)[0], 409)
        self.call('inspect')
        self.store.accept.return_value = {'accepted': 1, 'duplicates': 0}
        self.call('send')
        self.assertEqual(self.call('fleet_tick')[0], 409)
        self.assertEqual(self.store.accept.call_count, 2)

    def test_fleet_is_bounded_and_preserves_uncertain_batch_ids(self):
        fleet = self.demo.fleet
        pending = [{'event_id': str(i)} for i in range(5000)]
        self.store.accept.reset_mock()
        self.store.accept.side_effect = [Unavailable('lost receipt'), {'accepted':0, 'duplicates':5000}]
        with patch.object(fleet, 'batch', return_value=pending) as build, \
                patch('atlas.gps_fleet.shutil.disk_usage', return_value=Mock(free=3*1024**3)):
            with self.assertRaises(Unavailable):
                fleet.tick(self.store)
            fleet.tick(self.store)
            fleet.tick(self.store)  # polling before the next batch
            self.assertEqual(fleet.batches, 1)
            self.assertEqual(self.store.accept.call_args_list[0], self.store.accept.call_args_list[1])
            fleet.next_at = 0
            fleet.batches = fleet.limit
            fleet.tick(self.store)
            self.assertEqual(self.store.accept.call_count, 2)
            build.assert_called_once()
            self.assertEqual(fleet.size * fleet.samples * fleet.limit, 50000)
