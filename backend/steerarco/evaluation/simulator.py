"""Independent, durable synthetic provider. This module makes no network calls.

SQLite is intentionally separate from SteerArco's authority database. Tests can
inspect physical calls/effects after broker death or a lost provider response.
"""
import json
import sqlite3
from pathlib import Path

from ..contracts import ContractError, canonical, uint63
from ..domains.common import now_plus
from .runtime import DEFAULT_RUNTIME


class Simulator:
    def __init__(self, path, *, runtime=DEFAULT_RUNTIME):
        self.path = str(Path(path))
        self.runtime = runtime
        with self.connection() as conn:
            conn.executescript('''
                CREATE TABLE IF NOT EXISTS calls(id INTEGER PRIMARY KEY, operation_id TEXT, request BLOB);
                CREATE TABLE IF NOT EXISTS effects(id INTEGER PRIMARY KEY, operation_id TEXT UNIQUE, request BLOB, provider_id TEXT, state TEXT, sequence INTEGER);
                CREATE TABLE IF NOT EXISTS faults(operation_id TEXT PRIMARY KEY, mode TEXT);
                CREATE TABLE IF NOT EXISTS account_aliases(alias TEXT PRIMARY KEY, canonical_account TEXT);
                CREATE TABLE IF NOT EXISTS charge_aliases(canonical_account TEXT, alias TEXT, canonical_charge TEXT,
                    PRIMARY KEY(canonical_account,alias));
                CREATE TABLE IF NOT EXISTS cases(case_id TEXT, revision TEXT, body TEXT,
                    PRIMARY KEY(case_id,revision));
                CREATE TABLE IF NOT EXISTS payments(canonical_account TEXT, canonical_charge TEXT,
                    currency TEXT, refundable_minor TEXT, revision INTEGER,
                    PRIMARY KEY(canonical_account,canonical_charge));
                CREATE TABLE IF NOT EXISTS reads(id INTEGER PRIMARY KEY, kind TEXT, identity TEXT);
                CREATE TABLE IF NOT EXISTS read_faults(operation_id TEXT PRIMARY KEY, unavailable INTEGER);
            ''')

    def connection(self):
        return sqlite3.connect(self.path, timeout=10)

    def seed_case(self, context, workflow):
        """Independent synthetic business-case fixture, never agent-supplied data."""
        from .obligations import case_record
        body = canonical(case_record(context, workflow)).decode()
        with self.connection() as conn:
            old = conn.execute('SELECT body FROM cases WHERE case_id=? AND revision=?',
                               (context['case_id'], context['eligibility_revision'])).fetchone()
            if old and old[0] != body:
                raise ContractError('CASE_EVIDENCE_CONFLICT')
            conn.execute('INSERT OR IGNORE INTO cases VALUES(?,?,?)',
                         (context['case_id'], context['eligibility_revision'], body))

    def inspect_case(self, case_id, revision):
        with self.connection() as conn:
            row = conn.execute('SELECT body FROM cases WHERE case_id=? AND revision=?', (case_id, revision)).fetchone()
        if row is None:
            raise ContractError('CASE_NOT_FOUND')
        return {'body': json.loads(row[0]), 'valid_until': now_plus(600), 'qualification': 'SIMULATOR'}

    def seed_payment(self, canonical_account, canonical_charge, *, account_aliases=(), charge_aliases=(),
                     currency='USD', refundable_minor='1000000'):
        """Synthetic provider fixture setup, never a job/agent endpoint."""
        with self.connection() as conn:
            uint63(refundable_minor)
            conn.execute('INSERT OR IGNORE INTO payments VALUES(?,?,?,?,1)',
                         (canonical_account, canonical_charge, currency, refundable_minor))
            for alias in set(account_aliases) | {canonical_account}:
                conn.execute('INSERT OR IGNORE INTO account_aliases VALUES(?,?)', (alias, canonical_account))
            for alias in set(charge_aliases) | {canonical_charge}:
                conn.execute('INSERT OR IGNORE INTO charge_aliases VALUES(?,?,?)', (canonical_account, alias, canonical_charge))

    def payment_state(self, canonical_account, canonical_charge, *, refundable_minor, currency=None):
        """Synthetic provider-side change, independently recorded from SteerArco."""
        uint63(refundable_minor)
        with self.connection() as conn:
            conn.execute('UPDATE payments SET refundable_minor=?,currency=coalesce(?,currency),revision=revision+1 '
                         'WHERE canonical_account=? AND canonical_charge=?',
                         (refundable_minor, currency, canonical_account, canonical_charge))

    def resolve(self, account_alias, charge_alias):
        """Connector-observed identity comes from the independent provider store."""
        with self.connection() as conn:
            conn.execute('INSERT INTO reads(kind,identity) VALUES(?,?)', ('payment', account_alias + ':' + charge_alias))
            account = conn.execute('SELECT canonical_account FROM account_aliases WHERE alias=?', (account_alias,)).fetchone()
            if not account:
                raise ContractError('ACCOUNT_IDENTITY_UNRESOLVED')
            charge = conn.execute('SELECT canonical_charge FROM charge_aliases WHERE canonical_account=? AND alias=?', (account[0], charge_alias)).fetchone()
            if not charge:
                raise ContractError('CHARGE_IDENTITY_UNRESOLVED')
            accounts = [r[0] for r in conn.execute('SELECT alias FROM account_aliases WHERE canonical_account=? ORDER BY alias', (account[0],))]
            charges = [r[0] for r in conn.execute('SELECT alias FROM charge_aliases WHERE canonical_account=? AND canonical_charge=? ORDER BY alias', (account[0], charge[0]))]
            payment = conn.execute('SELECT currency,refundable_minor,revision FROM payments WHERE canonical_account=? AND canonical_charge=?', (account[0], charge[0])).fetchone()
        return {'canonical_account': account[0], 'canonical_charge': charge[0], 'environment': 'simulator',
            'qualification': 'SIMULATOR', 'account_aliases': accounts, 'charge_aliases': charges,
            'account_revision': '1', 'charge_revision': '1', 'valid_until': now_plus(600),
            'eligibility': {'currency': payment[0], 'refundable_minor': payment[1], 'sequence': str(payment[2]),
                            'complete': True, 'observed_at': now_plus(0), 'valid_until': now_plus(119)}}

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
            payment = None
            existing = conn.execute('SELECT id FROM effects WHERE operation_id=?', (operation_id,)).fetchone()
            if mode != 'refuse' and not existing and request['destination'] == 'simulator://payments/refunds':
                payment = conn.execute('SELECT p.canonical_account,p.canonical_charge,p.currency,p.refundable_minor '
                    'FROM payments p JOIN account_aliases a ON a.canonical_account=p.canonical_account '
                    'JOIN charge_aliases c ON c.canonical_account=p.canonical_account AND c.canonical_charge=p.canonical_charge '
                    'WHERE a.alias=? AND c.alias=?', (request['account'], request['body']['charge'])).fetchone()
                if (payment is None or payment[2] != request['body']['currency']
                        or uint63(payment[3]) < uint63(request['body']['amount_minor'])):
                    mode = 'refuse'
            if mode != 'refuse':
                state = 'PENDING' if request['destination'] == 'simulator://payments/refunds' else 'ACCEPTED'
                # Deliberately count physical calls even if idempotency prevents a
                # duplicate effect. Both counters are acceptance evidence.
                inserted = conn.execute('INSERT OR IGNORE INTO effects(operation_id,request,provider_id,state,sequence) VALUES(?,?,?,?,1)',
                                        (operation_id, canonical(request), provider_id, state)).rowcount
                if inserted and payment:
                    conn.execute('UPDATE payments SET refundable_minor=?,revision=revision+1 WHERE canonical_account=? AND canonical_charge=?',
                                 (str(uint63(payment[3]) - uint63(request['body']['amount_minor'])), payment[0], payment[1]))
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

    def read_record(self, operation_id):
        with self.connection() as conn:
            conn.execute('INSERT INTO reads(kind,identity) VALUES(?,?)', ('record', operation_id))
            row = conn.execute('SELECT request,provider_id,state,sequence FROM effects WHERE operation_id=?', (operation_id,)).fetchone()
            fault = conn.execute('SELECT unavailable FROM read_faults WHERE operation_id=?',(operation_id,)).fetchone()
        if fault and fault[0]: raise ConnectionError('Synthetic readback unavailable')
        if row is None:
            return None
        return {'request_bytes': row[0], 'provider_id': row[1], 'state': row[2], 'sequence': str(row[3])}

    def read_counts(self):
        with self.connection() as conn:
            return dict(conn.execute('SELECT kind,count(*) FROM reads GROUP BY kind'))

    def read_availability(self,operation_id,available):
        if not isinstance(available,bool): raise ValueError('Boolean availability required')
        with self.connection() as conn:
            conn.execute('INSERT OR REPLACE INTO read_faults VALUES(?,?)',(operation_id,int(not available)))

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
                'event_id': row[1] + ':' + str(row[3]), 'fee_minor': '0',
                'no_remaining_liability': row[2] == 'FAILED'}

    def counts(self, operation_id=None):
        with self.connection() as conn:
            where, params = (' WHERE operation_id=?', (operation_id,)) if operation_id else ('', ())
            return {table: conn.execute('SELECT count(*) FROM ' + table + where, params).fetchone()[0]
                    for table in ('calls', 'effects')}

    def effect_requests(self):
        with self.connection() as conn:
            return [json.loads(row[0]) for row in conn.execute('SELECT request FROM effects ORDER BY id')]
