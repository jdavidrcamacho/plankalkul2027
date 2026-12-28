"""Interpreter for the abstract syntax tree."""

from __future__ import annotations

import copy
from collections.abc import Callable, Iterable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import partial
from math import prod
from types import MappingProxyType

from . import ast, intrinsics, operators
from .errors import ExecutionError, SemanticError
from .limits import Budget, ExecutionLimits
from .named_types import resolve_program_types, resolve_source_types
from .output import check_output_size, format_value
from .parser import parse_source
from .semantic import analyze, analyze_source
from .type_model import Value as Value
from .typecheck import (
    RuntimeTypeChecker,
    TypeEnvironment,
    ValueType,
    bit_vector_width,
    is_bit_vector_base,
)


class _UnresolvedDimension(ExecutionError):
    """Signal that result storage must wait for a dimension binding."""


class _FinSignal(Exception):
    """Internal control-flow signal caught by the nearest guarded ``W`` loop."""


@dataclass
class Memory:
    """Named storage used by a running Plankalkül program.

    Attributes:
        values: Mapping from register or dimension names to runtime values.
    """

    values: dict[str, Value] = field(default_factory=dict)

    def copy(self) -> Memory:
        """Return an independent deep copy of this memory.

        Returns:
            New memory whose nested arrays do not alias this instance.
        """
        return Memory(copy.deepcopy(self.values))

    def __getitem__(self, name: str) -> Value:
        """Read a named value.

        Args:
            name: Register or dimension name to retrieve.

        Returns:
            The stored scalar, tuple, or array value.

        Raises:
            ExecutionError: If ``name`` has not been initialized.
        """
        try:
            return self.values[name]
        except KeyError as error:
            raise ExecutionError(
                f"variable {name!r} has not been initialized"
            ) from error

    def __setitem__(self, name: str, value: Value) -> None:
        """Store a value under a variable name.

        Args:
            name: Register or dimension name to update.
            value: Scalar, tuple, or array value to store.
        """
        self.values[name] = value

    def __str__(self) -> str:
        """Return a readable representation of stored values.

        Returns:
            The underlying mapping's standard string representation.
        """
        return str(self.values)


@dataclass(frozen=True)
class TraceEvent:
    """An execution observation with an independent memory snapshot.

    Attributes:
        plan: Current declaration's linked name.
        depth: Call depth, starting at zero for a host entry.
        phase: enter, before, after, or return.
        statement: AST statement class, or an empty string for call boundaries.
        memory: Copied registers, dimensions, and active lexical loop bindings.
        span: Statement source range when available.
    """

    plan: str
    depth: int
    phase: str
    statement: str
    memory: dict[str, Value]
    span: ast.SourceSpan | None = None


class Interpreter:
    """Reusable interpreter configuration with a fresh frame per call."""

    def __init__(
        self,
        memory: Memory | None = None,
        source_file: ast.SourceFile | None = None,
        output: Callable[[str], None] | None = None,
        trace: Callable[[TraceEvent], None] | None = None,
        depth: int = 0,
        environments: Mapping[str, TypeEnvironment] | None = None,
        limits: ExecutionLimits | None = None,
        budget: Budget | None = None,
        plans: Mapping[str, ast.Program] | None = None,
        trace_memory: bool = True,
        strict_results: bool = False,
    ):
        """Snapshot the seed and create a factory for independent invocations."""
        seed = (memory or Memory()).copy()
        self._memory = ContextVar[Memory]("last_memory", default=seed.copy())
        self._frame = partial(
            ExecutionFrame,
            seed,
            source_file,
            output,
            trace,
            depth,
            environments,
            limits,
            budget,
            plans,
            trace_memory,
            strict_results,
        )

    @property
    def memory(self) -> Memory:
        """Return the last completed invocation's memory in this context."""
        return self._memory.get()

    def run(self, program: ast.Program, inputs: Iterable[Value] = ()) -> list[Value]:
        """Run independently even when an observer calls back into this instance."""
        frame = self._frame()
        try:
            return frame.run(program, inputs)
        finally:
            self._memory.set(frame.memory)


def _independent_cells(value_type: ValueType) -> bool:
    """Return whether every contract applies only to a full array cell."""
    return (
        bool(value_type.dimensions)
        and not value_type.elements
        and all(
            rule.array_depth == len(value_type.dimensions)
            for rule in value_type.restrictions
        )
    )


