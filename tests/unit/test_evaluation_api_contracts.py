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
