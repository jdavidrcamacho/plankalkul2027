"""Release regressions for compilation, execution budgets and library algorithms."""

import math
import random

import pytest

from plankalkul import (
    ExecutionError,
    ExecutionLimits,
    ParseError,
    SemanticError,
    compile_source,
    execute,
    load_package,
    parse,
    parse_source,
)
from plankalkul.lexer import tokenize
from plankalkul.runtime import Interpreter, Memory, TraceEvent, Value
from plankalkul.tooling import format_source


def test_reuse_resets_results_and_preserves_seed():
    seed = Memory({"Z9": [1]})
    runner = Interpreter(seed)
    runner.run(parse("MAIN A()=>R0[:i]{1=>R0[:i]}"))
    first = runner.memory
    first.values["Z9"] = [2]
    assert runner.run(parse("MAIN B()=>R0[:i]{}")) == [0]
    assert runner.memory["Z9"] == [1]
    assert first["R0"] == 1


def test_recompile_unnecessary_for_new_generic_dimensions():
    compiled = compile_source("FUNC A(V0[:n*X])=>R0[:n*X]{V0[:n*X]=>R0[:n*X]}")
    for values in ([1, 2.5], [True], ["abc", "def", "ghi"]):
        argument = list[Value](values)
        memory, outputs = compiled.run([argument])
        assert outputs == [values]
        assert memory["n"] == len(values)
        assert outputs[0] is not argument
    assert compiled.run([[1, 2.5]])[1] == [[1.0, 2.5]]


@pytest.mark.parametrize(
    "expr", ["9" * 4500, "(" * 500 + "1" + ")" * 500, "-" * 1500 + "1"]
)
def test_deep_or_oversized_source(expr):
    with pytest.raises(ParseError):
        parse(f"MAIN A()=>R0[:i]{{{expr}=>R0[:i]}}")


@pytest.mark.parametrize("eol", ["\r", "\n", "\r\n"])
def test_spans_and_formatter(eol):
    source = f"MAIN A()=>(){{// comment{eol} DISPLAY('a\\n') {eol}}}"
    event_log: list[TraceEvent] = []
    program = parse_source(source, filename="é.plkk")
    execute(program, trace=event_log.append, trace_memory=False, output=lambda _: None)
    event = next(e for e in event_log if e.statement == "Display")
    assert event.span is not None
    assert (
        event.span.filename,
        event.span.line,
        event.span.column,
        event.span.end_column,
    ) == ("é.plkk", 2, 2, 16)
    assert not any(e.memory for e in event_log)
    formatted = format_source(source)
    assert format_source(formatted) == formatted
    assert [(t.kind, t.value) for t in tokenize(source)] == [
        (t.kind, t.value) for t in tokenize(formatted)
    ]


def test_error_location():
    with pytest.raises(SemanticError) as caught:
        compile_source("MAIN A()=>R0[:i]{\n #t=>R0[:i]}")
    assert caught.value.span is not None
    assert caught.value.span.line == 2
    with pytest.raises(ExecutionError) as runtime:
        compile_source("MAIN A()=>(){\n DISPLAY(1/0)}").run()
    assert "line 2, column 2" in runtime.value.diagnostic()


@pytest.mark.parametrize(
    ("body", "limit"),
    [
        ("W { #t -> {} }", ExecutionLimits(steps=15)),
        ("W0(999999999) {}", ExecutionLimits(steps=15)),
        ("ARRAY<n*i>(999999999,0)=>Z0[:n*i]", ExecutionLimits(array_elements=4)),
        ("32*32=>Z0[:i]", ExecutionLimits(integer_bits=8)),
        ("DISPLAY('abc') DISPLAY('xyz')", ExecutionLimits(output_chars=4)),
        ("Double(2)=>Z0[:i]", ExecutionLimits(call_depth=0)),
    ],
)
def test_limits(body, limit):
    source = "FUNC Double(V0[:i])=>R0[:i]{V0[:i]*2=>R0[:i]} MAIN A()=>(){" + body + "}"
    with pytest.raises(ExecutionError, match="limit exceeded"):
        compile_source(source).run(limits=limit, output=lambda _: None)


def test_division_properties():
    program = compile_source(
        "FUNC D(V0[:i],V1[:i])=>(R0[:i],R1[:i]){DIV(V0[:i],V1[:i])=>R0[:i] "
        "MOD(V0[:i],V1[:i])=>R1[:i]}"
    )
    rng = random.Random(2027)
    for _ in range(100):
        a, b = rng.randrange(-(2**200), 2**200), rng.choice([-7, 3, 11, -19])
        assert program.run([a, b])[1] == list(divmod(a, b))
    with pytest.raises(ExecutionError, match="zero"):
        program.run([1, 0])
    with pytest.raises(SemanticError):
        compile_source("MAIN A()=>(){DISPLAY(DIV(2.5,1))}")


