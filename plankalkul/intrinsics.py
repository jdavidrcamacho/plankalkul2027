"""Pure operations on checked values used by the bundled library."""

from __future__ import annotations

import math
from collections import Counter
from typing import Any

from .errors import ExecutionError
from .type_model import ValueType

INTEGER = ValueType((), "i")
FLOAT = ValueType((), "f")
STRING = ValueType((), "s")
STRINGS = ValueType((), "", collection="list", item=STRING)
FLOATS = ValueType((), "", collection="list", item=FLOAT)

# Signatures with a fixed result. Polymorphic collections use the caller's type.
SIGNATURES = {
    "find_text": ((STRING, STRING), INTEGER),
    "split_text": ((STRING, STRING), STRINGS),
    "join_text": ((STRINGS, STRING), STRING),
    "replace_text": ((STRING, STRING, STRING), STRING),
    "trim_text": ((STRING,), STRING),
    "sum_floats": ((FLOATS,), FLOAT),
    "mode_float": ((FLOATS,), FLOAT),
    "scale_float": ((FLOAT, INTEGER), FLOAT),
    "round_even": ((FLOAT,), INTEGER),
}
ARITIES = {name: len(args) for name, (args, _) in SIGNATURES.items()}
ARITIES.update(
    reverse_list=1, slice_list=3, unique_list=1, intersection=2, difference=2, subset=2
)


def evaluate(operator: str, values: list[Any]) -> Any:
    """Evaluate a statically checked operation without mutating its operands."""
    first = values[0]
    try:
        if operator == "find_text":
            return first.find(values[1])
        if operator == "split_text":
            return first.split(values[1])
        if operator == "join_text":
            return values[1].join(first)
        if operator == "replace_text":
            if not values[1]:
                raise ExecutionError("empty replacement pattern")
            return first.replace(values[1], values[2])
        if operator == "trim_text":
            return first.strip(" \t\n\r\v\f")
        if operator == "sum_floats":
            return math.fsum(first)
        if operator == "mode_float":
            if not first:
                raise ExecutionError("mode requires a nonempty list")
            return Counter(first).most_common(1)[0][0]
        if operator == "round_even":
            return round(first)
        if operator == "scale_float":
            return math.ldexp(float(first), values[1])
        if operator == "reverse_list":
            return first[::-1]
        if operator == "slice_list":
            _, start, stop = values
            if start > stop:
                return []
            if start < 0 or stop >= len(first):
                raise ExecutionError("slice index out of bounds")
            return first[start : stop + 1]
        if operator == "unique_list":
            return list(dict.fromkeys(first))
        if operator == "intersection":
            return first & values[1]
        if operator == "difference":
            return first - values[1]
        if operator == "subset":
            return first <= values[1]
    except (ValueError, OverflowError, TypeError) as error:
        raise ExecutionError(f"{operator.upper()} failed: {error}") from error
    raise ExecutionError(f"unknown intrinsic {operator!r}")
