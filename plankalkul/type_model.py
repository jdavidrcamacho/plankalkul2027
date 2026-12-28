"""Structural types, contracts and checked environments."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, fields, replace
from types import MappingProxyType

from . import ast
from .errors import SemanticError

Value = int | float | bool | str | list["Value"] | tuple["Value", ...] | set["Value"]


NUMERIC_BASES = {"i", "u", "f"}


def is_bit_vector_base(base: str) -> bool:
    """Return whether ``base`` is a canonical positive-width ``N.0`` type."""
    width, separator, leaf = base.partition(".")
    return (
        separator == "."
        and leaf == "0"
        and width.isdigit()
        and not width.startswith("0")
    )


def common_base(left: str, right: str) -> str | None:
    """Return the common scalar representation, allowing numeric widening."""
    if left == right:
        return left
    if left in NUMERIC_BASES and right in NUMERIC_BASES:
        return "f" if "f" in {left, right} else "i"
    return None


def scalar_assignable(target: str, source: str) -> bool:
    """Check concrete storage compatibility before value-dependent checks."""
    return target == source or (
        source in {"i", "u"} and (target in NUMERIC_BASES or is_bit_vector_base(target))
    )


def bit_vector_width(base: str) -> int:
    """Return the positive width encoded by a canonical bit-vector base.

    Args:
        base: Type spelling previously accepted by :func:`is_bit_vector_base`.

    Returns:
        Its number of bits.

    Raises:
        ValueError: If ``base`` is not a fixed-width bit-vector type.
    """
    if not is_bit_vector_base(base):
        raise ValueError(f"invalid bit-vector type {base!r}")
    return int(base[:-2])


@dataclass(frozen=True)
class ValueType:
    """A recursive scalar, tuple, array, list, or set type used in checking.

    Attributes:
        dimensions: Outer-to-inner symbolic dimensions; empty for a scalar.
        base: Concrete or named-generic scalar base; empty for a tuple.
        elements: Ordered tuple component types; empty for a scalar.
        collection: ``list`` or ``set`` for a dynamic collection.
        item: Homogeneous dynamic-collection element type.
        alias: Complete named source type spelling retained for diagnostics.
        restrictions: Runtime predicates attached to this structural node.
        text_length: Known length of a text literal, otherwise unknown.
    """

    dimensions: tuple[str, ...]
    base: str
    elements: tuple[ValueType, ...] = ()
    collection: str = ""
    item: ValueType | None = None
    alias: str = field(default="", compare=False)
    restrictions: tuple[ast.TypeRestriction, ...] = field(default=(), compare=False)

    text_length: int | None = field(default=None, compare=False)

    @classmethod
    def from_ref(cls, reference: ast.TypeRef) -> ValueType:
        """Convert an AST annotation into a checker type.

        Args:
            reference: Parsed source annotation.

        Returns:
            An equivalent immutable checker type.
        """
        return cls(
            reference.dimensions,
            reference.name,
            tuple(cls.from_ref(element) for element in reference.elements),
            reference.collection,
            cls.from_ref(reference.item) if reference.item is not None else None,
            reference.alias,
            reference.restrictions,
        )

    def same_contract(self, other: ValueType) -> bool:
        """Compare structure and every nested restriction."""
        return self == other and self.same_restrictions(other)

    def same_restrictions(self, other: ValueType) -> bool:
        """Compare recursive storage contracts without changing structural equality."""
        return (
            self.restrictions == other.restrictions
            and len(self.elements) == len(other.elements)
            and all(
                a.same_restrictions(b) for a, b in zip(self.elements, other.elements)
            )
            and (
                self.item is None
                and other.item is None
                or self.item is not None
                and other.item is not None
                and self.item.same_restrictions(other.item)
            )
        )

    def has_generic(self) -> bool:
        """Return whether runtime widening can affect this type."""
        return (
            self.base.startswith("X")
            or any(t.has_generic() for t in self.elements)
            or (self.item is not None and self.item.has_generic())
        )

    def has_restrictions(self) -> bool:
        """Return whether any structural component has a named restriction."""
        return bool(
            self.restrictions
            or any(item.has_restrictions() for item in self.elements)
            or self.item is not None
            and self.item.has_restrictions()
        )

    def element(self) -> ValueType:
        """Return the residual type selected by one array index.

        Returns:
            A type with its outermost dimension removed.

        Raises:
            SemanticError: If this is already a scalar type.
        """
        if self.dimensions:
            return ValueType(
                self.dimensions[1:],
                self.base,
                self.elements,
                self.collection,
                self.item,
                restrictions=tuple(
                    replace(rule, array_depth=rule.array_depth - 1)
                    for rule in self.restrictions
                    if rule.array_depth > 0
                ),
            )
        if self.collection == "list":
            assert self.item is not None
            return self.item
        if self.collection == "set":
            raise SemanticError(f"cannot index unordered set type {self}")
        if is_bit_vector_base(self.base):
            return ValueType((), "b")
        if self.base == "s":
            return ValueType((), "c")
        raise SemanticError(f"cannot index scalar type {self}")

    def __str__(self) -> str:
        """Return the source-like spelling of this type.

        Returns:
            A scalar base or ``*``-joined dimensions followed by the base.
        """
        if self.alias:
            return self.alias
        if self.collection:
            assert self.item is not None
            leaf = f"{self.collection.upper()}<{self.item}>"
        elif self.elements:
            leaf = f"({', '.join(str(element) for element in self.elements)})"
        else:
            leaf = self.base
        prefix = "*".join(self.dimensions)
        return f"{prefix}*{leaf}" if prefix else leaf


@dataclass(frozen=True)
class TypeEnvironment:
    """The checked register and generic types for one program.

    Attributes:
        registers: Complete type of every referenced register.
        aliases: Generic names mapped to their canonical names.
        concrete_generics: Statically known generic bindings.
        generic_requirements: Runtime constraints for unresolved generics.
        dimension_aliases: Dimension names mapped to statically equal names.
        expression_types: Inferred types keyed by node identity in the checked AST.
    """

    registers: Mapping[str, ValueType]
    aliases: Mapping[str, str]
    concrete_generics: Mapping[str, str]
    generic_requirements: Mapping[str, frozenset[str]]
    dimension_aliases: Mapping[str, str]
    expression_types: Mapping[int, ValueType] = field(
        default_factory=dict, compare=False, repr=False
    )

    def __post_init__(self) -> None:
        """Freeze owned snapshots, including bindings and expression metadata."""
        for member in fields(self):
            data = getattr(self, member.name)
            object.__setattr__(self, member.name, MappingProxyType(dict(data)))

    def variable_type(self, variable: ast.Variable) -> ValueType:
        """Return the residual type of a checked variable occurrence.

        Args:
            variable: Complete or indexed variable occurrence.

        Returns:
            Type remaining after all indexes; dimensions are always ``u``.
        """
        if not variable.name[0] in "VZR":
            return ValueType((), "u")
        result = self.registers[variable.name]
        for access in variable.accesses:
            if access.index is not None:
                if result.dimensions:
                    result = result.element()
                elif result.elements:
                    assert isinstance(access.index, ast.Number)
                    assert isinstance(access.index.value, int)
                    result = result.elements[access.index.value]
                else:
                    result = result.element()
        return result

    def generic_root(self, name: str) -> str:
        """Return the canonical name of a generic type.

        Args:
            name: Generic name from an annotation.

        Returns:
            Its canonical alias target, or ``name`` if it has none.
        """
        return self.aliases.get(name, name)

    def dimension_root(self, name: str) -> str:
        """Return the canonical name of a symbolic array dimension.

        Args:
            name: Dimension name from an annotation or expression.

        Returns:
            Its statically unified representative, or ``name`` when unconstrained.
        """
        return self.dimension_aliases.get(name, name)
