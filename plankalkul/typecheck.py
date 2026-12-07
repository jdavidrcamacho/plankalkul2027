"""Static and runtime checks for type annotations."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from . import ast
from .errors import ExecutionError, SemanticError
from .text import first_unsupported_emoji, is_surrogate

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


@dataclass
class GenericSolver:
    """Unify named generic types and record their required capabilities.

    Attributes:
        parent: Union-find parent links for generic names.
        concrete: Concrete bindings keyed by canonical generic names.
        requirements: Numeric, integer, Boolean, or ordered constraints by name.
    """

    parent: dict[str, str] = field(default_factory=dict)
    concrete: dict[str, str] = field(default_factory=dict)
    requirements: dict[str, set[str]] = field(default_factory=dict)

    def _add(self, name: str) -> None:
        """Initialize union-find state for a generic name when needed.

        Args:
            name: Potential generic base name.
        """
        if name.startswith("X") and name not in self.parent:
            self.parent[name] = name
            self.requirements[name] = set()

    def find(self, name: str) -> str:
        """Return the representative for a generic type name.

        Args:
            name: Generic name to canonicalize.

        Returns:
            Its union-find root after path compression.
        """
        self._add(name)
        parent = self.parent[name]
        if parent != name:
            self.parent[name] = self.find(parent)
        return self.parent[name]

    def union(self, left: str, right: str, context: str) -> str:
        """Unify two generic type names.

        Args:
            left: First generic name.
            right: Second generic name.
            context: Human-readable operation used in diagnostics.

        Returns:
            The canonical name of the combined generic.

        Raises:
            SemanticError: If existing bindings or constraints conflict.
        """
        left_root = self.find(left)
        right_root = self.find(right)
        if left_root == right_root:
            return left_root

        self.parent[right_root] = left_root
        self.requirements[left_root].update(self.requirements.pop(right_root))
        left_base = self.concrete.get(left_root)
        right_base = self.concrete.pop(right_root, None)
        if left_base is not None and right_base is not None:
            self.concrete[left_root] = self._merge_concrete(
                left_base, right_base, context
            )
        elif right_base is not None:
            self.concrete[left_root] = right_base
        self._check_requirements(left_root, context)
        return left_root

    def bind(self, generic: str, concrete: str, context: str) -> None:
        """Bind a generic type to a concrete scalar type.

        Args:
            generic: Generic name to bind.
            concrete: Concrete scalar base type.
            context: Human-readable operation used in diagnostics.

        Raises:
            SemanticError: If the binding conflicts with prior information.
        """
        root = self.find(generic)
        previous = self.concrete.get(root)
        self.concrete[root] = (
            concrete
            if previous is None
            else self._merge_concrete(previous, concrete, context)
        )
        self._check_requirements(root, context)

    def require(self, generic: str, requirement: str, context: str) -> None:
        """Require a generic type to be numeric, integral, Boolean, or ordered.

        Args:
            generic: Generic name being constrained.
            requirement: ``numeric``, ``integer``, ``boolean``, or ``ordered``.
            context: Human-readable operation used in diagnostics.

        Raises:
            SemanticError: If requirements or a concrete binding conflict.
        """
        root = self.find(generic)
        self.requirements[root].add(requirement)
        self._check_requirements(root, context)

    def resolved(self, base: str) -> str:
        """Return a concrete binding or canonical generic name.

        Args:
            base: Concrete or generic scalar base.

        Returns:
            Its known concrete binding, canonical generic, or unchanged base.
        """
        if not base.startswith("X"):
            return base
        root = self.find(base)
        return self.concrete.get(root, root)

    def canonical(self, base: str) -> str:
        """Return the representative without replacing it by its binding.

        Args:
            base: Concrete or generic scalar base.

        Returns:
            The generic root, or ``base`` itself when it is concrete.
        """
        return self.find(base) if base.startswith("X") else base

    def normalized_requirements(self) -> dict[str, frozenset[str]]:
        """Return requirements keyed by canonical generic names.

        Returns:
            An immutable constraint set for every encountered generic alias.
        """
        return {
            name: frozenset(self.requirements[self.find(name)]) for name in self.parent
        }

    def normalized_concrete(self) -> dict[str, str]:
        """Return concrete bindings keyed by canonical generic names.

        Returns:
            Known concrete bindings with aliases collapsed.
        """
        result: dict[str, str] = {}
        for name in self.parent:
            root = self.find(name)
            if root in self.concrete:
                result[root] = self.concrete[root]
        return result

    def _check_requirements(self, root: str, context: str) -> None:
        """Check accumulated requirements and any concrete binding.

        Args:
            root: Canonical generic name.
            context: Human-readable operation used in diagnostics.

        Raises:
            SemanticError: If requirements conflict or a concrete type violates them.
        """
        requirements = self.requirements[root]
        if "boolean" in requirements and "ordered" in requirements:
            raise SemanticError(
                f"generic type {root!r} cannot be both ordered and Boolean"
            )
        if "boolean" in requirements and requirements & {"numeric", "integer"}:
            raise SemanticError(
                f"generic type {root!r} cannot be both numeric and Boolean"
            )
        concrete = self.concrete.get(root)
        if concrete is None:
            return
        if (
            "ordered" in requirements
            and concrete not in NUMERIC_BASES | {"c", "s"}
            and not is_bit_vector_base(concrete)
        ):
            raise SemanticError(f"{context} requires an ordered type, got {concrete}")
        if "numeric" in requirements and concrete not in NUMERIC_BASES:
            raise SemanticError(f"{context} requires a numeric type, got {concrete}")
        if "integer" in requirements and concrete not in {"i", "u"}:
            raise SemanticError(f"{context} requires an integer type, got {concrete}")
        if "boolean" in requirements and concrete != "b":
            raise SemanticError(f"{context} requires type b, got {concrete}")

    @staticmethod
    def _merge_concrete(left: str, right: str, context: str) -> str:
        """Merge compatible concrete bindings, widening numeric types.

        Args:
            left: Existing concrete scalar base.
            right: New concrete scalar base.
            context: Human-readable operation used in diagnostics.

        Returns:
            The shared base, ``i`` for mixed ``i`` and ``u``, or ``f`` when a
            floating-point type participates.

        Raises:
            SemanticError: If the bases are incompatible.
        """
        if left == right:
            return left
        if {left, right} <= {"i", "u"}:
            return "i"
        if left in NUMERIC_BASES and right in NUMERIC_BASES:
            return "f"
        raise SemanticError(f"{context} has incompatible types {left} and {right}")


@dataclass
class DimensionSolver:
    """Unify symbolic array dimensions that an operation requires to match.

    Attributes:
        parent: Union-find parent links for dimension names.
    """

    parent: dict[str, str] = field(default_factory=dict)

    def add(self, name: str) -> None:
        """Initialize one symbolic dimension when needed.

        Args:
            name: Source-level or call-scoped dimension name.
        """
        if name not in self.parent:
            self.parent[name] = name

    def find(self, name: str) -> str:
        """Return a dimension's canonical representative.

        Args:
            name: Dimension name to canonicalize.

        Returns:
            Its union-find root after path compression.
        """
        self.add(name)
        parent = self.parent[name]
        if parent != name:
            self.parent[name] = self.find(parent)
        return self.parent[name]

    def union(self, left: str, right: str) -> str:
        """Record that two symbolic dimensions must have equal sizes.

        Args:
            left: First dimension name.
            right: Second dimension name.

        Returns:
            The canonical name of the combined constraint class.
        """
        left_root = self.find(left)
        right_root = self.find(right)
        if left_root != right_root:
            self.parent[right_root] = left_root
        return left_root

    def aliases(self) -> dict[str, str]:
        """Return every known dimension mapped to its canonical name."""
        return {name: self.find(name) for name in self.parent}


@dataclass(frozen=True)
class TypeEnvironment:
    """The checked register and generic types for one program.

    Attributes:
        registers: Complete type of every referenced register.
        aliases: Generic names mapped to their canonical names.
        concrete_generics: Statically known generic bindings.
        generic_requirements: Runtime constraints for unresolved generics.
        dimension_aliases: Dimension names mapped to statically equal names.
    """

    registers: dict[str, ValueType]
    aliases: dict[str, str]
    concrete_generics: dict[str, str]
    generic_requirements: dict[str, frozenset[str]]
    dimension_aliases: dict[str, str]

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


class TypeChecker:
    """Check all annotations and typed operations in a program AST.

    Attributes:
        program: Program being checked.
        registers: Complete register types discovered during collection.
        generics: Solver accumulating generic equality and capability constraints.
    """

    def __init__(self, program: ast.Program):
        """Initialize a checker for one program.

        Args:
            program: Role-valid parsed program to type-check.
        """
        self.program = program
        self.registers: dict[str, ValueType] = {}
        self.generics = GenericSolver()
        self.dimensions = DimensionSolver()
        self.loop_scopes: list[dict[str, ValueType]] = []
        self.call_argument_types: dict[int, ValueType] = {}
        self.checked_restrictions: set[int] = set()

    def check(self) -> TypeEnvironment:
        """Check the whole program and return its type environment.

        Returns:
            Canonical register types, generic aliases, bindings, and constraints.

        Raises:
            SemanticError: If an annotation or typed operation is invalid.
        """
        self._check_type_definitions()
        self._collect_program(self.program)
        self._statement(self.program.body)
        return self.environment()

    def environment(self) -> TypeEnvironment:
        """Return an environment reflecting the checker's current constraints.

        Call analysis may add constraints to a plan's generics after its body
        has been checked.  Rebuilding the environment keeps those propagated
        call-signature constraints available to callers and to runtime checks.

        Returns:
            Canonical register types, generic aliases, bindings, and constraints.
        """
        aliases = {name: self.generics.canonical(name) for name in self.generics.parent}
        return TypeEnvironment(
            {
                name: self._canonical_dimensions(value_type)
                for name, value_type in self.registers.items()
            },
            aliases,
            self.generics.normalized_concrete(),
            self.generics.normalized_requirements(),
            self.dimensions.aliases(),
        )

    def _canonical_dimensions(self, value_type: ValueType) -> ValueType:
        """Replace all dimensions in a recursive type with solved aliases."""
        return ValueType(
            tuple(self.dimensions.find(name) for name in value_type.dimensions),
            value_type.base,
            tuple(
                self._canonical_dimensions(element) for element in value_type.elements
            ),
            value_type.collection,
            (
                self._canonical_dimensions(value_type.item)
                if value_type.item is not None
                else None
            ),
            value_type.alias,
            value_type.restrictions,
        )

    def _check_type_definitions(self) -> None:
        """Validate every named type, including declarations never used by a plan."""
        for definition in self.program.type_definitions:
            self._check_supported(definition.target)
            self._collect_dimensions(definition.target)
            self._check_restrictions_in_ref(definition.target)
            if definition.predicate is None:
                continue
            value_type = ValueType.from_ref(definition.target)
            self._validate_restriction_expression(
                ast.TypeRestriction(
                    definition.name, definition.target, definition.predicate
                ),
                value_type,
            )

    def _check_restrictions_in_ref(self, reference: ast.TypeRef) -> None:
        """Statically validate restrictions embedded in one expanded type."""
        for restriction in reference.restrictions:
            marker = id(restriction)
            if marker in self.checked_restrictions:
                continue
            self.checked_restrictions.add(marker)
            self._validate_restriction_expression(
                restriction, ValueType.from_ref(restriction.value_type)
            )
        for element in reference.elements:
            self._check_restrictions_in_ref(element)
        if reference.item is not None:
            self._check_restrictions_in_ref(reference.item)

    def _validate_restriction_expression(
        self, restriction: ast.TypeRestriction, value_type: ValueType
    ) -> None:
        """Require a restriction to be a Boolean expression over ``value``."""
        self._validate_restriction_names(restriction.predicate, {"value"})
        self.loop_scopes.append({"value": value_type})
        try:
            self._collect_expression(restriction.predicate)
            predicate_type = self._expression(restriction.predicate)
            self._require_boolean(predicate_type, f"restriction {restriction.name!r}")
        finally:
            self.loop_scopes.pop()

    def _validate_restriction_names(
        self, expression: ast.Expression, allowed: set[str]
    ) -> None:
        """Reject references to registers or names outside a predicate scope."""
        if isinstance(expression, ast.ConstantReference):
            raise SemanticError(
                "type restrictions may reference only the implicit 'value' "
                "binding and local predicate bindings"
            )
        if isinstance(expression, ast.Variable):
            if expression.name not in allowed:
                raise SemanticError(
                    "type restrictions may reference only the implicit 'value' "
                    "binding and local predicate bindings; got "
                    f"{expression.name!r}"
                )
            for access in expression.accesses:
                if access.index is not None:
                    self._validate_restriction_names(access.index, allowed)
            return
        if isinstance(expression, ast.TupleValue):
            children = expression.items
        elif isinstance(expression, ast.ArrayConstruction):
            children = (*expression.sizes, expression.initializer)
        elif isinstance(expression, ast.CollectionLiteral):
            children = expression.items
        elif isinstance(expression, (ast.CollectionOperation, ast.TypePredicate)):
            children = expression.arguments
        elif isinstance(expression, ast.PredicateExpression):
            self._validate_restriction_names(expression.collection, allowed)
            self._validate_restriction_names(
                expression.predicate, allowed | {expression.variable.name}
            )
            return
        elif isinstance(expression, ast.Unary):
            children = (expression.operand,)
        elif isinstance(expression, ast.Length):
            children = (expression.array,)
        elif isinstance(expression, ast.Binary):
            children = (expression.left, expression.right)
        else:
            children = ()
        for child in children:
            self._validate_restriction_names(child, allowed)

    def expression_type(self, expression: ast.Expression) -> ValueType:
        """Return the checked type of an expression in this plan.

        Args:
            expression: Expression belonging to the checked plan.

        Returns:
            Its inferred scalar, tuple, or array type.
        """
        remembered = self.call_argument_types.get(id(expression))
        return remembered if remembered is not None else self._expression(expression)

    def variable_type(self, variable: ast.Variable) -> ValueType:
        """Return the checked residual type of a variable occurrence.

        Args:
            variable: Variable belonging to the checked plan.

        Returns:
            Its type after any indexes.
        """
        return self._variable(variable)

    def _collect_program(self, program: ast.Program) -> None:
        """Collect complete register types from an entire program.

        Args:
            program: Program whose interface and body are traversed.
        """
        for variable in (*program.inputs, *program.outputs):
            self._collect_variable(variable)
        self._collect_statement(program.body)

    def _collect_statement(self, statement: ast.Statement) -> None:
        """Collect register annotations recursively from a statement.

        Args:
            statement: Statement subtree to traverse.
        """
        if isinstance(statement, ast.Block):
            for child in statement.statements:
                self._collect_statement(child)
            return
        if isinstance(statement, ast.Display):
            self._collect_expression(statement.value)
            return
        if isinstance(statement, ast.Assignment):
            self._collect_expression(statement.value)
            self._collect_variable(statement.target)
            return
        if isinstance(statement, ast.Call):
            for argument in statement.arguments:
                self._collect_expression(argument)
            for target in statement.targets:
                self._collect_variable(target)
            return
        if isinstance(statement, ast.Fin):
            return
        if isinstance(statement, ast.If):
            self._collect_expression(statement.condition)
            self._collect_statement(statement.body)
            return
        if isinstance(statement, ast.While):
            self._collect_statement(statement.body)
            return
        if isinstance(statement, ast.For):
            for argument in statement.arguments:
                self._collect_expression(argument)
            if statement.variable is not None:
                self._collect_variable(statement.variable)
            self._collect_statement(statement.body)

    def _collect_expression(self, expression: ast.Expression) -> None:
        """Collect register annotations recursively from an expression.

        Args:
            expression: Expression subtree to traverse.
        """
        if isinstance(expression, ast.Variable):
            self._collect_variable(expression)
        elif isinstance(expression, ast.TupleValue):
            for item in expression.items:
                self._collect_expression(item)
        elif isinstance(expression, ast.ArrayConstruction):
            self._check_supported(expression.type)
            self._collect_dimensions(expression.type)
            self._check_restrictions_in_ref(expression.type)
            for item in (*expression.sizes, expression.initializer):
                self._collect_expression(item)
        elif isinstance(expression, ast.CollectionLiteral):
            self._check_supported(expression.item_type)
            self._collect_dimensions(expression.item_type)
            self._check_restrictions_in_ref(expression.item_type)
            for item in expression.items:
                self._collect_expression(item)
        elif isinstance(expression, (ast.CollectionOperation, ast.TypePredicate)):
            for argument in expression.arguments:
                self._collect_expression(argument)
        elif isinstance(expression, ast.PredicateExpression):
            self._collect_expression(expression.collection)
            self._collect_expression(expression.predicate)
        elif isinstance(expression, ast.Unary):
            self._collect_expression(expression.operand)
        elif isinstance(expression, ast.Length):
            self._collect_expression(expression.array)
        elif isinstance(expression, ast.Binary):
            self._collect_expression(expression.left)
            self._collect_expression(expression.right)

    def _collect_variable(self, variable: ast.Variable) -> None:
        """Record and reconcile a variable's complete annotation.

        Args:
            variable: Variable occurrence to inspect.

        Raises:
            SemanticError: If its type is unsupported or conflicts with a prior
                complete annotation for the same register.
        """
        for access in variable.accesses:
            self._check_supported(access.type)
            self._collect_dimensions(access.type)
            self._check_restrictions_in_ref(access.type)
            if access.index is not None:
                self._collect_expression(access.index)

        if not variable.name[0] in "VZR":
            return
        if len(variable.accesses) == 1 and variable.accesses[0].index is None:
            annotation = ValueType.from_ref(variable.accesses[0].type)
            previous = self.registers.get(variable.name)
            if previous is not None and previous != annotation:
                raise SemanticError(
                    f"register {variable.name!r} has inconsistent annotations "
                    f"{previous} and {annotation}"
                )
            if previous is not None and not previous.same_restrictions(annotation):
                raise SemanticError(
                    f"register {variable.name!r} has inconsistent restriction "
                    "annotations"
                )
            self.registers[variable.name] = annotation

    def _collect_dimensions(self, reference: ast.TypeRef) -> None:
        """Register every symbolic dimension in a recursive annotation."""
        for name in reference.dimensions:
            self.dimensions.add(name)
        for element in reference.elements:
            self._collect_dimensions(element)
        if reference.item is not None:
            self._collect_dimensions(reference.item)

    @staticmethod
    def _check_supported(reference: ast.TypeRef) -> None:
        """Reject parsed base types not yet implemented by the checker.

        Args:
            reference: Type annotation to inspect.

        Raises:
            SemanticError: If a recursively contained annotation is unsupported.
        """
        for element in reference.elements:
            TypeChecker._check_supported(element)
        if reference.collection not in {"", "list", "set"}:
            raise SemanticError(f"unsupported collection type {reference.collection!r}")
        if reference.collection and reference.item is None:
            raise SemanticError(
                f"collection type {reference.collection!r} requires an item type"
            )
        if reference.item is not None:
            TypeChecker._check_supported(reference.item)
        if reference.collection == "set":
            assert reference.item is not None
            TypeChecker._check_hashable_reference(reference.item)

    @staticmethod
    def _check_hashable_reference(reference: ast.TypeRef) -> None:
        """Require a source type to have hashable finite set values."""
        if reference.dimensions or reference.collection:
            raise SemanticError("set elements cannot be arrays, lists, or sets")
        for element in reference.elements:
            TypeChecker._check_hashable_reference(element)

    def _statement(self, statement: ast.Statement) -> ValueType | None:
        """Type-check one statement subtree and infer its produced type.

        Args:
            statement: Statement to check.

        Returns:
            Type of its final produced value, or ``None`` for an empty block.

        Raises:
            SemanticError: If any typed statement rule is violated.
        """
        if isinstance(statement, ast.Block):
            result = None
            for child in statement.statements:
                result = self._statement(child)
            return result
        if isinstance(statement, ast.Display):
            self._expression(statement.value)
            return None
        if isinstance(statement, ast.Assignment):
            value_type = self._expression(statement.value)
            target_type = self._variable(statement.target)
            self._assignable(target_type, value_type, "assignment")
            return value_type
        if isinstance(statement, ast.Call):
            for argument in statement.arguments:
                argument_type = self._expression(argument)
                self.call_argument_types[id(argument)] = argument_type
            for target in statement.targets:
                self._variable(target)
            return None
        if isinstance(statement, ast.Fin):
            return None
        if isinstance(statement, ast.If):
            self._require_boolean(self._expression(statement.condition), "condition")
            self._statement(statement.body)
            return ValueType((), "b")
        if isinstance(statement, ast.While):
            if not isinstance(statement.body, ast.Block):
                raise SemanticError("W requires a guarded block")
            for clause in statement.body.statements:
                if not isinstance(clause, (ast.If, ast.Fin)):
                    raise SemanticError(
                        "W body may contain only guarded commands and Fin"
                    )
                self._statement(clause)
            return None
        if isinstance(statement, ast.For):
            if statement.operator not in {"W0", "W1", "W2", "W3", "W4", "W5"}:
                raise SemanticError(
                    f"unsupported structured iteration {statement.operator!r}"
                )
            argument_types = [
                self._expression(argument) for argument in statement.arguments
            ]
            expected_arguments = 2 if statement.operator in {"W3", "W4", "W5"} else 1
            if len(argument_types) != expected_arguments:
                raise SemanticError(
                    f"{statement.operator} requires {expected_arguments} expression(s)"
                )
            if statement.operator == "W0":
                self._require_integer(argument_types[0], "W0 expression")
                return self._statement(statement.body)

            yielded_type: ValueType
            numeric_iteration = False
            if statement.operator in {"W1", "W2"}:
                iterable_type = argument_types[0]
                if iterable_type.dimensions:
                    yielded_type = iterable_type.element()
                elif iterable_type.collection == "list":
                    assert iterable_type.item is not None
                    yielded_type = iterable_type.item
                elif iterable_type.collection == "set":
                    raise SemanticError(
                        f"{statement.operator} cannot traverse an unordered set"
                    )
                elif iterable_type.base == "s":
                    yielded_type = ValueType((), "c")
                else:
                    self._require_integer(
                        iterable_type, f"{statement.operator} expression"
                    )
                    yielded_type = ValueType((), "u")
                    numeric_iteration = True
            else:
                for position, endpoint_type in enumerate(argument_types, 1):
                    self._require_integer(
                        endpoint_type,
                        f"{statement.operator} endpoint {position}",
                    )
                yielded_type = ValueType(
                    (),
                    "u" if all(item.base == "u" for item in argument_types) else "i",
                )
                numeric_iteration = True

            assert statement.variable is not None
            if statement.variable.name.startswith("Z"):
                target_type = self._variable(statement.variable)
                if numeric_iteration:
                    self._require_integer(
                        target_type, f"{statement.operator} loop variable"
                    )
                else:
                    self._same_type(
                        target_type,
                        yielded_type,
                        f"{statement.operator} loop variable",
                    )
                return self._statement(statement.body)

            self.loop_scopes.append({statement.variable.name: yielded_type})
            try:
                return self._statement(statement.body)
            finally:
                self.loop_scopes.pop()
        raise SemanticError(f"unsupported statement {type(statement).__name__}")

    def _expression(self, expression: ast.Expression) -> ValueType:
        """Type-check an expression and infer its result type.

        Args:
            expression: Expression subtree to check.

        Returns:
            Its scalar, tuple, or array type.

        Raises:
            SemanticError: If an operand or operator is invalid.
        """
        if isinstance(expression, ast.ConstantReference):
            return ValueType((), "f")
        if isinstance(expression, ast.Number):
            return ValueType((), "f" if isinstance(expression.value, float) else "i")
        if isinstance(expression, ast.Boolean):
            return ValueType((), "b")
        if isinstance(expression, ast.Character):
            self._check_text_literal(expression.value, "c")
            return ValueType((), "c")
        if isinstance(expression, ast.String):
            self._check_text_literal(expression.value, "s")
            return ValueType((), "s", text_length=len(expression.value))
        if isinstance(expression, ast.TupleValue):
            return ValueType(
                (), "", tuple(self._expression(x) for x in expression.items)
            )
        if isinstance(expression, ast.ArrayConstruction):
            result = ValueType.from_ref(expression.type)
            if not result.dimensions or len(expression.sizes) != len(result.dimensions):
                raise SemanticError("array construction needs one size per dimension")
            leaf = result
            for size in expression.sizes:
                self._require_integer(self._expression(size), "array size")
                leaf = leaf.element()
            self._assignable(
                leaf, self._expression(expression.initializer), "array initializer"
            )
            return result
        if isinstance(expression, ast.CollectionLiteral):
            item_type = ValueType.from_ref(expression.item_type)
            if expression.kind == "set":
                self._require_hashable(item_type, "set element type")
            for item in expression.items:
                self._assignable(
                    item_type,
                    self._expression(item),
                    f"{expression.kind} literal",
                )
            return ValueType((), "", (), expression.kind, item_type)
        if isinstance(expression, ast.TypePredicate):
            if (
                expression.operator
                not in {"is_string", "is_bool", "is_float", "is_integer"}
                or len(expression.arguments) != 1
            ):
                raise SemanticError("invalid type predicate: expected one argument")
            self._expression(expression.arguments[0])
            return ValueType((), "b")
        if isinstance(expression, ast.CollectionOperation):
            return self._collection_operation(expression)
        if isinstance(expression, ast.PredicateExpression):
            collection_type = self._expression(expression.collection)
            item_type = self._collection_item(
                collection_type, f"{expression.operator.upper()}()"
            )
            self.loop_scopes.append({expression.variable.name: item_type})
            try:
                predicate_type = self._expression(expression.predicate)
                self._require_boolean(
                    predicate_type, f"{expression.operator.upper()}() predicate"
                )
            finally:
                self.loop_scopes.pop()
            if expression.operator in {"forall", "exists"}:
                return ValueType((), "b")
            if expression.operator == "select_one":
                return item_type
            if expression.operator == "select_all":
                return collection_type
            raise SemanticError(
                f"unsupported predicate operation {expression.operator!r}"
            )
        if isinstance(expression, ast.Variable):
            return self._variable(expression)
        if isinstance(expression, ast.Unary):
            operand = self._expression(expression.operand)
            if expression.operator == "!":
                self._require_boolean(operand, "operator '!'")
                return ValueType((), "b")
            if expression.operator == "-":
                base = self.generics.resolved(operand.base)
                if operand.dimensions or not is_bit_vector_base(base):
                    self._require_numeric(operand, "unary '-'")
                if base == "u":
                    return ValueType((), "i")
                return operand
        if isinstance(expression, ast.Length):
            array = self._expression(expression.array)
            if not array.dimensions and array.base != "s" and not array.collection:
                raise SemanticError(
                    f"N() requires an array or string, got {array}; dynamic lists "
                    "and sets are also accepted"
                )
            return ValueType((), "u")
        if isinstance(expression, ast.Binary):
            left = self._expression(expression.left)
            right = self._expression(expression.right)
            if expression.operator == "in":
                item_type = self._collection_item(right, "operator 'in'")
                self._comparable(left, item_type, "operator 'in'")
                return ValueType((), "b")
            if expression.operator in {"=", "!="}:
                self._comparable(left, right, f"operator {expression.operator!r}")
                return ValueType((), "b")
            if expression.operator in {"<", ">", "<=", ">="}:
                if self._text_pair(left, right):
                    return ValueType((), "b")
                if any(
                    self.generics.resolved(item.base).startswith("X")
                    for item in (left, right)
                ):
                    context = f"operator {expression.operator!r}"
                    self._require_ordered(left, context)
                    self._require_ordered(right, context)
                    self._comparable(left, right, context)
                    return ValueType((), "b")
                self._numeric_pair(left, right, f"operator {expression.operator!r}")
                return ValueType((), "b")
            if expression.operator in {"&", "|"}:
                context = f"operator {expression.operator!r}"
                self._require_boolean(left, context)
                self._require_boolean(right, context)
                return ValueType((), "b")
            if expression.operator in {"+", "-", "*", "/"}:
                if expression.operator == "+" and self._text_pair(
                    left, right, allow_mixed=True
                ):
                    return ValueType((), "s")
                result = self._numeric_pair(
                    left, right, f"operator {expression.operator!r}"
                )
                if expression.operator == "/" and not is_bit_vector_base(result.base):
                    return ValueType((), "f")
                if expression.operator == "-" and result.base == "u":
                    return ValueType((), "i")
                return result
        raise SemanticError(f"unsupported expression {type(expression).__name__}")

    def _collection_operation(self, expression: ast.CollectionOperation) -> ValueType:
        """Type-check a named collection operation and return its result type."""
        arities = {
            "length": 1,
            "first": 1,
            "last": 1,
            "minimum": 1,
            "maximum": 1,
            "insert": 3,
            "concat": 2,
        }
        expected = arities.get(expression.operator)
        if expected is None:
            raise SemanticError(
                f"unsupported collection operation {expression.operator!r}"
            )
        if len(expression.arguments) != expected:
            raise SemanticError(
                f"{expression.operator.upper()}() requires {expected} argument(s), got "
                f"{len(expression.arguments)}"
            )
        arguments = [self._expression(argument) for argument in expression.arguments]
        operator = expression.operator
        if operator == "length":
            self._collection_item(arguments[0], "LENGTH()")
            return ValueType((), "u")
        if operator in {"first", "last", "minimum", "maximum"}:
            item_type = self._collection_item(
                arguments[0],
                f"{operator.upper()}()",
                required_kind=("list" if operator in {"first", "last"} else None),
            )
            if operator in {"minimum", "maximum"}:
                self._require_ordered(item_type, f"{operator.upper()}()")
            return item_type
        if operator == "insert":
            item_type = self._collection_item(
                arguments[0], "INSERT()", required_kind="list"
            )
            self._require_integer(arguments[1], "INSERT() index")
            self._assignable(item_type, arguments[2], "INSERT() value")
            return arguments[0]
        if operator == "concat":
            self._collection_item(arguments[0], "CONCAT()")
            self._collection_item(arguments[1], "CONCAT()")
            self._same_type(arguments[0], arguments[1], "CONCAT()")
            return arguments[0]
        raise SemanticError(f"unsupported collection operation {operator!r}")

    @staticmethod
    def _collection_item(
        value_type: ValueType, context: str, required_kind: str | None = None
    ) -> ValueType:
        """Return a dynamic collection's item type or reject another value."""
        if (
            value_type.dimensions
            or not value_type.collection
            or value_type.item is None
        ):
            expected = required_kind or "list or set"
            raise SemanticError(f"{context} requires a {expected}, got {value_type}")
        if required_kind is not None and value_type.collection != required_kind:
            raise SemanticError(
                f"{context} requires a {required_kind}, got {value_type}"
            )
        return value_type.item

    def _require_hashable(self, value_type: ValueType, context: str) -> None:
        """Reject set elements without a stable structural hash representation."""
        if value_type.dimensions or value_type.collection:
            raise SemanticError(
                f"{context} cannot contain arrays, lists, or sets: {value_type}"
            )
        for element in value_type.elements:
            self._require_hashable(element, context)

    def _require_ordered(self, value_type: ValueType, context: str) -> None:
        """Require a scalar numeric or text element for minimum/maximum."""
        if value_type.dimensions or value_type.elements or value_type.collection:
            raise SemanticError(f"{context} requires ordered scalar items")
        base = self.generics.resolved(value_type.base)
        if base.startswith("X"):
            self.generics.require(base, "ordered", context)
            return
        if base in {"c", "s"} or is_bit_vector_base(base):
            return
        self._require_numeric(value_type, context)

    @staticmethod
    def _check_text_literal(value: str, base: str) -> None:
        """Validate text embedded in a directly constructed AST.

        Args:
            value: Literal value from an AST node.
            base: Declared literal type, either ``c`` or ``s``.

        Raises:
            SemanticError: If the AST bypasses source-level text validation.
        """
        if not isinstance(value, str):
            raise SemanticError(f"{base} literal value must be text")
        if base == "c" and len(value) != 1:
            raise SemanticError(
                "character literals must contain exactly one Unicode scalar value"
            )
        if any(is_surrogate(character) for character in value):
            raise SemanticError("text literals cannot contain Unicode surrogates")
        if first_unsupported_emoji(value) is not None:
            raise SemanticError("emoji are not supported in text literals")

    def _variable(self, variable: ast.Variable) -> ValueType:
        """Validate a variable annotation chain and return its residual type.

        Args:
            variable: Complete or indexed variable occurrence.

        Returns:
            Type remaining after all indexes.

        Raises:
            SemanticError: If the register lacks a complete type or an access
                annotation disagrees with the expected residual type.
        """
        if not variable.name[0] in "VZR":
            for scope in reversed(self.loop_scopes):
                if variable.name in scope:
                    return self._accessed_type(variable, scope[variable.name])
            if variable.name not in self.dimensions.parent:
                raise SemanticError(
                    f"name {variable.name!r} is not a dimension or active lexical "
                    "loop variable"
                )
            return ValueType((), "u")
        try:
            result = self.registers[variable.name]
        except KeyError as error:
            raise SemanticError(
                f"register {variable.name!r} has no complete type annotation"
            ) from error

        return self._accessed_type(variable, result)

    def _accessed_type(self, variable: ast.Variable, result: ValueType) -> ValueType:
        """Apply a variable's annotation and index chain to a complete type.

        Args:
            variable: Register, dimension, or lexical loop-value occurrence.
            result: Complete type before applying the occurrence's accesses.

        Returns:
            Residual type after every validated access.

        Raises:
            SemanticError: If an access cannot select from ``result`` or its
                annotation does not describe the selected type.
        """
        if len(variable.accesses) > 1 and any(
            access.index is None for access in variable.accesses
        ):
            raise SemanticError(
                f"register {variable.name!r} has an invalid access annotation chain"
            )

        for access in variable.accesses:
            if access.index is None:
                annotation = ValueType.from_ref(access.type)
                if annotation != result:
                    raise SemanticError(
                        f"register {variable.name!r} is annotated {annotation}, "
                        f"expected {result}"
                    )
                continue
            index_type = self._expression(access.index)
            self._require_integer(index_type, "array index")
            if (
                not result.dimensions
                and not result.elements
                and not result.collection
                and not is_bit_vector_base(result.base)
                and result.base != "s"
            ):
                raise SemanticError(f"cannot index scalar register {variable.name!r}")
            if result.dimensions:
                result = result.element()
            elif result.collection:
                result = result.element()
            elif result.elements:
                if not isinstance(access.index, ast.Number) or not isinstance(
                    access.index.value, int
                ):
                    raise SemanticError("tuple indexes must be integer literals")
                index = access.index.value
                if index < 0 or index >= len(result.elements):
                    raise SemanticError(f"tuple index {index} is outside {result}")
                result = result.elements[index]
            else:
                result = result.element()
            annotation = ValueType.from_ref(access.type)
            if annotation.has_restrictions() and not annotation.same_restrictions(
                result
            ):
                raise SemanticError(
                    f"indexed {variable.name!r} changes its restriction contract"
                )
            if annotation != result:
                raise SemanticError(
                    f"indexed {variable.name!r} is annotated {annotation}, "
                    f"expected {result}"
                )
        return result

    def _assignable(self, target: ValueType, source: ValueType, context: str) -> None:
        """Require a source type to be storable in a target type.

        Args:
            target: Destination type.
            source: Value type.
            context: Human-readable operation used in diagnostics.

        Raises:
            SemanticError: If ranks or bases are incompatible, including ``f``
                assigned to a concrete ``i`` or ``u`` target.
        """
        if len(target.dimensions) != len(source.dimensions):
            raise SemanticError(f"{context} cannot store {source} in {target}")
        self._constrain_dimensions(target.dimensions, source.dimensions)
        if target.collection or source.collection:
            if (
                target.collection != source.collection
                or target.item is None
                or source.item is None
            ):
                raise SemanticError(f"{context} cannot store {source} in {target}")
            self._assignable(target.item, source.item, context)
            return
        if target.elements or source.elements:
            if len(target.elements) != len(source.elements):
                raise SemanticError(f"{context} cannot store {source} in {target}")
            for target_element, source_element in zip(target.elements, source.elements):
                self._assignable(target_element, source_element, context)
            return
        target_base = self.generics.resolved(target.base)
        source_base = self.generics.resolved(source.base)
        if target_base == "c" and source_base == "s" and source.text_length == 1:
            return
        if is_bit_vector_base(target_base):
            if source_base in {"i", "u"}:
                return
            if source_base.startswith("X"):
                self.generics.require(source_base, "integer", context)
                return
        if (
            not target.base.startswith("X")
            and target_base in {"i", "u"}
            and source_base == "f"
        ):
            raise SemanticError(f"{context} cannot store {source} in {target}")
        self._unify_bases(
            target.base, source.base, context, allow_numeric_widening=True
        )

    def _comparable(self, left: ValueType, right: ValueType, context: str) -> None:
        """Require two types to support equality comparison.

        Args:
            left: Left operand type.
            right: Right operand type.
            context: Human-readable operation used in diagnostics.
        """
        if len(left.dimensions) != len(right.dimensions):
            raise SemanticError(f"{context} cannot compare {left} with {right}")
        self._constrain_dimensions(left.dimensions, right.dimensions)
        if left.collection or right.collection:
            if (
                left.collection != right.collection
                or left.item is None
                or right.item is None
            ):
                raise SemanticError(f"{context} cannot compare {left} with {right}")
            self._comparable(left.item, right.item, context)
            return
        if left.elements or right.elements:
            if len(left.elements) != len(right.elements):
                raise SemanticError(f"{context} cannot compare {left} with {right}")
            for a, b in zip(left.elements, right.elements):
                self._comparable(a, b, context)
            return
        if self._text_pair(left, right):
            return
        left_base = self.generics.resolved(left.base)
        right_base = self.generics.resolved(right.base)
        if is_bit_vector_base(left_base) or is_bit_vector_base(right_base):
            if left.dimensions:
                if left_base != right_base:
                    raise SemanticError(
                        f"{context} has incompatible types {left} and {right}"
                    )
                return
            self._bit_vector_pair(left, right, context)
            return
        self._unify_bases(left.base, right.base, context, allow_numeric_widening=True)

    def _text_pair(
        self, left: ValueType, right: ValueType, allow_mixed: bool = False
    ) -> bool:
        """Return whether two scalar operands form a supported text pair."""
        if (
            left.dimensions
            or right.dimensions
            or left.elements
            or right.elements
            or left.collection
            or right.collection
        ):
            return False
        left_base = self.generics.resolved(left.base)
        right_base = self.generics.resolved(right.base)
        if left_base not in {"c", "s"} or right_base not in {"c", "s"}:
            return False
        return (
            allow_mixed
            or left_base == right_base
            or (left_base == "s" and left.text_length == 1)
            or (right_base == "s" and right.text_length == 1)
        )

    def _same_type(self, left: ValueType, right: ValueType, context: str) -> None:
        """Require equal ranks and bases without concrete numeric widening.

        Args:
            left: First type.
            right: Second type.
            context: Human-readable operation used in diagnostics.
        """
        if len(left.dimensions) != len(right.dimensions):
            raise SemanticError(f"{context} has incompatible types {left} and {right}")
        self._constrain_dimensions(left.dimensions, right.dimensions)
        if left.collection or right.collection:
            if (
                left.collection != right.collection
                or left.item is None
                or right.item is None
            ):
                raise SemanticError(
                    f"{context} has incompatible types {left} and {right}"
                )
            self._same_type(left.item, right.item, context)
            return
        if left.elements or right.elements:
            if len(left.elements) != len(right.elements):
                raise SemanticError(
                    f"{context} has incompatible types {left} and {right}"
                )
            for a, b in zip(left.elements, right.elements):
                self._same_type(a, b, context)
            return
        self._unify_bases(left.base, right.base, context, allow_numeric_widening=False)

    def _constrain_dimensions(
        self, left: tuple[str, ...], right: tuple[str, ...]
    ) -> None:
        """Require corresponding dimensions of two equal-rank types to match."""
        for left_name, right_name in zip(left, right):
            self.dimensions.union(left_name, right_name)

    def _numeric_pair(
        self, left: ValueType, right: ValueType, context: str
    ) -> ValueType:
        """Validate two numeric scalars and compute their common type.

        Args:
            left: Left operand type.
            right: Right operand type.
            context: Human-readable operation used in diagnostics.

        Returns:
            Common scalar type, widened to ``f`` when needed.

        Raises:
            SemanticError: If either operand is nonnumeric or an array.
        """
        bit_vector = self._bit_vector_pair(left, right, context)
        if bit_vector is not None:
            return ValueType((), bit_vector)
        self._require_numeric(left, context)
        self._require_numeric(right, context)
        base = self._unify_bases(
            left.base, right.base, context, allow_numeric_widening=True
        )
        return ValueType((), self.generics.resolved(base))

    def _bit_vector_pair(
        self, left: ValueType, right: ValueType, context: str
    ) -> str | None:
        """Check scalar operands when either one is a fixed-width bit vector.

        The other operand may be a vector of the same width or an unbounded
        integer. Integer-constrained generics are also accepted and retain their
        integer identity; the vector operand determines the result width.

        Args:
            left: Left operand type.
            right: Right operand type.
            context: Human-readable operator description.

        Returns:
            The fixed-width result base, or ``None`` for ordinary numeric types.

        Raises:
            SemanticError: If ranks, widths, or scalar bases are incompatible.
        """
        left_base = self.generics.resolved(left.base)
        right_base = self.generics.resolved(right.base)
        vectors = [base for base in (left_base, right_base) if is_bit_vector_base(base)]
        if not vectors:
            return None
        if (
            left.dimensions
            or right.dimensions
            or left.elements
            or right.elements
            or left.collection
            or right.collection
        ):
            raise SemanticError(
                f"{context} requires scalar operands, got {left} and {right}"
            )
        result = vectors[0]
        if any(base != result for base in vectors[1:]):
            raise SemanticError(
                f"{context} has incompatible types {left_base} and {right_base}"
            )
        for original, resolved in ((left.base, left_base), (right.base, right_base)):
            if resolved == result or resolved in {"i", "u"}:
                continue
            if resolved.startswith("X"):
                self.generics.require(original, "integer", context)
                continue
            raise SemanticError(
                f"{context} has incompatible types {left_base} and {right_base}"
            )
        return result

    def _require_numeric(self, value_type: ValueType, context: str) -> None:
        """Constrain a type to a numeric scalar.

        Args:
            value_type: Type to validate or constrain.
            context: Human-readable operation used in diagnostics.

        Raises:
            SemanticError: If a known type is not a numeric scalar.
        """
        if value_type.dimensions or value_type.elements or value_type.collection:
            raise SemanticError(f"{context} requires a numeric type, got {value_type}")
        base = self.generics.resolved(value_type.base)
        if base.startswith("X"):
            self.generics.require(base, "numeric", context)
        elif base not in NUMERIC_BASES:
            raise SemanticError(f"{context} requires a numeric type, got {base}")

    def _require_boolean(self, value_type: ValueType, context: str) -> None:
        """Constrain a type to a Boolean scalar.

        Args:
            value_type: Type to validate or constrain.
            context: Human-readable operation used in diagnostics.

        Raises:
            SemanticError: If a known type is not ``b``.
        """
        if value_type.dimensions or value_type.elements or value_type.collection:
            raise SemanticError(f"{context} requires type b, got {value_type}")
        base = self.generics.resolved(value_type.base)
        if base.startswith("X"):
            self.generics.require(base, "boolean", context)
        elif base != "b":
            raise SemanticError(f"{context} requires type b, got {base}")

    def _require_integer(self, value_type: ValueType, context: str) -> None:
        """Constrain a type to a non-Boolean integer scalar.

        Args:
            value_type: Type to validate or constrain.
            context: Human-readable operation used in diagnostics.

        Raises:
            SemanticError: If a known type is neither ``i`` nor ``u``.
        """
        if value_type.dimensions or value_type.elements or value_type.collection:
            raise SemanticError(f"{context} requires an integer type, got {value_type}")
        base = self.generics.resolved(value_type.base)
        if base.startswith("X"):
            self.generics.require(base, "integer", context)
        elif base not in {"i", "u"}:
            raise SemanticError(f"{context} requires an integer type, got {base}")

    def _unify_bases(
        self,
        left: str,
        right: str,
        context: str,
        allow_numeric_widening: bool,
    ) -> str:
        """Unify concrete or generic scalar bases.

        Args:
            left: First scalar base.
            right: Second scalar base.
            context: Human-readable operation used in diagnostics.
            allow_numeric_widening: Permit compatible mixtures of ``i``, ``u``,
                and ``f``.

        Returns:
            The common concrete or generic scalar base.

        Raises:
            SemanticError: If the bases cannot be unified.
        """
        if left.startswith("X") and right.startswith("X"):
            return self.generics.union(left, right, context)
        if left.startswith("X"):
            self.generics.bind(left, self.generics.resolved(right), context)
            return self.generics.resolved(left)
        if right.startswith("X"):
            self.generics.bind(right, self.generics.resolved(left), context)
            return self.generics.resolved(right)
        left = self.generics.resolved(left)
        right = self.generics.resolved(right)
        if left == right:
            return left
        if allow_numeric_widening and left in NUMERIC_BASES and right in NUMERIC_BASES:
            return "f" if "f" in {left, right} else "i"
        raise SemanticError(f"{context} has incompatible types {left} and {right}")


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
    ):
        """Initialize per-execution generic bindings.

        Args:
            environment: Successful static-checking result for the program.
            restriction_validator: Optional interpreter callback that evaluates
                predicates after structural normalization.
        """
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
        if expected.dimensions:
            if not isinstance(value, list):
                raise ExecutionError(f"{context} expects {expected}, got {value!r}")
            element_type = expected.element()
            # First resolve generic bindings across the complete array. A
            # second pass then applies the final binding uniformly, so a mixed
            # numeric generic array cannot retain integer leaves after widening
            # to f.
            for element in value:
                self.check(element, element_type, context)
            checked_array = [
                self.check(element, element_type, context) for element in value
            ]
            return self._finish(checked_array, expected, context)

        if expected.collection:
            assert expected.item is not None
            if expected.collection == "list":
                if not isinstance(value, list):
                    raise ExecutionError(f"{context} expects {expected}, got {value!r}")
                for element in value:
                    self.check(element, expected.item, context)
                checked_list = [
                    self.check(element, expected.item, context) for element in value
                ]
                return self._finish(checked_list, expected, context)
            if not isinstance(value, (set, list, tuple)):
                raise ExecutionError(f"{context} expects {expected}, got {value!r}")
            values = list(value)
            for element in values:
                self.check(element, expected.item, context)
            checked = [
                self.check(element, expected.item, context) for element in values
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
            # As for arrays, make one inference pass before normalization so
            # repeated generics have a single final representation.
            for item, item_type in zip(value, expected.elements):
                self.check(item, item_type, context)
            checked_tuple = tuple(
                self.check(item, item_type, context)
                for item, item_type in zip(value, expected.elements)
            )
            return self._finish(checked_tuple, expected, context)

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
            if previous in NUMERIC_BASES and actual in NUMERIC_BASES:
                self.bindings[root] = "f" if "f" in {previous, actual} else "i"
            else:
                raise ExecutionError(
                    f"{context} binds generic {name} as both {previous} and {actual}"
                )


def check_types(program: ast.Program) -> TypeEnvironment:
    """Type-check one program and return its checked environment.

    Args:
        program: Parsed, role-valid program to check.

    Returns:
        Canonical static types and generic information for runtime validation.

    Raises:
        SemanticError: If an annotation or typed operation is invalid.
    """
    return TypeChecker(program).check()
