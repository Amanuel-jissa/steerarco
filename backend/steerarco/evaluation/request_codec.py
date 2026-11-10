"""Reviewed deterministic simulator request encodings. No provider I/O."""
from ..contracts import ContractError
from ..domains.common import child_id
from .money import display_minor


def prepare(root_id, context, role, runtime):
    operation_id = child_id(root_id, 'evaluation-' + role)
    if role == 'refund':
        account, destination = context['account'], 'simulator://payments/refunds'
        body = {k: context[k] for k in ('charge', 'amount_minor', 'currency', 'case_id')}
    elif role == 'notice':
        account, destination = context['notification_account'], 'simulator://mail/messages'
        amount = display_minor(context['currency'], context['amount_minor'])
        body = {'to': context['contact'], 'subject': 'Refund issued for case ' + context['case_id'],
            'text': f"Your refund of {context['currency']} {amount} for case {context['case_id']} has been issued. "
                    'Your bank may take additional time to post the funds.'}
    else:
        raise ContractError('UNSUPPORTED_EFFECT')
    headers = {'content-type': 'application/json'}
    if runtime.version == '2':
        headers['x-steerarco-simulator-version'] = '2'
    return {'schema_version': 'steerarco.exact_request/2', 'method': 'POST',
        'destination': destination, 'headers': headers, 'body': body,
        'account': account, 'environment': context['environment'], 'account_revision': '1',
        'qualification': 'SIMULATOR', 'idempotency_key': 'sa2-' + operation_id,
        'verification_reads': '1', 'verification_request_bytes': '256',
        'adapter_digest': runtime.adapter_digest, 'verifier_digest': runtime.verifier_digest}
