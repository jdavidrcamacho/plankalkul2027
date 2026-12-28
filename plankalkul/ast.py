"""Abstract syntax tree nodes."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field, fields, is_dataclass
from typing import TYPE_CHECKING, TypeAlias

if TYPE_CHECKING:
    from .type_model import TypeEnvironment


@dataclass(slots=True, frozen=True)
class TypeRestriction:
    """A resolved runtime predicate attached to a named type use.

    Attributes:
        name: Source-level restricted type name used in diagnostics.
        value_type: Expanded type of the implicit ``value`` binding.
        predicate: Boolean expression that every stored value must satisfy.
        array_depth: Number of outer array levels before applying this predicate.
    """

    name: str
    value_type: TypeRef
    predicate: Expression
    array_depth: int = 0


@dataclass(slots=True, frozen=True)
class TypeRef:
    """A scalar, tuple, or collection type with optional array dimensions.

    Attributes:
        dimensions: Outer-to-inner symbolic array dimension names.
        name: Scalar base name, such as ``i``, ``u``, ``b``, ``f``, ``X``, or the
            fixed-width bit-vector spelling ``8.0``; empty for a tuple.
        elements: Ordered component types for a tuple; empty for a scalar.
        collection: ``list`` or ``set`` for a dynamic homogeneous collection.
        item: Element type of a collection; otherwise ``None``.
        alias: Complete source-level named type spelling retained for diagnostics.
        restrictions: Runtime predicates inherited from named types.
    """

    dimensions: tuple[str, ...]
    name: str
    elements: tuple[TypeRef, ...] = ()
    collection: str = ""
    item: TypeRef | None = None
    alias: str = field(default="", compare=False)
    restrictions: tuple[TypeRestriction, ...] = field(default=(), compare=False)


@dataclass(slots=True, frozen=True)
class Access:
    """An optional array index paired with its type annotation.

    Attributes:
        index: Index expression, or ``None`` for a complete-register annotation.
        type: Type remaining after this access is applied.
    """

    index: Expression | None
    type: TypeRef


@dataclass(slots=True, frozen=True)
class Variable:
    """A register or dimension variable with access annotations.

    Attributes:
        name: Source-level variable name.
        accesses: Ordered complete or indexed type annotations.
    """

    name: str
    accesses: tuple[Access, ...] = ()


@dataclass(slots=True, frozen=True)
class Number:
    """An integer or floating-point literal expression.

    Attributes:
        value: Parsed finite numeric value.
    """

    value: int | float


@dataclass(slots=True, frozen=True)
class Boolean:
    """A Boolean literal expression.

    Attributes:
        value: Parsed truth value.
    """

    value: bool


@dataclass(slots=True, frozen=True)
class Character:
    """A literal containing exactly one supported non-emoji Unicode scalar.

    Attributes:
        value: Decoded scalar value.
    """

    value: str


@dataclass(slots=True, frozen=True)
class String:
    """A literal containing zero or more supported non-emoji Unicode scalars.

    Attributes:
        value: Decoded scalar sequence.
    """

    value: str


@dataclass(slots=True, frozen=True)
class TupleValue:
    """A heterogeneous tuple literal with two or more components.

    Attributes:
        items: Component expressions in tuple order.
    """

    items: tuple[Expression, ...]


@dataclass(slots=True, frozen=True)
class CollectionLiteral:
    """An explicitly typed dynamic list or set literal.

    Attributes:
        kind: Either ``list`` or ``set``.
        item_type: Declared homogeneous element type.
        items: Literal element expressions in source order.
    """

    kind: str
    item_type: TypeRef
    items: tuple[Expression, ...]


@dataclass(slots=True, frozen=True)
class ArrayConstruction:
    """A fixed-shape array built from sizes and a repeated initializer.

    Attributes:
        type: Complete array type, including symbolic dimensions.
        sizes: One runtime size expression per outer array dimension.
        initializer: Value evaluated once and independently copied into each cell.
    """

    type: TypeRef
    sizes: tuple[Expression, ...]
    initializer: Expression


@dataclass(slots=True, frozen=True)
class CollectionOperation:
    """A named operation over one or more dynamic collection expressions.

    Attributes:
        operator: ASCII operation name such as ``first`` or ``concat``.
        arguments: Operand expressions in source order.
    """

    operator: str
    arguments: tuple[Expression, ...]


@dataclass(slots=True, frozen=True)
class TypePredicate:
    """A runtime scalar-type check returning a Boolean.

    Attributes:
        operator: Lowercase name of the requested type check.
        arguments: The single value expression to inspect.
    """

    operator: str
    arguments: tuple[Expression, ...]


@dataclass(slots=True, frozen=True)
class PredicateExpression:
    """A quantified or selecting expression with a lexical element binding.

    Attributes:
        operator: ``forall``, ``exists``, ``select_one``, or ``select_all``.
        variable: Read-only lowercase binding visible only in ``predicate``.
        collection: Dynamic list or set being inspected.
        predicate: Boolean expression evaluated for each element.
    """

    operator: str
    variable: Variable
    collection: Expression
    predicate: Expression


@dataclass(slots=True, frozen=True)
class Unary:
    """An expression with one prefix operator.

    Attributes:
        operator: Source spelling of the unary operator.
        operand: Expression to which the operator applies.
    """

    operator: str
    operand: Expression


@dataclass(slots=True, frozen=True)
class Length:
    """The outermost component count of an array expression.

    Attributes:
        array: Array expression whose outermost length is requested.
    """

    array: Expression


@dataclass(slots=True, frozen=True)
class Binary:
    """An expression combining two operands with an operator.

    Attributes:
        operator: Source spelling of the binary operator.
        left: Left-hand operand.
        right: Right-hand operand.
    """

    operator: str
    left: Expression
    right: Expression


@dataclass(slots=True, frozen=True)
class ConstantReference:
    """Read a zero-input CONS declaration by its visible name.

    Attributes:
        name: Local or linked CONS identifier.
    """

    name: str


Expression: TypeAlias = (
    Variable
    | ConstantReference
    | Number
    | Boolean
    | Character
    | String
    | TupleValue
    | CollectionLiteral
    | ArrayConstruction
    | CollectionOperation
    | TypePredicate
    | PredicateExpression
    | Unary
    | Length
    | Binary
)


@dataclass(slots=True, frozen=True)
class SourceSpan:
    """One-based source range with an exclusive end position."""

    filename: str | None
    line: int
    column: int
    end_line: int
    end_column: int


@dataclass(slots=True, frozen=True, kw_only=True)
class Located:
    """Preserve locations through rewrites without affecting structural equality."""

    span: SourceSpan | None = field(default=None, compare=False, repr=False)


@dataclass(slots=True, frozen=True)
class Assignment(Located):
    """A statement that stores an evaluated value in a variable.

    Attributes:
        value: Expression evaluated before the store.
        target: Register receiving the evaluated value.
    """

    value: Expression
    target: Variable


@dataclass(slots=True, frozen=True)
class Display(Located):
    """Write one expression value to the execution output stream.

    Attributes:
        value: Expression evaluated once when the statement executes.
    """

    value: Expression


@dataclass(slots=True, frozen=True)
class Call(Located):
    """Invoke a plan and store all returned values.

    Attributes:
        plan: Exact source-level plan identifier.
        arguments: Call-by-value argument expressions in interface order.
        targets: Caller variables receiving results in interface order.
    """

    plan: str
    arguments: tuple[Expression, ...]
    targets: tuple[Variable, ...]


@dataclass(slots=True, frozen=True)
class Fin(Located):
    """Terminate the nearest enclosing guarded ``W`` repetition."""


@dataclass(slots=True, frozen=True)
class If(Located):
    """A statement that conditionally executes another statement.

    Attributes:
        condition: Boolean expression controlling execution.
        body: Statement executed when the condition is true.
    """

    condition: Expression
    body: Statement


@dataclass(slots=True, frozen=True)
class While(Located):
    """A guarded repetition over a block of conditional clauses.

    Attributes:
        body: Guarded commands swept until none matches or ``Fin`` executes.
    """

    body: Block


@dataclass(slots=True, frozen=True)
class For(Located):
    """A structured ``W0`` through ``W5`` iteration.

    Attributes:
        operator: Exact loop form, from ``W0`` through ``W5``.
        arguments: One bound or sequence for ``W0``--``W2``; two integer
            endpoints for ``W3``--``W5``.
        variable: Lexical loop name or intermediate register receiving each
            iteration value; ``None`` for index-hiding ``W0``.
        body: Statement executed for every value.
    """

    operator: str
    arguments: tuple[Expression, ...]
    variable: Variable | None
    body: Statement


@dataclass(slots=True, frozen=True)
class Block(Located):
    """An ordered sequence of statements.

    Attributes:
        statements: Statements in source execution order.
    """

    statements: tuple[Statement, ...]


Statement: TypeAlias = Assignment | Display | Call | Fin | If | While | For | Block


@dataclass(slots=True, frozen=True)
class Program:
    """A complete top-level Plankalkül program.

    Attributes:
        name: Source-level program name.
        inputs: Declared input registers in argument order.
        outputs: Declared result registers in return order.
        body: Top-level statement or block.
        type_definitions: Resolved named types visible in this plan's module.
        kind: CONS, FUNC, PLAN, or MAIN declaration kind.
        module: Canonical owning module identity assigned by the loader.
    """

    name: str
    inputs: tuple[Variable, ...]
    outputs: tuple[Variable, ...]
    body: Statement
    type_definitions: tuple[TypeDefinition, ...] = ()
    kind: str = "FUNC"
    module: str = ""


@dataclass(slots=True, frozen=True)
class TypeDefinition:
    """A top-level named structural type and optional value restriction.

    Attributes:
        name: Exported source-level type name.
        target: Expanded structural type represented by the name.
        predicate: Optional Boolean condition over implicit lexical ``value``.
        line: One-based declaration line for diagnostics.
        column: One-based declaration column for diagnostics.
    """

    name: str
    target: TypeRef
    predicate: Expression | None = None
    line: int = 0
    column: int = 0


@dataclass(slots=True, frozen=True)
class ImportName:
    """One selectively imported plan or type and its required local name.

    Attributes:
        name: Exported declaration name in the imported module.
        alias: Required local plan or type name.
    """

    name: str
    alias: str


@dataclass(slots=True, frozen=True)
class Import:
    """A top-level selective module import.

    Attributes:
        path: Quoted relative module specifier from the source.
        names: Nonempty selective plan or type imports.
        kind: ``plan`` for the chapter 7 form or ``type`` for named types.
        line: One-based source line containing the import keyword.
        column: One-based source column containing the import keyword.
    """

    path: str
    names: tuple[ImportName, ...]
    line: int = 0
    column: int = 0
    kind: str = "plan"


@dataclass(slots=True, frozen=True)
class SourceFile:
    """All plans declared in one source unit.

    Attributes:
        plans: Plans in source order. Plan names are unique.
        imports: Top-level imports in source order.
        type_definitions: Named structural types declared by this source unit.
        entry_plans: Root plans selectable by a host. None means all public
            declarations in directly parsed source; an empty tuple means none.
    """

    plans: tuple[Program, ...]
    imports: tuple[Import, ...] = ()
    entry_plans: tuple[str, ...] | None = None
    type_definitions: tuple[TypeDefinition, ...] = ()
    # A rewritten tree must never inherit analysis keyed by old node identities.
    _environments: Mapping[str, TypeEnvironment] | None = field(
        default=None, init=False, repr=False, compare=False
    )


def walk(root: object) -> Iterator[tuple[object, int]]:
    """Yield AST nodes with their depth, skipping location metadata."""
    stack = [(root, 0)]
    while stack:
        node, depth = stack.pop()
        if isinstance(node, tuple):
            stack.extend((item, depth) for item in reversed(node))
        elif is_dataclass(node) and not isinstance(node, type):
            yield node, depth
            stack.extend(
                (getattr(node, f.name), depth + 1)
                for f in reversed(fields(node))
                if f.name != "span"
            )
