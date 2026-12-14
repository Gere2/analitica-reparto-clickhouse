"""Measure equivalent GPS analytics on PostgreSQL and ClickHouse in disposable Docker labs."""

import argparse
import csv
import gzip
import hashlib
import http.client
import json
import math
import shutil
import statistics
import subprocess
import tarfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import psycopg

MIB = 2**20
PASSWORD = 'local-gps-benchmark'
RUN_ID = '4f297d43-7255-4c72-8b4d-0dc108280f6c'
MEMBER = '2026-10-31_4f297d43/courier_positions.csv.gz'
EXPECTED_ROWS = 4_371_300
EXPECTED_COURIERS = 150
DOCKER_IMAGES = {'clickhouse': 'clickhouse/clickhouse-server:25.8', 'postgresql': 'postgres:17-alpine'}
PORTS = {'clickhouse': (18125, 8123), 'postgresql': (15437, 5432)}
FIELDS = ('courier_id', 'event_id', 'event_time', 'latitude', 'longitude')

CH_HISTORY = """
SELECT courier_id, state.1 AS event_id, toString(state.2) AS event_time,
       state.3 AS latitude, state.4 AS longitude
FROM (
    SELECT courier_id,
           argMax(tuple(event_id, event_time, latitude, longitude),
                  tuple(event_time, toString(event_id))) AS state
    FROM gps_history GROUP BY courier_id
)
"""
CH_PREPARED = 'SELECT courier_id, event_id, event_time, latitude, longitude FROM gps_latest'
PG_HISTORY = """
SELECT c.courier_id::text, p.event_id::text,
       to_char(p.event_time, 'YYYY-MM-DD HH24:MI:SS.MS'), p.latitude, p.longitude
FROM gps_couriers AS c
CROSS JOIN LATERAL (
    SELECT event_id, event_time, latitude, longitude
    FROM gps_history WHERE courier_id = c.courier_id
    ORDER BY event_time DESC, event_id DESC LIMIT 1
) AS p
"""
PG_PREPARED = """
SELECT courier_id::text, event_id::text,
       to_char(event_time, 'YYYY-MM-DD HH24:MI:SS.MS'), latitude, longitude
FROM gps_latest
"""
HOURLY_COUNTS = {
    'clickhouse': """
        SELECT toString(toStartOfHour(event_time)) AS hour, toString(courier_id), count()
        FROM gps_history GROUP BY hour, courier_id
    """,
    'postgresql': """
        SELECT date_trunc('hour', event_time)::text AS hour, courier_id::text, count(*)
        FROM gps_history GROUP BY hour, courier_id
    """,
}


def docker(*args):
    return subprocess.check_output(['docker', *args], text=True, timeout=90).strip()


class ClickHouseClient:
    def __init__(self):
        self.connection = http.client.HTTPConnection('127.0.0.1', PORTS['clickhouse'][0], timeout=30)
        self.headers = {'X-ClickHouse-User': 'benchmark', 'X-ClickHouse-Key': PASSWORD}

    def execute(self, query):
        self.connection.request(
            'POST',
            '/?wait_end_of_query=1&max_threads=2&use_query_cache=0&max_memory_usage=536870912',
            query.encode(),
            self.headers,
        )
        with self.connection.getresponse() as response:
            payload = response.read().decode()
            if response.status != 200:
                raise RuntimeError(f'ClickHouse HTTP {response.status}: {payload}')
            return payload

    def rows(self, query):
        return [json.loads(row) for row in self.execute(query + ' FORMAT JSONCompactEachRow').splitlines()]

    def close(self):
        self.connection.close()


@contextmanager
def database(engine):
    if engine == 'clickhouse':
        client = ClickHouseClient()
        try:
            yield client
        finally:
            client.close()
    else:
        with psycopg.connect(
            host='127.0.0.1', port=PORTS[engine][0], dbname='postgres', user='benchmark',
            password=PASSWORD, connect_timeout=3, autocommit=True, prepare_threshold=None,
        ) as client:
            client.execute('SET statement_timeout = 30000')
            yield client


def fetch(engine, client, sql):
    if engine == 'clickhouse':
        return client.rows(sql)
    return client.execute(sql).fetchall()


