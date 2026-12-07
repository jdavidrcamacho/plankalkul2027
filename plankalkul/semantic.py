"""Semantic validation for parsed programs."""

from __future__ import annotations

from dataclasses import fields, is_dataclass

from . import ast
from .errors import SemanticError
from .keywords import RESERVED_WORDS
from .named_types import resolve_program_types, resolve_source_types
from .typecheck import (
    DimensionSolver,
    GenericSolver,
    TypeChecker,
    TypeEnvironment,
    ValueType,
    check_types,
    is_bit_vector_base,
)


class Validator:
    """Check register roles and declarations in one parsed program.

    Attributes:
        program: Program being validated.
        inputs: Names of declared input registers.
        outputs: Names of declared result registers.
        while_depth: Number of enclosing guarded ``W`` repetitions.
        loop_scopes: Lexically nested structured-loop variable names.
    """

    def __init__(self, program: ast.Program):
        """Initialize validation state for a program.

        Args:
            program: Parsed program whose register rules will be checked.
        """
        self.program = program
        self.inputs = {variable.name for variable in program.inputs}
        self.outputs = {variable.name for variable in program.outputs}
        self.while_depth = 0
        self.loop_scopes: list[set[str]] = []

    def validate(self) -> None:
        """Validate interface declarations and every body statement.

        Raises:
            SemanticError: If a register role or declaration rule is violated.
        """
        if self.program.name in RESERVED_WORDS:
            raise SemanticError(
                f"{self.program.name} is reserved and cannot be used as a plan name"
            )
        source_name = self.program.name.rpartition("::")[2]
        if not source_name or not source_name[0].isupper():
            raise SemanticError("plan names must start with a capital letter")
        if self.program.kind not in {"CONS", "FUNC", "PLAN", "MAIN"}:
            raise SemanticError(f"unknown declaration kind {self.program.kind!r}")
        if self.program.kind in {"CONS", "MAIN"} and self.program.inputs:
            raise SemanticError(f"{self.program.kind} declarations cannot have inputs")
        if self.program.kind == "CONS":
            if len(self.program.outputs) != 1:
                raise SemanticError("CONS must declare exactly one f result")
            reference = self.program.outputs[0].accesses
            if (
                len(reference) != 1
                or reference[0].type.name != "f"
                or reference[0].type.dimensions
                or reference[0].type.collection
                or reference[0].type.elements
            ):
                raise SemanticError("CONS must declare exactly one f result")
        self._validate_interface()
        self._statement(self.program.body)

    def _validate_interface(self) -> None:
        """Validate input and output uniqueness, roles, and completeness."""
        self._require_unique(self.program.inputs, "input")
        self._require_unique(self.program.outputs, "output")

        for variable in self.program.inputs:
            if not variable.name.startswith("V"):
                raise SemanticError(
                    f"program input {variable.name!r} must be a V register"
                )
            self._require_complete_interface_register(variable, "input")
        for variable in self.program.outputs:
            if not variable.name.startswith("R"):
                raise SemanticError(
                    f"program output {variable.name!r} must be an R register"
                )
            self._require_complete_interface_register(variable, "output")

    @staticmethod
    def _require_complete_interface_register(
        variable: ast.Variable, description: str
    ) -> None:
        """Require an interface variable to name one unindexed register.

        Args:
            variable: Interface declaration being inspected.
            description: Human-readable role used in diagnostics.

        Raises:
            SemanticError: If the declaration selects a component or lacks a
                single complete-register annotation.
        """
        if len(variable.accesses) != 1 or variable.accesses[0].index is not None:
            raise SemanticError(
                f"program {description} {variable.name!r} must declare a complete "
                "register"
            )

    @staticmethod
    def _require_unique(variables: tuple[ast.Variable, ...], description: str) -> None:
        """Require each register name in an interface list to be unique.

        Args:
            variables: Input or output declarations.
            description: Human-readable interface role used in diagnostics.

        Raises:
            SemanticError: If a register occurs more than once.
        """
        names = [variable.name for variable in variables]
        if len(names) != len(set(names)):
            raise SemanticError(f"program {description} registers must be unique")

    def _statement(self, statement: ast.Statement) -> None:
        """Validate register-role rules recursively within a statement.

        Args:
            statement: Statement subtree to inspect.

        Raises:
            SemanticError: If the statement is unsupported or violates a role.
        """
        if isinstance(statement, ast.Block):
            for child in statement.statements:
                self._statement(child)
            return
        if isinstance(statement, ast.Display):
            self._expression(statement.value)
            return
        if isinstance(statement, ast.Assignment):
            self._expression(statement.value)
            self._assignment_target(statement.target)
            return
        if isinstance(statement, ast.Call):
            for argument in statement.arguments:
                self._expression(argument)
            for target in statement.targets:
                self._assignment_target(target)
            return
        if isinstance(statement, ast.Fin):
            if self.while_depth == 0:
                raise SemanticError("Fin may only appear inside a W loop")
            return
        if isinstance(statement, ast.If):
            self._expression(statement.condition)
            self._statement(statement.body)
            return
        if isinstance(statement, ast.While):
            if not isinstance(statement.body, ast.Block):
                raise SemanticError("W requires a guarded block")
            if any(
                not isinstance(clause, (ast.If, ast.Fin))
                for clause in statement.body.statements
            ):
                raise SemanticError("W body may contain only guarded commands and Fin")
            self.while_depth += 1
            try:
                self._statement(statement.body)
            finally:
                self.while_depth -= 1
            return
        if isinstance(statement, ast.For):
            if statement.operator not in {"W0", "W1", "W2", "W3", "W4", "W5"}:
                raise SemanticError(
                    f"unsupported structured iteration {statement.operator!r}"
                )
            for argument in statement.arguments:
                self._expression(argument)
            if statement.operator == "W0":
                if statement.variable is not None:
                    raise SemanticError("W0 does not expose a loop variable")
                self._statement(statement.body)
                return
            if statement.variable is None:
                raise SemanticError(f"{statement.operator} requires a loop variable")
            if statement.variable.name.startswith("Z"):
                self._indices(statement.variable)
                self._statement(statement.body)
                return
            if statement.variable.accesses or not (
                statement.variable.name.isalpha() and statement.variable.name.islower()
            ):
                if statement.variable.name[0] in "VR":
                    raise SemanticError(
                        f"loop variable {statement.variable.name!r} must be a Z "
                        "register"
                    )
                raise SemanticError(
                    f"loop variable {statement.variable.name!r} must be an "
                    "unannotated lowercase name or a Z register"
                )
            self.loop_scopes.append({statement.variable.name})
            try:
                self._statement(statement.body)
            finally:
                self.loop_scopes.pop()
            return
        raise SemanticError(f"unsupported statement {type(statement).__name__}")

    def _expression(self, expression: ast.Expression) -> None:
        """Validate every variable read in an expression subtree.

        Args:
            expression: Expression subtree to inspect.

        Raises:
            SemanticError: If a read is invalid or the node is unsupported.
        """
        if isinstance(expression, (ast.Number, ast.Boolean, ast.Character, ast.String)):
            return
        if isinstance(expression, ast.TupleValue):
            for item in expression.items:
                self._expression(item)
            return
        if isinstance(expression, ast.ArrayConstruction):
            for item in (*expression.sizes, expression.initializer):
                self._expression(item)
            return
        if isinstance(expression, ast.CollectionLiteral):
            if expression.kind not in {"list", "set"}:
                raise SemanticError(
                    f"unsupported collection literal {expression.kind!r}"
                )
            for item in expression.items:
                self._expression(item)
            return
        if isinstance(expression, (ast.CollectionOperation, ast.TypePredicate)):
            for argument in expression.arguments:
                self._expression(argument)
            return
        if isinstance(expression, ast.PredicateExpression):
            if expression.operator not in {
                "forall",
                "exists",
                "select_one",
                "select_all",
            }:
                raise SemanticError(
                    f"unsupported predicate operation {expression.operator!r}"
                )
            if expression.variable.accesses or not (
                expression.variable.name.isalpha()
                and expression.variable.name.islower()
            ):
                raise SemanticError(
                    f"{expression.operator}() binding must be an unannotated "
                    "lowercase name"
                )
            self._expression(expression.collection)
            self.loop_scopes.append({expression.variable.name})
            try:
                self._expression(expression.predicate)
            finally:
                self.loop_scopes.pop()
            return
        if isinstance(expression, ast.ConstantReference):
            return
        if isinstance(expression, ast.Variable):
            self._read_variable(expression)
            return
        if isinstance(expression, ast.Unary):
            self._expression(expression.operand)
            return
        if isinstance(expression, ast.Length):
            self._expression(expression.array)
            return
        if isinstance(expression, ast.Binary):
            self._expression(expression.left)
            self._expression(expression.right)
            return
        raise SemanticError(f"unsupported expression {type(expression).__name__}")

    def _read_variable(self, variable: ast.Variable) -> None:
        """Validate that a variable occurrence may be read.

        Args:
            variable: Variable occurrence used as an expression.

        Raises:
            SemanticError: If an input is undeclared or a result is read.
        """
        if not variable.name[0] in "VZR" and any(
            variable.name in scope for scope in reversed(self.loop_scopes)
        ):
            self._indices(variable)
            return
        if variable.name.startswith("V") and variable.name not in self.inputs:
            raise SemanticError(f"input register {variable.name!r} is not declared")
        if variable.name.startswith("R"):
            raise SemanticError(f"result register {variable.name!r} is write-only")
        self._indices(variable)

    def _assignment_target(self, variable: ast.Variable) -> None:
        """Validate that a variable occurrence may receive an assignment.

        Args:
            variable: Proposed assignment target.

        Raises:
            SemanticError: If the target is read-only, undeclared, or has the
                wrong register role.
        """
        if not variable.name[0] in "VZR" and any(
            variable.name in scope for scope in reversed(self.loop_scopes)
        ):
            raise SemanticError(f"lexical loop variable {variable.name!r} is read-only")
        if variable.name.startswith("V"):
            raise SemanticError(f"input register {variable.name!r} is read-only")
        if variable.name.startswith("R"):
            if variable.name not in self.outputs:
                raise SemanticError(
                    f"result register {variable.name!r} is not declared"
                )
        elif not variable.name.startswith("Z"):
            raise SemanticError(
                f"assignment target {variable.name!r} must be a Z or R register"
            )
        self._indices(variable)

    def _indices(self, variable: ast.Variable) -> None:
        """Validate expressions embedded in a variable's array accesses.

        Args:
            variable: Variable whose index expressions are inspected.
        """
        for access in variable.accesses:
            if access.index is not None:
                self._expression(access.index)


