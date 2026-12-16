"""Single API process with a durable queue and one batch publisher."""
import json
import os
import signal
import threading
import time
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from atlas.classroom import Classroom
from atlas.gps_demo import GPSDemo
from atlas.clickhouse import ClickHouse
from atlas.contract import validate_batch, KINDS, ACTIONS
from atlas.store import Conflict, Full, Unavailable
from atlas.operations import validate_operations
from atlas.simulation import Simulator
from atlas.catalog import demo_catalog, seed_demo_catalog
from atlas.analytics import Analytics, ROUTES as ANALYTICS_ROUTES, validate_filters
from atlas.order_benchmark import order_batch
from uuid import UUID

MAX_BATCH = 5000
MAX_BODY = 5 * 1024 * 1024
MAX_EVENT_BATCH = 25_000
MAX_EVENT_BODY = 12 * 1024 * 1024
ROOT = Path(__file__).resolve().parents[1]

class OperationsReader:
    """Share one recent analytical snapshot between concurrent viewers."""
    def __init__(self, ch, ttl=1.5):
        self.ch = ch
        self.ttl = ttl
        self.lock = threading.Lock()
        self.cache = {}

    def get(self, run, *, checkpoint=None):
        # Keep the lock through the read: waiting viewers reuse its completed
        # snapshot instead of starting another group of ClickHouse queries.
        with self.lock:
            cached = self.cache.get(run)
            if cached and cached[2] == checkpoint and time.monotonic() - cached[0] < self.ttl:
                return cached[1]
            body = self.ch.operations(run)
            self.cache[run] = (time.monotonic(), body, checkpoint)
            while len(self.cache) > 8:
                del self.cache[next(iter(self.cache))]
            return body

class AnalyticsReader:
    """Bounded shared snapshots so classroom viewers do not multiply scans."""
    def __init__(self, ch):
        self.ch = ch
        self.cache = {}
        self.locks = {endpoint: threading.Lock() for endpoint in ANALYTICS_ROUTES}
        self.cache_lock = threading.Lock()

    def get(self, endpoint, filters):
        key = (endpoint, tuple(sorted(filters.items())))
        ttl = 5 if endpoint == 'journey' else 10 if endpoint == 'performance' else 60
        with self.locks[endpoint]:
            with self.cache_lock:
                cached = self.cache.get(key)
            if cached and time.monotonic() - cached[0] < ttl:
                return cached[1]
            reader = Analytics(self.ch)
            body = getattr(reader, endpoint)(**filters)
            with self.cache_lock:
                self.cache[key] = (time.monotonic(), body)
                while len(self.cache) > 32:
                    del self.cache[next(iter(self.cache))]
            return body

class Publisher:
    def __init__(self, store, ch, batch_size=MAX_BATCH):
        self.store, self.ch = store, ch
        self.batch_size = batch_size
        self.stop = threading.Event()
        self.error = None
        self.phase='idle'
        self.phase_started=time.monotonic()
        self.last_publish_seconds=None
        self.last_batch=0
        self.awaiting_commit = None
        self.thread = threading.Thread(target=self.run, daemon=True)

    def once(self):
        if self.awaiting_commit is None:
            self.phase,self.phase_started='reading_queue',time.monotonic()
            rows = self.store.pending(self.batch_size)
            if not rows:
                self.phase='idle'
                return False
            self.phase,self.phase_started='clickhouse_insert',time.monotonic()
            self.insert_started = self.phase_started
            self.last_batch=len(rows)
            options = self.store.publication_options() if hasattr(self.store, 'publication_options') else {}
            self.ch.publish([payload for _, payload in rows], **options)
            # Only the checkpoint needs retrying after a confirmed write.
            self.awaiting_commit = [seq for seq, _ in rows]
        self.phase,self.phase_started='marking_published',time.monotonic()
        self.store.published(self.awaiting_commit)
        self.awaiting_commit = None
        self.last_publish_seconds=round(time.monotonic()-self.insert_started,3)
        self.phase='idle'
        self.error = None
        return True

    def run(self):
        while not self.stop.is_set():
            try:
                worked = self.once()
                if not worked:
                    self.stop.wait(0.02)
            except Exception as error:
                self.error = str(error)[:300]
                self.phase='retry_wait'
                self.store.count('publication_errors')
                self.stop.wait(2)

