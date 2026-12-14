"""Show one synthetic GPS update moving through Atlas to the dashboard."""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import time
from urllib.request import Request, urlopen
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from atlas.clickhouse import ClickHouse


def request(base, path, body=None):
    raw = json.dumps(body).encode() if body is not None else None
    http = Request(base + path, data=raw, headers={'Content-Type': 'application/json'})
    with urlopen(http, timeout=12) as response:
        return response.status, json.load(response)


def wait_for(check, reason):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(.2)
    raise RuntimeError(reason)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8001', help='Local Atlas API and dashboard URL')
    base = parser.parse_args().url.rstrip('/')
    if request(base, '/api/simulation')[1].get('running'):
        raise SystemExit('Pause the current simulation before starting the one-courier demo.')
    status = request(base, '/api/status')[1]
    if status.get('transport') != 'kafka' or status['pending']:
        raise SystemExit('Use the local Kafka installation with an empty publisher queue.')
    clickhouse = ClickHouse()
    clickhouse.query('SELECT 1')

    run = request(base, '/api/simulation/start', {
        'mode': 'legacy', 'fleet': 1, 'interval': 10, 'seed': 42,
    })[1]['run_id']
    operations = '/api/operations?run_id=' + run
    try:
        wait_for(lambda: request(base, operations)[1]['couriers'],
                 'The one-courier baseline did not reach ClickHouse.')
    finally:
        if request(base, '/api/simulation')[1]['run_id'] == run:
            request(base, '/api/simulation/stop', {})
    wait_for(lambda: request(base, '/api/status')[1]['pending'] == 0,
             'The baseline publisher queue did not drain.')
    previous = request(base, operations)[1]['couriers'][0]
    courier = previous['courier_id']
    print('Map:', base + '/?tour=off&view=simulated#tracking')
    print(f'Run {run} · courier {courier}')
    print(f'Before: {previous["latitude"]:.6f}, {previous["longitude"]:.6f} · {previous["event_time"]} UTC')
    print('Open the map and check that the one courier shows the baseline position.', flush=True)
    input('Press Enter to send one GPS update through Kafka. ')

    snapshot = request(base, '/api/simulation')[1]
    if snapshot['run_id'] != run or snapshot['running']:
        raise SystemExit('The map switched runs or the simulator restarted. Prepare a fresh demo.')
    at = max(datetime.now(timezone.utc), datetime.fromisoformat(previous['event_time']).replace(
        tzinfo=timezone.utc) + timedelta(milliseconds=1))
    event = {
        'schema_version': 1, 'event_id': str(uuid4()), 'simulation_run_id': run,
        'event_time': at.isoformat(timespec='milliseconds'), 'city_id': previous['city_id'],
        'courier_id': courier, 'order_id': previous['order_id'],
        'latitude': round(previous['latitude'] + .003, 6),
        'longitude': round(previous['longitude'] + .003, 6),
        'speed_kmh': 14.0, 'accuracy_m': 5.0,
        'source': 'atlas-kafka-map-demo', 'source_kind': 'synthetic',
    }
    payload = {'kind': 'courier_positions', 'events': [event]}
    print(f'Sending event {event["event_id"]} · {event["latitude"]:.6f}, {event["longitude"]:.6f}', flush=True)
    sent = time.monotonic()
    code, accepted = request(base, '/api/operations', payload)
    if code != 202 or accepted['accepted'] != 1:
        raise RuntimeError(f'Unexpected Kafka receipt: HTTP {code}, {accepted}')
    print(f'HTTP 202 · Kafka transaction confirmed after {(time.monotonic() - sent)*1000:.0f} ms', flush=True)
    code, retry = request(base, '/api/operations', payload)
    if code != 200 or retry['duplicates'] != 1 or retry['accepted'] != 0:
        raise RuntimeError(f'Unexpected retry receipt: HTTP {code}, {retry}')
    print('HTTP 200 on the identical retry · the API accepted no new event.', flush=True)

    def verify_map():
        rows = request(base, operations)[1]['couriers']
        for row in rows:
            if row['courier_id'] == courier and all(
                abs(row[field] - event[field]) < 1e-8 for field in ('latitude', 'longitude')
            ):
                return row
        return None

    row = wait_for(verify_map, 'The map API did not return the new coordinates.')
    counts = clickhouse.query("""SELECT count() AS physical, uniqExact(event_id) AS distinct_ids
        FROM delivery_atlas.courier_positions
        WHERE simulation_run_id={run:UUID} AND courier_id={courier:UUID} AND event_id={event:UUID}""",
        {'param_run': run, 'param_courier': courier, 'param_event': event['event_id']})[0]
    if (int(counts['physical']), int(counts['distinct_ids'])) != (1, 1):
        raise RuntimeError(f'Expected one ClickHouse row for this event: {counts}')
    print(f'ClickHouse · event {event["event_id"]} · one physical row and one distinct ID.')
    print(f'Map API · {row["latitude"]:.6f}, {row["longitude"]:.6f} · {row["event_time"]} UTC.')
    print('Return to the dashboard to see the same coordinates on the courier marker.')


if __name__ == '__main__':
    main()
