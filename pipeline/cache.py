"""Key -> JSON cache in SQLite (data/cache.sqlite), safe across threads. Holds Serper searches ('serper') and
website reads ('sites'), so each is paid for and fetched only once."""
import json, sqlite3, threading

from common import DATA

DB = DATA / 'cache.sqlite'


class Cache:
    def __init__(self, table):
        self.table = table
        self._lock = threading.Lock()
        self._con = sqlite3.connect(DB, check_same_thread=False, timeout=60)
        self._con.execute('PRAGMA journal_mode=WAL')
        self._con.execute(f'CREATE TABLE IF NOT EXISTS {table} (k TEXT PRIMARY KEY, v TEXT NOT NULL)')
        self._con.commit()

    def get(self, key):
        with self._lock:
            row = self._con.execute(f'SELECT v FROM {self.table} WHERE k = ?', (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def __contains__(self, key):
        return self.get(key) is not None

    def put(self, key, value):
        self.put_many([(key, value)])

    def put_many(self, items):
        with self._lock:
            self._con.executemany(f'INSERT OR REPLACE INTO {self.table} VALUES (?, ?)',
                                  [(k, json.dumps(v)) for k, v in items])
            self._con.commit()
