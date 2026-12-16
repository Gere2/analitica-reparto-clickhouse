"""Small, paced GPS stream for the final step of a single presenter session."""
from datetime import datetime, timedelta, timezone
import shutil
import time
from uuid import uuid4

from atlas.simulation import iso
from atlas.store import Unavailable

# One SQL snapshot. The counts cover all history, the map takes the ten most
# recent physical positions per courier. No externally supplied filters.
MAP_SQL = """SELECT toString(courier_id) AS id, count() AS n,
    argMax(toString(event_id),tuple(event_time,event_id)) AS eid,
    arrayMap(t -> [t.2,t.3],groupArraySorted(10)(
       tuple(-toUnixTimestamp64Milli(event_time),latitude,longitude))) AS points
FROM delivery_atlas.courier_positions
WHERE simulation_run_id={run:UUID}
GROUP BY courier_id ORDER BY courier_id"""

class GPSFleet:
    size = 500
    samples = 10
    limit = 10

    def __init__(self, base):
        self.base = base
        self.couriers = []
        self.pending = None
        self.next_at = 0
        self.batches = 0
        self.snapshot = None
        self.cached_until = 0

    def batch(self):
        from atlas.live_scale import location
        if not self.couriers:
            self.couriers = [(str(uuid4()), str(uuid4())) for _ in range(self.size)]
        now = datetime.now(timezone.utc)
        common = dict(self.base, source='atlas-step5-fleet', speed_kmh=14.0, accuracy_m=5.)
        rows = []
        for j in range(self.samples):
            at = iso(now - timedelta(milliseconds=100*(self.samples-1-j)))
            for i,(driver,order) in enumerate(self.couriers):
                lat,lon = location(i, (self.batches*self.samples+j)*.23)
                rows.append(dict(common, courier_id=driver, order_id=order, event_id=str(uuid4()),
                                 event_time=at, latitude=lat, longitude=lon))
        return rows

    def tick(self, store):
        # The host generates a fixed batch. The browser never supplies events.
        # No timer writes in the background. Closing the map stops new batches.
        if self.batches >= self.limit or time.monotonic() < self.next_at:
            return
        if shutil.disk_usage('/state').free < 2 * 1024**3:
            raise Unavailable('Not enough space for the live GPS fleet.')
        if self.pending is None:
            self.pending = self.batch()
        # A lost Kafka reply must retry the exact same IDs.
        r = store.accept(self.pending)
        if r['accepted'] + r['duplicates'] != len(self.pending):
            raise Unavailable('Incomplete GPS batch.')
        self.pending = None
        self.batches += 1
        self.next_at = time.monotonic() + 1.25
        self.cached_until = 0

    def view(self, ch):
        if self.snapshot and time.monotonic() < self.cached_until:
            return self.snapshot
        run = self.base['simulation_run_id']
        result = ch.query(MAP_SQL, {'param_run':run})
        total = sum(int(r['n']) for r in result)
        self.snapshot = {'run_id':run,'batches':self.batches,'limit':self.limit,
                         'batch_size':self.size*self.samples,'rows':total,'drivers':result}
        self.cached_until = time.monotonic() + .27
        return self.snapshot
