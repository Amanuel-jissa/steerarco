import pytest

from steerarco.contracts import ContractError
from steerarco.evaluation.money import display_minor, liability
from steerarco.evaluation.fintech import validate_context
from tests.unit.test_evaluation_contracts import context


@pytest.mark.parametrize('amount,fee', [('9223372036854775807', '1'), ('1', '-1'), ('1', 'unbounded'),
    ('1.0', '0'), ('0', '0'), ('1', 0), ('1', '9223372036854775808')])
def test_money_and_fees_are_checked_decimal_strings(amount, fee):
    with pytest.raises(ContractError):
        liability({**context(), 'amount_minor': amount, 'fee_ceiling_minor': fee})


def test_maximum_signed_storage_quantity_is_exact_and_fx_is_rejected():
    assert liability({**context(), 'amount_minor': '9223372036854775806', 'fee_ceiling_minor': '1'}) == 9223372036854775807
    with pytest.raises(ContractError):
        validate_context({**context(), 'fx_rate': '1.2'})


@pytest.mark.parametrize('currency,quantity,display', [('USD', '1', '0.01'), ('JPY', '1', '1'), ('KWD', '1', '0.001'),
    ('USD', '9223372036854775807', '92233720368547758.07')])
def test_currency_exponents_preserve_all_digits(currency, quantity, display):
    assert display_minor(currency, quantity) == display
