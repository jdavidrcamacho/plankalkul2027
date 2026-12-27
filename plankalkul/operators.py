"""Scalar arithmetic and fixed-width integer operations."""

from __future__ import annotations

import math

from .errors import ExecutionError
from .type_model import Value


def signed_bit_vector(value: Value, width: int) -> int:
    """Decode a validated raw pattern as a signed two's-complement integer."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ExecutionError(f"expected a bit-vector pattern, got {value!r}")
    sign = 1 << (width - 1)
    return value - (1 << width) if value & sign else value


def wrap_bit_vector(value: int, width: int) -> int:
    """Encode an integer modulo ``2**width`` as a raw bit pattern."""
    return value & ((1 << width) - 1)


def truncating_division(left: int, right: int) -> int:
    """Divide integers with truncation toward zero."""
    if right == 0:
        raise ZeroDivisionError("division by zero")
    quotient = abs(left) // abs(right)
    return -quotient if (left < 0) != (right < 0) else quotient


def number(value: Value) -> int | float:
    """Require and return a non-Boolean numeric scalar.

    Args:
        value: Runtime value used as a numeric operand.

    Returns:
        ``value`` narrowed to ``int`` or ``float``.

    Raises:
        ExecutionError: If ``value`` is Boolean, an array, infinity, or NaN.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ExecutionError(f"expected a number, got {value!r}")
    if isinstance(value, float) and not math.isfinite(value):
        raise ExecutionError(f"expected a finite number, got {value!r}")
    return value


def finite_result(
    value: int | float, left: Value, operator: str, right: Value
) -> int | float:
    """Require an arithmetic result to remain finite.

    Args:
        value: Result produced by host integer or binary64 arithmetic.
        left: Original left operand, used in diagnostics.
        operator: Source arithmetic operator.
        right: Original right operand, used in diagnostics.

    Returns:
        The finite arithmetic result.

    Raises:
        ExecutionError: If floating-point overflow produced infinity or NaN.
    """
    if isinstance(value, float) and not math.isfinite(value):
        raise ExecutionError(
            f"floating-point operation {left!r} {operator} {right!r} "
            f"produced non-finite result {value!r}"
        )
    return value


def require_boolean(value: Value | None, context: str) -> None:
    """Require a statement result to be an actual Boolean value.

    Args:
        value: Runtime result used for Boolean control flow.
        context: Human-readable operation used in diagnostics.

    Raises:
        ExecutionError: If ``value`` is not Boolean.
    """
    if not isinstance(value, bool):
        description = "no value" if value is None else repr(value)
        raise ExecutionError(
            f"{context} must produce a Boolean value, got {description}"
        )
