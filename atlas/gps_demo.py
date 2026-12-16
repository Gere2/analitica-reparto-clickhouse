"""A presenter may advance one isolated, host-created synthetic GPS trace."""
from datetime import datetime, timedelta, timezone
import hmac
import secrets
import threading
import time
from uuid import uuid4

from atlas.operations import validate_operation
from atlas.gps_fleet import GPSFleet
from atlas.simulation import Scenario, iso


# A bounded preview and the unbounded counts share a single ClickHouse read.
# Never use FINAL here: even two copies with the same ID must be detectable.
COUNT_SQL = """SELECT count() AS physical, uniqExact(event_id) AS distinct_ids,
       countIf(courier_id={courier:UUID} AND event_time = parseDateTime64BestEffort({at:String},3,'UTC')
               AND city_id={city:String} AND latitude={lat:Float64}
               AND longitude={lon:Float64}) AS matches,
       groupArray(2)(tuple(toString(event_id), toString(courier_id),
                           toString(event_time), latitude, longitude)) AS samples,
       toString(now64(3, 'UTC')) AS checked_at
FROM delivery_atlas.courier_positions
WHERE simulation_run_id={run:UUID}
  AND event_id={event:UUID}"""


class GPSDemo:
    """Only the host can create a session. No client-supplied event or SQL."""

    def __init__(self, store, ch):
        self.store, self.ch = store, ch
        self.lock = threading.Lock()
        self.key = None

    def manage(self, action):
        with self.lock:
            if action == 'close':
                self.key = None
                return 200, {'closed': True}
            if action != 'open':
                return 400, {'error': 'Unknown host action.'}
            if self.store.status().get('transport') != 'kafka':
                return 409, {'error': 'Start Atlas with Kafka first.'}
            now = datetime.now(timezone.utc)
            run = str(uuid4())
            positions, orders, _ = Scenario(run, now, fleet=1).sample(now)
            # A separate run never changes the fleet or classroom on the dashboard.
            self.store.accept(positions + orders)
            self.base = positions[0]
            self.fleet = GPSFleet(self.base)
            self.key = secrets.token_urlsafe(16)
            self.expires = time.monotonic() + 1800
            self.sent = self.retry = self.event = self.before = None
            self.cached = None
            return 201, {'key': self.key, 'minutes': 30}

    def command(self, data):
        if (not isinstance(data, dict) or set(data) != {'key', 'action'}
                or not isinstance(data['key'], str) or not data['key'].isascii()
                or data['action'] not in ('inspect', 'send', 'retry', 'fleet_tick', 'fleet_view')):
            return 400, {'error': 'Invalid presenter request.'}
        with self.lock:
            if not self.key or not hmac.compare_digest(self.key, data['key']) or time.monotonic() >= self.expires:
                return 403, {'error': 'Invalid or expired presenter code. Ask the host for a new code.'}
            action = data['action']
            if action in ('fleet_tick', 'fleet_view'):
                if not self.retry or self.retry['http'] != 200 or self.retry['duplicates'] != 1:
                    return 409, {'error':'Verify the retry first.'}
                if action == 'fleet_tick':
                    self.fleet.tick(self.store)
                return 200, self.fleet.view(self.ch)
            if action == 'inspect':
                return 200, self.inspect()
            if not self.before:
                return 409, {'error': 'Wait for the first position in ClickHouse.'}
            if action == 'retry' and not self.sent:
                return 409, {'error': 'Send the GPS update first.'}
            # Retain this exact payload even if the Kafka acknowledgement is lost.
            if not self.event:
                base = {k: v for k, v in self.base.items() if k != '_stream'}
                at = max(datetime.now(timezone.utc),
                         datetime.fromisoformat(base['event_time']) + timedelta(milliseconds=1))
                self.event = validate_operation('courier_positions', dict(
                    base, event_id=str(uuid4()), event_time=iso(at), source='atlas-kafka-map-demo',
                    latitude=round(base['latitude'] + .003, 6),
                    longitude=round(base['longitude'] + .003, 6), speed_kmh=14.0))
            receipt = self.sent if action == 'send' else self.retry
            if not receipt:
                result = self.store.accept([self.event])
                code = 202 if result['accepted'] else 200
                receipt = {'http': code, 'accepted': result['accepted'], 'duplicates': result['duplicates']}
                if action == 'send':
                    self.sent = receipt
                else:
                    self.retry = receipt
                self.cached = None
            return receipt['http'], {'event_id': self.event['event_id'], 'receipt': receipt}

    def inspect(self):
        if self.cached and time.monotonic() < self.refresh_at:
            return self.cached
        base = self.base
        run = base['simulation_run_id']
        rows = self.ch.couriers(run, base['courier_id']) if self.fleet.couriers else self.ch.couriers(run)
        row = rows[0] if len(rows) == 1 and rows[0]['courier_id'] == base['courier_id'] else None
        if row and self.before is None:
            self.before = row
        state = {'run_id': run, 'before': self.before, 'position': row,
                 'sent': self.sent, 'retry': self.retry, 'event': None, 'counts': None}
        if self.sent:
            e = self.event
            state['event'] = {k: e[k] for k in ('event_id', 'latitude', 'longitude', 'event_time')}
            params = {'param_run': run, 'param_courier': e['courier_id'], 'param_event': e['event_id'],
                      'param_at': e['event_time'], 'param_city': e['city_id'],
                      'param_lat': e['latitude'], 'param_lon': e['longitude']}
            counts = self.ch.query(COUNT_SQL, params)[0]
            state['counts'] = {k: int(counts[k]) for k in ('physical', 'distinct_ids', 'matches')}
            fields = ('event_id', 'courier_id', 'event_time', 'latitude', 'longitude')
            state['stored_rows'] = [dict(zip(fields, row)) for row in counts['samples']]
            state['checked_at'] = counts['checked_at']
            state['sql'] = COUNT_SQL
        self.cached = state
        self.refresh_at = time.monotonic() + .35
        return state