def make_handler(store, ch, publisher, simulator, event_batch_size=MAX_BATCH):
    classroom = Classroom(store, simulator, ch)
    gps_demo = GPSDemo(store, ch)
    local_port = os.getenv('ATLAS_PRESENTATION_PORT')
    local_host = f'127.0.0.1:{local_port}' if local_port in ('18416', '18418') else None
    live_scale = None
    if local_host:
        from atlas.live_scale import LiveScale
        live_scale = LiveScale(ch, store)
    operations_reader = OperationsReader(ch)
    analytics_reader = AnalyticsReader(ch)
    benchmark_enabled = os.environ.get('ATLAS_ENABLE_ORDER_BENCHMARK') == '1'
    event_body_size = MAX_EVENT_BODY if event_batch_size > MAX_BATCH else MAX_BODY
    class Handler(BaseHTTPRequestHandler):
        def send_json(self, data, status=200):
            raw = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(raw)))
            self.send_header('Cache-Control', 'no-store')
            if status == 503:
                self.send_header('Retry-After', '2')
            try:
                self.end_headers()
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError):
                pass  # A disconnected viewer must not trigger another response.

        def do_POST(self):
            route=urlparse(self.path).path
            if live_scale and self.path == '/api/live-scale':
                if (self.headers.get('Host') != local_host
                        or self.headers.get('Origin') != 'http://' + local_host
                        or self.headers.get('X-Atlas-Host')!='present'
                        or self.headers.get_content_type()!='application/json'):
                    return self.send_json({'error':'Use the local demo.'},403)
                self.connection.settimeout(4)
                try:
                    size=int(self.headers.get('Content-Length',0))
                    if not 0<size<=180:raise ValueError
                    code,result=live_scale.command(json.loads(self.rfile.read(size)))
                    return self.send_json(result,code)
                except (TypeError,ValueError,OSError):
                    return self.send_json({'error':'Invalid request.'},400)
            benchmark = benchmark_enabled and route == '/api/benchmark-orders'
            gps = route in {'/api/gps-host', '/api/gps-demo'}
            if not benchmark and not gps and route not in {'/api/events','/api/operations','/api/simulation/start','/api/simulation/stop','/api/checkout','/api/classroom-order','/api/classroom-open','/api/classroom-close'}:
                return self.send_json({'error':'Unknown route'}, 404)
            self.connection.settimeout(15)
            try:
                size = int(self.headers.get('Content-Length', '0'))
                body_limit = event_body_size if route == '/api/events' else MAX_BODY
                if gps:
                    body_limit = 256
                    if not 0 < size <= body_limit:
                        return self.send_json({'error': 'Expected a presenter request of up to 256 bytes.'}, 413)
                    if self.headers.get_content_type() != 'application/json' or self.path != route:
                        return self.send_json({'error': 'Invalid presenter request.'}, 400)
                    if route == '/api/gps-host' and self.headers.get('X-Atlas-Host') != 'present':
                        return self.send_json({'error': 'Use the host dashboard.'}, 403)
                if not 0 < size <= body_limit:
                    return self.send_json({'error':f'Body required, maximum {body_limit // 2**20} MiB'}, 413)
                raw = self.rfile.read(size)
                if len(raw) != size:
                    raise ValueError('Incomplete body')
                data = json.loads(raw)
                if gps:
                    try:
                        if route == '/api/gps-host':
                            if not isinstance(data, dict) or set(data) != {'action'}:
                                return self.send_json({'error': 'Invalid host action.'}, 400)
                            code, result = gps_demo.manage(data['action'])
                        else:
                            if isinstance(data, dict) and data.get('action') in ('fleet_tick', 'fleet_view'):
                                if (not local_host or self.headers.get('Host') != local_host
                                        or self.headers.get('Origin') != 'http://' + local_host):
                                    return self.send_json({'error': 'Use the local demo.'}, 403)
                            code, result = gps_demo.command(data)
                        return self.send_json(result, code)
                    except (OSError, Unavailable, Full):
                        return self.send_json({'error': 'Check the Atlas host and retry the same step.'}, 503)
                if benchmark:
                    result = store.accept(order_batch(data, demo_catalog(ch)))
                    return self.send_json(result, 202 if result['accepted'] else 200)
                if route.startswith('/api/classroom-'):
                    try:
                        if route == '/api/classroom-order':
                            return self.send_json(classroom.submit(data), 202)
                        if data != {}:
                            raise ValueError('Send an empty object.')
                        return self.send_json(classroom.manage(route.rsplit('-', 1)[1]))
                    except LookupError as error:
                        return self.send_json({'error':str(error)},409)
                if route=='/api/simulation/start':
                    if not isinstance(data,dict) or set(data)-{'fleet','interval','seed','mode','customers','agent_mode'}:
                        raise ValueError('Unknown simulation configuration.')
                    return self.send_json(simulator.start(**data,ch=ch),202)
                if route=='/api/simulation/stop':
                    if data!={}:raise ValueError('Send {} to stop.')
                    return self.send_json(simulator.stop())
                if route=='/api/checkout':
                    # Miniapp checkout: 202 queued, 200 retry of an accepted order,
                    # 409 when no customers run can deliver it (nothing is created).
                    try:
                        result=simulator.checkout(data)
                    except LookupError as error:
                        return self.send_json({'error':str(error)+' Click "Start customers and delivery" on the dashboard (Local AI or Local test policy) and place the order again.',
                            'code':'no_customer_run'},409)
                    return self.send_json(result,202 if result['state']=='queued' else 200)
                if route=='/api/operations':
                    if not isinstance(data,dict) or set(data)!={'kind','events'} or not isinstance(data['events'],list) or not 1<=len(data['events'])<=MAX_BATCH:
                        raise ValueError('Send {kind,events} with 1 to 5000 events.')
                    events=validate_operations(data['kind'], data['events'])
                    result=store.accept(events)
                    return self.send_json(result,202 if result['accepted'] else 200)
                if not isinstance(data, dict) or set(data) != {'events'} or not isinstance(data['events'], list) or not 1 <= len(data['events']) <= event_batch_size:
                    raise ValueError(f'Send {{events: [...]}} with 1 to {event_batch_size} events.')
                events = validate_batch(data['events'])
                result = store.accept(events)
                self.send_json(result, 202 if result['accepted'] else 200)
            except Conflict as error:
                store.count('conflicts')
                self.send_json({'error':str(error)}, 409)
            except Unavailable as error:
                self.send_json({'error':str(error)}, 503)
            except Full as error:
                store.count('backpressure')
                self.send_json({'error':str(error)}, 503)
            except (ValueError, TypeError, OSError) as error:
                store.count('rejected_requests')
                self.send_json({'error':str(error)}, 400)

        def do_GET(self):
            parsed = urlparse(self.path)
            try:
                if parsed.path == '/api/classroom':
                    q=parse_qs(parsed.query,keep_blank_values=True,max_num_fields=2)
                    if not q:
                        return self.send_json(classroom.current())
                    if set(q)!={'room_id'} or len(q['room_id'])!=1:
                        raise ValueError('Send room_id once.')
                    try:
                        return self.send_json(classroom.snapshot(q['room_id'][0]))
                    except LookupError as error:
                        return self.send_json({'error':str(error)},404)
                if live_scale and self.path == '/api/live-scale':
                    return self.send_json(live_scale.view())
                if parsed.path == '/health':
                    store.check_broker()
                    ch.query('SELECT 1')
                    return self.send_json({'ok': True, 'publisher_error':publisher.error})
                if parsed.path == '/api/status':
                    return self.send_json(dict(store.status(), publisher_error=publisher.error,
                        publisher_phase=publisher.phase,publisher_phase_seconds=round(time.monotonic()-publisher.phase_started,3),
                        last_batch=publisher.last_batch,last_publish_seconds=publisher.last_publish_seconds,
                        max_event_batch=event_batch_size,max_event_body_bytes=event_body_size))
                if parsed.path=='/api/simulation':
                    return self.send_json(simulator.snapshot())
                endpoint = parsed.path.removeprefix('/api/')
                if parsed.path.startswith('/api/') and endpoint in ANALYTICS_ROUTES:
                    filters = validate_filters(endpoint, parse_qs(parsed.query, keep_blank_values=True, max_num_fields=8))
                    if endpoint == 'journey':
                        filters.setdefault('run_id', simulator.snapshot().get('run_id'))
                    return self.send_json(analytics_reader.get(endpoint, filters))
                if parsed.path=='/api/order':
                    filters=parse_qs(parsed.query,keep_blank_values=True)
                    if set(filters)!={'run_id','order_id'} or any(len(v)!=1 for v in filters.values()):
                        raise ValueError('Send run_id and order_id exactly once.')
                    run=str(UUID(filters['run_id'][0]));order=str(UUID(filters['order_id'][0]))
                    return self.send_json({'run_id':run,'order_id':order,'order':ch.order(run,order)})
                if parsed.path in {'/api/operations','/api/track'}:
                    filters=parse_qs(parsed.query,keep_blank_values=True)
                    allowed={'run_id'} if parsed.path=='/api/operations' else {'run_id','courier_id'}
                    if set(filters)-allowed or any(len(v)!=1 for v in filters.values()):
                        raise ValueError('Unknown or repeated filter.')
                    simulation = simulator.snapshot()
                    run = filters.get('run_id', [simulation.get('run_id')])[0]
                    if not run:
                        return self.send_json({'couriers':[],'orders':[],'metrics':{},'positions_by_5s':[],
                            'run_id':None,'source_kind':'synthetic','snapshot_at':None})
                    run=str(UUID(run))
                    if parsed.path=='/api/track':
                        courier=str(UUID(filters.get('courier_id',[''])[0]))
                        return self.send_json({'run_id':run,'courier_id':courier,'rows':ch.history(run,courier)})
                    # A paused trace changes once. Refresh on publication, never on a
                    # producer receipt. Keep the shared TTL for high-volume fleets.
                    checkpoint = None
                    if (run == simulation.get('run_id') and simulation.get('fleet') == 1
                            and simulation.get('running') is False):
                        checkpoint = getattr(store, 'published_total', None)
                    return self.send_json(operations_reader.get(run, checkpoint=checkpoint))
                if parsed.path=='/api/catalog':
                    if not ch.query('EXISTS TABLE delivery.glovo_products')[0]['result']:
                        return self.send_json({'rows':[],'meaning':'Glovo catalog not loaded on this computer. The simulation does not need it.'})
                    return self.send_json({'meaning':'Sample of the published Glovo catalog; no clicks or GPS.',
                        'rows':ch.query("SELECT source_row,city_code,store_name,product_name,collection_section "
                            "FROM delivery.glovo_products WHERE country_code='ES' AND city_code='MAD' "
                            "ORDER BY store_name,source_row LIMIT 40")})
                if parsed.path=='/api/datasets':
                    return self.send_json(ch.datasets())
                if parsed.path=='/api/demo-catalog':
                    return self.send_json({**demo_catalog(ch),
                        'meaning':'Fictional restaurants, coordinates and prices. Product names keep their provenance per field.'})
                if parsed.path=='/api/inventory':
                    # Metadata, not expensive repeated full counts of all historical tables.
                    return self.send_json({'rows':ch.query("SELECT database,name,engine,total_rows,"
                        "formatReadableSize(total_bytes) AS disk FROM system.tables WHERE database IN "
                        "('delivery','delivery_atlas') AND engine NOT IN ('MaterializedView','View') ORDER BY database,name"),
                        'meaning':'Physical rows estimated from the ClickHouse catalog; different sources.'})
                if parsed.path == '/api/summary':
                    multi = parse_qs(parsed.query, keep_blank_values=True)
                    if set(multi)-{'from','to','city_id','source_kind','event_type'} or any(len(v)!=1 for v in multi.values()):
                        raise ValueError('Unknown or repeated filter.')
                    filters = {k:v[0] for k,v in multi.items()}
                    if any(not 0<len(v)<=160 for v in filters.values()):
                        raise ValueError('Empty or too long filter.')
                    for k in ('from','to'):
                        if k in filters:
                            date.fromisoformat(filters[k])
                    if 'from' in filters and 'to' in filters and filters['from']>filters['to']:
                        raise ValueError('Reversed interval.')
                    if 'source_kind' in filters and filters['source_kind'] not in KINDS or 'event_type' in filters and filters['event_type'] not in ACTIONS:
                        raise ValueError('Invalid type or origin.')
                    return self.send_json(ch.summary(filters))
                if parsed.path == '/api/recent':
                    return self.send_json({'rows':ch.query('SELECT toString(event_id) AS event_id, '
                        'toString(session_id) AS session_id,toString(event_time) AS event_time, '
                        'toString(ingested_at) AS ingested_at,event_type,city_id,source,source_kind '
                        'FROM delivery_atlas.app_events FINAL ORDER BY ingested_at DESC LIMIT 30')})
                target = (ROOT/'web'/('atlas-dashboard.html' if parsed.path=='/' else parsed.path.lstrip('/'))).resolve()
                if not target.is_relative_to(ROOT/'web') or not target.is_file():
                    return self.send_json({'error':'Unknown route'}, 404)
                content = target.read_bytes()
                mime = {'.html':'text/html; charset=utf-8','.js':'text/javascript; charset=utf-8',
                        '.css':'text/css; charset=utf-8','.svg':'image/svg+xml','.png':'image/png'}.get(target.suffix, 'application/octet-stream')
                self.send_response(200)
                self.send_header('Content-Type', mime)
                self.send_header('Content-Length', str(len(content)))
                self.end_headers()
                self.wfile.write(content)
            except (ValueError, TypeError) as error:
                self.send_json({'error':str(error)}, 400)
            except Unavailable as error:
                self.send_json({'error':str(error)}, 503)
            except OSError:
                self.send_json({'error':'ClickHouse not available. The accepted queue is kept.'}, 503)

        def log_message(self, *_):
            pass
    return Handler