def analyze(program: ast.Program) -> TypeEnvironment:
    """Validate roles and types and return the checked type environment.

    Args:
        program: Parsed program to analyze.

    Returns:
        Canonical register and generic type information for execution.

    Raises:
        SemanticError: If register roles, declarations, or types are invalid.
    """
    program = resolve_program_types(program)
    if _calls(program.body) or _constant_references(program.body):
        raise SemanticError("plan calls require source-file context")
    Validator(program).validate()
    DefiniteAssignmentAnalyzer(program).analyze()
    return check_types(program)


def analyze_source(source_file: ast.SourceFile) -> dict[str, TypeEnvironment]:
    """Validate all plans, calls, signatures, and the acyclic call graph.

    Args:
        source_file: Complete source unit providing call-resolution context.

    Returns:
        Checked type environments keyed by plan name.

    Raises:
        SemanticError: If a plan or call is invalid or recursion is present.
    """
    if source_file.imports:
        raise SemanticError("unresolved imports require load() or load_module()")
    source_file, _ = resolve_source_types(source_file)
    plans = {plan.name: plan for plan in source_file.plans}
    checkers: dict[str, TypeChecker] = {}
    environments: dict[str, TypeEnvironment] = {}
    for plan in source_file.plans:
        Validator(plan).validate()
        DefiniteAssignmentAnalyzer(plan).analyze()
        checker = TypeChecker(plan)
        environments[plan.name] = checker.check()
        checkers[plan.name] = checker

    calls: dict[str, list[ast.Call]] = {name: [] for name in plans}
    graph: dict[str, set[str]] = {name: set() for name in plans}
    for plan in source_file.plans:
        for call in _calls(plan.body):
            callee = plans.get(call.plan)
            if callee is None:
                raise SemanticError(
                    f"plan {plan.name!r} calls unknown plan {call.plan!r}"
                )
            if callee.kind in {"CONS", "MAIN"}:
                raise SemanticError(
                    f"{callee.kind} {callee.name!r} cannot be called with parentheses"
                )
            if callee.kind == "PLAN" and callee.module != plan.module:
                raise SemanticError(f"PLAN {callee.name!r} is private to its module")
            calls[plan.name].append(call)
            graph[plan.name].add(call.plan)
        for reference in _constant_references(plan.body):
            callee = plans.get(reference.name)
            if callee is None or callee.kind != "CONS":
                raise SemanticError(
                    f"bare reference {reference.name!r} must name a CONS"
                )
            graph[plan.name].add(reference.name)
    _reject_recursive_calls(graph)

    checked: set[str] = set()

    def check_plan(name: str) -> None:
        """Check callees before propagating their signatures into a caller."""
        if name in checked:
            return
        for callee_name in graph[name]:
            check_plan(callee_name)
        for call in calls[name]:
            _check_call(
                call,
                plans[call.plan],
                checkers[name],
                checkers[call.plan].environment(),
            )
        environments[name] = checkers[name].environment()
        checked.add(name)

    for plan in source_file.plans:
        check_plan(plan.name)
    return environments


