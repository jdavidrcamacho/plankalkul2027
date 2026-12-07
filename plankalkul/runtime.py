"""Interpreter for the abstract syntax tree."""

from __future__ import annotations

import copy
import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from . import ast
from .errors import ExecutionError
from .named_types import resolve_program_types, resolve_source_types
from .output import format_value
from .semantic import analyze, analyze_source
from .typecheck import (
    RuntimeTypeChecker,
    TypeEnvironment,
    ValueType,
    bit_vector_width,
    is_bit_vector_base,
)

Value = int | float | bool | str | list["Value"] | tuple["Value", ...] | set["Value"]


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
    """

    plan: str
    depth: int
    phase: str
    statement: str
    memory: dict[str, Value]


class Interpreter:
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
        environments: dict[str, TypeEnvironment] | None = None,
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
        """
        self.memory = (memory or Memory()).copy()
        self.type_checker: RuntimeTypeChecker | None = None
        self.source_file = source_file
        self.environments = environments
        self.output = output
        self.trace = trace
        self.depth = depth
        self.plan_name = ""
        self.loop_scopes: list[dict[str, Value]] = []
        self.loop_type_scopes: list[dict[str, ValueType]] = []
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
        if self.environments is not None:
            environment = self.environments[program.name]
        elif self.source_file is not None:
            environment = analyze_source(self.source_file)[program.name]
        else:
            environment = analyze(program)
        self.type_checker = RuntimeTypeChecker(environment, self._validate_restriction)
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
            if self.pending_results.get(output.name):
                raise ExecutionError(
                    f"result {output.name!r} has incomplete construction"
                )
        results = [self._read(output, allow_result=True) for output in program.outputs]
        self._observe("return")
        return results

    def _observe(self, phase: str, statement: str = "") -> None:
        """Copy memory only when tracing is enabled; observers cannot mutate it."""
        if self.trace is not None:
            values = dict(self.memory.values)
            for scope in self.loop_scopes:
                values.update(scope)
            self.trace(
                TraceEvent(
                    self.plan_name, self.depth, phase, statement, copy.deepcopy(values)
                )
            )

    def _execute(self, statement: ast.Statement) -> Value | None:
        """Observe one statement before and after successful execution."""
        self._observe("before", type(statement).__name__)
        result = self._execute_statement(statement)
        self._observe("after", type(statement).__name__)
        return result

    def _execute_statement(self, statement: ast.Statement) -> Value | None:
        """Execute one statement subtree.

        Args:
            statement: Statement to execute.

        Returns:
            The statement's last value, or ``None`` for an empty block or loop.

        Raises:
            ExecutionError: If the statement or a runtime operation is invalid.
        """
        if isinstance(statement, ast.Block):
            block_result: Value | None = None
            for child in statement.statements:
                block_result = self._execute(child)
            return block_result

        if isinstance(statement, ast.Display):
            text = format_value(self._evaluate(statement.value))
            if self.output is None:
                print(text, flush=True)
            else:
                self.output(text)
            return None

        if isinstance(statement, ast.Assignment):
            value = self._evaluate(statement.value)
            self._assign(statement.target, value)
            return value

        if isinstance(statement, ast.Call):
            if self.source_file is None:
                raise ExecutionError("plan calls require source-file context")
            arguments = [
                copy.deepcopy(self._evaluate(item)) for item in statement.arguments
            ]
            callee = next(
                plan for plan in self.source_file.plans if plan.name == statement.plan
            )
            child_interpreter = Interpreter(
                source_file=self.source_file,
                output=self.output,
                trace=self.trace,
                depth=self.depth + 1,
                environments=self.environments,
            )
            outputs = child_interpreter.run(callee, arguments)
            for target, value in zip(statement.targets, outputs):
                self._assign(target, copy.deepcopy(value))
            return None

        if isinstance(statement, ast.Fin):
            raise _FinSignal

        if isinstance(statement, ast.If):
            condition = self._evaluate(statement.condition)
            if condition:
                self._execute(statement.body)
            return bool(condition)

        if isinstance(statement, ast.While):
            self._execute_guarded_while(statement)
            return None

        if isinstance(statement, ast.For):
            values, value_type = self._structured_iteration_values(statement)
            for_result: Value | None = None
            lexical = (
                statement.variable is not None
                and not statement.variable.name.startswith("Z")
            )
            if lexical:
                assert statement.variable is not None
                self.loop_scopes.append({})
                self.loop_type_scopes.append({statement.variable.name: value_type})
            try:
                for value in values:
                    if statement.variable is not None:
                        if lexical:
                            self.loop_scopes[-1][statement.variable.name] = (
                                copy.deepcopy(value)
                            )
                        else:
                            self._assign(statement.variable, value)
                    for_result = self._execute(statement.body)
            finally:
                if lexical:
                    self.loop_scopes.pop()
                    self.loop_type_scopes.pop()
            return for_result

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
                    self._require_boolean(condition, "W guard")
                    if condition:
                        matched = True
                        self._execute(clause.body)
            except _FinSignal:
                return None
            if not matched:
                return None

    def _evaluate(self, expression: ast.Expression) -> Value:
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
            callee = next(
                plan for plan in self.source_file.plans if plan.name == expression.name
            )
            child = Interpreter(
                source_file=self.source_file,
                output=self.output,
                trace=self.trace,
                depth=self.depth + 1,
                environments=self.environments,
            )
            return child.run(callee)[0]
        if isinstance(expression, ast.Number):
            return self._number(expression.value)
        if isinstance(expression, ast.Boolean):
            return expression.value
        if isinstance(expression, (ast.Character, ast.String)):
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
            values = [self._evaluate(item) for item in expression.items]
            for value in values:
                self.type_checker.check(value, item_type, f"{expression.kind} literal")
            checked: list[Value] = []
            for value in values:
                normalized = self.type_checker.check(
                    value, item_type, f"{expression.kind} literal"
                )
                assert isinstance(normalized, (bool, int, float, str, list, tuple, set))
                checked.append(normalized)
            if expression.kind == "list":
                return copy.deepcopy(checked)
            try:
                return set(copy.deepcopy(checked))
            except TypeError as error:
                raise ExecutionError(
                    "set literal contains an unhashable value"
                ) from error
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
                    width = bit_vector_width(operand_type.base)
                    signed = self._signed_bit_vector(value, width)
                    return self._wrap_bit_vector(-signed, width)
                return -self._number(value)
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
            try:
                left_number = self._number(left)
                right_number = self._number(right)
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
            return self._finite_result(result, left, expression.operator, right)
        raise ExecutionError(f"unsupported expression {type(expression).__name__}")

    def _construct_array(self, expression: ast.ArrayConstruction) -> Value:
        """Construct independent cells, bind sizes, and check restrictions."""
        value_type = ValueType.from_ref(expression.type)
        sizes = [self._evaluate(size) for size in expression.sizes]
        for name, size in zip(value_type.dimensions, sizes):
            checked_size = self._require_dimension(name, size)
            self._reconcile_dimension(name, checked_size, "array construction")
        leaf = value_type
        for _ in sizes:
            leaf = leaf.element()
        assert self.type_checker is not None
        value = self.type_checker.check(
            self._evaluate(expression.initializer), leaf, "array initializer"
        )
        for size in reversed(sizes):
            assert isinstance(size, int)
            value = [copy.deepcopy(value) for _ in range(size)]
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
                combined = copy.deepcopy(left)
                combined.update(copy.deepcopy(right))
                return combined
            assert isinstance(left, list) and isinstance(right, list)
            return copy.deepcopy(left) + copy.deepcopy(right)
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
            width = bit_vector_width(resolved.base)
            return lambda value: self._signed_bit_vector(value, width)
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
        items = copy.deepcopy(list(collection))
        matches: list[Value] = []
        self.loop_scopes.append({})
        self.loop_type_scopes.append({expression.variable.name: collection_type.item})
        try:
            for item in items:
                self.loop_scopes[-1][expression.variable.name] = item
                result = self._evaluate(expression.predicate)
                self._require_boolean(
                    result, f"{expression.operator.upper()}() predicate"
                )
                if expression.operator == "forall" and not result:
                    return False
                if expression.operator == "exists" and result:
                    return True
                if result:
                    matches.append(copy.deepcopy(item))
        finally:
            self.loop_scopes.pop()
            self.loop_type_scopes.pop()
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
            width = bit_vector_width(bit_vector_base)
            return self._bit_vector_operand(
                left, left_type, width
            ) == self._bit_vector_operand(right, right_type, width)
        return left == right

    def _runtime_expression_type(self, expression: ast.Expression) -> ValueType:
        """Infer an already validated expression's current runtime type.

        Args:
            expression: Expression whose generic bindings are now known.

        Returns:
            Scalar, tuple, or array type with runtime generic bindings resolved.
        """
        if isinstance(expression, ast.ConstantReference):
            return ValueType((), "f")
        if isinstance(expression, ast.Number):
            return ValueType((), "f" if isinstance(expression.value, float) else "i")
        if isinstance(expression, ast.Boolean):
            return ValueType((), "b")
        if isinstance(expression, ast.Character):
            return ValueType((), "c")
        if isinstance(expression, ast.String):
            return ValueType((), "s", text_length=len(expression.value))
        if isinstance(expression, ast.TupleValue):
            return ValueType(
                (),
                "",
                tuple(self._runtime_expression_type(x) for x in expression.items),
            )
        if isinstance(expression, ast.ArrayConstruction):
            return self._resolved_value_type(ValueType.from_ref(expression.type))
        if isinstance(expression, ast.CollectionLiteral):
            return self._resolved_value_type(
                ValueType(
                    (),
                    "",
                    (),
                    expression.kind,
                    ValueType.from_ref(expression.item_type),
                )
            )
        if isinstance(expression, ast.TypePredicate):
            return ValueType((), "b")
        if isinstance(expression, ast.CollectionOperation):
            operator = expression.operator
            first = self._runtime_expression_type(expression.arguments[0])
            if operator == "length":
                return ValueType((), "u")
            if operator in {"first", "last", "minimum", "maximum"}:
                assert first.item is not None
                return first.item
            return first
        if isinstance(expression, ast.PredicateExpression):
            collection = self._runtime_expression_type(expression.collection)
            if expression.operator in {"forall", "exists"}:
                return ValueType((), "b")
            if expression.operator == "select_one":
                assert collection.item is not None
                return collection.item
            return collection
        if isinstance(expression, ast.Variable):
            if not expression.name[0] in "VZR":
                for scope in reversed(self.loop_type_scopes):
                    if expression.name in scope:
                        return self._runtime_accessed_type(
                            expression, scope[expression.name]
                        )
            assert self.type_checker is not None
            return self._resolved_value_type(
                self.type_checker.environment.variable_type(expression)
            )
        if isinstance(expression, ast.Unary):
            if expression.operator == "!":
                return ValueType((), "b")
            operand = self._runtime_expression_type(expression.operand)
            return ValueType((), "i") if operand.base == "u" else operand
        if isinstance(expression, ast.Length):
            return ValueType((), "u")
        if isinstance(expression, ast.Binary):
            if expression.operator in {
                "=",
                "!=",
                "<",
                ">",
                "<=",
                ">=",
                "&",
                "|",
                "in",
            }:
                return ValueType((), "b")
            left = self._runtime_expression_type(expression.left)
            right = self._runtime_expression_type(expression.right)
            bit_vector = self._binary_bit_vector_base(left, right)
            if bit_vector is not None:
                return ValueType((), bit_vector)
            if expression.operator == "+" and left.base in {"c", "s"}:
                return ValueType((), "s")
            if expression.operator == "/" or "f" in {left.base, right.base}:
                return ValueType((), "f")
            if expression.operator in {"+", "*"} and left.base == right.base == "u":
                return ValueType((), "u")
            return ValueType((), "i")
        raise ExecutionError(f"unsupported expression {type(expression).__name__}")

    @staticmethod
    def _runtime_accessed_type(
        variable: ast.Variable, value_type: ValueType
    ) -> ValueType:
        """Return a lexical value's residual type after checked accesses."""
        result = value_type
        for access in variable.accesses:
            if access.index is None:
                continue
            if result.dimensions:
                result = result.element()
            elif result.elements:
                assert isinstance(access.index, ast.Number)
                assert isinstance(access.index.value, int)
                result = result.elements[access.index.value]
            else:
                result = result.element()
        return result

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
        self.loop_scopes.append({"value": copy.deepcopy(value)})
        self.loop_type_scopes.append({"value": value_type})
        try:
            result = self._evaluate(restriction.predicate)
        finally:
            self.loop_type_scopes.pop()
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
        width = bit_vector_width(base)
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
                result = self._truncating_division(left_number, right_number)
            else:
                raise ExecutionError(f"unknown binary operator {operator!r}")
        except (ExecutionError, ZeroDivisionError) as error:
            raise ExecutionError(
                f"cannot evaluate {left!r} {operator} {right!r} as {base}"
            ) from error
        return self._wrap_bit_vector(result, width)

    def _bit_vector_operand(
        self, value: Value, value_type: ValueType, width: int
    ) -> int:
        """Return a signed operand, decoding raw vectors when necessary."""
        number = self._number(value)
        if not isinstance(number, int):
            raise ExecutionError(
                f"bit-vector arithmetic requires integers, got {value!r}"
            )
        return (
            self._signed_bit_vector(number, width)
            if is_bit_vector_base(value_type.base)
            else number
        )

    @staticmethod
    def _signed_bit_vector(value: Value, width: int) -> int:
        """Decode a validated raw pattern as a signed two's-complement integer."""
        if isinstance(value, bool) or not isinstance(value, int):
            raise ExecutionError(f"expected a bit-vector pattern, got {value!r}")
        sign = 1 << (width - 1)
        return value - (1 << width) if value & sign else value

    @staticmethod
    def _wrap_bit_vector(value: int, width: int) -> int:
        """Encode an integer modulo ``2**width`` as a raw bit pattern."""
        return value & ((1 << width) - 1)

    @staticmethod
    def _truncating_division(left: int, right: int) -> int:
        """Divide integers with truncation toward zero."""
        if right == 0:
            raise ZeroDivisionError("division by zero")
        quotient = abs(left) // abs(right)
        return -quotient if (left < 0) != (right < 0) else quotient

    @staticmethod
    def _number(value: Value) -> int | float:
        """Require and return a non-Boolean numeric scalar.

        Args:
            value: Runtime value used as a numeric operand.

        Returns:
            ``value`` narrowed to ``int`` or ``float``.

        Raises:
            ExecutionError: If ``value`` is Boolean, an array, infinity, or NaN.
        """
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ExecutionError(f"expected a number, got {value!r}")
        if isinstance(value, float) and not math.isfinite(value):
            raise ExecutionError(f"expected a finite number, got {value!r}")
        return value

    @staticmethod
    def _finite_result(
        value: int | float, left: Value, operator: str, right: Value
    ) -> int | float:
        """Require an arithmetic result to remain finite.

        Args:
            value: Result produced by host integer or binary64 arithmetic.
            left: Original left operand, used in diagnostics.
            operator: Source arithmetic operator.
            right: Original right operand, used in diagnostics.

        Returns:
            The finite arithmetic result.

        Raises:
            ExecutionError: If floating-point overflow produced infinity or NaN.
        """
        if isinstance(value, float) and not math.isfinite(value):
            raise ExecutionError(
                f"floating-point operation {left!r} {operator} {right!r} "
                f"produced non-finite result {value!r}"
            )
        return value

    @staticmethod
    def _require_boolean(value: Value | None, context: str) -> None:
        """Require a statement result to be an actual Boolean value.

        Args:
            value: Runtime result used for Boolean control flow.
            context: Human-readable operation used in diagnostics.

        Raises:
            ExecutionError: If ``value`` is not Boolean.
        """
        if not isinstance(value, bool):
            description = "no value" if value is None else repr(value)
            raise ExecutionError(
                f"{context} must produce a Boolean value, got {description}"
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
                    value = copy.deepcopy(scope[variable.name])
                    for type_scope in reversed(self.loop_type_scopes):
                        if variable.name in type_scope:
                            current_type = type_scope[variable.name]
                            break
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
                width = bit_vector_width(current_type.base)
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
        value = self._check_value(variable, value, f"value read from {variable.name}")
        self._validate_dimensions(variable, value, f"value read from {variable.name}")
        if not selected_bit:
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
            self.memory[variable.name] = copy.deepcopy(value)
            self.pending_results.pop(variable.name, None)
            return

        if variable.name.startswith("R") and variable.name not in self.memory.values:
            self._initialize_result(variable)
        complete_type = self._complete_type(variable)
        updated = self._replace_indexed(
            self.memory[variable.name],
            complete_type,
            indices,
            copy.deepcopy(value),
            variable.name,
        )
        assert self.type_checker is not None
        remaining = {
            path
            for path in self.pending_results.get(variable.name, set())
            if path[: len(indices)] != tuple(indices)
        }
        checked = (
            updated
            if remaining
            else self.type_checker.check(updated, complete_type, context)
        )
        assert isinstance(checked, (bool, int, float, str, list, tuple, set))
        self._validate_typed_shape(checked, complete_type, context)
        self.memory[variable.name] = copy.deepcopy(checked)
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
    ) -> Value:
        """Return a value with one array/tuple/bit-vector path replaced."""
        if not indices:
            return value
        index, *rest = indices
        if current_type.dimensions:
            if not isinstance(current, list) or index >= len(current):
                raise ExecutionError(f"cannot write index {index!r} in {name}")
            updated = copy.deepcopy(current)
            updated[index] = self._replace_indexed(
                updated[index], current_type.element(), rest, value, name
            )
            return updated
        if current_type.collection == "list":
            if not isinstance(current, list) or index >= len(current):
                raise ExecutionError(f"cannot write index {index!r} in {name}")
            assert current_type.item is not None
            updated = copy.deepcopy(current)
            updated[index] = self._replace_indexed(
                updated[index], current_type.item, rest, value, name
            )
            return updated
        if current_type.elements:
            if not isinstance(current, tuple) or index >= len(current):
                raise ExecutionError(f"cannot write index {index!r} in {name}")
            updated_items = list(current)
            updated_items[index] = self._replace_indexed(
                updated_items[index], current_type.elements[index], rest, value, name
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
            width = bit_vector_width(current_type.base)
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
        self.memory[variable.name] = copy.deepcopy(value)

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
        return value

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
        complete_type = (
            self.type_checker.environment.registers[name] if self.type_checker else None
        )
        if complete_type is not None:
            self.memory[name] = self._replace_indexed(
                self.memory[name], complete_type, indices, copy.deepcopy(value), name
            )
            return
        target = self.memory[name]
        for index in indices[:-1]:
            assert isinstance(target, list)
            target = target[index]
        assert isinstance(target, list)
        target[indices[-1]] = copy.deepcopy(value)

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
        if value_type.has_restrictions():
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


def execute(
    program: ast.Program | ast.SourceFile,
    inputs: Iterable[Value] = (),
    memory: Memory | None = None,
    plan: str | None = None,
    *,
    output: Callable[[str], None] | None = None,
    trace: Callable[[TraceEvent], None] | None = None,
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

    Returns:
        A pair containing execution-local final memory and output values in
        declaration order. Running multiple MAIN plans returns the last MAIN plan memory
        and concatenates their results.

    Raises:
        SemanticError: If the program is semantically or statically invalid.
        ExecutionError: If an input or operation is invalid at runtime.
    """
    source_file = program if isinstance(program, ast.SourceFile) else None
    environments = None
    if source_file is not None:
        source_file, _ = resolve_source_types(source_file)
        environments = analyze_source(source_file)
        entry_names = source_file.entry_plans
        if entry_names is None:
            entry_names = tuple(
                item.name for item in source_file.plans if item.kind != "PLAN"
            )
        entries = [item for item in source_file.plans if item.name in entry_names]
        mains = [item for item in entries if item.kind == "MAIN"]
        if plan is None and mains:
            all_outputs: list[Value] = []
            for selected_main in mains:
                interpreter = Interpreter(
                    memory,
                    source_file,
                    output=output,
                    trace=trace,
                    environments=environments,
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
        assert isinstance(program, ast.Program)
        selected = resolve_program_types(program)
    interpreter = Interpreter(
        memory, source_file, output=output, trace=trace, environments=environments
    )
    outputs = interpreter.run(selected, inputs)
    return interpreter.memory, outputs