def test_integer_sorts():
    program = compile_source(load_package("plankalkul", "resources/stdlib/sorting"))
    rng = random.Random(27)
    for plan in ["CountingSort", "RadixSort", "HeapSort"]:
        values = [rng.randrange(16) for _ in range(16)]
        if plan == "RadixSort":
            values.extend([2**100 + 1, 2**100])
        assert program.run(
            [list[Value](values)], plan=plan, limits=ExecutionLimits(steps=50000)
        )[1] == [sorted(values)]


def test_math_differential():
    program = compile_source(load_package("plankalkul", "resources/stdlib/math"))
    for name, reference, values in [
        (
            "Exp",
            math.exp,
            [-746.0, -744.0, -708.0, -0.1, 0.0, 0.1, 708.0, 709.782712893384],
        ),
        ("Sin", math.sin, [-1e6, -math.pi, 0.0, 1.0, 1e6]),
        ("Cos", math.cos, [0.0, math.pi / 2, 1e6]),
        ("Ln", math.log, [5e-324, 1.0, 2.0, 1e300]),
        ("SqRoot", math.sqrt, [5e-324, 1.0, 1e300]),
    ]:
        for x in values:
            actual = program.run([x], plan=name)[1][0]
            assert isinstance(actual, float)
            expected = reference(x)
            assert math.isclose(
                actual, expected, rel_tol=1e-12, abs_tol=8 * math.ulp(expected)
            )


def test_numerical_collections():
    program = compile_source(load_package("plankalkul", "resources/stdlib/statistics"))
    assert program.run([[3.0, 2.0, 2.0, 3.0]], plan="Mode")[1] == [3.0]
    for values in [[-2.0, 2.0], [1e150, -1e150], [1.0]]:
        assert program.run([list[Value](values)], plan="Variance")[1][
            0
        ] == pytest.approx(0 if len(values) == 1 else values[0] ** 2)
    lists = compile_source(load_package("plankalkul", "resources/stdlib/lists"))
    assert lists.run([[1e20, 1.0, -1e20]], plan="SumList")[1] == [1.0]


def test_nested_concrete_validation():
    nested = "LIST<" * 24 + "i" + ">" * 24
    value: Value = 1
    for _ in range(24):
        value = [value]
    program = compile_source(
        f"FUNC Test(V0[:{nested}])=>R0[:{nested}]{{V0[:{nested}]=>R0[:{nested}]}}"
    )
    assert program.run([value])[1] == [value]


def test_expression_api_and_strict_results():
    from plankalkul import evaluate_expression, parse_expression

    assert evaluate_expression("LIST<i>(DIV(7,2),1)") == [3, 1]
    assert (
        evaluate_expression(
            "Pi * 2",
            context="IMPORT 'lib/constants' {Pi=>Pi} MAIN Ignore()=>(){DISPLAY(1/0)}",
        )
        == math.tau
    )
    with pytest.raises(ParseError):
        parse_expression("1 DISPLAY(2)")
    empty = compile_source("MAIN A()=>R0[:i]{}")
    assert empty.run()[1] == [0]
    with pytest.raises(ExecutionError, match="incomplete"):
        empty.run(strict_results=True)


def test_syntax_recovery_and_fuzz():
    from plankalkul import syntax_errors

    errors = syntax_errors("MAIN A()=>(){DISPLAY()}\nMAIN B()=>(){DISPLAY(1+)}")
    assert [error.line for error in errors] == [1, 2]
    with pytest.raises(ParseError, match="nesting"):
        parse("MAIN A()=>(){DISPLAY(" + "+".join(["1"] * 1500) + ")}")
    with pytest.raises(ParseError):
        parse("MAIN A()=>R١[:i]{}")
    rng = random.Random(2027)
    for _ in range(250):
        expression = "".join(rng.choices("(){}:*+!1.'<Z0[]", k=24))
        try:
            parse_source(f"MAIN A()=>(){{DISPLAY({expression})}}")
        except ParseError:
            pass


def test_restricted_indexed_assignment_is_transactional():
    source = parse("""
        TYPE Ordered = (i,i) WHERE value[0:i] <= value[1:i]
        MAIN A()=>(){(1,2)=>Z0[:Ordered] 3=>Z0[0:i]}
    """)
    runner = Interpreter()
    with pytest.raises(ExecutionError, match="Ordered"):
        runner.run(source)
    assert runner.memory["Z0"] == (1, 2)


def test_generic_widening_and_snapshot():
    source = compile_source("""
        FUNC Widen(V0[:LIST<X>], V1[:X])=>R0[:LIST<X>]{
            V0[:LIST<X>]=>Z0[:LIST<X>]
            V1[:X]=>Z0[0:X]
            Z0[:LIST<X>]=>R0[:LIST<X>]
        }
    """)
    memory, outputs = source.run([[1, 2], 3.5])
    assert outputs == [[3.5, 2.0]]
    assert memory["V0"] == [1, 2]
    assert isinstance(outputs[0], list)
    assert type(outputs[0][1]) is float