class DefiniteAssignmentAnalyzer:
    """Reject reads of intermediate registers not assigned on every path."""

    def __init__(self, program: ast.Program):
        """Create an analyzer for one plan.

        Args:
            program: Plan whose intermediate-register flow will be checked.
        """
        self.program = program

    def analyze(self) -> None:
        """Check the plan body from an initially empty set of ``Z`` values."""
        self._statement(self.program.body, set())

    def _statement(
        self, statement: ast.Statement, assigned: set[str]
    ) -> set[str] | None:
        """Analyze one statement and return its normally reachable exit state.

        Args:
            statement: Statement whose reads and writes are inspected.
            assigned: Complete intermediate registers initialized on entry.

        Returns:
            Registers definitely assigned after normal completion, or ``None``
            when the statement unconditionally transfers control with ``Fin``.

        Raises:
            SemanticError: If a potentially uninitialized intermediate is read
                or used as the base of an indexed assignment.
        """
        if isinstance(statement, ast.Block):
            current = set(assigned)
            for child in statement.statements:
                result = self._statement(child, current)
                if result is None:
                    return None
                current = result
            return current
        if isinstance(statement, ast.Display):
            self._expression(statement.value, assigned)
            return set(assigned)
        if isinstance(statement, ast.Assignment):
            self._expression(statement.value, assigned)
            self._target(statement.target, assigned)
            result = set(assigned)
            if statement.target.name.startswith("Z") and all(
                access.index is None for access in statement.target.accesses
            ):
                result.add(statement.target.name)
            return result
        if isinstance(statement, ast.Call):
            for argument in statement.arguments:
                self._expression(argument, assigned)
            result = set(assigned)
            for target in statement.targets:
                self._target(target, result)
                if target.name.startswith("Z") and all(
                    access.index is None for access in target.accesses
                ):
                    result.add(target.name)
            return result
        if isinstance(statement, ast.If):
            self._expression(statement.condition, assigned)
            self._statement(statement.body, set(assigned))
            return set(assigned)
        if isinstance(statement, ast.While):
            for clause in statement.body.statements:
                if self._statement(clause, set(assigned)) is None:
                    break
            return set(assigned)
        if isinstance(statement, ast.For):
            for argument in statement.arguments:
                self._expression(argument, assigned)
            body_assigned = set(assigned)
            if statement.variable is not None and statement.variable.name.startswith(
                "Z"
            ):
                self._target(statement.variable, assigned)
                if all(access.index is None for access in statement.variable.accesses):
                    body_assigned.add(statement.variable.name)
            self._statement(statement.body, body_assigned)
            return set(assigned)
        if isinstance(statement, ast.Fin):
            return None
        raise SemanticError(f"unsupported statement {type(statement).__name__}")

    def _target(self, variable: ast.Variable, assigned: set[str]) -> None:
        """Check reads needed to assign one complete or indexed target.

        Args:
            variable: Assignment or loop target being evaluated.
            assigned: Complete intermediate registers initialized beforehand.

        Raises:
            SemanticError: If an index reads an uninitialized intermediate or
                an indexed assignment requires an uninitialized base register.
        """
        for access in variable.accesses:
            if access.index is not None:
                self._expression(access.index, assigned)
        if (
            variable.name.startswith("Z")
            and any(access.index is not None for access in variable.accesses)
            and variable.name not in assigned
        ):
            raise SemanticError(
                f"intermediate register {variable.name!r} may be uninitialized "
                "before indexed assignment"
            )

    def _expression(self, expression: ast.Expression, assigned: set[str]) -> None:
        """Reject uninitialized intermediate reads in an expression tree.

        Args:
            expression: Expression whose variable reads are traversed.
            assigned: Complete intermediate registers initialized beforehand.

        Raises:
            SemanticError: If the expression reads an intermediate absent from
                ``assigned``.
        """
        if isinstance(expression, ast.Variable):
            if expression.name.startswith("Z") and expression.name not in assigned:
                raise SemanticError(
                    f"intermediate register {expression.name!r} may be uninitialized"
                )
            for access in expression.accesses:
                if access.index is not None:
                    self._expression(access.index, assigned)
            return
        if isinstance(expression, ast.TupleValue):
            for item in expression.items:
                self._expression(item, assigned)
        elif isinstance(expression, ast.ArrayConstruction):
            for item in (*expression.sizes, expression.initializer):
                self._expression(item, assigned)
        elif isinstance(expression, ast.CollectionLiteral):
            for item in expression.items:
                self._expression(item, assigned)
        elif isinstance(expression, (ast.CollectionOperation, ast.TypePredicate)):
            for argument in expression.arguments:
                self._expression(argument, assigned)
        elif isinstance(expression, ast.PredicateExpression):
            self._expression(expression.collection, assigned)
            self._expression(expression.predicate, assigned)
        elif isinstance(expression, ast.Unary):
            self._expression(expression.operand, assigned)
        elif isinstance(expression, ast.Length):
            self._expression(expression.array, assigned)
        elif isinstance(expression, ast.Binary):
            self._expression(expression.left, assigned)
            self._expression(expression.right, assigned)


