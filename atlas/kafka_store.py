"""Kafka carries committed Atlas batches. LMDB indexes IDs for synchronous HTTP retries."""
import fcntl
import hashlib
import json
import threading
import time
from collections import deque
from concurrent.futures import Future
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import lmdb
from confluent_kafka import Consumer, KafkaError, KafkaException, Producer, TopicCollection, TopicPartition
from confluent_kafka.admin import AdminClient, NewTopic

from atlas.store import Conflict, Full, Unavailable

TOPIC = 'atlas.events.v1'
MAX_BYTES = 16 * 1024 * 1024
GROUP_SIZE = 4
GROUP_WAIT_SECONDS = .004
REPLAY_BATCH_SIZE = 4


@dataclass
class Admission:
    prepared: list
    previously_accepted: bool
    reply: Future
    queued_at: float


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()


def receipt(event):
    return b'id/' + UUID(event['event_id']).bytes, hashlib.sha256(encode(event)).digest()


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
        self.admissions = deque()
        self.admission_ready = threading.Condition()
        self.closing = False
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
        # The controller can confirm creation before broker metadata sees the topic.
        deadline = time.monotonic() + 5
        while True:
            try:
                info = self.admin.describe_topics(TopicCollection([topic]), request_timeout=10)[topic].result()
                break
            except KafkaException as exc:
                if exc.args[0].code() != KafkaError.UNKNOWN_TOPIC_OR_PART or time.monotonic() >= deadline:
                    raise
                time.sleep(.1)
        if [p.id for p in info.partitions] != [0]:
            raise RuntimeError('Atlas requires one ordered partition on ' + topic)
        identity = str(info.topic_id).encode()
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
        self.writer = threading.Thread(target=self.write_admissions, daemon=True)
        self.writer.start()
        from atlas.migrate_outbox import import_legacy
        try:
            import_legacy(self, directory / 'outbox.sqlite')
        except Exception:
            self.close()
            raise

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
            checkpoint = offset
            records = []
            buffered_bytes = 0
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
                    value = msg.value()
                    records.append((int(msg.key()), value))
                    buffered_bytes += len(value)
                    offset = msg.offset() + 1
                    if len(records) >= REPLAY_BATCH_SIZE or buffered_bytes >= MAX_BYTES:
                        self.restore_receipts(records, offset)
                        checkpoint = offset
                        records = []
                        buffered_bytes = 0
                deadline = time.monotonic() + 30
            if records or checkpoint != end:
                self.restore_receipts(records, end)
        finally:
            reader.close()
        self.producer = producer

    def restore_receipts(self, records, offset):
        # Advance the indexed offset only with the receipt IDs it covers.
        with self.db.begin(write=True) as tx:
            accepted = number(tx, b'stream_accepted')
            for total, value in records:
                lines = value.splitlines()
                accepted += len(lines)
                if accepted != total:
                    raise RuntimeError('Kafka batch sequence differs from the receipt index')
                for line in lines:
                    event = json.loads(line)
                    del event['ingested_at']
                    tx.put(*receipt(event))
            if records:
                tx.put(b'stream_accepted', str(accepted).encode())
            tx.put(b'offset', str(offset).encode())

    def accept(self, events):
        # Canonical hashes exclude the server receipt timestamp, including on legacy replay.
        return self.submit([(event, None) for event in events])

    def submit(self, items, previously_accepted=False):
        prepared = [(event, at, *receipt(event)) for event, at in items]
        reply = Future()
        with self.admission_ready:
            if self.closing:
                raise Unavailable('Atlas is shutting down. Retry the same IDs.')
            self.admissions.append(Admission(prepared, previously_accepted, reply, time.monotonic()))
            self.admission_ready.notify()
        return reply.result()

    def write_admissions(self):
        while True:
            with self.admission_ready:
                self.admission_ready.wait_for(lambda: self.admissions or self.closing)
                if not self.admissions:
                    return
                remaining = self.admissions[0].queued_at + GROUP_WAIT_SECONDS - time.monotonic()
                if remaining > 0:
                    self.admission_ready.wait_for(
                        lambda: len(self.admissions) >= GROUP_SIZE or self.closing, remaining)
                group = [self.admissions.popleft() for _ in range(min(GROUP_SIZE, len(self.admissions)))]
            try:
                if self.producer is None:
                    self.restore()
                outcomes = self.send_group(group)
            except (KafkaException, BufferError) as exc:
                # A commit timeout is ambiguous. Fence and replay before the next admission.
                self.producer = None
                for request in group:
                    error = Unavailable('Kafka unavailable. Retry the same IDs.')
                    error.__cause__ = exc
                    request.reply.set_exception(error)
                continue
            except Exception as exc:
                self.producer = None
                for request in group:
                    request.reply.set_exception(exc)
                continue
            for request, outcome in zip(group, outcomes):
                if isinstance(outcome, Exception):
                    request.reply.set_exception(outcome)
                else:
                    request.reply.set_result(outcome)

    def prepare_admission(self, request, tx, staged, accepted):
        new = {}
        payload = []
        now = datetime.now(timezone.utc).isoformat(timespec='milliseconds')
        for event, at, key, digest in request.prepared:
            prior = new.get(key) or staged.get(key) or tx.get(key)
            if prior is not None:
                if prior != digest:
                    raise Conflict('The same event_id has different content. Batch rejected.')
                continue
            new[key] = digest
            payload.append(encode(dict(event, ingested_at=at or now)))
        total = accepted + len(new)
        if new and not request.previously_accepted and total - self.published_total > self.max_pending:
            raise Full('Queue full. Retry the same batch later.')
        data = b'\n'.join(payload)
        if len(data) >= MAX_BYTES - 1024:
            raise ValueError('Normalized Kafka batch is too large.')
        duplicates = len(request.prepared) - len(new)
        return new, data, {'received': len(request.prepared), 'accepted': len(new), 'duplicates': duplicates,
                           'state': 'queued' if new else 'already_accepted'}

    def send_group(self, group):
        records = []
        staged = {}
        outcomes = []
        requests = duplicates = 0
        with self.db.begin() as tx:
            accepted = number(tx, b'stream_accepted')
            for request in group:
                try:
                    new, data, result = self.prepare_admission(request, tx, staged, accepted)
                except (Full, ValueError) as exc:
                    outcomes.append(exc)
                    continue
                if new:
                    staged.update(new)
                    accepted += len(new)
                    records.append((accepted, data))
                if not request.previously_accepted:
                    duplicates += result['duplicates']
                    requests += 1
                outcomes.append(result)

        # Keep one Kafka record per admitted request and monotonic accepted counts
        # so old readers and checkpoint recovery can still consume the log.
        offset = self.commit_records(records) if records else None
        if staged or requests:
            self.checkpoint(staged, accepted, offset, requests, duplicates)
        return outcomes

    def commit_records(self, records):
        delivered = []

        def on_delivery(error, message):
            delivered.append((error, message.offset() if error is None else None))

        self.producer.begin_transaction()
        for total, data in records:
            self.producer.produce(self.topic, partition=0, key=str(total), value=data, on_delivery=on_delivery)
        try:
            self.producer.commit_transaction(15)
        except KafkaException as exc:
            if not exc.args[0].retriable():
                raise
            # Resume the same commit once. A second failure is fenced and replayed.
            self.producer.commit_transaction(15)
        if len(delivered) != len(records) or any(error is not None for error, _ in delivered):
            raise Unavailable('Kafka delivery is uncertain. Retry the same IDs.')
        return max(offset for _, offset in delivered) + 1

    def checkpoint(self, staged, accepted, offset, requests, duplicates):
        try:
            with self.db.begin(write=True) as tx:
                if staged:
                    tx.cursor().putmulti(list(staged.items()))
                    tx.put(b'stream_accepted', str(accepted).encode())
                    tx.put(b'offset', str(offset).encode())
                if requests:
                    increment(tx, b'stat/duplicates', duplicates)
                    increment(tx, b'stat/requests', requests)
        except lmdb.Error as exc:
            raise Unavailable('Could not checkpoint Kafka receipts. Retry the same IDs.') from exc

    def pending(self, limit):
        # Hold the messages through insert AND commit. A failed second table insert
        # or lost offset acknowledgement retries the identical records.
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
        with self.admission_ready:
            self.closing = True
            self.admission_ready.notify_all()
        self.writer.join()
        self.consumer.close()
        self.db.close()
        self.owner.close()