@contextmanager
def lab(engine, hourly_only=False):
    host_port, service_port = PORTS[engine]
    name = f'atlas-cross-gps-{engine}-{uuid4().hex[:8]}'
    defaults = (
        ['-e', 'CLICKHOUSE_USER=benchmark', '-e', f'CLICKHOUSE_PASSWORD={PASSWORD}']
        if engine == 'clickhouse'
        else ['-e', 'POSTGRES_USER=benchmark', '-e', f'POSTGRES_PASSWORD={PASSWORD}']
    )
    config = [] if engine == 'clickhouse' else [
        '-c', 'shared_buffers=128MB', '-c', 'work_mem=32MB', '-c', 'maintenance_work_mem=384MB',
        '-c', 'temp_file_limit=196608', '-c', 'max_parallel_maintenance_workers=0',
        '-c', 'max_parallel_workers_per_gather=1',
    ]
    tmpfs = []
    if hourly_only:
        data_dir = '/var/lib/clickhouse' if engine == 'clickhouse' else '/var/lib/postgresql/data'
        tmpfs = ['--tmpfs', f'{data_dir}:rw,size=256m']
    docker('run', '-d', '--rm', '--name', name, '--cpus', '2', '--memory', '1g',
           '--memory-swap', '1g', '-p', f'127.0.0.1:{host_port}:{service_port}',
           *tmpfs, *defaults, DOCKER_IMAGES[engine], *config)
    try:
        deadline = time.monotonic() + 50
        while True:
            try:
                with database(engine) as client:
                    fetch(engine, client, 'SELECT 1')
                    if engine == 'postgresql':
                        try:
                            docker('exec', name, 'pg_isready', '-h', '127.0.0.1', '-U', 'benchmark')
                        except subprocess.CalledProcessError:
                            raise RuntimeError('Waiting for PostgreSQL TCP listener')
                break
            except (OSError, RuntimeError, psycopg.OperationalError, http.client.HTTPException):
                if time.monotonic() >= deadline:
                    raise RuntimeError(f'{engine} did not become ready')
                time.sleep(0.5)
        yield name
    finally:
        docker('stop', '--time', '5', name)


