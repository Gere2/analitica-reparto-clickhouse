"""One-time, resumable import of a stopped Atlas SQLite outbox into Kafka receipt state."""
import json
import sqlite3
from uuid import UUID

from atlas.kafka_store import increment, number


def import_legacy(store, path):
    with store.db.begin() as tx:
        if tx.get(b'legacy_done') or not path.is_file():
            return
    # The former API must be stopped. Read through SQLite so committed WAL pages are visible.
    old = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)
    try:
        with store.db.begin() as tx:
            last = number(tx, b'legacy_seq')
        while True:
            rows = old.execute('SELECT seq,event_id,digest FROM outbox WHERE published=1 AND seq>? '
                               'ORDER BY seq LIMIT 5000', (last,)).fetchall()
            if not rows:
                break
            last = rows[-1][0]
            with store.db.begin(write=True) as tx:
                tx.cursor().putmulti([(b'id/' + UUID(eid).bytes, bytes.fromhex(digest))
                                      for _, eid, digest in rows])
                increment(tx, b'legacy_published', len(rows))
                tx.put(b'legacy_seq', str(last).encode())
        pending = old.execute('SELECT payload FROM outbox WHERE published=0 ORDER BY seq')
        while rows := pending.fetchmany(1000):
            items = []
            for raw, in rows:
                event = json.loads(raw)
                at = event.pop('ingested_at')
                items.append((event, at))
            store.submit(items, previously_accepted=True)
        with store.db.begin(write=True) as tx:
            for name, value in old.execute('SELECT name,value FROM metadata'):
                tx.put(b'meta/' + name.encode(), value.encode(), overwrite=False)
            for name, value in old.execute("SELECT name,value FROM counters WHERE name != 'accepted'"):
                increment(tx, b'stat/' + name.encode(), value)
            tx.put(b'legacy_done', b'1')
    finally:
        old.close()
