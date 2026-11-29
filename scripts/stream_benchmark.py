"""Measure live synthetic HTTP -> Kafka -> ClickHouse ingestion on a new run."""
import argparse
import json
import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from atlas.clickhouse import ClickHouse
from scripts.atlas import call, event


def wait_for(read, timeout=120):
    deadline = time.monotonic() + timeout
    while not read():
        if time.monotonic() >= deadline:
            raise RuntimeError('Timed out waiting for the run in ClickHouse')
        time.sleep(0.05)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--events', type=int, default=2_000_000)
    parser.add_argument('--batch', type=int, default=2_000)
    parser.add_argument('--rate', type=int, default=0, help='Target events/s, 0 for maximum')
    parser.add_argument('--url', default='http://127.0.0.1:8001')
    args = parser.parse_args()
    if args.events < 1 or not 1 <= args.batch <= 5000 or args.rate < 0:
        parser.error('events must be positive, batch 1..5000, rate nonnegative')
    before = call(args.url, '/api/status')
    if before.get('transport') != 'kafka':
        raise SystemExit('This endpoint is not running the Kafka ingestion path.')

    ch = ClickHouse()
    run = uuid4()
    params = {'param_run': str(run)}
    probe_ms = []
    accepted = duplicates = retries = 0
    batches = math.ceil(args.events / args.batch)
    sample_every = max(1, batches // 20)
    start = time.monotonic()
    print('Live run', run, flush=True)
    for batch_no, offset in enumerate(range(0, args.events, args.batch)):
        sampled_at = time.monotonic()
        now = datetime.now(timezone.utc)
        at = now.isoformat(timespec='milliseconds')
        rows = [event(i, run, now, 42, event_time=at) for i in
                range(offset, min(offset + args.batch, args.events))]
        for attempt in range(10):
            try:
                result = call(args.url, '/api/events', {'events': rows})
                break
            except OSError as exc:
                if getattr(exc, 'code', None) in {400, 409, 413} or attempt == 9:
                    raise
                retries += 1
                time.sleep(min(2**attempt, 5))
        accepted += result['accepted']
        duplicates += result['duplicates']
        if batch_no % sample_every == 0:
            # Probe one known row from this batch through the detail table during ingestion.
            query = """SELECT 1 FROM delivery_atlas.app_events WHERE source_kind='synthetic'
                AND event_date=toDate(parseDateTime64BestEffort({at:String},3,'UTC'))
                AND city_id={city:String} AND event_type={action:String}
                AND event_time=parseDateTime64BestEffort({at:String},3,'UTC')
                AND event_id={id:UUID} AND simulation_run_id={run:UUID} LIMIT 1"""
            probe = rows[-1]
            wait_for(lambda: ch.query(query, dict(params, param_at=at, param_city=probe['city_id'],
                        param_action=probe['event_type'], param_id=probe['event_id'])))
            probe_ms.append(round((time.monotonic() - sampled_at) * 1000, 1))
            print(f'{offset + len(rows):,} submitted; sample visible in {probe_ms[-1]} ms', flush=True)
        if args.rate:
            time.sleep(max(0, (offset + len(rows)) / args.rate - (time.monotonic() - start)))

    submitted = time.monotonic() - start
    query = """SELECT count() AS physical, uniqExact(event_id) AS distinct_ids
               FROM delivery_atlas.app_events WHERE simulation_run_id={run:UUID}
               AND source_kind='synthetic'"""
    counts = {}
    def complete():
        counts.update({k: int(v) for k, v in ch.query(query, params)[0].items()})
        if counts['distinct_ids'] > args.events:
            raise RuntimeError('Observed unexpected IDs for this run')
        return counts['distinct_ids'] == args.events

    wait_for(complete)
    elapsed = time.monotonic() - start
    if accepted + duplicates != args.events:
        raise RuntimeError('HTTP receipts do not match the generated events')
    result = dict(run_id=str(run), checked_at=datetime.now(timezone.utc).isoformat(),
                  transport='kafka', source_kind='synthetic', events=args.events, batch=args.batch,
                  target_events_per_second=args.rate, http_accepted=accepted, http_duplicates=duplicates,
                  http_retries=retries, **counts, submission_seconds=round(submitted, 3),
                  end_to_end_seconds=round(elapsed, 3), events_per_second=round(args.events / elapsed, 1),
                  visibility_probe_ms=probe_ms, visibility_probe_p95_ms=sorted(probe_ms)[math.ceil(.95*len(probe_ms))-1],
                  final_status=call(args.url, '/api/status'))
    dest = ROOT/'data/atlas'/f'stream-{run}.json'
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))
    print(dest)


if __name__ == '__main__':
    main()
