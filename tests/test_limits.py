"""Execution budgets and allocation checks."""

import pytest

from plankalkul import (
    ExecutionError,
    ExecutionLimits,
    compile_expression,
    compile_source,
)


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


@pytest.mark.parametrize("rows,cols,slots", [(2, 3, 8), (3, 0, 3), (0, 10**9, 0)])
def test_array_budget(rows, cols, slots):
    program = compile_expression(f"ARRAY<n*m*i>({rows},{cols},0)")
    expected = [[0] * cols for _ in range(rows)]
    assert program.run(limits=ExecutionLimits(array_elements=slots))[1] == [expected]
    if slots:
        with pytest.raises(ExecutionError, match="array_elements"):
            program.run(limits=ExecutionLimits(array_elements=slots - 1))


@pytest.mark.parametrize(
    "expr,limit",
    [
        ("LIST<i>(1,2)", ExecutionLimits(collection_elements=1)),
        ("CONCAT(LIST<i>(1,2),LIST<i>(3,4))", ExecutionLimits(collection_elements=3)),
        ("INSERT(LIST<i>(1,2),1,3)", ExecutionLimits(collection_elements=2)),
        ("SPLIT_TEXT('a:b:c',':')", ExecutionLimits(collection_elements=2)),
        ("'aaa' + 'bbb'", ExecutionLimits(string_chars=5)),
        ("JOIN_TEXT(LIST<s>('aa','bb'),'-')", ExecutionLimits(string_chars=4)),
        ("REPLACE_TEXT('aaa','a','xx')", ExecutionLimits(string_chars=5)),
        ("CONCAT(LIST<i>(1,2),LIST<i>(3,4))", ExecutionLimits(allocation_units=7)),
        ("255*255", ExecutionLimits(integer_bits=8)),
    ],
)
def test_preflight_limits(expr, limit):
    with pytest.raises(ExecutionError, match="limit exceeded"):
        compile_expression(expr).run(limits=limit)