def _constant_references(node: object) -> list[ast.ConstantReference]:
    """Collect CONS dependencies, including references nested in expressions."""
    if isinstance(node, ast.ConstantReference):
        return [node]
    if isinstance(node, tuple):
        return [reference for item in node for reference in _constant_references(item)]
    if is_dataclass(node) and not isinstance(node, type):
        return [
            reference
            for field in fields(node)
            for reference in _constant_references(getattr(node, field.name))
        ]
    return []


def _calls(statement: ast.Statement) -> list[ast.Call]:
    """Collect calls recursively from one statement subtree."""
    if isinstance(statement, ast.Call):
        return [statement]
    if isinstance(statement, ast.Block):
        return [call for child in statement.statements for call in _calls(child)]
    if isinstance(statement, ast.If):
        return _calls(statement.body)
    if isinstance(statement, ast.While):
        return _calls(statement.body)
    if isinstance(statement, ast.For):
        return _calls(statement.body)
    return []


def _check_call(
    call: ast.Call,
    callee: ast.Program,
    caller_checker: TypeChecker,
    callee_environment: TypeEnvironment,
) -> None:
    """Check one call and propagate its generic constraints to the caller."""
    if len(call.arguments) != len(callee.inputs):
        raise SemanticError(
            f"call to {callee.name!r} expects {len(callee.inputs)} argument(s), "
            f"received {len(call.arguments)}"
        )
    if len(call.targets) != len(callee.outputs):
        raise SemanticError(
            f"call to {callee.name!r} returns {len(callee.outputs)} value(s), "
            f"but has {len(call.targets)} target(s)"
        )

    caller_environment = caller_checker.environment()
    solver = GenericSolver()
    dimension_solver = DimensionSolver()
    caller_generics: dict[str, str] = {}
    caller_dimensions: dict[str, str] = {}
    edges: list[tuple[ValueType, ValueType, str]] = []

    for argument, parameter in zip(call.arguments, callee.inputs):
        actual = _scoped_type(
            caller_checker.expression_type(argument),
            caller_environment,
            "caller",
            solver,
            caller_generics,
            dimension_solver,
            caller_dimensions,
        )
        expected = _scoped_type(
            callee_environment.variable_type(parameter),
            callee_environment,
            "callee",
            solver,
            dimension_solver=dimension_solver,
        )
        edges.append((expected, actual, f"call to {callee.name!r}"))
    for target, result in zip(call.targets, callee.outputs):
        expected = _scoped_type(
            caller_checker.variable_type(target),
            caller_environment,
            "caller",
            solver,
            caller_generics,
            dimension_solver,
            caller_dimensions,
        )
        actual = _scoped_type(
            callee_environment.variable_type(result),
            callee_environment,
            "callee",
            solver,
            dimension_solver=dimension_solver,
        )
        edges.append((expected, actual, f"result from {callee.name!r}"))

    for edge_target, edge_source, context in edges:
        _constrain_call_edge(
            edge_target, edge_source, solver, dimension_solver, context
        )
    for edge_target, edge_source, context in edges:
        _check_resolved_call_edge(edge_target, edge_source, solver, context)
    _propagate_caller_generics(caller_checker, caller_generics, solver)
    _propagate_caller_dimensions(caller_checker, caller_dimensions, dimension_solver)


