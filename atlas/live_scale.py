"""One bounded classroom run. No background simulation outside an explicit start."""
from datetime import datetime, timezone, timedelta
from uuid import uuid4
from urllib.request import urlopen, Request
import json, math, os, shutil, threading, time, traceback
from confluent_kafka import Producer, Consumer, KafkaError, KafkaException, TopicPartition
from confluent_kafka.admin import AdminClient, NewTopic

BATCH = 5000
SOURCES = {'orders':'order_events','clicks':'app_events','gps':'courier_positions'}
TOPIC = 'atlas.classroom.direct.v1'
STATUS = ['created','preparing','picked_up','en_route','delivered']
ACTIONS = ['search','restaurant_opened','product_opened','cart_added','order_submitted']
CLOCK = time.monotonic
ROWS = " UNION ALL ".join(
    "SELECT event_id,'"+kind+"' AS kind FROM delivery_atlas."+table+
    " WHERE simulation_run_id={run:UUID}" for kind,table in SOURCES.items())
COUNT = "SELECT count() AS n, countIf(kind='orders') AS orders, countIf(kind='clicks') AS clicks, countIf(kind='gps') AS gps"
# The receipt and the ClickHouse measurement are intentionally independent.
SAMPLE = """SELECT toString(courier_id) AS id, latitude AS lat, longitude AS lon
 FROM delivery_atlas.courier_latest WHERE simulation_run_id={run:UUID}
 ORDER BY courier_id LIMIT 36"""
def pack(o):
    return json.dumps(o,separators=(',',':')).encode()
def iso(t):
    return t.isoformat(timespec='milliseconds')

# Waypoints in the bundled 1056 x 680 Madrid map, sampled along the street
# corridors. Synthetic positions, never downloaded or live user locations.
ROADS=[
 [(10,94),(49,92),(198,96),(283,98),(357,118),(426,98),(484,114),(559,89),(612,91),(652,69),(698,88),(765,121),(839,164),(919,215),(1014,282)],
 [(204,14),(196,93),(186,225),(185,288),(198,329),(229,410),(288,518),(341,548),(503,584),(663,621),(718,629),(804,601),(930,550),(1040,513)],
 [(249,660),(281,536),(307,488),(342,424),(376,356),(414,301),(453,249),(479,182),(488,122),(449,105),(393,75),(334,61),(262,29)],
 [(44,99),(11,213),(72,391),(164,463),(270,523),(328,546),(526,592),(679,624),(727,626),(843,587),(953,547)],
 [(187,287),(296,249),(345,230),(401,191),(443,170),(466,130),(484,122),(578,167),(621,185),(701,182),(783,188),(859,189),(909,212),(1014,288)],
 [(99,648),(279,533),(227,418),(349,420),(397,405),(470,390),(492,387),(493,270),(489,245),(591,210),(625,183),(616,136),(650,75),(696,49)],
 [(479,114),(487,244),(493,268),(527,312),(578,390),(644,475),(690,563),(713,617),(755,554),(793,508),(777,453),(833,424),(945,317),(1008,362)],
 [(322,655),(315,553),(290,528),(228,415),(309,439),(347,415),(396,404),(431,395),(458,521),(497,514),(568,496),(665,453),(786,416),(829,423),(995,468)],
 [(63,524),(192,455),(282,533),(379,557),(414,528),(491,516),(493,388),(492,264),(450,254),(349,230),(296,246),(235,232),(187,225),(192,118)],
 [(265,36),(314,51),(394,76),(456,109),(535,149),(609,182),(650,260),(707,355),(752,424),(785,493),(830,577),(869,658)],
 [(999,469),(887,441),(795,418),(733,331),(694,270),(665,229),(741,213),(801,216),(846,213),(867,227),(881,267),(928,299),(1000,357)],
 [(670,649),(714,617),(785,498),(849,407),(922,332),(953,318),(879,263),(854,226),(850,189),(851,127),(887,56)]
]
def path(points):
    segments=[]
    length=0
    for (a,b),(x,y) in zip(points,points[1:]):
        length+=math.hypot(x-a,y-b)
        segments.append((length,a,b,x,y))
    return length,segments
