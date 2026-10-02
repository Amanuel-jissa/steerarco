"""Independent PostgreSQL canonicalization conformance against shipped Python/Node vectors."""
import json
import os
from pathlib import Path
from uuid import uuid4
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb
import pytest
from steerarco.contracts import canonical, normalize, semantic_digest

ROOT=Path(__file__).resolve().parents[2]

@pytest.fixture(scope='module')
def sql_contract_dsn():
    path=Path(os.environ.get('STEERARCO_TEST_DSNS','/tmp/steerarco-test-dsns.json'))
    if not path.exists():raise RuntimeError('NOT_RUN: PostgreSQL18 admin DSN required')
    admin=json.loads(path.read_text())['admin'];name='hashcheck_'+uuid4().hex[:16]
    with psycopg.connect(admin,autocommit=True) as c:
        assert int(c.execute('SHOW server_version_num').fetchone()[0])//10000==18
        c.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
    dsn=make_conninfo(admin,dbname=name)
    try:
        with psycopg.connect(dsn,autocommit=True) as c:
            for migration in sorted((ROOT/'db').glob('[0-9]*.sql')):
                if migration.name[:3]<='006':c.execute(migration.read_text(),prepare=False)
        yield dsn
    finally:
        with psycopg.connect(admin,autocommit=True) as c:c.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(name)))


def test_sql_python_node_published_hash_vectors(sql_contract_dsn):
    with psycopg.connect(sql_contract_dsn) as c:
        for vector in json.loads((ROOT/'tests/hash_vectors.json').read_text()):
            value=vector['input']
            row=c.execute('SELECT steerarco.canonical_json(%s),steerarco.kernel_semantic_digest(%s,%s)',(Jsonb(value),vector['kind'],Jsonb(value))).fetchone()
            assert row[0].encode()==canonical(value)
            assert row[1]==vector['expected']==semantic_digest(vector['kind'],value)


def test_sql_set_normalization_escaping_and_binding_prefixes(sql_contract_dsn):
    corpus=[{'to':['z@example.com','a@example.com','z@example.com'],'attachments':['z','a'],'args':['z','a']},
            {'provenance':['\uE000','😀','\uE000'],'text':'é e\u0301 አ 😀\n\r\t\b\f "/\\'},
            {'10':'ten','2':'two','0':'zero'}, {'body':'\u0001\u0002\u001f\u2028\u2029\x7f'}]
    corpus.extend(json.loads((ROOT/'examples'/name).read_text()) for name in ['task.json','message.json'])
    corpus.append(json.loads((ROOT/'examples/operation.json').read_text())['binding'])
    with psycopg.connect(sql_contract_dsn) as c:
        for value in corpus:
            row=c.execute('SELECT steerarco.canonical_json(steerarco.normalize_semantic(%s))',(Jsonb(value),)).fetchone()
            assert row[0].encode()==canonical(normalize(value))
            for kind in ('task','message','operation-binding'):
                assert c.execute('SELECT steerarco.kernel_semantic_digest(%s,%s)',(kind,Jsonb(value))).fetchone()[0]==semantic_digest(kind,value)


@pytest.mark.parametrize('value',[{'value':1},{'value':-1},{'value':1.25},{'é':'forbidden property'}])
def test_sql_rejects_nonsemantic_json(sql_contract_dsn,value):
    with psycopg.connect(sql_contract_dsn) as c:
        with pytest.raises(psycopg.errors.RaiseException):c.execute('SELECT steerarco.kernel_semantic_digest(%s,%s)',('test',Jsonb(value)))