def _scoped_type(
    value_type: ValueType,
    environment: TypeEnvironment,
    scope: str,
    solver: GenericSolver,
    caller_generics: dict[str, str] | None = None,
    dimension_solver: DimensionSolver | None = None,
    caller_dimensions: dict[str, str] | None = None,
) -> ValueType:
    """Copy a type's generic into one call-local constraint namespace."""
    assert dimension_solver is not None
    dimensions: list[str] = []
    for name in value_type.dimensions:
        original = environment.dimension_root(name)
        scoped_dimension = f"d@{scope}:{original}"
        dimension_solver.add(scoped_dimension)
        dimensions.append(scoped_dimension)
        if caller_dimensions is not None:
            caller_dimensions[scoped_dimension] = original
    if value_type.collection:
        assert value_type.item is not None
        return ValueType(
            tuple(dimensions),
            "",
            (),
            value_type.collection,
            _scoped_type(
                value_type.item,
                environment,
                scope,
                solver,
                caller_generics,
                dimension_solver,
                caller_dimensions,
            ),
            value_type.alias,
            value_type.restrictions,
        )
    if value_type.elements:
        return ValueType(
            tuple(dimensions),
            "",
            tuple(
                _scoped_type(
                    x,
                    environment,
                    scope,
                    solver,
                    caller_generics,
                    dimension_solver,
                    caller_dimensions,
                )
                for x in value_type.elements
            ),
            "",
            None,
            value_type.alias,
            value_type.restrictions,
        )
    if not value_type.base.startswith("X"):
        return ValueType(
            tuple(dimensions),
            value_type.base,
            alias=value_type.alias,
            restrictions=value_type.restrictions,
        )

    original = environment.generic_root(value_type.base)
    scoped = f"X@{scope}:{original}"
    solver.find(scoped)
    concrete = environment.concrete_generics.get(original)
    if concrete is not None:
        solver.bind(scoped, concrete, "plan-call signature")
    for requirement in environment.generic_requirements.get(original, frozenset()):
        solver.require(scoped, requirement, "plan-call signature")
    if caller_generics is not None:
        caller_generics[scoped] = original
    return ValueType(
        tuple(dimensions),
        scoped,
        alias=value_type.alias,
        restrictions=value_type.restrictions,
    )


