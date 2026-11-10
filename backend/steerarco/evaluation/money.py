"""Versioned currency minor units. No floating point, implicit FX or open fees."""
from ..contracts import ContractError, checked_add, uint63

CURRENCY_CATALOG_VERSION = 'steerarco.currency_catalog/1'
CURRENCY_EXPONENTS = {'USD': 2, 'JPY': 0, 'KWD': 3}


def liability(context):
    if context['currency'] not in CURRENCY_EXPONENTS:
        raise ContractError('UNSUPPORTED_CURRENCY')
    amount = uint63(context['amount_minor'])
    fee = uint63(context.get('fee_ceiling_minor', '0'))
    if amount == 0:
        raise ContractError('INVALID_AMOUNT')
    return checked_add(amount, fee)


def display_minor(currency, minor_units):
    if currency not in CURRENCY_EXPONENTS:
        raise ContractError('UNSUPPORTED_CURRENCY')
    amount, exponent = uint63(minor_units), CURRENCY_EXPONENTS[currency]
    factor = 10 ** exponent
    return str(amount) if exponent == 0 else f'{amount // factor}.{amount % factor:0{exponent}d}'