ROUTES=[path(r) for r in ROADS]
def location(i,k):
    total,segments=ROUTES[i%len(ROUTES)]
    t=((.12+(i//12)*.317+(i%12)*.071)*total+k*(9+(i%5))*(-1 if i%2 else 1))%(2*total)
    at=min(t,2*total-t)
    prev=0
    for end,ax,ay,bx,by in segments:
        if at<=end:
            u=(at-prev)/(end-prev)
            x=ax+(bx-ax)*u
            y=ay+(by-ay)*u
            return round(40.4154075174-y*.01106112497/680,7),round(-3.71792793274+x*.02261638641/1056,7)
        prev=end

def batches(run,blocks):
    drivers=sorted(str(uuid4()) for _ in range(1000))
    # Compressed scenario time, ending near now. Wall time is measured separately.
    epoch=datetime.now(timezone.utc)-timedelta(minutes=30*blocks)
    common=dict(schema_version=1,simulation_run_id=run,source='atlas-class-live',source_kind='synthetic',city_id='madrid')
    for b in range(blocks):
        start=epoch+timedelta(minutes=30*b)
        orders=[str(uuid4()) for _ in drivers]
        shops=['madrid-demo-'+str(i%24) for i in range(len(drivers))]
        sessions=[str(uuid4()) for _ in drivers]
        at=iso(datetime.now(timezone.utc))
        stamps=[iso(start-timedelta(seconds=n)) for n in (60,45,30,15,5)]
        yield 'clicks', b'\n'.join(pack(dict(common, event_id=str(uuid4()),event_time=stamps[j],ingested_at=at,
            order_id=orders[i],session_id=sessions[i],restaurant_id=shops[i],product_id=shops[i]+'-1',
            section=('search','restaurants','menu','cart','checkout')[j],event_type=action))
            for i in range(1000) for j,action in enumerate(ACTIONS))
        stamps=[iso(start+timedelta(minutes=m)) for m in (0,3,10,12,30,35)]
        states=[]
        for i,courier in enumerate(drivers):
            a,c=location(i,15*b),location(i,15*(b+1))
            base=dict(common,order_id=orders[i],courier_id=courier,restaurant_id=shops[i],currency='EUR',
                amount_minor=1100+i,pickup_lat=a[0],pickup_lon=a[1],dropoff_lat=c[0],dropoff_lon=c[1],
                order_created_at=stamps[0],promised_delivery_at=stamps[-1])
            states.extend(dict(base,event_id=str(uuid4()),status=s,event_time=stamps[j]) for j,s in enumerate(STATUS))
        yield 'orders', pack({'kind':'order_events','events':states})
        for part in range(3):
            gps=[]
            at=iso(datetime.now(timezone.utc))
            for j in range(5*part+1,5*part+6):
                stamp=iso(start+timedelta(seconds=600+80*j))
                for i,courier in enumerate(drivers):
                    lat,lon=location(i,15*b+j)
                    gps.append(pack(dict(common,event_id=str(uuid4()),order_id=orders[i],courier_id=courier,
                        latitude=lat,longitude=lon,event_time=stamp,ingested_at=at,speed_kmh=9.,accuracy_m=5.)))
            yield 'gps',b'\n'.join(gps)

class LiveScale:
    def __init__(self,ch,store):
        self.ch=ch
        self.store=store
        self.lock=threading.RLock()
        self.thread=None
        self.state={'phase':'idle'}
        self.cancel=threading.Event()
    def view(self):
        with self.lock:
            self.last_seen=CLOCK()
            return dict(self.state)
    def put(self,**changes):
        with self.lock:
            self.state.update(changes)
    def command(self,payload):
        with self.lock:
            if payload in ({'action':'start','target':50000},{'action':'start','target':200000}):
                target=int(payload['target'])
                if self.thread and self.thread.is_alive():
                    return 409,{'error':'A live run is already active. Follow the existing run.'}
                if shutil.disk_usage('/state').free < 2*1024**3:
                    return 409,{'error':'Not enough free disk space for a live run. Use the measured results.'}
                if self.store.status().get('transport')!='kafka':
                    return 503,{'error':'Kafka is unavailable.'}
                self.cancel.clear()
                self.start=self.last_seen=CLOCK()
                run=str(uuid4())
                self.state=dict(run=run,phase='starting',target=target,ack=0,n=0,orders=0,clicks=0,gps=0,
                    batches=0,drivers=[],elapsed=0,ids=None,duplicates=None,api=0,direct=0)
                self.thread=threading.Thread(target=self.worker,args=(run,target),daemon=True)
                self.thread.start()
                return 202,self.view()
            if payload=={'action':'stop','run':self.state.get('run')} and self.state.get('run'):
                self.cancel.set()
                return 200,self.view()
            return 400,{'error':'Unknown action or run.'}
    def read(self,run,audit=False):
        result=self.ch.query(COUNT+(',uniqExact(event_id) AS ids' if audit else '')+' FROM ('+ROWS+')',{'param_run':run})[0]
        data={k:int(v) for k,v in result.items()}
        if data['gps'] and data['gps']!=self.state['gps']:
            data['drivers']=self.ch.query(SAMPLE,{'param_run':run})
        if audit:
            data['duplicates']=data['n']-data['ids']
        elapsed=round(CLOCK()-self.start,3)
        self.put(**data,elapsed=elapsed)
        return data
    def worker(self,run,target):
        blocks=target//25000
        broker=self.store.brokers
        consumer=None
        try:
            admin=AdminClient({'bootstrap.servers':broker})
            try:
                definition=NewTopic(TOPIC,num_partitions=1,replication_factor=1,config={
                    'retention.ms':'3600000','retention.bytes':'134217728','segment.bytes':'16777216'})
                admin.create_topics([definition],request_timeout=8)[TOPIC].result()
            except KafkaException as e:
                if e.args[0].code()!=KafkaError.TOPIC_ALREADY_EXISTS:raise
            producer=Producer({'bootstrap.servers':broker,'acks':'all','enable.idempotence':True,
                'compression.type':'lz4','message.max.bytes':5242880,'message.timeout.ms':8000})
            consumer=Consumer({'bootstrap.servers':broker,'group.id':'atlas.classroom.scale.reader',
                'enable.auto.commit':False,'auto.offset.reset':'error','fetch.wait.max.ms':25,
                'isolation.level':'read_committed','fetch.message.max.bytes':5242880})
            self.put(phase='running')
            api=direct=0
            next_at=CLOCK()
            first=True
            for kind,body in batches(run,blocks):
                if self.cancel.wait(max(0,next_at-CLOCK())) or CLOCK()-self.last_seen>12 or CLOCK()-self.start>150:
                    self.cancel.set()
                    break
                next_at=CLOCK()+.36
                if kind=='orders':
                    url='http://127.0.0.1:'+os.getenv('PORT','8001')+'/api/operations'
                    req=Request(url,data=body,headers={'Content-Type':'application/json'})
                    with urlopen(req, timeout=12) as res:
                        receipt=json.load(res)
                        if res.status!=202 or receipt['accepted']!=BATCH or receipt['duplicates']!=0:
                            raise ValueError('Unexpected order receipt')
                    api+=BATCH
                else:
                    if body.count(b'\n')+1!=BATCH:raise ValueError('Incomplete direct batch')
                    ack=[]
                    producer.produce(TOPIC,key=run.encode(),value=body,partition=0,
                        on_delivery=lambda err,msg:ack.append((err,msg.offset())))
                    if producer.flush(9) or len(ack)!=1 or ack[0][0]:
                        raise RuntimeError('No Kafka acknowledgement')
                    direct+=BATCH
                self.put(api=api,direct=direct,ack=api+direct,batches=(api+direct)//BATCH)
                if kind!='orders':
                    # Start at this run's first broker-confirmed offset. Never consume a prior rehearsal.
                    if first:
                        consumer.assign([TopicPartition(TOPIC,0,ack[0][1])])
                        first=False
                    msg=consumer.poll(7)
                    if msg is None or msg.error() or msg.offset()!=ack[0][1] or msg.key()!=run.encode() or msg.value()!=body:
                        raise ValueError('Unexpected direct batch')
                    self.ch.execute('INSERT INTO delivery_atlas.'+SOURCES[kind]+' FORMAT JSONEachRow\n'+msg.value().decode())
                    consumer.commit(message=msg,asynchronous=True)
                data=self.read(run)
                if data['n']>api+direct:raise ValueError('Extra rows')
            self.put(phase='checking')
            deadline=CLOCK()+8
            while self.read(run)['n']<api+direct and CLOCK()<deadline: time.sleep(.15)
            if not self.cancel.is_set() and self.state['n']==target:
                self.put(visible_s=round(CLOCK()-self.start,3))
            counts=self.read(run,True)
            if self.cancel.is_set():
                self.put(phase='stopped')
                return
            if (api,direct,counts['orders'],counts['clicks'],counts['gps'],counts['n'],counts['ids'])!=(
                target//5,target*4//5,target//5,target//5,target*3//5,target,target):
                raise ValueError('Audit mismatch')
            business=self.ch.query("""SELECT uniqExact(order_id) AS orders,uniqExactIf(order_id,status='delivered') AS delivered,
                uniqExact(courier_id) AS fleet FROM delivery_atlas.order_events WHERE simulation_run_id={run:UUID}""",{'param_run':run})[0]
            if tuple(int(business[k]) for k in ('orders','delivered','fleet'))!=(1000*blocks,1000*blocks,1000):
                raise ValueError('Delivery check failed')
            self.put(phase='verified',elapsed=round(CLOCK()-self.start,3),delivered=1000*blocks,fleet=1000)
        except Exception:
            traceback.print_exc()
            self.put(phase='failed',error='The stream or the audit did not finish. Use the measured results.')
        finally:
            if consumer:consumer.close()