def _constrain_call_edge(
    target: ValueType,
    source: ValueType,
    solver: GenericSolver,
    dimension_solver: DimensionSolver,
    context: str,
) -> None:
    """Collect scalar equalities implied by one directional call edge."""
    if len(target.dimensions) != len(source.dimensions):
        raise SemanticError(f"{context} cannot store {source} in {target}")
    for target_name, source_name in zip(target.dimensions, source.dimensions):
        dimension_solver.union(target_name, source_name)
    if target.collection or source.collection:
        if (
            target.collection != source.collection
            or target.item is None
            or source.item is None
        ):
            raise SemanticError(f"{context} cannot store {source} in {target}")
        _constrain_call_edge(
            target.item, source.item, solver, dimension_solver, context
        )
        return
    if target.elements or source.elements:
        if len(target.elements) != len(source.elements):
            raise SemanticError(f"{context} cannot store {source} in {target}")
        for target_item, source_item in zip(target.elements, source.elements):
            _constrain_call_edge(
                target_item, source_item, solver, dimension_solver, context
            )
        return
    if target.base.startswith("X") and source.base.startswith("X"):
        solver.union(target.base, source.base, context)
    elif target.base.startswith("X"):
        solver.bind(target.base, source.base, context)
    elif source.base.startswith("X"):
        source_base = solver.resolved(source.base)
        if is_bit_vector_base(target.base) and source_base in {"i", "u"}:
            return
        if is_bit_vector_base(target.base) and source_base.startswith("X"):
            solver.require(source.base, "integer", context)
            return
        if target.base == "f":
            # Assignment to f accepts either numeric representation.  Preserve
            # that choice for a source generic instead of prematurely binding
            # it to f and normalizing the caller's own value.
            solver.require(source.base, "numeric", context)
        else:
            solver.bind(source.base, target.base, context)


