"""Kafka carries committed Atlas batches. LMDB indexes IDs for synchronous HTTP retries."""
import fcntl
import hashlib
import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import lmdb
from confluent_kafka import Consumer, KafkaError, KafkaException, Producer, TopicCollection, TopicPartition
from confluent_kafka.admin import AdminClient, NewTopic

from atlas.store import Conflict, Full, Unavailable

TOPIC = 'atlas.events.v1'
MAX_BYTES = 16 * 1024 * 1024
_CANONICAL_JSON = json.JSONEncoder(sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def encode(obj):
    return _CANONICAL_JSON.encode(obj).encode()


def receipt(event, canonical=None):
    if canonical is None:
        canonical = encode(event)
    return b'id/' + UUID(event['event_id']).bytes, hashlib.sha256(canonical).digest()


def number(tx, key):
    return int(tx.get(key) or 0)


def increment(tx, key, amount=1):
    tx.put(key, str(number(tx, key) + amount).encode())


def check(message):
    if message.error():
        raise KafkaException(message.error())
    return message


class KafkaStore:
    def __init__(self, directory, brokers, max_pending=200_000, *, topic=TOPIC):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        # The simulator, receipt index and single-partition writer share one owner.
        self.owner = (directory / 'atlas.lock').open('a')
        fcntl.flock(self.owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.db = lmdb.open(str(directory / 'receipts.lmdb'), map_size=32 * 1024**3)
        self.max_pending = max_pending
        self.writer = threading.Lock()
        self.brokers = brokers
        self.topic = topic
        group = 'atlas-clickhouse-v1' if topic == TOPIC else topic + '.clickhouse'
        self.transaction_id = 'atlas-api-v1' if topic == TOPIC else topic + '.api'
        self.admin = AdminClient({'bootstrap.servers': brokers})
        request = NewTopic(topic, num_partitions=1, replication_factor=1,
                         config={'retention.ms': '-1', 'retention.bytes': '-1'})
        try:
            self.admin.create_topics([request], request_timeout=15)[topic].result()
        except KafkaException as exc:
            if exc.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:
                raise
        deadline = time.monotonic() + 15
        while True:
            try:
                info = self.admin.describe_topics(TopicCollection([topic]), request_timeout=10)[topic].result()
                break
            except KafkaException as exc:
                # The broker can acknowledge topic creation before its metadata is visible.
                if exc.args[0].code() != KafkaError.UNKNOWN_TOPIC_OR_PART or time.monotonic() >= deadline:
                    raise
                time.sleep(.1)
        if [p.id for p in info.partitions] != [0]:
            raise RuntimeError('Atlas requires one ordered partition on ' + topic)
        identity = str(info.topic_id).encode()
        # One synchronous ClickHouse writer per topic. Reuse its identity after a
        # crash so an old in-flight query conflicts with a recovery read.
        self.sink_query_id = 'atlas-sink-' + identity.decode()
        with self.db.begin(write=True) as tx:
            if tx.get(b'topic_id', identity) != identity:
                raise RuntimeError('Restore the Kafka topic paired with this Atlas receipt volume')
            tx.put(b'topic_id', identity)
        self.consumer = self.reader(group)
        self.batch = []
        partition = TopicPartition(self.topic, 0)
        deadline = time.monotonic() + 30
        while True:
            try:
                committed = self.consumer.committed([partition], timeout=10)[0]
                if committed.error:
                    raise KafkaException(committed.error)
                break
            except KafkaException as exc:
                if time.monotonic() >= deadline or exc.args[0].code() not in {
                    KafkaError.NOT_COORDINATOR, KafkaError.COORDINATOR_LOAD_IN_PROGRESS,
                    KafkaError.COORDINATOR_NOT_AVAILABLE, KafkaError._TIMED_OUT,
                }:
                    raise
                time.sleep(.5)
        self.published_total = int(committed.metadata or 0)
        self.consumer.assign([TopicPartition(self.topic, 0, max(0, committed.offset))])
        self.producer = None
        self.restore()
        # Any record committed before this start could already be in the sink.
        # The receipt index is rebuilt from read_committed Kafka on recovery,
        # including after a crash between broker commit and LMDB checkpoint.
        with self.db.begin() as tx:
            self.reconcile_through = number(tx, b'stream_accepted')
        from atlas.migrate_outbox import import_legacy
        import_legacy(self, directory / 'outbox.sqlite')

    def check_broker(self):
        try:
            info = self.admin.list_topics(self.topic, timeout=2).topics[self.topic]
            if info.error:
                raise KafkaException(info.error)
        except KafkaException as exc:
            raise Unavailable('Kafka is unavailable.') from exc

    def reader(self, group):
        return Consumer({'bootstrap.servers': self.brokers, 'group.id': group,
                         'enable.auto.commit': False, 'enable.auto.offset.store': False,
                         'auto.offset.reset': 'error', 'isolation.level': 'read_committed',
                         'enable.partition.eof': True, 'fetch.message.max.bytes': MAX_BYTES,
                         'fetch.wait.max.ms': 50})

    def restore(self):
        """Fence the previous writer and index any committed but unacknowledged requests."""
        producer = Producer({'bootstrap.servers': self.brokers, 'transactional.id': self.transaction_id,
                             'acks': 'all', 'compression.type': 'lz4', 'linger.ms': 0,
                             'message.max.bytes': MAX_BYTES, 'transaction.timeout.ms': 30000})
        producer.init_transactions(30)
        reader = self.reader('atlas-receipt-recovery')
        try:
            with self.db.begin() as tx:
                offset = number(tx, b'offset')
            low, end = reader.get_watermark_offsets(TopicPartition(self.topic, 0), timeout=10)
            if not low <= offset <= end:
                raise RuntimeError('Kafka log and receipt volume have incompatible offsets')
            reader.assign([TopicPartition(self.topic, 0, offset)])
            deadline = time.monotonic() + 30
            while offset < end:
                msg = reader.poll(1)
                if msg is None:
                    if time.monotonic() > deadline:
                        raise Unavailable('Kafka receipt recovery timed out')
                    continue
                if msg.error() and msg.error().code() == KafkaError._PARTITION_EOF:
                    offset = msg.offset()
                else:
                    check(msg)
                    offset = msg.offset() + 1
                    with self.db.begin(write=True) as tx:
                        lines = msg.value().splitlines()
                        if number(tx, b'stream_accepted') + len(lines) != int(msg.key()):
                            raise RuntimeError('Kafka batch sequence differs from the receipt index')
                        for line in lines:
                            event = json.loads(line)
                            del event['ingested_at']
                            tx.put(*receipt(event))
                        tx.put(b'stream_accepted', msg.key())
                        tx.put(b'offset', str(offset).encode())
                deadline = time.monotonic() + 30
            with self.db.begin(write=True) as tx:
                tx.put(b'offset', str(end).encode())
        finally:
            reader.close()
        self.producer = producer

    def accept(self, events):
        # Canonical hashes exclude the server receipt timestamp, including on legacy replay.
        return self.submit([(event, None) for event in events])

    def submit(self, items, previously_accepted=False):
        prepared = []
        for event, at in items:
            canonical = encode(event)
            prepared.append((canonical, at, *receipt(event, canonical)))
        with self.writer:
            try:
                if self.producer is None:
                    self.restore()
                return self.send_batch(prepared, previously_accepted)
            except (KafkaException, BufferError) as exc:
                # A commit timeout is ambiguous. Fence and replay before the next admission.
                self.producer = None
                raise Unavailable('Kafka unavailable. Retry the same IDs.') from exc

    def send_batch(self, prepared, previously_accepted):
        new = {}
        payload = []
        now = encode(datetime.now(timezone.utc).isoformat(timespec='milliseconds'))
        with self.db.begin() as tx:
            accepted = number(tx, b'stream_accepted')
            for canonical, at, key, digest in prepared:
                prior = new.get(key) or tx.get(key)
                if prior is not None:
                    if prior != digest:
                        raise Conflict('The same event_id has different content. Batch rejected.')
                    continue
                new[key] = digest
                # The receipt stays byte-compatible with existing checkpoints.
                # Append only the server field to the encoded JSON object.
                payload.append(canonical[:-1] + b',"ingested_at":' + (encode(at) if at else now) + b'}')
        total = accepted + len(new)
        if new and not previously_accepted and total - self.published_total > self.max_pending:
            raise Full('Queue full. Retry the same batch later.')
        if new:
            data = b'\n'.join(payload)
            if len(data) >= MAX_BYTES - 1024:
                raise ValueError('Normalized Kafka batch is too large.')
            # One atomic record per accepted batch, including mixed-stream checkouts.
            delivered = []
            self.producer.begin_transaction()
            self.producer.produce(self.topic, partition=0, key=str(total), value=data,
                                  on_delivery=lambda err, msg: delivered.append((err, msg.offset())))
            try:
                self.producer.commit_transaction(15)
            except KafkaException as exc:
                if not exc.args[0].retriable():
                    raise
                # Resume the same commit once. A second failure goes through
                # submit()'s fence-and-recover path for uncertain receipts.
                self.producer.commit_transaction(15)
            if not delivered or delivered[0][0] is not None:
                self.producer = None
                raise Unavailable('Kafka delivery is uncertain. Retry the same IDs.')
        duplicates = len(prepared) - len(new)
        try:
            with self.db.begin(write=True) as tx:
                if new:
                    tx.cursor().putmulti(list(new.items()))
                    tx.put(b'stream_accepted', str(total).encode())
                    tx.put(b'offset', str(delivered[0][1] + 1).encode())
                if not previously_accepted:
                    increment(tx, b'stat/duplicates', duplicates)
                    increment(tx, b'stat/requests')
        except lmdb.Error as exc:
            self.producer = None
            raise Unavailable('Could not checkpoint Kafka receipts. Retry the same IDs.') from exc
        return {'received': len(prepared), 'accepted': len(new), 'duplicates': duplicates,
                'state': 'queued' if new else 'already_accepted'}

    def pending(self, limit):
        # Hold the messages through both the insert and the offset commit.
        if not self.batch:
            rows = 0
            while rows < limit:
                msg = self.consumer.poll(0 if self.batch else 0.25)
                if msg is None or (msg.error() and msg.error().code() == KafkaError._PARTITION_EOF):
                    break
                check(msg)
                self.batch.append(msg)
                rows += msg.value().count(b'\n') + 1
        return [(msg.offset(), line) for msg in self.batch for line in msg.value().splitlines()]

    def publication_options(self):
        # Mark the attempt *before* any network I/O. If the response is lost,
        # even a new Publisher on this store must reconcile the same records.
        # Use cumulative event counts, not offsets (transactions leave gaps).
        reconcile = self.published_total < self.reconcile_through
        self.reconcile_through = max(self.reconcile_through, int(self.batch[-1].key()))
        return dict(reconcile=reconcile, query_id=self.sink_query_id)

    def published(self, seqs):
        msg = self.batch[-1]
        if seqs[-1] != msg.offset():
            raise ValueError('Kafka acknowledgement does not match the pending batch')
        checkpoint = TopicPartition(self.topic, 0, msg.offset() + 1, msg.key().decode())
        result = self.consumer.commit(offsets=[checkpoint], asynchronous=False)
        if result[0].error:
            raise KafkaException(result[0].error)
        self.published_total = int(msg.key())
        self.batch.clear()

    def status(self):
        with self.db.begin() as tx:
            accepted = number(tx, b'stream_accepted')
            legacy = number(tx, b'legacy_published')
            stats = {}
            cursor = tx.cursor()
            if cursor.set_range(b'stat/'):
                for key, value in cursor:
                    if not key.startswith(b'stat/'):
                        break
                    stats[key[5:].decode()] = int(value)
        published = min(accepted, self.published_total)
        return dict(stats, transport='kafka', topic=self.topic, accepted=legacy + accepted,
                    published=legacy + published, pending=accepted - published, max_pending=self.max_pending)

    def count(self, name, n=1):
        with self.db.begin(write=True) as tx:
            increment(tx, b'stat/' + name.encode(), n)

    def metadata(self, name, value=None):
        with self.db.begin(write=value is not None) as tx:
            key = b'meta/' + name.encode()
            if value is not None:
                tx.put(key, encode(value))
            raw = tx.get(key)
            return json.loads(raw) if raw else None

    def close(self):
        self.consumer.close()
        self.db.close()
        self.owner.close()
