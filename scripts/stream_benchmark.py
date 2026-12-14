"""Measure live synthetic HTTP -> Kafka -> ClickHouse ingestion for a new run."""

import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import json
import math
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from atlas.clickhouse import ClickHouse
from scripts.atlas import call, event_batch

MAX_BATCH = 25_000
COUNT_QUERY = """SELECT count() AS physical, uniqExact(event_id) AS distinct_ids
                  FROM delivery_atlas.app_events
                  WHERE simulation_run_id={run:UUID} AND source_kind='synthetic'"""
PROBE_QUERY = """SELECT 1 FROM delivery_atlas.app_events WHERE source_kind='synthetic'
                AND event_date=toDate(parseDateTime64BestEffort({at:String},3,'UTC'))
                AND city_id={city:String} AND event_type={action:String}
                AND event_time=parseDateTime64BestEffort({at:String},3,'UTC')
                AND event_id={id:UUID} AND simulation_run_id={run:UUID} LIMIT 1"""


def wait_for(read, timeout=120):
    deadline = time.monotonic() + timeout
    while not read():
        if time.monotonic() >= deadline:
            raise RuntimeError('Timed out waiting for the run in ClickHouse')
        time.sleep(0.05)


def metrics(samples):
    ordered = sorted(samples)
    return {
        'samples': len(samples),
        'p50_ms': round(ordered[(len(ordered) - 1) // 2] * 1000, 1),
        'p95_ms': round(ordered[math.ceil(.95 * len(ordered)) - 1] * 1000, 1),
        'max_ms': round(ordered[-1] * 1000, 1),
    }


def observe(ch, run, row, sent_at):
    params = {'param_run': str(run), 'param_at': row['event_time'], 'param_city': row['city_id'],
              'param_action': row['event_type'], 'param_id': row['event_id']}
    wait_for(lambda: ch.query(PROBE_QUERY, params))
    return sent_at, time.monotonic()


def live_batch(offset, count, run, now, id_factory=None):
    rows = list(event_batch(offset, count, run, now, 42,
                            event_time=now.isoformat(timespec='milliseconds')))
    # Keep the original synthetic workload intact. Only the live experiment
    # replaces IDs, once before serialization, never inside the retry loop.
    if id_factory is not None:
        for row in rows:
            row['event_id'] = str(id_factory())
    return rows


def submit(url, payload, expected, observe_batch):
    request = Request(url.rstrip('/') + '/api/events', data=payload,
                      headers={'Content-Type': 'application/json'})
    sent_at = time.monotonic()
    probe = observe_batch(sent_at) if observe_batch else None
    for attempt in range(10):
        try:
            with urlopen(request, timeout=60) as response:
                status = response.status
                result = json.load(response)
            break
        except OSError as exc:
            if getattr(exc, 'code', None) in {400, 409, 413} or attempt == 9:
                raise
            time.sleep(min(2**attempt, 5))
    accepted, duplicates = result['accepted'], result['duplicates']
    if accepted + duplicates != expected or status != (202 if accepted else 200):
        raise RuntimeError(f'HTTP receipt does not match the submitted batch: {result}')
    return accepted, duplicates, attempt, time.monotonic() - sent_at, probe


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--events', type=int, default=2_000_000)
    parser.add_argument('--batch', type=int, default=2_000)
    parser.add_argument('--rate', type=int, default=0, help='Target events/s, 0 for maximum')
    parser.add_argument('--url', default='http://127.0.0.1:8001')
    parser.add_argument('--workers', type=int, default=1, help='Maximum concurrent HTTP batches, 1–8')
    parser.add_argument('--event-ids', choices=('uuid5', 'uuid7'), default='uuid5',
                        help='Keep deterministic IDs or try time-ordered live IDs (Python 3.14+)')
    parser.add_argument('--output', type=Path, help='Write the JSON report at this path')
    args = parser.parse_args()
    id_factory = None
    if args.event_ids == 'uuid7':
        if not hasattr(uuid, 'uuid7'):
            parser.error('--event-ids uuid7 requires Python 3.14 or newer on the client')
        id_factory = uuid.uuid7
    if args.events < 1 or not 1 <= args.batch <= MAX_BATCH or args.rate < 0 or not 1 <= args.workers <= 8:
        parser.error(f'events must be positive, batch 1..{MAX_BATCH}, rate nonnegative, workers 1..8')
    before = call(args.url, '/api/status')
    if before.get('transport') != 'kafka':
        raise SystemExit('This endpoint is not running the Kafka ingestion path.')
    if before['pending']:
        raise SystemExit('Wait for the existing Kafka backlog to drain before benchmarking.')
    batch_limit = before.get('max_event_batch', 5_000)
    if args.batch > batch_limit:
        parser.error(f'The API accepts at most {batch_limit} events per request.')

    ch = ClickHouse()
    run = uuid4()
    params = {'param_run': str(run)}
    probes, ack_times, generation_times, progress = [], [], [], []
    requests = deque()
    accepted = duplicates = retries = 0
    batches = math.ceil(args.events / args.batch)
    sample_every = max(1, math.ceil(batches / 20))
    progress_every = max(1, math.ceil(batches / 10))
    start = time.monotonic()
    print('Live run', run, flush=True)

    def collect(future):
        nonlocal accepted, duplicates, retries
        new, already, attempts, seconds, probe = future.result()
        accepted += new
        duplicates += already
        retries += attempts
        ack_times.append(seconds)
        if probe:
            probes.append(probe)
        if len(ack_times) % progress_every == 0 and len(ack_times) < batches:
            status = call(args.url, '/api/status')
            progress.append({'seconds': round(time.monotonic() - start, 3),
                             'acknowledged': accepted + duplicates,
                             'publisher_checkpoint': status['published'] - before['published'],
                             'pending': status['pending'],
                             'last_publish_seconds': status.get('last_publish_seconds')})
            print(f'{accepted + duplicates:,} acknowledged; {status["pending"]:,} pending', flush=True)

    with ThreadPoolExecutor(max_workers=args.workers) as senders, ThreadPoolExecutor(max_workers=2) as observers:
        for batch_no, offset in enumerate(range(0, args.events, args.batch)):
            if len(requests) == args.workers:
                collect(requests.popleft())
            generation_start = time.monotonic()
            now = datetime.now(timezone.utc)
            rows = live_batch(offset, min(args.batch, args.events - offset), run, now, id_factory)
            payload = json.dumps({'events': rows}, separators=(',', ':')).encode()
            generation_times.append(time.monotonic() - generation_start)
            observe_batch = None
            if batch_no % sample_every == 0:
                def observe_batch(sent_at, row=rows[-1]):
                    return observers.submit(observe, ch, run, row, sent_at)
            if args.rate:
                time.sleep(max(0, offset / args.rate - (time.monotonic() - start)))
            requests.append(senders.submit(submit, args.url, payload, len(rows), observe_batch))
        while requests:
            collect(requests.popleft())
        submitted_at = time.monotonic()
        counts = {}
        final_status = {}

        def complete():
            final_status.update(call(args.url, '/api/status'))
            if final_status['pending']:
                return False
            counts.update({k: int(v) for k, v in ch.query(COUNT_QUERY, params)[0].items()})
            if counts['distinct_ids'] > args.events:
                raise RuntimeError('Observed unexpected IDs for this run')
            return counts['distinct_ids'] == args.events

        wait_for(complete)
        elapsed = time.monotonic() - start
        observations = [future.result() for future in probes]

    submitted = submitted_at - start
    visibility_times = [seen - sent for sent, seen in observations]
    visibility = metrics(visibility_times)
    if accepted + duplicates != args.events:
        raise RuntimeError('HTTP receipts do not match the generated events')
    physical_duplicates = counts['physical'] - counts['distinct_ids']
    result = dict(run_id=str(run), checked_at=datetime.now(timezone.utc).isoformat(),
                  transport='kafka', source_kind='synthetic', events=args.events, batch=args.batch,
                  event_ids=args.event_ids, client_python=sys.version.split()[0],
                  workers=args.workers, target_events_per_second=args.rate, http_accepted=accepted,
                  http_duplicates=duplicates, http_retries=retries, **counts,
                  physical_duplicate_rows=physical_duplicates, submission_seconds=round(submitted, 3),
                  submitted_events_per_second=round(args.events / submitted, 1),
                  end_to_end_seconds=round(elapsed, 3), events_per_second=round(args.events / elapsed, 1),
                  generation_and_encoding=metrics(generation_times),
                  latency_post_to_kafka_ack=metrics(ack_times), latency_post_to_visible=visibility,
                  visibility_probe_ms=[round(delay * 1000, 1) for delay in visibility_times],
                  visibility_probe_p95_ms=visibility['p95_ms'],
                  visible_samples_during_submission=sum(seen < submitted_at for _, seen in observations),
                  progress=progress, final_status=final_status,
                  target_20m_in_15min_met=(args.events == 20_000_000 and elapsed <= 900
                                           and physical_duplicates == 0))
    dest = args.output or ROOT/'data/atlas'/f'stream-{run}.json'
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))
    print(dest)
    if physical_duplicates:
        raise SystemExit('ClickHouse contains physical duplicate rows for this run.')


if __name__ == '__main__':
    main()
