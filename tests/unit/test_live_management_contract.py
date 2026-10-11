"""Published management wire shapes reject authority/secret injection."""
import json
from pathlib import Path
from uuid import uuid4

import jsonschema
import pytest

from steerarco.scope_rules import DIMENSIONS, LIST_FIELDS, validate_policy
from steerarco.services.connections import restrictions

SPEC = json.loads((Path(__file__).resolve().parents[2] / 'contracts/live-integration-openapi.json').read_text())
SCHEMAS = SPEC['components']['schemas']


def validator(name):
    schema = {'$ref': '#/components/schemas/' + name, 'components': SPEC['components']}
    return jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())


def test_openapi_components_are_valid_and_paths_are_actual_closed_management_surface():
    assert SPEC['openapi'] == '3.1.0'
    for schema in SCHEMAS.values():
        jsonschema.Draft202012Validator.check_schema(schema)
    assert len(SPEC['paths']) == 27
    assert SPEC['paths']['/auth/logout']['post']['security'] == [{'humanSession': [], 'csrf': []}]
    assert '/enrollment/artifact' in SPEC['paths']
    assert '/connections/{connection_id}/revoke' in SPEC['paths']
    assert '/auth/google/callback' in SPEC['paths']
    assert not any('proxy' in path or 'approve-task' in path or 'provision' in path for path in SPEC['paths'])


def test_google_browser_surface_does_not_grant_management_or_redirect_authority():
    assert SPEC['paths']['/auth/options']['get']['security'] == []
    validator('AuthOptions').validate({'google': False, 'mode': 'local-fixture'})
    validator('GoogleLoginStart').validate({})
    for value in ({'password': 'forbidden'}, {'token': 'forbidden'}, {'tenant_id': str(uuid4())},
                  {'redirect_uri': 'https://untrusted.example.invalid/'}):
        with pytest.raises(jsonschema.ValidationError):
            validator('GoogleLoginStart').validate(value)
    start = SPEC['paths']['/auth/google/start']['post']
    assert start['security'] == []
    assert any(field['name'] == 'Origin' and field['required'] for field in start['parameters'])
    connection = SPEC['paths']['/connections/google/start']['post']
    assert connection['security'] == [{'humanSession': [], 'csrf': []}]
    assert {field['name'] for field in connection['parameters'] if field['required']} == {'Origin', 'Idempotency-Key'}
    callback = SPEC['paths']['/auth/google/callback']['get']
    assert callback['security'] == [{'googleFlowCookie': []}]
    assert callback['responses']['303']['headers']['Location']['schema']['enum'] == ['/?google=login', '/?google=connected']
    assert 'application/json' not in callback['responses']['303'].get('content', {})


@pytest.mark.parametrize('service,action,resources', [
    ('gmail', 'gmail.messages.send', {'recipients': ['designated@example.invalid']}),
    ('google_calendar', 'google_calendar.events.create', {'calendars': ['designated-calendar']}),
])
def test_google_connection_start_accepts_reconnect_pair_but_rejects_secret_and_authority_injection(service, action, resources):
    value = {'service': service, 'restrictions': {'actions': [action], 'resources': resources}, 'designated_test': True}
    validator('GoogleConnectionStart').validate(value)
    restrictions(service, value['restrictions'], 'verified-test-account')
    validator('GoogleConnectionStart').validate({**value, 'connection_id': str(uuid4()), 'expected_revision': '1'})
    for field, forged in [('credential', {'access_token': 'forbidden'}), ('client_secret', 'forbidden'),
                          ('owner_id', str(uuid4())), ('scopes', ['all']), ('approval', True),
                          ('connection_id', str(uuid4())), ('expected_revision', '1')]:
        with pytest.raises(jsonschema.ValidationError):
            validator('GoogleConnectionStart').validate({**value, field: forged})
    with pytest.raises(jsonschema.ValidationError):
        validator('GoogleConnectionStart').validate({**value, 'designated_test': False})
    with pytest.raises(jsonschema.ValidationError):
        validator('GoogleConnectionStart').validate({**value, 'service': 'github'})


@pytest.mark.parametrize('amount', ['0', '1', '50', '9223372036854775807'])
def test_decimal_quantities_are_valid_canonical_strings(amount):
    validator('UInt63').validate(amount)