@dataclass
class _PendingArray:
    """Flat initialization flags for a rectangular array of scalar leaves."""

    shape: list[int]
    flags: bytearray
    remaining: int

    @classmethod
    def create(cls, value: Value, rank: int) -> _PendingArray:
        """Infer reachable dimensions from the rectangular default."""
        shape = []
        count = 1
        for _ in range(rank):
            if not isinstance(value, list):
                raise ExecutionError("invalid result shape")
            shape.append(len(value))
            count *= len(value)
            if not value:
                break
            value = value[0]
        return cls(shape, bytearray((count + 7) // 8), count)

    def mark(self, indices: list[int]) -> None:
        """Mark a cell or a contiguous subarray once, ignoring repeat writes."""
        if len(indices) > len(self.shape):
            return
        start = 0
        size = prod(self.shape)
        for index, dimension in zip(indices, self.shape):
            size //= dimension
            start += index * size
        for i in range(start, start + size):
            byte, bit = divmod(i, 8)
            mask = 1 << bit
            if not self.flags[byte] & mask:
                self.flags[byte] |= mask
                self.remaining -= 1


class ExecutionFrame:
    """Execute a parsed program against isolated memory.

    Attributes:
        memory: Execution-local register and dimension storage.
        type_checker: Per-run runtime checker, initialized by :meth:`run`.
        output: Display callback, or None for immediate standard output.
    """

    def __init__(
        self,
        memory: Memory | None = None,
        source_file: ast.SourceFile | None = None,
        output: Callable[[str], None] | None = None,
        trace: Callable[[TraceEvent], None] | None = None,
        depth: int = 0,
        environments: Mapping[str, TypeEnvironment] | None = None,
        limits: ExecutionLimits | None = None,
        budget: Budget | None = None,
        plans: Mapping[str, ast.Program] | None = None,
        trace_memory: bool = True,
        strict_results: bool = False,
    ):
        """Create an interpreter with an isolated copy of optional memory.

        Args:
            memory: Optional seed memory. Its values are deep-copied so execution
                cannot mutate the caller's object.
            source_file: Source unit used to resolve plan calls.
            output: Optional callback receiving each formatted display value.
                None writes to standard output with a trailing newline and flush.
            trace: Optional observer receiving independent execution snapshots.
            depth: Current call depth for trace events.
            environments: Checked plans shared within one execution.
            limits: Per-invocation resource limits.
            budget: Existing budget shared by sibling or nested calls.
            plans: Linked plans indexed by name.
            strict_results: Require explicit assignment of all result leaves.
            trace_memory: Include memory snapshots in trace events.
        """
        self._seed = memory or Memory()
        self.memory = self._seed.copy()
        self.plans = (
            plans
            if plans is not None
            else ({p.name: p for p in source_file.plans} if source_file else {})
        )
        self.limits = limits
        self.budget = budget or (Budget(limits) if limits else None)
        self._stored_bindings: dict[str, dict[str, str]] = {}
        self._pending_arrays: dict[str, _PendingArray] = {}
        self.trace_memory = trace_memory
        self.strict_results = strict_results
        self.type_checker: RuntimeTypeChecker | None = None
        self.source_file = source_file
        self.environments = environments
        self.output = output
        self.trace = trace
        self.depth = depth
        self.plan_name = ""
        self.loop_scopes: list[dict[str, tuple[Value, ValueType]]] = []
        self.pending_results: dict[str, set[tuple[int, ...]]] = {}

    def run(self, program: ast.Program, inputs: Iterable[Value] = ()) -> list[Value]:
        """Execute a program with inputs and return its declared outputs.

        Args:
            program: Parsed program to validate and execute.
            inputs: Values bound positionally to the declared input registers.

        Returns:
            Deeply stored output values in declaration order.

        Raises:
            SemanticError: If the program fails semantic or static type checks.
            ExecutionError: If inputs or an operation are invalid at runtime.
        """
        if self.budget:
            self.budget.check("call_depth", self.depth)
        try:
            return self._run(program, inputs)
        except ValueError as error:
            if "integer string conversion" not in str(error):
                raise
            raise ExecutionError(
                "integer exceeds the host decimal rendering limit"
            ) from error
        except RecursionError as error:
            raise ExecutionError("execution nesting too deep") from error

    def _run(self, program: ast.Program, inputs: Iterable[Value]) -> list[Value]:
        """Bind inputs and execute in a fresh frame."""
        if self.source_file is not None and self.environments is None:
            compiled = compile_source(self.source_file)
            self.source_file = compiled.source
            self.plans = compiled.plans
            self.environments = compiled.environments
        if self.environments is not None:
            if program.name not in self.plans:
                raise ExecutionError(f"unknown plan {program.name!r}")
            program = self.plans[program.name]
            environment = self.environments[program.name]
        else:
            program = resolve_program_types(program)
            environment = analyze(program, resolved=True)
        self.type_checker = RuntimeTypeChecker(
            environment, self._validate_restriction, self.budget
        )
        arguments = list(inputs)
        if len(arguments) != len(program.inputs):
            raise ExecutionError(
                f"{program.name} expects {len(program.inputs)} input(s), "
                f"received {len(arguments)}"
            )
        self._validate_seeded_dimensions()

        for variable, value in zip(program.inputs, arguments):
            self._bind_input(variable, value)

        for output in program.outputs:
            if self.strict_results and output.name in self._seed.values:
                raise ExecutionError(
                    f"strict results prohibit seeded result {output.name!r}"
                )
            if output.name not in self.memory.values:
                try:
                    self._initialize_result(output)
                except _UnresolvedDimension:
                    pass

        self.plan_name = program.name
        self._observe("enter")
        self._execute(program.body)
        for output in program.outputs:
            if output.name not in self.memory.values:
                self._initialize_result(output)
            pending = self._pending_arrays.get(output.name)
            if self.pending_results.get(output.name) or (pending and pending.remaining):
                raise ExecutionError(
                    f"result {output.name!r} has incomplete construction"
                )
        results = [self._read(output, allow_result=True) for output in program.outputs]
        self._observe("return")
        return results

    def _observe(self, phase: str, statement: ast.Statement | None = None) -> None:
        """Copy memory only when tracing is enabled; observers cannot mutate it."""
        if self.trace is not None:
            values: dict[str, Value] = {}
            if self.trace_memory:
                values.update(self.memory.values)
                for scope in self.loop_scopes:
                    values.update({name: pair[0] for name, pair in scope.items()})
            self.trace(
                TraceEvent(
                    self.plan_name,
                    self.depth,
                    phase,
                    type(statement).__name__ if statement else "",
                    copy.deepcopy(values),
                    statement.span if statement else None,
                )
            )

    def _execute(self, statement: ast.Statement) -> None:
        """Observe one statement before and after successful execution."""
        if self.budget:
            self.budget.consume("steps")
        self._observe("before", statement)
        try:
            self._execute_statement(statement)
        except ValueError as error:
            if "integer string conversion" not in str(error):
                raise
            diagnostic = ExecutionError(
                "integer exceeds the host decimal rendering limit"
            )
            diagnostic.locate(statement.span)
            raise diagnostic from error
        except ExecutionError as error:
            error.locate(statement.span)
            raise
        self._observe("after", statement)

    def _execute_statement(self, statement: ast.Statement) -> None:
        """Execute one statement subtree.

        Args:
            statement: Statement to execute.

        Raises:
            ExecutionError: If the statement or a runtime operation is invalid.
        """
        if isinstance(statement, ast.Block):
            for child in statement.statements:
                self._execute(child)
            return

        if isinstance(statement, ast.Display):
            displayed = self._evaluate(statement.value)
            if self.budget and self.budget.limits.output_chars is not None:
                check_output_size(
                    displayed,
                    self.budget.limits.output_chars - self.budget.output_chars,
                )
            text = format_value(displayed)
            if self.budget:
                self.budget.consume("output_chars", len(text))
            if self.output is None:
                print(text, flush=True)
            else:
                self.output(text)
            return None

        if isinstance(statement, ast.Assignment):
            value = self._evaluate(statement.value)
            self._assign(statement.target, value)
            return

        if isinstance(statement, ast.Call):
            if self.source_file is None:
                raise ExecutionError("plan calls require source-file context")
            arguments = [self._evaluate(item) for item in statement.arguments]
            callee = self.plans[statement.plan]
            child_interpreter = ExecutionFrame(
                source_file=self.source_file,
                output=self.output,
                trace=self.trace,
                depth=self.depth + 1,
                environments=self.environments,
                budget=self.budget,
                plans=self.plans,
                trace_memory=self.trace_memory,
                strict_results=self.strict_results,
            )
            outputs = child_interpreter.run(callee, arguments)
            for target, value in zip(statement.targets, outputs):
                self._assign(target, value)
            return None

        if isinstance(statement, ast.Fin):
            raise _FinSignal

        if isinstance(statement, ast.If):
            condition = self._evaluate(statement.condition)
            if condition:
                self._execute(statement.body)
            return

        if isinstance(statement, ast.While):
            self._execute_guarded_while(statement)
            return None

        if isinstance(statement, ast.For):
            values, value_type = self._structured_iteration_values(statement)
            lexical = (
                statement.variable is not None
                and not statement.variable.name.startswith("Z")
            )
            if lexical:
                self.loop_scopes.append({})
            try:
                for value in values:
                    if statement.variable is not None:
                        if lexical:
                            self.loop_scopes[-1][statement.variable.name] = (
                                value,
                                value_type,
                            )
                        else:
                            self._assign(statement.variable, value)
                    self._execute(statement.body)
            finally:
                if lexical:
                    self.loop_scopes.pop()
            return

        raise ExecutionError(f"unsupported statement {type(statement).__name__}")

    def _structured_iteration_values(
        self, statement: ast.For
    ) -> tuple[Iterable[Value], ValueType]:
        """Evaluate one ``W0``--``W5`` header into deterministic values.

        Args:
            statement: Statically checked structured iteration.

        Returns:
            A finite iterable snapshot and the type of each exposed value.

        Raises:
            ExecutionError: If a count or endpoint is not an integer, a count
                is negative, or a traversal value is not an array or string.
        """
        arguments = [self._evaluate(argument) for argument in statement.arguments]
        if statement.operator in {"W0", "W1", "W2"}:
            value = arguments[0]
            if isinstance(value, bool):
                raise ExecutionError(
                    f"{statement.operator} expression cannot be Boolean"
                )
            if isinstance(value, int):
                if value < 0:
                    if statement.operator == "W1":
                        raise ExecutionError(
                            f"for-loop bound must be non-negative, got {value}"
                        )
                    raise ExecutionError(
                        f"{statement.operator} bound must be non-negative, got {value}"
                    )
                if statement.operator in {"W0", "W1"}:
                    return range(value), ValueType((), "u")
                return range(value, 0, -1), ValueType((), "u")
            if statement.operator == "W0":
                raise ExecutionError("W0 expression must be an integer")
            if not isinstance(value, (list, str)):
                raise ExecutionError(
                    f"{statement.operator} expression must be an integer, array, "
                    "or string"
                )
            expression_type = self._runtime_expression_type(statement.arguments[0])
            item_type = (
                ValueType((), "c")
                if expression_type.base == "s" and not expression_type.dimensions
                else expression_type.element()
            )
            snapshot = copy.deepcopy(value)
            return (
                snapshot if statement.operator == "W1" else reversed(snapshot),
                item_type,
            )

        start = self._loop_endpoint(statement.operator, arguments[0], 1)
        stop = self._loop_endpoint(statement.operator, arguments[1], 2)
        endpoint_types = [
            self._runtime_expression_type(argument) for argument in statement.arguments
        ]
        item_type = ValueType(
            (), "u" if all(item.base == "u" for item in endpoint_types) else "i"
        )
        if statement.operator == "W3":
            return range(start, stop), item_type
        if statement.operator == "W4":
            return range(start, stop, -1), item_type
        step = 1 if start < stop else -1
        return range(start, stop, step), item_type

    @staticmethod
    def _loop_endpoint(operator: str, value: Value, position: int) -> int:
        """Require one bounded-loop endpoint to be a non-Boolean integer."""
        if isinstance(value, bool) or not isinstance(value, int):
            raise ExecutionError(
                f"{operator} endpoint {position} must be an integer, got {value!r}"
            )
        return value

    def _execute_guarded_while(self, statement: ast.While) -> None:
        """Execute guarded sweeps until no guard matches or ``Fin`` runs.

        Each sweep evaluates top-level guards in source order against the
        current memory. Every true guard executes its statement, so mutations
        from an earlier clause are visible to later guards in the same sweep.

        Args:
            statement: Validated guarded repetition whose body contains only
                conditional clauses and optional ``Fin`` statements.

        Raises:
            ExecutionError: If a directly constructed AST supplies a non-Boolean
                guard or an invalid top-level clause.
        """
        while True:
            if self.budget:
                self.budget.consume("steps")
            matched = False
            try:
                for clause in statement.body.statements:
                    if isinstance(clause, ast.Fin):
                        raise _FinSignal
                    if not isinstance(clause, ast.If):
                        raise ExecutionError(
                            "W body may contain only guarded commands and Fin"
                        )
                    condition = self._evaluate(clause.condition)
                    operators.require_boolean(condition, "W guard")
                    if condition:
                        matched = True
                        self._execute(clause.body)
            except _FinSignal:
                return None
            if not matched:
                return None

    def _bit_width(self, base: str) -> int:
        """Check the requested width before allocating a mask."""
        width = bit_vector_width(base)
        if self.budget:
            self.budget.check("integer_bits", width)
        return width

    def _evaluate(self, expression: ast.Expression) -> Value:
        """Enforce the integer limit on intermediate results too."""
        value = self._evaluate_value(expression)
        if self.budget:
            if type(value) is int:
                self.budget.check("integer_bits", value.bit_length())
            elif isinstance(value, str):
                self.budget.check("string_chars", len(value))
            elif isinstance(value, set):
                self.budget.check("collection_elements", len(value))
        return value

    def _evaluate_value(self, expression: ast.Expression) -> Value:
        """Evaluate an expression against the current memory.

        Args:
            expression: Expression subtree to evaluate.

        Returns:
            Its scalar, tuple, or array value.

        Raises:
            ExecutionError: If an operator, read, or operand is invalid.
        """
        if isinstance(expression, ast.ConstantReference):
            if self.source_file is None:
                raise ExecutionError("CONS references require source-file context")
            callee = self.plans[expression.name]
            # Only literal float constants with no contracts are pure by construction.
            if (
                self.trace is None
                and self.budget is None
                and isinstance(callee.body, ast.Block)
                and len(callee.body.statements) == 1
            ):
                assignment = callee.body.statements[0]
                if (
                    isinstance(assignment, ast.Assignment)
                    and assignment.target == callee.outputs[0]
                    and isinstance(assignment.value, ast.Number)
                    and isinstance(assignment.value.value, float)
                    and self.environments is not None
                    and not self.environments[callee.name]
                    .registers[assignment.target.name]
                    .has_restrictions()
                ):
                    return operators.number(assignment.value.value)
            child = ExecutionFrame(
                source_file=self.source_file,
                output=self.output,
                trace=self.trace,
                depth=self.depth + 1,
                environments=self.environments,
                budget=self.budget,
                plans=self.plans,
                trace_memory=self.trace_memory,
                strict_results=self.strict_results,
            )
            return child.run(callee)[0]
        if isinstance(expression, ast.Number):
            return operators.number(expression.value)
        if isinstance(expression, ast.Boolean):
            return expression.value
        if isinstance(expression, (ast.Character, ast.String)):
            if self.budget:
                self.budget.allocate("string_chars", len(expression.value))
            return expression.value
        if isinstance(expression, ast.TupleValue):
            return tuple(self._evaluate(item) for item in expression.items)
        if isinstance(expression, ast.ArrayConstruction):
            return self._construct_array(expression)
        if isinstance(expression, ast.CollectionLiteral):
            assert self.type_checker is not None
            item_type = self._resolved_value_type(
                ValueType.from_ref(expression.item_type)
            )
            if self.budget:
                self.budget.allocate("collection_elements", len(expression.items))
            values = [self._evaluate(item) for item in expression.items]
            container = ValueType((), "", collection=expression.kind, item=item_type)
            literal = self.type_checker.check(
                values, container, f"{expression.kind} literal"
            )
            if not isinstance(literal, (list, set)):
                raise ExecutionError("invalid collection literal")
            return literal
        if isinstance(expression, ast.TypePredicate):
            value = self._evaluate(expression.arguments[0])
            expected = {
                "is_string": str,
                "is_bool": bool,
                "is_float": float,
                "is_integer": int,
            }[expression.operator]
            return type(value) is expected
        if isinstance(expression, ast.CollectionOperation):
            return self._evaluate_collection_operation(expression)
        if isinstance(expression, ast.PredicateExpression):
            return self._evaluate_predicate_expression(expression)
        if isinstance(expression, ast.Variable):
            return self._read(expression)
        if isinstance(expression, ast.Unary):
            value = self._evaluate(expression.operand)
            if expression.operator == "!":
                return not value
            if expression.operator == "-":
                operand_type = self._runtime_expression_type(expression.operand)
                if is_bit_vector_base(operand_type.base):
                    width = self._bit_width(operand_type.base)
                    signed = operators.signed_bit_vector(value, width)
                    return operators.wrap_bit_vector(-signed, width)
                return -operators.number(value)
            raise ExecutionError(f"unknown unary operator {expression.operator!r}")
        if isinstance(expression, ast.Length):
            value = self._evaluate(expression.array)
            if not isinstance(value, (list, str, set)):
                raise ExecutionError(
                    f"N() requires an array, string, list, or set, got {value!r}"
                )
            return len(value)
        if isinstance(expression, ast.Binary):
            left_type = self._runtime_expression_type(expression.left)
            right_type = self._runtime_expression_type(expression.right)
            left = self._evaluate(expression.left)
            right = self._evaluate(expression.right)
            if expression.operator == "in":
                if not isinstance(right, (list, set)) or right_type.item is None:
                    raise ExecutionError(
                        f"operator 'in' requires a list or set, got {right!r}"
                    )
                if (
                    isinstance(right, set)
                    and left_type == right_type.item
                    and left_type.base in {"i", "u", "b", "s", "c", "f"}
                    and not left_type.dimensions
                ):
                    return left in right
                return any(
                    self._equal_values(left, left_type, item, right_type.item)
                    for item in right
                )
            bit_vector_base = self._binary_bit_vector_base(left_type, right_type)
            if bit_vector_base is not None:
                return self._evaluate_bit_vector_binary(
                    left,
                    left_type,
                    expression.operator,
                    right,
                    right_type,
                    bit_vector_base,
                )
            if expression.operator in {"=", "!="}:
                equal = self._equal_values(left, left_type, right, right_type)
                return equal if expression.operator == "=" else not equal
            if (
                expression.operator == "+"
                and isinstance(left, str)
                and isinstance(right, str)
            ):
                if self.budget:
                    self.budget.allocate("string_chars", len(left) + len(right))
                return left + right
            if (
                expression.operator in {"<", ">", "<=", ">="}
                and isinstance(left, str)
                and isinstance(right, str)
            ):
                if expression.operator == "<":
                    return left < right
                if expression.operator == ">":
                    return left > right
                if expression.operator == "<=":
                    return left <= right
                return left >= right
            if expression.operator in {"&", "|"}:
                if not isinstance(left, bool) or not isinstance(right, bool):
                    raise ExecutionError(
                        f"operator {expression.operator!r} requires Boolean operands"
                    )
                return left and right if expression.operator == "&" else left or right
            if (
                self.budget
                and expression.operator == "*"
                and type(left) is int
                and type(right) is int
            ):
                self.budget.product(left, right)
            try:
                left_number = operators.number(left)
                right_number = operators.number(right)
                if expression.operator == "+":
                    result = left_number + right_number
                elif expression.operator == "-":
                    result = left_number - right_number
                elif expression.operator == "*":
                    result = left_number * right_number
                elif expression.operator == "/":
                    result = left_number / right_number
                elif expression.operator == "<":
                    return left_number < right_number
                elif expression.operator == ">":
                    return left_number > right_number
                elif expression.operator == "<=":
                    return left_number <= right_number
                elif expression.operator == ">=":
                    return left_number >= right_number
                else:
                    raise ExecutionError(
                        f"unknown binary operator {expression.operator!r}"
                    )
            except (ExecutionError, OverflowError, ZeroDivisionError) as error:
                raise ExecutionError(
                    f"cannot evaluate {left!r} {expression.operator} {right!r}"
                ) from error
            return operators.finite_result(result, left, expression.operator, right)
        raise ExecutionError(f"unsupported expression {type(expression).__name__}")

    def _construct_array(self, expression: ast.ArrayConstruction) -> Value:
        """Construct independent cells, bind sizes, and check restrictions."""
        value_type = ValueType.from_ref(expression.type)
        sizes = [self._evaluate(size) for size in expression.sizes]
        shape: list[int] = []
        leaf = value_type
        cells = 1
        slots = 0
        for name, size in zip(value_type.dimensions, sizes):
            count = self._require_dimension(name, size)
            self._reconcile_dimension(name, count, "array construction")
            leaf = leaf.element()
            if cells:
                shape.append(count)
                cells *= count
                slots += cells
        if self.budget:
            self.budget.allocate("array_elements", slots)
        assert self.type_checker is not None
        value = self.type_checker.check(
            self._evaluate(expression.initializer), leaf, "array initializer"
        )
        for count in reversed(shape):
            value = [copy.deepcopy(value) for _ in range(count)]
        checked = self.type_checker.check(value, value_type, "array construction")
        assert isinstance(checked, list)
        self._validate_typed_shape(checked, value_type, "array construction")
        return checked

    def _evaluate_collection_operation(
        self, expression: ast.CollectionOperation
    ) -> Value:
        """Evaluate one checked dynamic list or set operation."""
        values = [self._evaluate(argument) for argument in expression.arguments]
        operator = expression.operator
        collection = values[0]
        if operator in intrinsics.ARITIES:
            return intrinsics.evaluate(operator, values, self.budget)
        if operator in {"div", "mod"}:
            left, right = values
            if type(left) is not int or type(right) is not int:
                raise ExecutionError("DIV and MOD require integers")
            if right == 0:
                raise ExecutionError("integer division by zero")
            return left // right if operator == "div" else left % right
        if operator == "length":
            assert isinstance(collection, (list, set))
            return len(collection)
        if operator in {"first", "last"}:
            assert isinstance(collection, list)
            if not collection:
                raise ExecutionError(f"{operator.upper()}() requires a non-empty list")
            return copy.deepcopy(collection[0 if operator == "first" else -1])
        if operator in {"minimum", "maximum"}:
            assert isinstance(collection, (list, set))
            if not collection:
                raise ExecutionError(
                    f"{operator.upper()}() requires a non-empty collection"
                )
            collection_type = self._runtime_expression_type(expression.arguments[0])
            assert collection_type.item is not None
            key = self._collection_order_key(collection_type.item)
            selected = (
                min(collection, key=key)
                if operator == "minimum"
                else max(collection, key=key)
            )
            return copy.deepcopy(selected)
        if operator == "insert":
            assert isinstance(collection, list)
            index = values[1]
            if isinstance(index, bool) or not isinstance(index, int):
                raise ExecutionError(
                    f"INSERT() index must be an integer, got {index!r}"
                )
            if index < 0 or index > len(collection):
                raise ExecutionError(
                    f"INSERT() index {index} is outside 0..{len(collection)}"
                )
            if self.budget:
                self.budget.allocate("collection_elements", len(collection) + 1)
            result = copy.deepcopy(collection)
            assert self.type_checker is not None
            list_type = self._runtime_expression_type(expression.arguments[0])
            assert list_type.item is not None
            inserted = self.type_checker.check(
                values[2], list_type.item, "INSERT() value"
            )
            assert isinstance(inserted, (bool, int, float, str, list, tuple, set))
            result.insert(index, copy.deepcopy(inserted))
            return result
        if operator == "concat":
            left, right = values
            if isinstance(left, set) and isinstance(right, set):
                if self.budget:
                    self.budget.allocate(
                        "collection_elements",
                        len(left) + sum(item not in left for item in right),
                    )
                combined = copy.deepcopy(left)
                combined.update(copy.deepcopy(right))
                return combined
            assert isinstance(left, list) and isinstance(right, list)
            if self.budget:
                self.budget.allocate("collection_elements", len(left) + len(right))
            return left + right
        raise ExecutionError(f"unsupported collection operation {operator!r}")

    def _collection_order_key(self, item_type: ValueType) -> Callable[[Value], Value]:
        """Return a key implementing the checked element ordering semantics.

        Args:
            item_type: Statically ordered collection element type.

        Returns:
            A key exposing signed bit-vector values or ordinary scalar values.
        """
        resolved = self._resolved_value_type(item_type)
        if is_bit_vector_base(resolved.base):
            width = self._bit_width(resolved.base)
            return lambda value: operators.signed_bit_vector(value, width)
        return lambda value: value

    def _evaluate_predicate_expression(
        self, expression: ast.PredicateExpression
    ) -> Value:
        """Evaluate a quantifier or selection with an isolated lexical binding."""
        collection = self._evaluate(expression.collection)
        if not isinstance(collection, (list, set)):
            raise ExecutionError(
                f"{expression.operator.upper()}() requires a list or set, "
                f"got {collection!r}"
            )
        collection_type = self._runtime_expression_type(expression.collection)
        assert collection_type.item is not None
        items = collection
        matches: list[Value] = []
        self.loop_scopes.append({})
        try:
            for item in items:
                self.loop_scopes[-1][expression.variable.name] = (
                    item,
                    collection_type.item,
                )
                result = self._evaluate(expression.predicate)
                operators.require_boolean(
                    result, f"{expression.operator.upper()}() predicate"
                )
                if expression.operator == "forall" and not result:
                    return False
                if expression.operator == "exists" and result:
                    return True
                if result and expression.operator in {"select_one", "select_all"}:
                    if self.budget:
                        self.budget.check("collection_elements", len(matches) + 1)
                        self.budget.consume("allocation_units")
                    matches.append(copy.deepcopy(item))
        finally:
            self.loop_scopes.pop()
        if expression.operator == "forall":
            return True
        if expression.operator == "exists":
            return False
        if expression.operator == "select_one":
            if len(matches) != 1:
                raise ExecutionError(
                    f"SELECT_ONE() requires exactly one match, found {len(matches)}"
                )
            return matches[0]
        if expression.operator == "select_all":
            return set(matches) if collection_type.collection == "set" else matches
        raise ExecutionError(f"unsupported predicate operation {expression.operator!r}")

    def _equal_values(
        self,
        left: Value,
        left_type: ValueType,
        right: Value,
        right_type: ValueType,
    ) -> bool:
        """Compare compatible values recursively using their declared types.

        Tuple and array containers are traversed so scalar bit-vector
        components retain their signed two's-complement equality semantics
        when compared with ordinary integers.

        Args:
            left: Evaluated left operand.
            left_type: Resolved static type of ``left``.
            right: Evaluated right operand.
            right_type: Resolved static type of ``right``.

        Returns:
            Whether both values are equal under their declared type semantics.
        """
        if left_type.dimensions or right_type.dimensions:
            if not isinstance(left, list) or not isinstance(right, list):
                return False
            if len(left) != len(right):
                return False
            return all(
                self._equal_values(
                    left_item,
                    left_type.element(),
                    right_item,
                    right_type.element(),
                )
                for left_item, right_item in zip(left, right)
            )

        if left_type.collection or right_type.collection:
            if (
                left_type.collection != right_type.collection
                or left_type.item is None
                or right_type.item is None
            ):
                return False
            if left_type.collection == "set":
                if not isinstance(left, set) or not isinstance(right, set):
                    return False
                if len(left) != len(right):
                    return False
                unmatched = list(right)
                for left_item in left:
                    match = next(
                        (
                            index
                            for index, right_item in enumerate(unmatched)
                            if self._equal_values(
                                left_item,
                                left_type.item,
                                right_item,
                                right_type.item,
                            )
                        ),
                        None,
                    )
                    if match is None:
                        return False
                    unmatched.pop(match)
                return True
            if not isinstance(left, list) or not isinstance(right, list):
                return False
            if len(left) != len(right):
                return False
            return all(
                self._equal_values(
                    left_item,
                    left_type.item,
                    right_item,
                    right_type.item,
                )
                for left_item, right_item in zip(left, right)
            )

        if left_type.elements or right_type.elements:
            if not isinstance(left, tuple) or not isinstance(right, tuple):
                return False
            if len(left) != len(right):
                return False
            return all(
                self._equal_values(
                    left_item, left_item_type, right_item, right_item_type
                )
                for left_item, left_item_type, right_item, right_item_type in zip(
                    left,
                    left_type.elements,
                    right,
                    right_type.elements,
                )
            )

        bit_vector_base = self._binary_bit_vector_base(left_type, right_type)
        if bit_vector_base is not None:
            width = self._bit_width(bit_vector_base)
            return self._bit_vector_operand(
                left, left_type, width
            ) == self._bit_vector_operand(right, right_type, width)
        return left == right

    def _runtime_expression_type(self, expression: ast.Expression) -> ValueType:
        """Resolve only the generic leaves of a statically checked expression."""
        if self.type_checker is None:
            raise ExecutionError("expression requires an active execution frame")
        inferred = self.type_checker.environment.expression_types.get(id(expression))
        if inferred is None:
            raise ExecutionError("expression missing from checked plan")
        return (
            self._resolved_value_type(inferred) if inferred.has_generic() else inferred
        )

    def _resolved_value_type(self, value_type: ValueType) -> ValueType:
        """Resolve a generic base using this invocation's runtime bindings."""
        if value_type.collection:
            assert value_type.item is not None
            return ValueType(
                value_type.dimensions,
                "",
                (),
                value_type.collection,
                self._resolved_value_type(value_type.item),
                value_type.alias,
                value_type.restrictions,
            )
        if value_type.elements:
            return ValueType(
                value_type.dimensions,
                "",
                tuple(self._resolved_value_type(x) for x in value_type.elements),
                "",
                None,
                value_type.alias,
                value_type.restrictions,
            )
        if not value_type.base.startswith("X"):
            return value_type
        assert self.type_checker is not None
        root = self.type_checker.environment.generic_root(value_type.base)
        base = self.type_checker.bindings.get(root, root)
        return ValueType(
            value_type.dimensions,
            base,
            alias=value_type.alias,
            restrictions=value_type.restrictions,
        )

    def _validate_restriction(
        self, restriction: ast.TypeRestriction, value: object, context: str
    ) -> None:
        """Evaluate one named-type predicate with a read-only ``value`` binding."""
        value_type = self._resolved_value_type(
            ValueType.from_ref(restriction.value_type)
        )
        assert isinstance(value, (bool, int, float, str, list, tuple, set))
        self.loop_scopes.append({"value": (value, value_type)})
        try:
            result = self._evaluate(restriction.predicate)
        finally:
            self.loop_scopes.pop()
        if not isinstance(result, bool):
            raise ExecutionError(
                f"restriction {restriction.name!r} did not produce a Boolean"
            )
        if not result:
            raise ExecutionError(f"{context} violates restriction {restriction.name!r}")

    @staticmethod
    def _binary_bit_vector_base(left: ValueType, right: ValueType) -> str | None:
        """Return the scalar bit-vector base governing two operands, if any."""
        if left.dimensions or right.dimensions:
            return None
        for base in (left.base, right.base):
            if is_bit_vector_base(base):
                return base
        return None

    def _evaluate_bit_vector_binary(
        self,
        left: Value,
        left_type: ValueType,
        operator: str,
        right: Value,
        right_type: ValueType,
        base: str,
    ) -> Value:
        """Evaluate signed two's-complement arithmetic or comparison.

        Args:
            left: Evaluated left operand.
            left_type: Resolved static type of ``left``.
            operator: Source binary operator.
            right: Evaluated right operand.
            right_type: Resolved static type of ``right``.
            base: Bit-vector type determining result width.

        Returns:
            A Boolean comparison or a wrapped raw bit pattern.

        Raises:
            ExecutionError: If an operand or operator is invalid or division is
                attempted by zero.
        """
        width = self._bit_width(base)
        left_number = self._bit_vector_operand(left, left_type, width)
        right_number = self._bit_vector_operand(right, right_type, width)
        if operator == "=":
            return left_number == right_number
        if operator == "!=":
            return left_number != right_number
        if operator == "<":
            return left_number < right_number
        if operator == ">":
            return left_number > right_number
        if operator == "<=":
            return left_number <= right_number
        if operator == ">=":
            return left_number >= right_number
        try:
            if operator == "+":
                result = left_number + right_number
            elif operator == "-":
                result = left_number - right_number
            elif operator == "*":
                result = left_number * right_number
            elif operator == "/":
                result = operators.truncating_division(left_number, right_number)
            else:
                raise ExecutionError(f"unknown binary operator {operator!r}")
        except (ExecutionError, ZeroDivisionError) as error:
            raise ExecutionError(
                f"cannot evaluate {left!r} {operator} {right!r} as {base}"
            ) from error
        return operators.wrap_bit_vector(result, width)

    def _bit_vector_operand(
        self, value: Value, value_type: ValueType, width: int
    ) -> int:
        """Return a signed operand, decoding raw vectors when necessary."""
        number = operators.number(value)
        if not isinstance(number, int):
            raise ExecutionError(
                f"bit-vector arithmetic requires integers, got {value!r}"
            )
        return (
            operators.signed_bit_vector(number, width)
            if is_bit_vector_base(value_type.base)
            else number
        )

    def _read(self, variable: ast.Variable, allow_result: bool = False) -> Value:
        """Read a complete register or indexed component.

        Args:
            variable: Variable occurrence describing the value to read.
            allow_result: Permit reading an ``R`` register for final collection.

        Returns:
            The selected runtime value.

        Raises:
            ExecutionError: If the read, index, or runtime type is invalid.
        """
        lexical = False
        value: Value
        current_type: ValueType
        if not variable.name[0] in "VZR":
            for scope in reversed(self.loop_scopes):
                if variable.name in scope:
                    value, current_type = scope[variable.name]
                    lexical = True
                    break
        if not lexical:
            if variable.name.startswith("R") and not allow_result:
                raise ExecutionError(f"result register {variable.name!r} is write-only")
            value = self.memory[variable.name]
            current_type = self._complete_type(variable)
        indices = self._indices(variable)
        selected_bit = False
        for index in indices:
            if current_type.dimensions:
                if not isinstance(value, list):
                    raise ExecutionError(
                        f"cannot read index {index!r} from {variable.name}"
                    )
                try:
                    value = value[index]
                except IndexError as error:
                    raise ExecutionError(
                        f"cannot read index {index!r} from {variable.name}"
                    ) from error
            elif current_type.collection == "list":
                if not isinstance(value, list):
                    raise ExecutionError(
                        f"cannot read index {index!r} from {variable.name}"
                    )
                try:
                    value = value[index]
                except IndexError as error:
                    raise ExecutionError(
                        f"cannot read index {index!r} from {variable.name}"
                    ) from error
            elif current_type.elements:
                if not isinstance(value, tuple) or index >= len(value):
                    raise ExecutionError(
                        f"cannot read index {index!r} from {variable.name}"
                    )
                value = value[index]
            elif current_type.base == "s":
                if not isinstance(value, str) or index >= len(value):
                    raise ExecutionError(
                        f"cannot read index {index!r} from {variable.name}"
                    )
                value = value[index]
            elif is_bit_vector_base(current_type.base):
                assert self.type_checker is not None
                checked = self.type_checker.check(
                    value,
                    current_type,
                    f"value read from {variable.name}",
                )
                assert isinstance(checked, int) and not isinstance(checked, bool)
                value = checked
                width = self._bit_width(current_type.base)
                if index >= width:
                    raise ExecutionError(
                        f"bit index {index} is outside {current_type.base}"
                    )
                value = bool((value >> index) & 1)
                selected_bit = True
            else:
                raise ExecutionError(
                    f"cannot read index {index!r} from {variable.name}"
                )
            current_type = (
                current_type.elements[index]
                if current_type.elements
                else current_type.element()
            )
        if lexical:
            assert self.type_checker is not None
            checked = self.type_checker.check(
                value,
                current_type,
                f"value read from lexical loop variable {variable.name}",
            )
            assert isinstance(checked, (bool, int, float, str, list, tuple, set))
            return checked
        # Expression evaluation borrows frame-owned values. Assignment, call
        # binding, iteration snapshots and public results own their copies.
        if (
            not allow_result
            and variable.name[0] in "VZ"
            and variable.name not in self._seed.values
            and (
                not current_type.has_generic()
                or (
                    self.type_checker is not None
                    and self._stored_bindings.get(variable.name)
                    == self.type_checker.bindings
                )
            )
        ):
            return value
        original = value
        value = self._check_value(variable, value, f"value read from {variable.name}")
        self._validate_dimensions(variable, value, f"value read from {variable.name}")
        if not selected_bit and original is not value:
            self._store_normalized_read(variable.name, indices, value)
        return value

    def _assign(self, variable: ast.Variable, value: Value) -> None:
        """Assign a value to a complete register or indexed component.

        Args:
            variable: Writable ``Z`` or ``R`` register occurrence.
            value: Value to deep-copy into memory.

        Raises:
            ExecutionError: If the target, index, or runtime type is invalid.
        """
        if variable.name.startswith("V"):
            raise ExecutionError(f"input register {variable.name!r} is read-only")
        if not variable.name.startswith(("Z", "R")):
            raise ExecutionError(
                f"assignment target {variable.name!r} must be a Z or R register"
            )
        context = f"assignment to {variable.name}"
        value = self._check_value(variable, value, context)
        self._validate_dimensions(variable, value, context)
        indices = self._indices(variable)
        if not indices:
            self.memory[variable.name] = value
            self.pending_results.pop(variable.name, None)
            self._pending_arrays.pop(variable.name, None)
            if self.type_checker and self._complete_type(variable).has_generic():
                self._stored_bindings[variable.name] = self.type_checker.bindings.copy()
            return

        if variable.name.startswith("R") and variable.name not in self.memory.values:
            self._initialize_result(variable)
        complete_type = self._complete_type(variable)
        # _check_value has validated the replacement. Any enclosing
        # restriction still requires a transactional whole-value check.
        direct = (
            (
                not complete_type.has_restrictions()
                or (
                    _independent_cells(complete_type)
                    and len(indices) <= len(complete_type.dimensions)
                )
            )
            and (
                not complete_type.has_generic()
                or (
                    self.type_checker is not None
                    and self._stored_bindings.get(variable.name)
                    == self.type_checker.bindings
                )
            )
            and variable.name not in self._seed.values
            and variable.name not in self.pending_results
        )
        updated = self._replace_indexed(
            self.memory[variable.name],
            complete_type,
            indices,
            value,
            variable.name,
            direct,
        )
        bitmap = self._pending_arrays.get(variable.name)
        if direct:
            if bitmap:
                bitmap.mark(indices)
            self.memory[variable.name] = updated
            return
        assert self.type_checker is not None
        remaining = self.pending_results.get(variable.name, set())
        path = tuple(indices)
        if path in remaining:
            remaining.remove(path)
        elif remaining and isinstance(value, (list, tuple)):
            remaining = {item for item in remaining if item[: len(path)] != path}
        checked = (
            updated
            if remaining
            else self.type_checker.check(updated, complete_type, context)
        )
        assert isinstance(checked, (bool, int, float, str, list, tuple, set))
        self._validate_typed_shape(checked, complete_type, context)
        self.memory[variable.name] = checked
        if bitmap:
            bitmap.mark(indices)
        if not remaining and complete_type.has_generic():
            self._stored_bindings[variable.name] = self.type_checker.bindings.copy()
        if remaining:
            self.pending_results[variable.name] = remaining
        else:
            self.pending_results.pop(variable.name, None)

    def _replace_indexed(
        self,
        current: Value,
        current_type: ValueType,
        indices: list[int],
        value: Value,
        name: str,
        direct: bool = False,
    ) -> Value:
        """Return a value with one array/tuple/bit-vector path replaced."""
        if not indices:
            return value
        index, *rest = indices
        if current_type.dimensions:
            if not isinstance(current, list) or index >= len(current):
                raise ExecutionError(f"cannot write index {index!r} in {name}")
            updated = current if direct else current.copy()
            updated[index] = self._replace_indexed(
                updated[index], current_type.element(), rest, value, name, direct
            )
            return updated
        if current_type.collection == "list":
            if not isinstance(current, list) or index >= len(current):
                raise ExecutionError(f"cannot write index {index!r} in {name}")
            assert current_type.item is not None
            updated = current if direct else current.copy()
            updated[index] = self._replace_indexed(
                updated[index], current_type.item, rest, value, name, direct
            )
            return updated
        if current_type.elements:
            if not isinstance(current, tuple) or index >= len(current):
                raise ExecutionError(f"cannot write index {index!r} in {name}")
            updated_items = list(current)
            updated_items[index] = self._replace_indexed(
                updated_items[index],
                current_type.elements[index],
                rest,
                value,
                name,
                direct,
            )
            return tuple(updated_items)
        if current_type.base == "s" and not rest:
            if (
                not isinstance(current, str)
                or not isinstance(value, str)
                or len(value) != 1
                or index >= len(current)
            ):
                raise ExecutionError(f"cannot write index {index!r} in {name}")
            return current[:index] + value + current[index + 1 :]
        if is_bit_vector_base(current_type.base) and not rest:
            assert isinstance(value, bool)
            width = self._bit_width(current_type.base)
            if index >= width:
                raise ExecutionError(
                    f"bit index {index} is outside {current_type.base}"
                )
            assert self.type_checker is not None
            checked = self.type_checker.check(
                current, current_type, f"assignment to {name}"
            )
            assert isinstance(checked, int) and not isinstance(checked, bool)
            mask = 1 << index
            return checked | mask if value else checked & ~mask
        raise ExecutionError(f"cannot write index {index!r} in {name}")

    def _bind_input(self, variable: ast.Variable, value: Value) -> None:
        """Initialize a read-only input without using ordinary assignment.

        Args:
            variable: Declared input register.
            value: Caller-provided value to validate and deep-copy.

        Raises:
            ExecutionError: If the value conflicts with its declared type or
                previously established dimensions.
        """
        value = self._check_value(variable, value, f"input {variable.name}")
        self._validate_dimensions(variable, value, f"input {variable.name}")
        self.memory[variable.name] = value
        if self.type_checker and self._complete_type(variable).has_generic():
            self._stored_bindings[variable.name] = self.type_checker.bindings.copy()

    def _check_value(self, variable: ast.Variable, value: Value, context: str) -> Value:
        """Apply runtime type checking and representation normalization.

        Args:
            variable: Variable occurrence providing the expected type.
            value: Runtime value to validate.
            context: Human-readable operation used in diagnostics.

        Returns:
            The checked value, recursively converted where its resolved type is
            ``f``.

        Raises:
            ExecutionError: If ``value`` does not satisfy the expected type.
        """
        if self.type_checker is not None:
            checked = self.type_checker.check_variable(variable, value, context)
            assert isinstance(checked, (bool, int, float, str, list, tuple, set))
            return checked
        raise ExecutionError("value checking requires an active execution frame")

    def _store_normalized_read(
        self, name: str, indices: list[int], value: Value
    ) -> None:
        """Write a normalized read value back to execution-local memory.

        Seed memory may contain an integer in a location whose annotation is
        ``f``, or a generic location may widen after it was first stored. Reads
        normalize those values before use; retaining the normalized form keeps
        final memory consistent with the language-level representation.

        Args:
            name: Register containing the value.
            indices: Already validated path to an indexed component.
            value: Normalized scalar, tuple, or array selected by the read.
        """
        if not indices:
            self.memory[name] = copy.deepcopy(value)
            return
        if self.type_checker is None:
            raise ExecutionError("normalization requires an active execution frame")
        self.memory[name] = self._replace_indexed(
            self.memory[name],
            self.type_checker.environment.registers[name],
            indices,
            value,
            name,
        )

    def _indices(self, variable: ast.Variable) -> list[int]:
        """Evaluate all index expressions attached to a variable.

        Args:
            variable: Variable occurrence containing zero or more accesses.

        Returns:
            Evaluated integer indexes in access order.

        Raises:
            ExecutionError: If any index is not a non-Boolean integer.
        """
        indices: list[int] = []
        for access in variable.accesses:
            if access.index is None:
                continue
            index = self._evaluate(access.index)
            if isinstance(index, bool) or not isinstance(index, int):
                raise ExecutionError(f"array index must be an integer, got {index!r}")
            if index < 0:
                raise ExecutionError(f"array index must be non-negative, got {index}")
            indices.append(index)
        return indices

    def _complete_type(self, variable: ast.Variable) -> ValueType:
        """Return the statically checked complete type of a variable.

        Args:
            variable: Register or symbolic-dimension occurrence.

        Returns:
            Its complete type before applying any indexes.
        """
        if not variable.name[0] in "VZR":
            return ValueType((), "u")
        assert self.type_checker is not None
        return self.type_checker.environment.registers[variable.name]

    def _initialize_result(self, variable: ast.Variable) -> None:
        """Allocate defaults and track explicit construction of restricted results.

        Restricted results require each scalar or dynamic-collection component
        to be assigned before publication. Whole-value predicates run when the
        final component is supplied. Empty fixed arrays contain no pending cells.
        """
        value = self._default_value(variable)
        value_type = self._complete_type(variable)
        self._validate_typed_shape(value, value_type, "result initialization")
        self.memory[variable.name] = value
        if (
            self.strict_results or value_type.has_restrictions()
        ) and _independent_cells(value_type):
            self._pending_arrays[variable.name] = _PendingArray.create(
                value, len(value_type.dimensions)
            )
        elif self.strict_results or value_type.has_restrictions():
            self.pending_results[variable.name] = self._construction_paths(
                value, value_type
            )

    def _construction_paths(
        self, value: Value, value_type: ValueType
    ) -> set[tuple[int, ...]]:
        """Return leaf paths that need explicit writes in a restricted result."""
        if value_type.dimensions:
            assert isinstance(value, list)
            return {
                (index, *path)
                for index, item in enumerate(value)
                for path in self._construction_paths(item, value_type.element())
            }
        if value_type.elements:
            assert isinstance(value, tuple)
            return {
                (index, *path)
                for index, (item, item_type) in enumerate(
                    zip(value, value_type.elements)
                )
                for path in self._construction_paths(item, item_type)
            }
        return {()}

    def _default_value(self, variable: ast.Variable) -> Value:
        """Construct an output's zero value from observable dimensions.

        Args:
            variable: Complete result-register declaration.

        Returns:
            ``False`` for Boolean leaves, otherwise zero, nested to the declared
            array rank and current dimension sizes. A zero-sized level stops
            construction without requiring dimensions below it.

        Raises:
            ExecutionError: If a dimension needed to construct a nonempty level
                is missing or invalid.
        """
        value_type = self._complete_type(variable)

        def slots(current: ValueType) -> int:
            """Count only reachable slots, before allocating or debiting."""
            total = 0
            cells = 1
            for name in current.dimensions:
                if name not in self.memory.values:
                    raise _UnresolvedDimension(
                        f"dimension {name!r} has not been inferred"
                    )
                cells *= self._require_dimension(name, self.memory.values[name])
                if not cells:
                    return total
                total += cells
            return total + cells * sum(slots(t) for t in current.elements)

        if self.budget:
            self.budget.allocate("array_elements", slots(value_type))

        def build(current: ValueType) -> Value:
            """Recursively nest a scalar default for remaining dimensions.

            Args:
                names: Symbolic dimension names still to construct.

            Returns:
                A scalar default or a nested list at the requested rank.

            Raises:
                ExecutionError: If the next observable dimension is unresolved.
            """
            if current.dimensions:
                name = current.dimensions[0]
                if name not in self.memory.values:
                    raise _UnresolvedDimension(
                        f"dimension {name!r} has not been inferred"
                    )
                size = self._require_dimension(name, self.memory.values[name])
                if size == 0:
                    return []
                return [build(current.element()) for _ in range(size)]
            if current.collection == "list":
                return []
            if current.collection == "set":
                return set()
            if current.elements:
                return tuple(build(element) for element in current.elements)
            if not current.dimensions:
                if self.type_checker is None:
                    return False if current.base == "b" else 0
                return self.type_checker.default_scalar(current.base)
            raise AssertionError("unreachable default type")

        return build(value_type)

    def _validate_seeded_dimensions(self) -> None:
        """Validate seeded values for every dimension used by the program.

        Missing dimensions remain available for runtime inference. A dimension
        already present in seed memory is validated even when an empty outer
        array will make its size unobservable during shape traversal.

        Raises:
            ExecutionError: If a seeded dimension is Boolean, nonintegral, or
                negative.
        """
        if self.type_checker is None:
            return

        environment = self.type_checker.environment
        roots = {
            environment.dimension_root(name) for name in environment.dimension_aliases
        }
        for root in sorted(roots):
            aliases = [
                name
                for name in environment.dimension_aliases
                if environment.dimension_root(name) == root
            ]
            seeded = next(
                (name for name in aliases if name in self.memory.values), None
            )
            if seeded is not None:
                value = self._require_dimension(seeded, self.memory.values[seeded])
                self._reconcile_dimension(root, value, f"seeded dimension {seeded!r}")

    def _validate_dimensions(
        self, variable: ast.Variable, value: Value, context: str
    ) -> None:
        """Validate an array's complete shape and reconcile named dimensions.

        Args:
            variable: Annotated variable receiving or exposing ``value``.
            value: Runtime value whose shape is validated.
            context: Human-readable operation used in diagnostics.

        Raises:
            ExecutionError: If the value is ragged, has insufficient rank, or a
                named dimension is invalid or conflicts with an earlier size.
        """
        if not variable.accesses:
            return
        value_type = (
            self.type_checker.environment.variable_type(variable)
            if self.type_checker is not None
            else ValueType.from_ref(variable.accesses[-1].type)
        )
        self._validate_typed_shape(value, value_type, context)

    def _validate_typed_shape(
        self, value: Value, value_type: ValueType, context: str
    ) -> None:
        """Reconcile dimensions recursively through arrays and tuple fields."""
        if value_type.dimensions:
            if not isinstance(value, list):
                raise ExecutionError(
                    f"{context} does not match array dimension "
                    f"{value_type.dimensions[0]!r}"
                )
            self._reconcile_dimension(value_type.dimensions[0], len(value), context)
            for item in value:
                self._validate_typed_shape(item, value_type.element(), context)
            return
        if value_type.collection:
            expected_container = list if value_type.collection == "list" else set
            if not isinstance(value, expected_container):
                raise ExecutionError(
                    f"{context} does not match collection type {value_type}"
                )
            assert value_type.item is not None
            for item in value:
                self._validate_typed_shape(item, value_type.item, context)
            return
        if value_type.elements:
            if not isinstance(value, tuple) or len(value) != len(value_type.elements):
                raise ExecutionError(
                    f"{context} does not match tuple type {value_type}"
                )
            for item, item_type in zip(value, value_type.elements):
                self._validate_typed_shape(item, item_type, context)

    def _validate_shape(
        self, value: Value, dimensions: tuple[str, ...], context: str
    ) -> None:
        """Recursively validate one value against symbolic dimensions.

        Empty arrays establish their current dimension as zero but provide no
        evidence about deeper dimensions. Nonempty arrays visit every branch,
        which both rejects ragged shapes and reconciles repeated dimension names.

        Args:
            value: Scalar or nested array at the current depth.
            dimensions: Remaining outer-to-inner symbolic dimensions.
            context: Human-readable operation used in diagnostics.

        Raises:
            ExecutionError: If the shape or a dimension binding is invalid.
        """
        if not dimensions:
            return
        name = dimensions[0]
        if not isinstance(value, list):
            raise ExecutionError(f"{context} does not match array dimension {name!r}")
        self._reconcile_dimension(name, len(value), context)
        if not value:
            return
        for element in value:
            self._validate_shape(element, dimensions[1:], context)

    def _reconcile_dimension(self, name: str, size: int, context: str) -> None:
        """Bind a dimension name or require its previous size to agree.

        Args:
            name: Symbolic dimension name.
            size: Observed non-negative array length.
            context: Human-readable operation used in diagnostics.

        Raises:
            ExecutionError: If a seeded value is invalid or sizes conflict.
        """
        environment = (
            self.type_checker.environment if self.type_checker is not None else None
        )
        root = environment.dimension_root(name) if environment is not None else name
        aliases = (
            [
                alias
                for alias in environment.dimension_aliases
                if environment.dimension_root(alias) == root
            ]
            if environment is not None
            else [name]
        )
        if root not in aliases:
            aliases.append(root)

        previous: int | None = None
        for alias in aliases:
            if alias not in self.memory.values:
                continue
            candidate = self._require_dimension(alias, self.memory.values[alias])
            if previous is None:
                previous = candidate
            elif previous != candidate:
                raise ExecutionError(
                    f"{context} has conflicting seeded dimensions in the "
                    f"constraint for {root!r}: {previous} and {candidate}"
                )
        if previous is not None and previous != size:
            raise ExecutionError(
                f"{context} has dimension {root!r} of size {size}, "
                f"but it is already {previous}"
            )
        for alias in aliases:
            self.memory[alias] = size

    @staticmethod
    def _require_dimension(name: str, value: Value) -> int:
        """Require one stored dimension to be a non-negative integer.

        Args:
            name: Symbolic dimension name used in an annotation.
            value: Runtime value stored for that name.

        Returns:
            The validated dimension value.

        Raises:
            ExecutionError: If the value is Boolean, nonintegral, or negative.
        """
        if isinstance(value, bool) or not isinstance(value, int):
            raise ExecutionError(f"dimension {name!r} must be an integer")
        if value < 0:
            raise ExecutionError(
                f"dimension {name!r} must be non-negative, got {value}"
            )
        return value


@dataclass(frozen=True)
class CompiledProgram:
    """A resolved source and checked environments reusable across executions."""

    source: ast.SourceFile
    environments: Mapping[str, TypeEnvironment]
    plans: Mapping[str, ast.Program] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        """Index all linked declarations once for repeated invocations."""
        object.__setattr__(
            self, "plans", MappingProxyType({p.name: p for p in self.source.plans})
        )
        object.__setattr__(
            self, "environments", MappingProxyType(dict(self.environments))
        )

    def run(
        self,
        inputs: Iterable[Value] = (),
        *,
        plan: str | None = None,
        memory: Memory | None = None,
        output: Callable[[str], None] | None = None,
        trace: Callable[[TraceEvent], None] | None = None,
        limits: ExecutionLimits | None = None,
        trace_memory: bool = True,
        strict_results: bool = False,
    ) -> tuple[Memory, list[Value]]:
        """Run with fresh memory and return the same pair as execute()."""
        return execute(
            self,
            inputs,
            memory,
            plan,
            output=output,
            trace=trace,
            limits=limits,
            trace_memory=trace_memory,
            strict_results=strict_results,
        )


def compile_source(source: str | ast.SourceFile) -> CompiledProgram:
    """Compile source text or an already linked source file for repeated runs."""
    try:
        parsed = parse_source(source) if isinstance(source, str) else source
        if parsed._environments is not None:
            return CompiledProgram(parsed, parsed._environments)
        resolved, _ = resolve_source_types(parsed)
        return CompiledProgram(resolved, analyze_source(resolved, resolved=True))
    except RecursionError as error:
        raise SemanticError("source nesting too deep") from error


def execute(
    program: ast.Program | ast.SourceFile | CompiledProgram,
    inputs: Iterable[Value] = (),
    memory: Memory | None = None,
    plan: str | None = None,
    *,
    output: Callable[[str], None] | None = None,
    trace: Callable[[TraceEvent], None] | None = None,
    limits: ExecutionLimits | None = None,
    trace_memory: bool = True,
    strict_results: bool = False,
) -> tuple[Memory, list[Value]]:
    """Execute a program and return final memory plus declared outputs.

    Args:
        program: Parsed plan or complete source file to execute.
        inputs: Values bound positionally to declared input registers.
        memory: Optional seed memory, copied before execution.
        plan: Root FUNC, CONS, or MAIN name. If omitted, run all MAIN plans,
            or the sole public declaration when no MAIN exists.
        output: Optional callback receiving formatted ``display`` values without
            an added newline, shared by all calls. None prints immediately to
            standard output. Final result values are returned, not sent here.
        trace: Optional callback receiving call and statement memory snapshots.
            Observer exceptions propagate; no snapshots are made when omitted.
        trace_memory: Include register snapshots with statement locations.
        limits: Optional shared execution budgets for all entries and calls.
        strict_results: Require explicit result construction even without contracts.

    Returns:
        A pair containing execution-local final memory and output values in
        declaration order. Running multiple MAIN plans returns the last MAIN plan memory
        and concatenates their results.

    Raises:
        SemanticError: If the program is semantically or statically invalid.
        ExecutionError: If an input or operation is invalid at runtime.
    """
    source_file = None
    plans = None
    environments = None
    budget = Budget(limits) if limits else None
    if isinstance(program, (ast.SourceFile, CompiledProgram)):
        compiled = (
            program if isinstance(program, CompiledProgram) else compile_source(program)
        )
        source_file = compiled.source
        plans = compiled.plans
        environments = compiled.environments
        entry_names = source_file.entry_plans
        if entry_names is None:
            entry_names = tuple(
                item.name for item in source_file.plans if item.kind != "PLAN"
            )
        entries = [item for item in source_file.plans if item.name in entry_names]
        mains = [item for item in entries if item.kind == "MAIN"]
        if plan is None and mains:
            all_outputs: list[Value] = []
            inputs = tuple(inputs)
            for selected_main in mains:
                interpreter = ExecutionFrame(
                    memory,
                    source_file,
                    output=output,
                    trace=trace,
                    plans=plans,
                    environments=environments,
                    budget=budget,
                    trace_memory=trace_memory,
                    strict_results=strict_results,
                )
                all_outputs.extend(interpreter.run(selected_main, inputs))
            return interpreter.memory, all_outputs
        if plan is None:
            if len(entries) != 1:
                names = ", ".join(item.name for item in entries)
                raise ExecutionError(
                    f"source contains multiple plans ({names}); select one by name"
                )
            selected = entries[0]
        else:
            try:
                selected = next(item for item in entries if item.name == plan)
            except StopIteration as error:
                names = ", ".join(item.name for item in entries)
                raise ExecutionError(
                    f"entry plan {plan!r} was not found; available root plans: {names}"
                ) from error
    else:
        if not isinstance(program, ast.Program):
            raise ExecutionError("expected a program or source file")
        selected = program
    interpreter = ExecutionFrame(
        memory,
        source_file,
        output=output,
        trace=trace,
        plans=plans,
        environments=environments,
        budget=budget,
        trace_memory=trace_memory,
        strict_results=strict_results,
    )
    outputs = interpreter.run(selected, inputs)
    return interpreter.memory, outputs
