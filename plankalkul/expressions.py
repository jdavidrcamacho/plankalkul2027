"""Standalone and contextual expression compilation for the REPL and hosts."""

from dataclasses import replace

from . import ast
from .errors import SemanticError
from .loader import ModuleResolver, _Linker
from .runtime import CompiledProgram, compile_source
from .type_model import Value, ValueType
from .typecheck import TypeChecker


def _reference(value: ValueType) -> ast.TypeRef:
    """Materialize an inferred interface without reparsing its string form."""
    return ast.TypeRef(
        value.dimensions,
        value.base,
        tuple(_reference(t) for t in value.elements),
        value.collection,
        _reference(value.item) if value.item else None,
        value.alias,
        value.restrictions,
    )


def compile_expression(
    expression: str,
    *,
    context: str = "",
    identity: str = "<expression>",
    resolver: ModuleResolver | None = None,
) -> CompiledProgram:
    """Compile one expression with optional declarations and imports in scope."""
    linked = _Linker(resolver, expression).link(context, identity)
    entry = linked.plans[-1]
    if not isinstance(entry.body, ast.Display):
        raise SemanticError("expected an expression")
    value = entry.body.value
    checker = TypeChecker(entry)
    checker.check()
    reference = _reference(checker.expression_type(value))
    target = ast.Variable("R0", (ast.Access(None, reference),))
    result = replace(entry, outputs=(target,), body=ast.Assignment(value, target))
    return compile_source(
        replace(linked, plans=(*linked.plans[:-1], result), entry_plans=(entry.name,))
    )


def evaluate_expression(expression: str, *, context: str = "") -> Value:
    """Return one evaluated value without executing any MAIN in the context."""
    return compile_expression(expression, context=context).run()[1][0]