@pytest.mark.parametrize('amount', [0, -1, '01', '+1', '1.0', '1e3', '9223372036854775808', '9999999999999999999'])
def test_quantities_reject_ambiguous_or_overflowed_wire_values(amount):
    with pytest.raises(jsonschema.ValidationError):
        validator('UInt63').validate(amount)


@pytest.mark.parametrize('service,action,resources', [
    ('gmail', 'gmail.messages.send', {'recipients': ['designated@example.invalid']}),
    ('google_calendar', 'google_calendar.events.create', {'calendars': ['designated-calendar']}),
    ('github', 'github.issues.create', {'repositories': ['designated/protocol-test']}),
])
def test_connection_shapes_agree_with_backend_and_reject_forged_grants(service, action, resources):
    value = {'service': service, 'credential': {'access_token': 'FAKE-NONLIVE-TOKEN'},
             'restrictions': {'actions': [action], 'resources': resources}, 'designated_test': True}
    validator('ConnectionCreate').validate(value)
    restrictions(service, value['restrictions'], 'verified-test-account')
    for field, forged in [('approval', True), ('owner_id', str(uuid4())), ('scopes', ['all']), ('root_id', str(uuid4()))]:
        with pytest.raises(jsonschema.ValidationError):
            validator('ConnectionCreate').validate({**value, field: forged})
    with pytest.raises(jsonschema.ValidationError):
        validator('ConnectionCreate').validate({**value, 'designated_test': False})


def test_secret_entry_is_write_only_and_metadata_never_has_secrets():
    assert SCHEMAS['CredentialSecret']['writeOnly'] is True
    assert SCHEMAS['EnrollmentSecret']['writeOnly'] is True
    for name in ('Connection', 'ConnectionVersionMetadata', 'Enrollment', 'Agent'):
        fields = SCHEMAS[name]['properties']
        assert not {'ciphertext', 'access_token', 'refresh_token', 'client_secret', 'claim_hash', 'device_hash', 'token_hash', 'token'} & set(fields)
        assert SCHEMAS[name]['additionalProperties'] is False
    paired = SCHEMAS['PairedAgent']['properties']['token']
    assert paired['readOnly'] is True and paired['x-sensitive'] is True
    assert 'exactly once' in paired['description']


def test_pairing_routes_are_single_purpose_and_management_remains_human_only():
    validator('PairingRequest').validate({'claim': 'a' * 32, 'device_secret': 'b' * 32})
    with pytest.raises(jsonschema.ValidationError):
        validator('PairingRequest').validate({'claim': 'a' * 32, 'device_secret': 'b' * 32, 'role': 'admin'})
    for path in ('/connections', '/enrollment', '/agents/{agent_id}/reconnect', '/policies', '/templates'):
        security = SPEC['paths'][path]['post']['security']
        assert not any('agentBearer' in entry for entry in security)
    assert SPEC['paths']['/enrollment/redeem']['post']['security'] == []


def test_policy_shape_matches_supported_editor_and_preview_never_authorizes():
    policy = {'schema_version': 'steerarco.scope_rules/1', 'name': 'Test restrictions',
              'budgets': {dimension: '50' for dimension in DIMENSIONS},
              'valid_from': None, 'valid_until': None, 'deadline': None,
              **{field: [] for field in LIST_FIELDS}}
    validator('ScopeRules').validate(policy)
    assert validate_policy(policy) == policy
    with pytest.raises(jsonschema.ValidationError):
        validator('ScopeRules').validate({**policy, 'natural_language_authority': 'allow everything'})
    for field, action in [('required_approval', 'model.request'), ('required_approval', 'docs.restore'),
                          ('prohibited_actions', 'docs.restore')]:
        with pytest.raises(jsonschema.ValidationError):
            validator('ScopeRules').validate({**policy, field: [action]})
    result = {'decision': 'PERMITTED', 'reason_codes': [], 'required_approval': False,
              'authorization': False, 'revision': '1', 'digest': 'a' * 64, 'policy_epoch': '1'}
    validator('PolicyPreview').validate(result)
    with pytest.raises(jsonschema.ValidationError):
        validator('PolicyPreview').validate({**result, 'authorization': True})