def disk_space(container):
    free = int(docker('exec', container, 'df', '-m', '/').splitlines()[-1].split()[3])
    return {'docker_free_MiB': free, 'mac_free_MiB': shutil.disk_usage(Path.cwd()).free // MIB}


def load(engine, client, container, archive, target_rows, hourly_only=False):
    columns = ','.join(FIELDS)
    if engine == 'clickhouse':
        client.execute("""CREATE TABLE gps_history (
            courier_id UUID, event_id UUID, event_time DateTime64(3, 'UTC'),
            latitude Float64, longitude Float64
        ) ENGINE=MergeTree ORDER BY (courier_id,event_time)""")
        command = ['clickhouse-client', '--user', 'benchmark', '--password', PASSWORD, '--query',
                   f'INSERT INTO gps_history ({columns}) FORMAT CSV']
    else:
        client.execute("""CREATE UNLOGGED TABLE gps_history (
            courier_id uuid NOT NULL, event_id uuid NOT NULL, event_time timestamp(3) NOT NULL,
            latitude double precision NOT NULL, longitude double precision NOT NULL
        )""")
        command = ['psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'benchmark', '-d', 'postgres',
                   '-c', f'COPY gps_history ({columns}) FROM STDIN (FORMAT csv)']

    digest = hashlib.sha256()
    latest = {}
    hourly_counts = Counter()
    count = 0
    phase_started = time.monotonic()
    with tarfile.open(archive, 'r:') as source, source.extractfile(MEMBER) as member:
        with gzip.open(member, 'rt', encoding='utf-8', newline='') as csv_source:
            rows = csv.reader(csv_source)
            header = next(rows)
            courier_id, event_id, event_time, latitude, longitude = [header.index(field) for field in FIELDS]
            run, city = header.index('simulation_run_id'), header.index('city_id')
            command = ['docker', 'exec', '-i', container, *command]
            with subprocess.Popen(command, stdin=subprocess.PIPE, bufsize=2**20) as insert:
                try:
                    for raw in rows:
                        if raw[run] != RUN_ID or raw[city] != 'madrid':
                            raise RuntimeError('The export contains a different run or city')
                        courier = raw[courier_id]
                        event = raw[event_id]
                        at = raw[event_time]
                        lat, lon = raw[latitude], raw[longitude]
                        line = f'{courier},{event},{at},{lat},{lon}\n'.encode()
                        digest.update(line)
                        insert.stdin.write(line)
                        previous = latest.get(courier)
                        if previous is None or (at, event) > (previous[2], previous[1]):
                            latest[courier] = (courier, event, at, float(lat), float(lon))
                        if hourly_only:
                            hourly_counts[at[:13] + ':00:00', courier] += 1
                        count += 1
                        if count % 250_000 == 0:
                            free = disk_space(container)
                            if min(free.values()) < 224:
                                raise RuntimeError(f'Disk guard stopped import after {count:,} rows: {free}')
                            if count % 1_000_000 == 0:
                                print(engine, 'loaded', count, 'rows', free, flush=True)
                        if target_rows < EXPECTED_ROWS and count >= target_rows:
                            break
                    insert.stdin.close()
                except BaseException:
                    insert.kill()
                    raise
                if insert.wait(timeout=45):
                    raise RuntimeError('Docker bulk import failed')
    if count != target_rows or (count == EXPECTED_ROWS and len(latest) != EXPECTED_COURIERS):
        raise RuntimeError(f'Unexpected source population: {count} rows, {len(latest)} couriers')
    if engine == 'clickhouse':
        # The HTTP connection used before loading may have expired while docker exec streamed the CSV.
        client.close()
    actual_rows, actual_couriers = fetch(
        engine, client, 'SELECT count(*), count(DISTINCT courier_id) FROM gps_history'
    )[0]
    if (int(actual_rows), int(actual_couriers)) != (count, len(latest)):
        raise RuntimeError('The database population differs from the CSV projection')
    expected = (
        sorted((hour, courier, count) for (hour, courier), count in hourly_counts.items())
        if hourly_only else sorted(latest.values())
    )
    return (
        expected,
        {'rows': count, 'couriers': len(latest), 'sha256': digest.hexdigest(),
         'import_seconds': round(time.monotonic() - phase_started, 3)},
    )


def prepare(engine, client, container, corpus_rows):
    if engine == 'clickhouse':
        select = CH_HISTORY.replace('toString(state.2)', 'state.2')
        client.execute('CREATE TABLE gps_latest ENGINE=MergeTree ORDER BY courier_id AS ' + select)
        return
    index_reserve_mib = 224 + math.ceil(corpus_rows * 42 / MIB)
    if min(disk_space(container).values()) < index_reserve_mib:
        raise RuntimeError('Insufficient free disk to safely build the PostgreSQL index')
    client.execute('SET statement_timeout = 180000')
    client.execute('SET temp_file_limit = 65536')
    client.execute('CREATE INDEX gps_by_courier_time ON gps_history (courier_id, event_time DESC)')
    client.execute('CREATE UNLOGGED TABLE gps_couriers (courier_id uuid PRIMARY KEY)')
    client.execute('INSERT INTO gps_couriers SELECT DISTINCT courier_id FROM gps_history')
    client.execute("""CREATE UNLOGGED TABLE gps_latest AS
        SELECT courier_id::uuid, event_id::uuid, event_time::timestamp(3), latitude, longitude
        FROM (""" + PG_HISTORY + ') AS latest(courier_id,event_id,event_time,latitude,longitude)')
    client.execute('CREATE UNIQUE INDEX gps_latest_courier ON gps_latest (courier_id)')
    client.execute('ANALYZE gps_history')
    client.execute('ANALYZE gps_couriers')
    client.execute('ANALYZE gps_latest')


def verify_rows(rows, golden):
    actual = sorted(tuple(row) for row in rows)
    if actual != golden:
        for index, (seen, expected) in enumerate(zip(actual, golden)):
            if seen != expected:
                raise RuntimeError(f'Mismatch in result row {index + 1}: {seen} vs {expected}')
        raise RuntimeError(f'Expected {len(golden)} result rows, got {len(actual)}')


def phase(engine, query, golden, readers, requests):
    def reader():
        with database(engine) as client:
            verify_rows(fetch(engine, client, query), golden)
            ready.wait(timeout=30)
            samples = []
            for _ in range(requests):
                started = time.perf_counter()
                rows = fetch(engine, client, query)
                samples.append(round((time.perf_counter() - started) * 1000, 3))
                verify_rows(rows, golden)
            return samples

    ready = Barrier(readers)
    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=readers) as workers:
        futures = [workers.submit(reader) for _ in range(readers)]
        samples = sorted(sample for task in futures for sample in task.result())
    return {
        'p50_ms': round(statistics.median(samples), 3),
        'p95_ms': samples[math.ceil(0.95 * len(samples)) - 1],
        'max_ms': samples[-1],
        'wall_seconds_including_connection_and_warmup': round(time.perf_counter() - started, 3),
        'requests': len(samples), 'errors': 0, 'samples_ms': samples,
    }


