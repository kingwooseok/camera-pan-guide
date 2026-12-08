import json
import sqlite3
from pathlib import Path


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / 'captures').mkdir(exist_ok=True)
        with self.connect() as conn:
            conn.execute('PRAGMA journal_mode=WAL')
            conn.execute('CREATE TABLE IF NOT EXISTS captures (id TEXT PRIMARY KEY, created TEXT NOT NULL, digest TEXT NOT NULL, record TEXT NOT NULL)')
            conn.execute('CREATE TABLE IF NOT EXISTS advice_events (id INTEGER PRIMARY KEY, capture_id TEXT, kind TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)')

    def connect(self):
        conn = sqlite3.connect(self.root / 'captures.sqlite3', timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    def get(self, capture_id):
        with self.connect() as conn:
            row = conn.execute('SELECT record, digest FROM captures WHERE id=?', (str(capture_id),)).fetchone()
        return (json.loads(row['record']), row['digest']) if row else (None, None)

    def summaries(self):
        with self.connect() as conn:
            rows = conn.execute('SELECT record FROM captures ORDER BY created DESC').fetchall()
        result = []
        for row in rows:
            item = json.loads(row['record'])
            result.append({k: item[k] for k in ('id', 'title', 'created', 'target_angle', 'target_duration', 'audio', 'direction', 'duration')} |
                          {'mae': item['analysis']['mae'], 'in_band_percent': item['analysis']['in_band_percent'],
                           'angle': item['analysis']['angle'], 'coverage_percent': item['analysis']['coverage_percent']})
        return result

    def event(self, capture_id, kind):
        with self.connect() as conn:
            conn.execute('INSERT INTO advice_events(capture_id,kind) VALUES (?,?)', (str(capture_id), kind))

    def counters(self):
        with self.connect() as conn:
            rows = conn.execute('SELECT kind,COUNT(*) AS n FROM advice_events GROUP BY kind').fetchall()
        return {key: next((r['n'] for r in rows if r['kind'] == key), 0)
                for key in ('calls', 'failures', 'discarded', 'fallbacks')}
