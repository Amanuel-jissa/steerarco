"""The live broker's lease sweeper keeps running and never leaks exception text."""
import threading

import pytest

from steerarco.connected_execution import ConnectedBroker
from steerarco.contracts import ContractError


class Broker(ConnectedBroker):
    def __init__(self, outcomes):
        self.outcomes, self.seen = list(outcomes), []

    def recover_expired(self, identity, grace_seconds=None):
        self.seen.append(identity['tenant_id'])
        outcome = self.outcomes.pop(0) if self.outcomes else []
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def test_sweeper_survives_failures_and_reports_only_counts(capsys):
    stop = threading.Event()
    broker = Broker([RuntimeError('postgresql://SECRET@db'), ['op-1'], []])
    identities = [{'tenant_id': 't1', 'principal_id': 'p1', 'kind': 'SERVICE'},
                  {'tenant_id': 't2', 'principal_id': 'p2', 'kind': 'SERVICE'}]
    original = stop.wait
    rounds = []

    def wait(timeout):
        rounds.append(timeout)
        if len(rounds) == 2:
            stop.set()
        return original(0)
    stop.wait = wait
    broker.sweep_forever(identities, interval=5.0, stop=stop)
    output = capsys.readouterr().out
    assert broker.seen == ['t1', 't2', 't1', 't2'] and rounds == [5.0, 5.0]
    assert 'RuntimeError' in output and '1 operation(s)' in output and 'SECRET' not in output


def test_only_service_identities_may_recover_leases():
    broker = ConnectedBroker.__new__(ConnectedBroker)
    with pytest.raises(ContractError, match='TRUSTED_BROKER_REQUIRED'):
        broker.recover_expired({'tenant_id': 't', 'principal_id': 'p', 'kind': 'AGENT'})
