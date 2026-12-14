"""The recorded position must belong to the same courier, run and UTC instant."""
import unittest

from scripts.trace_gps_event import matching_position, utc_label


class TraceTests(unittest.TestCase):
    def setUp(self):
        self.event = dict(simulation_run_id='run-a', courier_id='a', city_id='madrid',
                          latitude=40.411387, longitude=-3.705128,
                          event_time='2026-12-14T09:45:23.881+00:00')
        self.row = dict(self.event, event_time='2026-12-14 09:45:23.881')
        self.snapshot = dict(run_id='run-a', couriers=[self.row])

    def test_same_point_yesterday_or_one_ms_later_never_passes(self):
        self.assertIsNone(matching_position(dict(self.snapshot, run_id='other'), self.event))
        for changed in (dict(event_time='2026-12-13 09:45:23.881'),
                        dict(event_time='2026-12-14 09:45:23.882'),
                        dict(latitude=40.411388), dict(longitude=-3.705127),
                        dict(city_id='other'), dict(courier_id='other')):
            with self.subTest(changed=changed):
                snapshot = dict(self.snapshot, couriers=[dict(self.row, **changed)])
                self.assertIsNone(matching_position(snapshot, self.event))

    def test_matching_madrid_offset_and_utc_have_same_label(self):
        self.assertIs(matching_position(self.snapshot, self.event), self.row)
        self.row['event_time'] = '2026-12-14T10:45:23.881+01:00'
        self.assertIs(matching_position(self.snapshot, self.event), self.row)
        self.assertEqual(utc_label(self.row['event_time']), '2026-12-14 09:45:23.881 UTC')
