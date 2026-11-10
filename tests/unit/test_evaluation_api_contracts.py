"""Conformance checks over snapshots captured from actual PostgreSQL scenarios."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import pytest
from steerarco.contracts import ContractError, strict_loads
from steerarco.evaluation.api_contracts import validate

ROOT=Path(__file__).resolve().parents[2]
VIEWS=json.loads((ROOT/'fixtures/evaluation/job-views.json').read_text())


def test_generated_contracts_are_current_and_actual_status_axes_remain_distinct():
    subprocess.run([sys.executable,str(ROOT/'scripts/generate_evaluation_contracts.py'),'--check'],check=True)
    subprocess.run([sys.executable,str(ROOT/'scripts/generate_evaluation_openapi.py'),'--check'],check=True)
    for view in VIEWS: validate(view,'JobView')
    assert any(v['financial_processing']=='PENDING' and v['acceptance']['refund_record']=='SUCCEEDED' for v in VIEWS)
    assert any(v['disposition']=='CLOSED_UNCERTAIN' and v['goal']=='UNKNOWN' for v in VIEWS)
    assert any(v['disposition']=='CLOSED_UNCERTAIN' and v['goal']=='SATISFIED' for v in VIEWS)
    assert all(v['bank_posting']=='UNOBSERVED' for v in VIEWS)


@pytest.mark.parametrize('field,value', [('view_revision',1),('view_revision','9223372036854775808'),
    ('job_id','not-a-uuid'),('grant',True)])
def test_ambiguous_quantities_unknown_permission_fields_and_invalid_identities_are_refused(field,value):
    view=deepcopy(VIEWS[0]);view[field]=value
    with pytest.raises(ContractError): validate(view,'JobView')


def test_exact_approval_wire_requires_digest_challenge_and_current_view_revision():
    view=VIEWS[0]
    p={'bundle_id':view['bundle_id'],'digest':view['bundle_digest'],'challenge_digest':'a'*64,'expected_view_revision':view['view_revision']}
    validate(p,'ApproveBundle')
    for key in p:
        bad={k:v for k,v in p.items() if k!=key}
        with pytest.raises(ContractError): validate(bad,'ApproveBundle')
    with pytest.raises(ContractError): validate({**p,'expected_view_revision':'01'},'ApproveBundle')
    with pytest.raises(ContractError): strict_loads('{"digest":"a","digest":"b"}')


@pytest.mark.parametrize('mutation', ['grant','path','payload','missing'])
def test_sdk_refuses_a_receipt_for_different_content_or_an_authority_claim(monkeypatch,mutation):
    from steerarco.agents.client import EvaluationClient,GovernanceError
    from steerarco.contracts import digest
    payload={'case_id':'synthetic-€','workflow_digest':'a'*64,'note':'untrusted note'}
    receipt={'schema_version':'steerarco.command_receipt/2','command_id':'b'*64,
        'request_digest':digest('evaluation-wire-request',payload),'command':'/v2/evaluation/proposals',
        'result_kind':'CURRENT_STATUS','dispatch_permit':False}
    result={'tenant_id':VIEWS[0]['job_id'],'proposal_id':VIEWS[0]['job_id'],'actor_id':VIEWS[0]['job_id'],
        'case_id':payload['case_id'],'workflow_digest':'a'*64,'note':payload['note'],'root_id':None,
        'created_at':'2026-11-10T00:00:00Z','command_receipt':receipt}
    client=EvaluationClient('http://127.0.0.1:8900','synthetic-token')
    monkeypatch.setattr(client.http,'request',lambda *a,**kw:result)
    assert client.propose(payload['case_id'],payload['workflow_digest'],payload['note'],key='synthetic')==result
    if mutation=='grant':receipt['dispatch_permit']=True
    elif mutation=='path':receipt['command']='/v2/evaluation/jobs'
    elif mutation=='payload':receipt['request_digest']='0'*64
    else:result.pop('command_receipt')
    with pytest.raises(GovernanceError):client.propose(payload['case_id'],payload['workflow_digest'],payload['note'],key='synthetic')
