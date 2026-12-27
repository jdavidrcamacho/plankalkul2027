"""Resolution and AST rewriting for named structural types."""

from __future__ import annotations

from dataclasses import replace

from . import ast
from .errors import SemanticError
from .keywords import RESERVED_WORDS
from .typecheck import is_bit_vector_base

BUILTIN_TYPES = {"i", "u", "b", "f", "c", "s"}


def resolve_source_types(
    source_file: ast.SourceFile,
    imported: dict[str, ast.TypeRef] | None = None,
) -> tuple[ast.SourceFile, dict[str, ast.TypeRef]]:
    """Resolve every named type in one source unit.

    Args:
        source_file: Parsed source whose type references may still be named.
        imported: Type aliases explicitly selected from other modules.

    Returns:
        The rewritten source and its locally declared type exports.

    Raises:
        SemanticError: If declarations are invalid, unknown, duplicated, or cyclic.
    """
    imported = dict(imported or {})
    for name in imported:
        _validate_type_name(name)
    declarations: dict[str, ast.TypeDefinition] = {}
    for definition in source_file.type_definitions:
        _validate_type_name(definition.name)
        if definition.name in declarations:
            raise SemanticError(f"duplicate type name {definition.name!r}")
        if definition.name in imported:
            raise SemanticError(
                f"type declaration/import name collision for {definition.name!r}"
            )
        declarations[definition.name] = definition

    resolved: dict[str, ast.TypeRef] = dict(imported)
    resolved_definitions: dict[str, ast.TypeDefinition] = {}
    active: list[str] = []

    def resolve_name(name: str) -> ast.TypeRef:
        existing = resolved.get(name)
        if existing is not None:
            return existing
        if name in active:
            cycle = active[active.index(name) :] + [name]
            raise SemanticError("cyclic type definitions: " + " -> ".join(cycle))
        definition = declarations.get(name)
        if definition is None:
            raise SemanticError(f"unknown type {name!r}")
        if len(active) >= 128:
            raise SemanticError("type alias nesting too deep")
        active.append(name)
        try:
            target = resolve_ref(definition.target)
            predicate = (
                rewrite_expression(definition.predicate)
                if definition.predicate is not None
                else None
            )
            resolved_definition = replace(
                definition, target=target, predicate=predicate
            )
            resolved_definitions[name] = resolved_definition
            restrictions = target.restrictions
            if predicate is not None:
                restrictions += (ast.TypeRestriction(name, target, predicate),)
            exposed = replace(target, alias=name, restrictions=restrictions)
            resolved[name] = exposed
            return exposed
        finally:
            active.pop()

    def resolve_ref(reference: ast.TypeRef) -> ast.TypeRef:
        if reference.elements:
            return replace(
                reference,
                elements=tuple(resolve_ref(item) for item in reference.elements),
            )
        if reference.collection:
            if reference.item is None:
                raise SemanticError("collection requires an item type")
            return replace(reference, item=resolve_ref(reference.item))
        if (
            reference.name in BUILTIN_TYPES
            or reference.name == "X"
            or (reference.name.startswith("X") and reference.name[1:].isdigit())
            or is_bit_vector_base(reference.name)
        ):
            return reference
        target = resolve_name(reference.name)
        source_spelling = "*".join((*reference.dimensions, reference.name))
        return replace(
            target,
            dimensions=reference.dimensions + target.dimensions,
            alias=source_spelling,
            restrictions=tuple(
                replace(rule, array_depth=rule.array_depth + len(reference.dimensions))
                for rule in target.restrictions
            ),
        )

    def rewrite_variable(variable: ast.Variable) -> ast.Variable:
        return replace(
            variable,
            accesses=tuple(
                replace(
                    access,
                    index=(
                        rewrite_expression(access.index)
                        if access.index is not None
                        else None
                    ),
                    type=resolve_ref(access.type),
                )
                for access in variable.accesses
            ),
        )

    def rewrite_expression(expression: ast.Expression) -> ast.Expression:
        if isinstance(expression, ast.Variable):
            return rewrite_variable(expression)
        if isinstance(expression, ast.TupleValue):
            return replace(
                expression,
                items=tuple(rewrite_expression(item) for item in expression.items),
            )
        if isinstance(expression, ast.ArrayConstruction):
            return replace(
                expression,
                type=resolve_ref(expression.type),
                sizes=tuple(rewrite_expression(size) for size in expression.sizes),
                initializer=rewrite_expression(expression.initializer),
            )
        if isinstance(expression, ast.CollectionLiteral):
            return replace(
                expression,
                item_type=resolve_ref(expression.item_type),
                items=tuple(rewrite_expression(item) for item in expression.items),
            )
        if isinstance(expression, (ast.CollectionOperation, ast.TypePredicate)):
            return replace(
                expression,
                arguments=tuple(
                    rewrite_expression(item) for item in expression.arguments
                ),
            )
        if isinstance(expression, ast.PredicateExpression):
            return replace(
                expression,
                variable=rewrite_variable(expression.variable),
                collection=rewrite_expression(expression.collection),
                predicate=rewrite_expression(expression.predicate),
            )
        if isinstance(expression, ast.Unary):
            return replace(expression, operand=rewrite_expression(expression.operand))
        if isinstance(expression, ast.Length):
            return replace(expression, array=rewrite_expression(expression.array))
        if isinstance(expression, ast.Binary):
            return replace(
                expression,
                left=rewrite_expression(expression.left),
                right=rewrite_expression(expression.right),
            )
        return expression

    def rewrite_statement(statement: ast.Statement) -> ast.Statement:
        if isinstance(statement, ast.Display):
            return replace(statement, value=rewrite_expression(statement.value))
        if isinstance(statement, ast.Assignment):
            return replace(
                statement,
                value=rewrite_expression(statement.value),
                target=rewrite_variable(statement.target),
            )
        if isinstance(statement, ast.Call):
            return replace(
                statement,
                arguments=tuple(
                    rewrite_expression(item) for item in statement.arguments
                ),
                targets=tuple(rewrite_variable(item) for item in statement.targets),
            )
        if isinstance(statement, ast.If):
            return replace(
                statement,
                condition=rewrite_expression(statement.condition),
                body=rewrite_statement(statement.body),
            )
        if isinstance(statement, ast.While):
            body = rewrite_statement(statement.body)
            if not isinstance(body, ast.Block):
                raise SemanticError("W requires a guarded block")
            return replace(statement, body=body)
        if isinstance(statement, ast.For):
            return replace(
                statement,
                arguments=tuple(
                    rewrite_expression(item) for item in statement.arguments
                ),
                variable=(
                    rewrite_variable(statement.variable)
                    if statement.variable is not None
                    else None
                ),
                body=rewrite_statement(statement.body),
            )
        if isinstance(statement, ast.Block):
            return replace(
                statement,
                statements=tuple(
                    rewrite_statement(item) for item in statement.statements
                ),
            )
        return statement

    for name in declarations:
        resolve_name(name)
    definitions = tuple(
        resolved_definitions[item.name] for item in source_file.type_definitions
    )
    plans = tuple(
        replace(
            plan,
            inputs=tuple(rewrite_variable(item) for item in plan.inputs),
            outputs=tuple(rewrite_variable(item) for item in plan.outputs),
            body=rewrite_statement(plan.body),
            type_definitions=(definitions or plan.type_definitions),
        )
        for plan in source_file.plans
    )
    rewritten = replace(source_file, plans=plans, type_definitions=definitions)
    exports = {name: resolved[name] for name in declarations}
    return rewritten, exports


def resolve_program_types(program: ast.Program) -> ast.Program:
    """Resolve named types attached to a directly constructed program."""
    source = ast.SourceFile((program,), type_definitions=program.type_definitions)
    resolved, _ = resolve_source_types(source)
    return resolved.plans[0]


def _validate_type_name(name: str) -> None:
    """Require a distinct capitalized identifier for a named type."""
    if name in RESERVED_WORDS:
        raise SemanticError(f"{name} is reserved and cannot be used as a type name")
    if (
        not name.isidentifier()
        or not name[0].isupper()
        or name == "X"
        or (name.startswith("X") and name[1:].isdigit())
        or name in BUILTIN_TYPES
    ):
        raise SemanticError(
            f"named type {name!r} must start with an uppercase letter and must "
            "not use a generic X name"
        )
