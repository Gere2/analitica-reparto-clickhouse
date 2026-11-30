"""Measure local HTTP → Kafka → ClickHouse throughput for synthetic purchases."""
import argparse
import json
import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from atlas.clickhouse import ClickHouse
from atlas.order_benchmark import MAX_ORDERS_PER_BATCH, SOURCE
from scripts.atlas import call
from scripts.stream_benchmark import wait_for


def post_batch(url, payload):
    for attempt in range(6):
        try:
            return call(url, '/api/benchmark-orders', payload), attempt
        except OSError as error:
            if (isinstance(error, HTTPError) and error.code != 503) or attempt == 5:
                raise
            time.sleep(min(2 ** attempt, 4))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--orders', type=int, default=10_000)
    parser.add_argument('--batch', type=int, default=1000)
    parser.add_argument('--rate', type=int, default=0, help='Target orders/s, 0 for maximum')
    parser.add_argument('--url', default='http://127.0.0.1:8001')
    args = parser.parse_args()
    if args.orders < 1 or not 1 <= args.batch <= MAX_ORDERS_PER_BATCH or args.rate < 0:
        parser.error(f'orders must be positive, batch 1..{MAX_ORDERS_PER_BATCH}, rate nonnegative')
    if urlsplit(args.url).hostname not in {'127.0.0.1', 'localhost', '::1'}:
        parser.error('the benchmark must run against a local Atlas installation')
    if call(args.url, '/api/status').get('transport') != 'kafka':
        raise SystemExit('This endpoint is not running Kafka.')

    ch = ClickHouse()
    run = str(uuid4())
    params = {'param_run': run, 'param_source': SOURCE}
    purchases = """SELECT count() AS physical, uniqExact(order_id) AS distinct_orders
                   FROM delivery_atlas.customer_orders
                   WHERE simulation_run_id={run:UUID} AND decision_mode='benchmark'"""

    def visible():
        row = ch.query(purchases, params)[0]
        return {key: int(value) for key, value in row.items()}

    seen = []
    accepted = duplicates = retries = 0
    batches = math.ceil(args.orders / args.batch)
    sample_every = math.ceil(batches / 20)
    print('Synthetic order run', run, flush=True)
    start = time.monotonic()
    for batch, offset in enumerate(range(0, args.orders, args.batch), 1):
        if args.rate:
            time.sleep(max(0, offset / args.rate - (time.monotonic() - start)))
        count = min(args.batch, args.orders - offset)
        payload = {
            'run_id': run, 'offset': offset, 'count': count,
            'event_time': datetime.now(timezone.utc).isoformat(timespec='milliseconds'),
        }
        receipt, attempts = post_batch(args.url, payload)
        if receipt['accepted'] + receipt['duplicates'] != 3 * count:
            raise RuntimeError('HTTP receipts do not match this batch.')
        accepted += receipt['accepted']
        duplicates += receipt['duplicates']
        retries += attempts
        submitted_at = time.monotonic()
        if batch % sample_every == 0 and batch < batches:
            visible_purchases = visible()['distinct_orders']
            sample = {'seconds': round(time.monotonic() - start, 3),
                      'submitted_orders': offset + count,
                      'visible_purchases': visible_purchases}
            seen.append(sample)
            print(sample, flush=True)

    def complete():
        queue = call(args.url, '/api/status')
        return queue['pending'] == 0 and visible()['distinct_orders'] == args.orders

    wait_for(complete)
    persisted_at = time.monotonic()
    counts = visible()
    for table, condition in (
        ('app_events', "source={source:String} AND event_type='order_submitted'"),
        ('order_events', "source={source:String} AND status='created'"),
    ):
        row = ch.query(f'SELECT count() AS physical, uniqExact(order_id) AS distinct_orders '
                       f'FROM delivery_atlas.{table} WHERE simulation_run_id={{run:UUID}} AND {condition}', params)[0]
        counts[table] = {key: int(value) for key, value in row.items()}
    if any(n != args.orders for n in (counts['distinct_orders'],
           counts['app_events']['distinct_orders'], counts['order_events']['distinct_orders'])):
        raise RuntimeError(f'ClickHouse counts do not match submitted orders: {counts}')

    duration = persisted_at - start
    report = {
        'run_id': run, 'checked_at': datetime.now(timezone.utc).isoformat(),
        'transport': 'kafka', 'source_kind': 'synthetic',
        'orders': args.orders, 'batch_orders': args.batch, 'target_orders_per_second': args.rate,
        'http_accepted_events': accepted, 'http_duplicate_events': duplicates, 'http_retries': retries,
        'submission_seconds': round(submitted_at - start, 3), 'end_to_end_seconds': round(duration, 3),
        'orders_per_second': round(args.orders / duration, 1),
        'visible_during_submission': seen, 'clickhouse': counts,
        'final_status': call(args.url, '/api/status'),
    }
    out = ROOT / 'data/atlas'
    out.mkdir(parents=True, exist_ok=True)
    path = out / f'order-benchmark-{run}.json'
    path.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))
    print(path)


if __name__ == '__main__':
    main()
