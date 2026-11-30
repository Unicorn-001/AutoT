"""Exact advisory arithmetic from decimal provider representations.

Fraction retains exact decimal ratios through division and subtraction; Decimal
parsing avoids introducing binary-float digits. No epsilon or rounded comparison.
JSON numeric fields are compatibility projections, never calculation inputs.
"""
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
import math


def positive_decimal(value):
    try:
        if isinstance(value, bool):
            return None
        number = Decimal(str(value))
        # Preserve the existing finite positive JSON-number input envelope.
        if number.is_finite() and number > 0 and math.isfinite(float(number)) and float(number) > 0:
            return number
    except (InvalidOperation, ValueError, TypeError, OverflowError):
        pass
    return None


def threshold(value):
    return Fraction(Decimal(str(value)))


def percentage_change(price, prior):
    if price is None or prior is None:
        return None
    return (Fraction(price) - Fraction(prior)) * 100 / Fraction(prior)


def number(value):
    if value is None:
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (ValueError, OverflowError):
        return None


def encode(value):
    return None if value is None else dict(numerator=str(value.numerator), denominator=str(value.denominator))


def decode(value):
    try:
        return Fraction(int(value['numerator']), int(value['denominator']))
    except (TypeError, KeyError, ValueError, ZeroDivisionError, OverflowError):
        return None


def text(value):
    """Exact terminating decimal, otherwise an explicitly exact fraction."""
    if value is None:
        return None
    denominator = value.denominator
    for factor in (2, 5):
        while denominator % factor == 0:
            denominator //= factor
    if denominator != 1:
        return f'{value.numerator}/{value.denominator}'
    with localcontext() as context:
        # Sufficient for all digits of a terminating ratio, independent of the
        # process Decimal context. No rounding is applied to classification.
        context.prec = len(str(abs(value.numerator))) + value.denominator.bit_length() + 2
        result = format(Decimal(value.numerator) / Decimal(value.denominator), 'f')
    return result.rstrip('0').rstrip('.') if '.' in result else result


def display(record, field):
    """Prefer saved exact text; legacy evidence retains its stored value."""
    return record.get(field + '_text', record.get(field))
