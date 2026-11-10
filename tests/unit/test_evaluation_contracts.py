from copy import deepcopy
from uuid import uuid4

import pytest

from steerarco.contracts import ContractError, canonical, semantic_digest
from steerarco.evaluation.contracts import validate
from steerarco.evaluation.fintech import prepare_request, validate_context, verify_request


def context():
    return {'case_id': 'case-17', 'eligibility_revision': '1', 'account': 'sim-account',
        'environment': 'simulator', 'charge': 'charge-17', 'policy_slot': 'customer-refund',
        'amount_minor': '5000', 'currency': 'USD', 'contact': 'customer@example.invalid',
        'contact_revision': '1', 'notification_account': 'sim-mail'}


@pytest.mark.parametrize('field,value', [('amount_minor', 5000), ('amount_minor', '01'),
    ('amount_minor', '9223372036854775808'), ('amount_minor', '0'), ('environment', 'live'),
    ('currency', 'EUR'), ('contact', 'a@example.invalid\r\nBcc: hidden@example.invalid'),
    ('extra', 'arbitrary'), ('eligibility_revision', '0')])
def test_invalid_confirmed_case_cannot_be_prepared(field, value):
    c = context(); c[field] = value
    with pytest.raises(ContractError):
        validate_context(c)


@pytest.mark.parametrize('field,value', [('destination', 'https://attacker.invalid'),
    ('headers', {'authorization': 'leaked'}), ('qualification', 'LIVE'), ('adapter_digest', '0' * 64)])
def test_changed_request_meaning_fails_independent_recomputation(field, value):
    root, c = str(uuid4()), context()
    request = prepare_request(root, c, 'refund')
    changed = deepcopy(request); changed[field] = value
    effect = {'role': 'refund', 'request': changed, 'request_digest': semantic_digest('exact-request', changed)}
    with pytest.raises(ContractError, match='REQUEST_BINDING_MISMATCH'):
        verify_request(root, c, effect, canonical(changed))


def test_both_exact_requests_validate_without_a_future_provider_identifier():
    root, c = str(uuid4()), context()
    for role in ('refund', 'notice'):
        request = prepare_request(root, c, role)
        assert validate(request, 'ExactRequest') == request
        assert 'provider_id' not in canonical(request).decode()
    assert 'USD 50.00' in prepare_request(root, c, 'notice')['body']['text']
