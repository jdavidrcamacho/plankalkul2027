"""Runtime normalization and contract checks."""

from __future__ import annotations

import math
from collections.abc import Callable

from . import ast
from .errors import ExecutionError
from .limits import Budget
from .text import first_unsupported_emoji, is_surrogate
from .type_model import (
    NUMERIC_BASES,
    TypeEnvironment,
    ValueType,
    bit_vector_width,
    common_base,
    is_bit_vector_base,
)


class RuntimeTypeChecker:
    """Validate runtime values using a statically checked environment.

    Attributes:
        environment: Static register types and generic constraints.
        bindings: Per-execution concrete bindings for generic types.
    """

    def __init__(
        self,
        environment: TypeEnvironment,
        restriction_validator: (
            Callable[[ast.TypeRestriction, object, str], None] | None
        ) = None,
        budget: Budget | None = None,
    ):
        """Initialize per-execution generic bindings.

        Args:
            environment: Successful static-checking result for the program.
            restriction_validator: Optional interpreter callback that evaluates
                predicates after structural normalization.
            budget: Optional execution budget for integer values.
        """
        self.budget = budget
        self.environment = environment
        self.bindings = dict(environment.concrete_generics)
        self.restriction_validator = restriction_validator

    def check_variable(
        self, variable: ast.Variable, value: object, context: str
    ) -> object:
        """Validate and normalize a value against a variable occurrence.

        Args:
            variable: Checked variable occurrence providing the expected type.
            value: Runtime value to validate.
            context: Human-readable operation used in diagnostics.

        Returns:
            The checked value, with integer leaves converted to binary64 when
            the variable's resolved scalar type is ``f``.

        Raises:
            ExecutionError: If the value violates the expected type.
        """
        return self.check(value, self.environment.variable_type(variable), context)

    def check(self, value: object, expected: ValueType, context: str) -> object:
        """Validate and normalize one value against an expected type.

        Args:
            value: Runtime scalar, tuple, or nested list to inspect.
            expected: Static type expected at this recursion level.
            context: Human-readable operation used in diagnostics.

        Returns:
            The checked scalar or a fresh nested list. Numeric values stored as
            ``f`` are returned as finite Python floats (binary64 values on the
            supported runtime).

        Raises:
            ExecutionError: If rank, a leaf type, or a generic binding conflicts.
        """
        # Resolve all generic leaves before applying contracts. Never repeat
        # inference recursively at each container level.
        if expected.has_generic() and (
            expected.dimensions or expected.elements or expected.collection
        ):
            self._infer(value, expected, context)
        return self._normalize(value, expected, context)

    def _infer(self, value: object, expected: ValueType, context: str) -> None:
        """Bind generic leaves without evaluating intermediate restrictions."""
        if expected.dimensions or expected.collection:
            if isinstance(value, (list, tuple, set)):
                item = expected.element() if expected.dimensions else expected.item
                if item is None:
                    raise ExecutionError("collection requires an element type")
                for child in value:
                    self._infer(child, item, context)
        elif expected.elements:
            if isinstance(value, (list, tuple)):
                for child, field_type in zip(value, expected.elements):
                    self._infer(child, field_type, context)
        elif expected.base.startswith("X"):
            root = self.environment.generic_root(expected.base)
            if self.bindings.get(root, "i") in NUMERIC_BASES - {"u"}:
                self._bind_generic(
                    expected.base, self._scalar_base(value, context), context
                )

    def _normalize(self, value: object, expected: ValueType, context: str) -> object:
        """Validate once per node using the final scalar representations."""
        if expected.dimensions:
            if not isinstance(value, list):
                raise ExecutionError(f"{context} expects {expected}, got {value!r}")
            element_type = expected.element()
            checked_array = [
                self._normalize(element, element_type, context) for element in value
            ]
            return self._finish(checked_array, expected, context)

        if expected.collection:
            if self.budget and isinstance(value, (list, tuple, set)):
                self.budget.check("collection_elements", len(value))
            if expected.item is None:
                raise ExecutionError("collection requires an element type")
            if expected.collection == "list":
                if not isinstance(value, list):
                    raise ExecutionError(f"{context} expects {expected}, got {value!r}")
                checked_list = [
                    self._normalize(element, expected.item, context)
                    for element in value
                ]
                return self._finish(checked_list, expected, context)
            if not isinstance(value, (set, list, tuple)):
                raise ExecutionError(f"{context} expects {expected}, got {value!r}")
            values = list(value)
            checked = [
                self._normalize(element, expected.item, context) for element in values
            ]
            try:
                return self._finish(set(checked), expected, context)
            except TypeError as error:
                raise ExecutionError(
                    f"{context} contains an unhashable set element"
                ) from error

        if expected.elements:
            if not isinstance(value, (list, tuple)) or len(value) != len(
                expected.elements
            ):
                raise ExecutionError(f"{context} expects {expected}, got {value!r}")
            checked_tuple = tuple(
                self._normalize(item, item_type, context)
                for item, item_type in zip(value, expected.elements)
            )
            return self._finish(checked_tuple, expected, context)

        if self.budget and isinstance(value, str):
            self.budget.check("string_chars", len(value))
        if self.budget and type(value) is int:
            self.budget.check("integer_bits", value.bit_length())
        base = expected.base
        if base.startswith("X"):
            root = self.environment.generic_root(base)
            resolved = self.bindings.get(root)
            if resolved is not None and is_bit_vector_base(resolved):
                return self._finish(
                    self._check_bit_vector(value, resolved, context), expected, context
                )
            if resolved in {"c", "s"}:
                return self._finish(
                    self._check_text(value, resolved, context), expected, context
                )
            if resolved == "u":
                return self._finish(
                    self._check_unsigned(value, context), expected, context
                )
            actual = self._scalar_base(value, context)
            self._bind_generic(base, actual, context)
            base = self.bindings[root]
        if base in {"c", "s"}:
            return self._finish(
                self._check_text(value, base, context), expected, context
            )
        if base == "u":
            return self._finish(self._check_unsigned(value, context), expected, context)
        if is_bit_vector_base(base):
            return self._finish(
                self._check_bit_vector(value, base, context), expected, context
            )
        actual = self._scalar_base(value, context)
        if base == "f" and actual in NUMERIC_BASES:
            assert isinstance(value, (int, float)) and not isinstance(value, bool)
            return self._finish(self._as_binary64(value, context), expected, context)
        if actual != base:
            raise ExecutionError(f"{context} expects type {expected}, got {value!r}")
        return self._finish(value, expected, context)

    def _finish(self, value: object, expected: ValueType, context: str) -> object:
        """Apply restrictions after structural checking and normalization."""
        if self.restriction_validator is not None:
            for restriction in expected.restrictions:
                if restriction.array_depth == 0:
                    self.restriction_validator(restriction, value, context)
        return value

    @staticmethod
    def _check_unsigned(value: object, context: str) -> int:
        """Validate one arbitrary-precision non-negative integer.

        Args:
            value: Runtime scalar supplied at a refined-integer boundary.
            context: Human-readable storage or call boundary for diagnostics.

        Returns:
            The unchanged Python integer.

        Raises:
            ExecutionError: If ``value`` is Boolean, nonintegral, or negative.
        """
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ExecutionError(
                f"{context} expects a non-negative integer, got {value!r}"
            )
        return value

    @staticmethod
    def _check_text(value: object, base: str, context: str) -> str:
        """Validate a character or string against the Unicode text profile."""
        if not isinstance(value, str):
            raise ExecutionError(f"{context} expects type {base}, got {value!r}")
        if base == "c" and len(value) != 1:
            raise ExecutionError(
                f"{context} expects one Unicode scalar value, got {value!r}"
            )
        if any(is_surrogate(character) for character in value):
            raise ExecutionError(f"{context} contains a Unicode surrogate code point")
        emoji = first_unsupported_emoji(value)
        if emoji is not None:
            raise ExecutionError(
                f"{context} contains unsupported emoji code point "
                f"U+{ord(emoji):04X}"
            )
        return value

    @staticmethod
    def _check_bit_vector(value: object, base: str, context: str) -> int:
        """Validate an integer as the exact bit pattern of an ``N.0`` value.

        Args:
            value: Runtime value supplied at a storage boundary.
            base: Canonical fixed-width bit-vector type.
            context: Human-readable operation used in diagnostics.

        Returns:
            The unchanged non-negative integer bit pattern.

        Raises:
            ExecutionError: If the value is not an integer or exceeds the width.
        """
        if isinstance(value, bool) or not isinstance(value, int):
            raise ExecutionError(f"{context} expects type {base}, got {value!r}")
        width = bit_vector_width(base)
        if value < 0 or value.bit_length() > width:
            raise ExecutionError(
                f"{context} expects a non-negative value fitting {width} bits, "
                f"got {value!r}"
            )
        return value

    def default_scalar(self, base: str) -> int | float | bool | str:
        """Return the default scalar for a concrete or generic base type.

        A generic may already have been bound by an input or a static
        constraint before result registers are initialized. Boolean generics
        must therefore default to ``False`` instead of the numeric default.
        Unresolved and numeric generics retain the language's default of zero.

        Args:
            base: Concrete or named-generic scalar base.

        Returns:
            ``False`` for a known Boolean base, ``0.0`` for ``f``, otherwise
            integer zero.
        """
        resolved = base
        if base.startswith("X"):
            root = self.environment.generic_root(base)
            resolved = self.bindings.get(root, root)
            if resolved.startswith("X"):
                requirements = self.environment.generic_requirements.get(
                    root, frozenset()
                )
                if "boolean" in requirements:
                    resolved = "b"
        if resolved == "b":
            return False
        if resolved == "c":
            return "\0"
        if resolved == "s":
            return ""
        return 0.0 if resolved == "f" else 0

    @staticmethod
    def _as_binary64(value: int | float, context: str) -> float:
        """Convert a numeric scalar to a finite binary64 value.

        Args:
            value: Previously validated integer or floating-point scalar.
            context: Human-readable operation used in diagnostics.

        Returns:
            The value represented as a finite Python float.

        Raises:
            ExecutionError: If an integer is outside the finite binary64 range.
        """
        try:
            converted = float(value)
        except (OverflowError, ValueError) as error:
            raise ExecutionError(
                f"{context} cannot convert {value!r} to a finite binary64 value"
            ) from error
        if not math.isfinite(converted):
            raise ExecutionError(
                f"{context} cannot convert {value!r} to a finite binary64 value"
            )
        return converted

    @staticmethod
    def _scalar_base(value: object, context: str) -> str:
        """Map a supported Python scalar to a Plankalkül base type.

        Args:
            value: Runtime leaf value.
            context: Human-readable operation used in diagnostics.

        Returns:
            ``b``, ``i``, ``f``, or ``s``. Refined ``u`` values use Python's
            ordinary integer representation and are checked at their boundary.

        Raises:
            ExecutionError: If ``value`` is unsupported, infinite, or NaN.
        """
        if isinstance(value, bool):
            return "b"
        if isinstance(value, int):
            return "i"
        if isinstance(value, float):
            if not math.isfinite(value):
                raise ExecutionError(
                    f"{context} requires a finite floating-point value, "
                    f"got {value!r}"
                )
            return "f"
        if isinstance(value, str):
            if any(is_surrogate(character) for character in value):
                raise ExecutionError(
                    f"{context} contains a Unicode surrogate code point"
                )
            emoji = first_unsupported_emoji(value)
            if emoji is not None:
                raise ExecutionError(
                    f"{context} contains unsupported emoji code point "
                    f"U+{ord(emoji):04X}"
                )
            return "s"
        raise ExecutionError(f"unsupported runtime value {value!r}")

    def _bind_generic(self, name: str, actual: str, context: str) -> None:
        """Reconcile a runtime scalar with a generic binding.

        Args:
            name: Generic name from the expected type.
            actual: Concrete runtime scalar base.
            context: Human-readable operation used in diagnostics.

        Raises:
            ExecutionError: If a capability constraint or previous binding is
                incompatible. Mixed numeric bindings widen to ``f``.
        """
        root = self.environment.generic_root(name)
        requirements = self.environment.generic_requirements.get(root, frozenset())
        if (
            "ordered" in requirements
            and actual not in NUMERIC_BASES | {"c", "s"}
            and not is_bit_vector_base(actual)
        ):
            raise ExecutionError(f"{context} requires generic {name} to be ordered")
        if "numeric" in requirements and actual not in NUMERIC_BASES:
            raise ExecutionError(f"{context} requires generic {name} to be numeric")
        if "integer" in requirements and actual != "i":
            raise ExecutionError(f"{context} requires generic {name} to be integer")
        if "boolean" in requirements and actual != "b":
            raise ExecutionError(f"{context} requires generic {name} to be Boolean")

        previous = self.bindings.get(root)
        if previous is None:
            self.bindings[root] = actual
        elif previous != actual:
            merged = common_base(previous, actual)
            if merged is not None:
                self.bindings[root] = merged
            else:
                raise ExecutionError(
                    f"{context} binds generic {name} as both {previous} and {actual}"
                )
