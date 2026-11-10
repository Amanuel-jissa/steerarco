"""Independent, durable synthetic provider. This module makes no network calls.

SQLite is intentionally separate from SteerArco's authority database. Tests can
inspect physical calls/effects after broker death or a lost provider response.
"""
import json
import sqlite3
from pathlib import Path

from ..contracts import ContractError, canonical


class Simulator:
    def __init__(self, path):
        self.path = str(Path(path))
        with self.connection() as conn:
            conn.executescript('''
                CREATE TABLE IF NOT EXISTS calls(id INTEGER PRIMARY KEY, operation_id TEXT, request BLOB);
                CREATE TABLE IF NOT EXISTS effects(id INTEGER PRIMARY KEY, operation_id TEXT UNIQUE, request BLOB, provider_id TEXT, state TEXT, sequence INTEGER);
                CREATE TABLE IF NOT EXISTS faults(operation_id TEXT PRIMARY KEY, mode TEXT);
            ''')

    def connection(self):
        return sqlite3.connect(self.path, timeout=10)

    def fault(self, operation_id, mode):
        if mode not in ('refuse', 'lose_reply', 'invalid_receipt', 'normal'):
            raise ValueError('Unsupported simulator fault')
        with self.connection() as conn:
            conn.execute('INSERT OR REPLACE INTO faults VALUES(?,?)', (operation_id, mode))

    def execute(self, operation_id, request):
        if request['qualification'] != 'SIMULATOR' or not request['destination'].startswith('simulator://'):
            raise ContractError('UNQUALIFIED_PROFILE')
        with self.connection() as conn:
            conn.execute('INSERT INTO calls(operation_id,request) VALUES(?,?)', (operation_id, canonical(request)))
            fault = conn.execute('SELECT mode FROM faults WHERE operation_id=?', (operation_id,)).fetchone()
            mode = fault[0] if fault else 'normal'
            provider_id = 'sim-' + operation_id
            if mode != 'refuse':
                state = 'PENDING' if request['destination'] == 'simulator://payments/refunds' else 'ACCEPTED'
                # Deliberately count physical calls even if idempotency prevents a
                # duplicate effect. Both counters are acceptance evidence.
                conn.execute('INSERT OR IGNORE INTO effects(operation_id,request,provider_id,state,sequence) VALUES(?,?,?,?,1)',
                             (operation_id, canonical(request), provider_id, state))
        if mode == 'lose_reply':
            raise ConnectionError('Synthetic reply loss after independent effect commit')
        if mode == 'refuse':
            return {'outcome': 'NO_EFFECT', 'provider_id': None, 'evidence': {'reason': 'SIMULATOR_DEFINITIVE_REFUSAL'}}
        return {'outcome': 'DONE', 'provider_id': 'mismatched' if mode == 'invalid_receipt' else provider_id,
                'evidence': {'reason': 'SIMULATOR_RECORD_CREATED', 'operation_id': operation_id}}

    def verify(self, operation_id, request, result):
        with self.connection() as conn:
            row = conn.execute('SELECT request,provider_id FROM effects WHERE operation_id=?', (operation_id,)).fetchone()
        return row is not None and row[0] == canonical(request) and row[1] == result['provider_id']

    def processing(self, operation_id, state):
        if state not in ('PENDING', 'ISSUED', 'FAILED', 'UNKNOWN'):
            raise ValueError('Unsupported simulator state')
        with self.connection() as conn:
            conn.execute('UPDATE effects SET state=?,sequence=sequence+1 WHERE operation_id=?', (state, operation_id))

    def observe(self, operation_id, request):
        with self.connection() as conn:
            row = conn.execute('SELECT request,provider_id,state,sequence FROM effects WHERE operation_id=?', (operation_id,)).fetchone()
        if row is None:
            return None  # absence is not proof of no effect
        if row[0] != canonical(request):
            raise ContractError('OBSERVATION_BINDING_MISMATCH')
        return {'provider_id': row[1], 'state': row[2], 'sequence': str(row[3]),
                'event_id': row[1] + ':' + str(row[3])}

    def counts(self, operation_id=None):
        with self.connection() as conn:
            where, params = (' WHERE operation_id=?', (operation_id,)) if operation_id else ('', ())
            return {table: conn.execute('SELECT count(*) FROM ' + table + where, params).fetchone()[0]
                    for table in ('calls', 'effects')}

    def effect_requests(self):
        with self.connection() as conn:
            return [json.loads(row[0]) for row in conn.execute('SELECT request FROM effects ORDER BY id')]
