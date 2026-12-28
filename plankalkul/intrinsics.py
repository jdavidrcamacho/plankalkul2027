"""Pure operations on checked values used by the bundled library."""

from __future__ import annotations

import math
import statistics
from collections import Counter
from typing import Any

from .errors import ExecutionError
from .limits import Budget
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
    "mean_float": ((FLOATS,), FLOAT),
    "pvar_float": ((FLOATS,), FLOAT),
    "pstdev_float": ((FLOATS,), FLOAT),
    "mode_float": ((FLOATS,), FLOAT),
    "scale_float": ((FLOAT, INTEGER), FLOAT),
    "round_even": ((FLOAT,), INTEGER),
}
ARITIES = {name: len(args) for name, (args, _) in SIGNATURES.items()}
ARITIES.update(
    reverse_list=1, slice_list=3, unique_list=1, intersection=2, difference=2, subset=2
)


def evaluate(operator: str, values: list[Any], budget: Budget | None = None) -> Any:
    """Evaluate a statically checked operation without mutating its operands."""
    first = values[0]
    try:
        if budget:
            _reserve(operator, values, budget)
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
        if operator == "mean_float":
            return float(statistics.mean(first))
        if operator == "pvar_float":
            return float(statistics.pvariance(first))
        if operator == "pstdev_float":
            # Scale by an exact power of two on hosts that round variance
            # before taking the square root.
            exponent = math.frexp(max(map(abs, first)))[1]
            scaled = (math.ldexp(x, -exponent) for x in first)
            return math.ldexp(statistics.pstdev(scaled), exponent)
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
            try:
                return list(dict.fromkeys(first))
            except TypeError:
                unique: list[Any] = []
                for item in first:
                    if item not in unique:
                        unique.append(item)
                return unique
        if operator == "intersection":
            return first & values[1]
        if operator == "difference":
            return first - values[1]
        if operator == "subset":
            return first <= values[1]
    except (ValueError, OverflowError, TypeError) as error:
        raise ExecutionError(f"{operator.upper()} failed: {error}") from error
    raise ExecutionError(f"unknown intrinsic {operator!r}")


def _reserve(operator: str, values: list[Any], budget: Budget) -> None:
    """Bound intrinsic results before constructing strings or collections."""
    first = values[0]
    if operator == "split_text" and values[1]:
        count = first.count(values[1])
        budget.allocate("collection_elements", count + 1)
        budget.consume("allocation_units", len(first) - count * len(values[1]))
    elif operator == "join_text":
        size = sum(map(len, first)) + max(0, len(first) - 1) * len(values[1])
        budget.allocate("string_chars", size)
    elif operator == "replace_text" and values[1]:
        size = len(first) + first.count(values[1]) * (len(values[2]) - len(values[1]))
        budget.allocate("string_chars", size)
    elif operator == "trim_text":
        budget.allocate("string_chars", len(first))
    elif operator in {"reverse_list", "unique_list", "intersection", "difference"}:
        budget.allocate("collection_elements", len(first))
    elif operator == "slice_list":
        budget.allocate("collection_elements", max(0, values[2] - values[1] + 1))