def _check_resolved_call_edge(
    target: ValueType,
    source: ValueType,
    solver: GenericSolver,
    context: str,
) -> None:
    """Require a solved call edge to support assignment in its direction."""
    target_base = solver.resolved(target.base)
    source_base = solver.resolved(source.base)
    if target.collection or source.collection:
        if (
            target.collection != source.collection
            or target.item is None
            or source.item is None
        ):
            raise SemanticError(f"{context} cannot store {source} in {target}")
        _check_resolved_call_edge(target.item, source.item, solver, context)
        return
    if target.elements or source.elements:
        if len(target.elements) != len(source.elements):
            raise SemanticError(f"{context} cannot store {source} in {target}")
        for target_item, source_item in zip(target.elements, source.elements):
            _check_resolved_call_edge(target_item, source_item, solver, context)
        return
    if target_base.startswith("X") or source_base.startswith("X"):
        return
    if (
        target_base == source_base
        or (target_base == "f" and source_base in {"i", "u"})
        or (target_base == "i" and source_base == "u")
        or (target_base == "u" and source_base == "i")
        or (is_bit_vector_base(target_base) and source_base in {"i", "u"})
    ):
        return
    raise SemanticError(f"{context} cannot store {source_base} in {target_base}")


def _propagate_caller_generics(
    checker: TypeChecker,
    caller_generics: dict[str, str],
    solver: GenericSolver,
) -> None:
    """Apply call-imposed aliases, bindings, and requirements to a caller."""
    by_call_root: dict[str, list[str]] = {}
    for scoped, original in caller_generics.items():
        by_call_root.setdefault(solver.find(scoped), []).append(original)
    for originals in by_call_root.values():
        first = originals[0]
        for other in originals[1:]:
            checker.generics.union(first, other, "plan-call signature")

    requirements = solver.normalized_requirements()
    for scoped, original in caller_generics.items():
        for requirement in requirements.get(scoped, frozenset()):
            checker.generics.require(original, requirement, "plan-call signature")
        resolved = solver.resolved(scoped)
        if not resolved.startswith("X"):
            checker.generics.bind(original, resolved, "plan-call signature")


def _propagate_caller_dimensions(
    checker: TypeChecker,
    caller_dimensions: dict[str, str],
    solver: DimensionSolver,
) -> None:
    """Apply call-imposed dimension equalities to the caller's shape solver."""
    by_call_root: dict[str, list[str]] = {}
    for scoped, original in caller_dimensions.items():
        by_call_root.setdefault(solver.find(scoped), []).append(original)
    for originals in by_call_root.values():
        first = originals[0]
        for other in originals[1:]:
            checker.dimensions.union(first, other)


def _reject_recursive_calls(graph: dict[str, set[str]]) -> None:
    """Reject direct and indirect recursion in a plan-call graph."""
    active: list[str] = []
    finished: set[str] = set()

    def visit(name: str) -> None:
        if name in active:
            cycle = active[active.index(name) :] + [name]
            path = " -> ".join(cycle)
            raise SemanticError(f"recursive plan calls are not supported: {path}")
        if name in finished:
            return
        active.append(name)
        for callee in graph[name]:
            visit(callee)
        active.pop()
        finished.add(name)

    for name in graph:
        visit(name)


def validate(program: ast.Program | ast.SourceFile) -> None:
    """Validate one plan or every plan in a source file.

    Args:
        program: Parsed plan or complete source file to validate.

    Raises:
        SemanticError: If any semantic or static type rule is violated.
    """
    if isinstance(program, ast.SourceFile):
        analyze_source(program)
        return
    analyze(program)
