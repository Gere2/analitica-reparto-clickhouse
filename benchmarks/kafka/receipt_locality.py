"""Small LMDB-only experiment. Run in two stages as documented in docs/KAFKA.md."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import time
import uuid

ORDER = ('uuid5', 'uuid7', 'uuid7', 'uuid5')
BATCH = 5_000
EVENTS = 250_000


def generate():
    if not hasattr(uuid, 'uuid7'):
        raise SystemExit('Use Python 3.14 or newer for generation.')
    for mode in ORDER:
        run = uuid.uuid4()
        for start in range(0, EVENTS, BATCH):
            for i in range(start, start + BATCH):
                key = uuid.uuid5(run, f'event-{i}') if mode == 'uuid5' else uuid.uuid7()
                sys.stdout.buffer.write(key.bytes)


def measure(mode, directory):
    import lmdb
    path = Path(directory)
    with lmdb.open(str(path), map_size=56 * 1024**2) as db:
        elapsed = []
        for batch in range(EVENTS // BATCH):
            data = sys.stdin.buffer.read(BATCH * 16)
            if len(data) != BATCH * 16:
                raise ValueError('Incomplete batch')
            keys = [b'id/' + data[i:i+16] for i in range(0, len(data), 16)]
            if any(key[9] >> 4 != int(mode[-1]) for key in keys):
                raise ValueError('Unexpected UUID version')
            # Model the receipt sizes. Exclude generation, pipe I/O and hashing.
            items = [(key, hashlib.sha256(key).digest()) for key in keys]
            start = time.perf_counter()
            with db.begin() as tx:
                if any(tx.get(key) is not None for key in keys):
                    raise ValueError('Unexpected retry')
            with db.begin(write=True) as tx:
                if tx.cursor().putmulti(items) != (BATCH, BATCH):
                    raise ValueError('Incomplete checkpoint')
                tx.put(b'stream_accepted', str((batch + 1) * BATCH).encode())
                tx.put(b'offset', str(batch + 1).encode())
            elapsed.append(time.perf_counter() - start)
        count = db.stat()['entries'] - 2
        if count != EVENTS:
            raise ValueError('Unexpected count')
        with db.begin() as tx:
            if any(tx.get(key) != value for key, value in items):
                raise ValueError('Receipt mismatch')
        return dict(event_ids=mode, distinct_keys=count, last_batch_verified=BATCH,
                    data_file_bytes=(path/'data.mdb').stat().st_size,
                    lookup_and_checkpoint_ms=round(sum(elapsed) * 1000, 3),
                    batch_ms=[round(value * 1000, 3) for value in elapsed])


def consume():
    trials = []
    for mode in ORDER:
        with tempfile.TemporaryDirectory(dir='/scratch') as directory:
            trials.append(measure(mode, directory))
    if sys.stdin.buffer.read(1):
        raise ValueError('Extra input')
    print(json.dumps(dict(scope='Isolated LMDB receipt keys in tmpfs. No HTTP, Kafka or ClickHouse. '
                          'Timer covers key lookup and checkpoint only. Values are 32-byte hashes of keys.',
                          events_per_trial=EVENTS, batch=BATCH, trials=trials), indent=2))


if __name__ == '__main__':
    if sys.argv[1:] == ['generate']:
        generate()
    elif sys.argv[1:] == ['consume']:
        consume()
    else:
        raise SystemExit('Specify generate or consume.')