def main():
    event_batch_size = int(os.environ.get('ATLAS_EVENT_BATCH_SIZE', MAX_BATCH))
    if not MAX_BATCH <= event_batch_size <= MAX_EVENT_BATCH:
        raise ValueError(f'ATLAS_EVENT_BATCH_SIZE must be in {MAX_BATCH}..{MAX_EVENT_BATCH}')
    ch = ClickHouse()
    ch.init()
    seed_demo_catalog(ch)
    from atlas.kafka_store import KafkaStore, TOPIC
    store = KafkaStore(os.environ.get('ATLAS_STATE_DIR', ROOT/'data/atlas'),
                       os.environ.get('KAFKA_BOOTSTRAP_SERVERS', 'localhost:9092'),
                       int(os.environ.get('ATLAS_MAX_PENDING', '200000')),
                       topic=os.environ.get('ATLAS_KAFKA_TOPIC', TOPIC))
    publisher = Publisher(store, ch, batch_size=event_batch_size)
    simulator=Simulator(store)
    server = ThreadingHTTPServer((os.environ.get('HOST','127.0.0.1'), int(os.environ.get('PORT','8001'))), make_handler(store,ch,publisher,simulator,event_batch_size))
    server.daemon_threads = False
    publisher.thread.start()
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
    print('Delivery Atlas: API and publisher ready', flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        simulator.stop()
        publisher.stop.set()
        publisher.thread.join()
        store.close()

if __name__ == '__main__':
    main()