def benchmark(engine, args):
    history, prepared = (CH_HISTORY, CH_PREPARED) if engine == 'clickhouse' else (PG_HISTORY, PG_PREPARED)
    queries = [('hourly_counts', HOURLY_COUNTS[engine])] if args.hourly_only else [
        ('history', history), ('prepared', prepared),
    ]
    with lab(engine, args.hourly_only) as container, database(engine) as client:
        print(engine, 'starting', disk_space(container), flush=True)
        version = fetch(engine, client, 'SELECT version()')[0][0]
        golden, corpus = load(engine, client, container, args.archive, args.rows, args.hourly_only)
        print(engine, 'corpus', corpus, 'free disk', disk_space(container), flush=True)
        if args.hourly_only:
            if engine == 'postgresql':
                client.execute('ANALYZE gps_history')
        else:
            prepare(engine, client, container, corpus['rows'])
        for _, sql in queries:
            verify_rows(fetch(engine, client, sql), golden)
        explain_sql = queries[0][1]
        if engine == 'clickhouse':
            plan = client.execute('EXPLAIN indexes = 1 ' + explain_sql)
            sizes = client.rows("""SELECT table, sum(bytes_on_disk)
                FROM system.parts WHERE database='default' AND active
                AND table IN ('gps_history','gps_latest') GROUP BY table ORDER BY table""")
        else:
            plan = client.execute('EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ' + explain_sql).fetchone()[0]
            sizes = client.execute("""SELECT relname, pg_total_relation_size(oid)
                FROM pg_class WHERE relnamespace = 'public'::regnamespace
                AND relname IN ('gps_history','gps_couriers','gps_latest')""").fetchall()
        phases = []
        for readers in (1, 2):
            for repetition in range(1, args.repetitions + 1):
                for design, sql in (queries if repetition % 2 else reversed(queries)):
                    result = phase(engine, sql, golden, readers, args.requests)
                    phases.append(dict(design=design, readers=readers, repetition=repetition, **result))
                    print(engine, readers, design, 'rep', repetition, 'p95 ms', result['p95_ms'], flush=True)
        return {
            'version': version,
            'image_digests': json.loads(docker('image', 'inspect', '--format', '{{json .RepoDigests}}', DOCKER_IMAGES[engine])),
            'disk_after': disk_space(container),
            'corpus': corpus,
            'reference_rows': len(golden),
            'reference_sha256': hashlib.sha256(json.dumps(golden, separators=(',', ':')).encode()).hexdigest(),
            'history_plan': plan,
            'query_sql': {design: sql.strip() for design, sql in queries},
            'stored_bytes_by_table': dict(sizes),
            'phases': phases,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--rows', type=int, default=EXPECTED_ROWS)
    parser.add_argument('--requests', type=int, default=30, help='Measured requests per reader and repetition')
    parser.add_argument('--repetitions', type=int, default=3)
    parser.add_argument('--hourly-only', action='store_true',
                        help='Measure a full history count per courier and hour, using temporary memory-backed storage')
    args = parser.parse_args()
    if not 1 <= args.rows <= EXPECTED_ROWS or min(args.repetitions, args.requests) < 1:
        parser.error('Invalid row, request or repetition count')
    if args.hourly_only and args.rows > 1_000_000:
        parser.error('The memory-backed hourly lab supports up to 1,000,000 rows. Pass --rows 1000000.')
    report = {
        'run_id': RUN_ID, 'archive_member': MEMBER, 'source_fields': FIELDS,
        'scope': ('Full history count grouped by UTC hour and courier'
                  if args.hourly_only else 'Latest latitude and longitude for each courier, with timestamp and event ID'),
        'storage': 'memory-backed tmpfs' if args.hourly_only else 'Docker data volume',
        'selection': 'First requested rows in archive order, all from one Madrid simulation run',
        'resource_budget_per_engine': {'cpus': 2, 'memory_MiB': 1024, 'swap_MiB': 0},
        'docker_vm': docker('info', '--format', '{{.Architecture}} / {{.NCPU}} CPUs / {{.MemTotal}} bytes RAM'),
        'source_rows_requested': args.rows,
        'requests_per_reader': args.requests, 'repetitions': args.repetitions,
        'postgresql_client_version': psycopg.__version__,
        'cache': 'Warm runs; one correctness warmup per reader plus setup validations; no ClickHouse result cache.',
        'timing': 'Local database client, including transfer and decoding, excluding verification.',
        'started_at': datetime.now(timezone.utc).isoformat(),
        'status': 'incomplete', 'engines': {},
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    try:
        for engine in ('clickhouse', 'postgresql'):
            report['engines'][engine] = benchmark(engine, args)
        ch = report['engines']['clickhouse']
        pg = report['engines']['postgresql']
        if ch['corpus']['sha256'] != pg['corpus']['sha256'] or ch['reference_sha256'] != pg['reference_sha256']:
            raise RuntimeError('Input or output fingerprints differ between engines')
        report['status'] = 'complete'
    except Exception as error:
        report['failure'] = str(error)
        raise
    finally:
        report['finished_at'] = datetime.now(timezone.utc).isoformat()
        args.output.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
