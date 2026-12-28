"""Rendering contracts for display text and final CLI results."""

import sys

import pytest

from plankalkul import ExecutionError, ExecutionLimits, compile_source
from plankalkul.output import format_value


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Hello\nworld", "Hello\nworld"),
        ("", ""),
        (True, "True"),
        (2.5, "2.5"),
        ([3, 5, 6], "[3, 5, 6]"),
        (["hello", "a\nb"], "['hello', 'a\\nb']"),
        ((1, "x"), "(1, 'x')"),
        ((1,), "(1,)"),
        ({3, 1, 2}, "{1, 2, 3}"),
        (set(), "set()"),
        ([{3, 1}, ("x", False)], "[{1, 3}, ('x', False)]"),
    ],
)
def test_display_rendering(value, expected):
    assert format_value(value) == expected


def test_final_text_results_keep_quotes_and_escapes():
    assert format_value("Hello\nworld", quote_text=True) == "'Hello\\nworld'"


@pytest.mark.parametrize("value", ["can't", 'say "hello"', "both '\" and \\", "\n"])
def test_quoted_output_always_uses_single_quotes_and_round_trips(value):
    import ast

    rendered = format_value(value, quote_text=True)
    assert rendered.startswith("'") and rendered.endswith("'")
    assert ast.literal_eval(rendered) == value


def test_rendering_limits():
    p = compile_source("FUNC A(V0[:i])=>(){\n DISPLAY(V0[:i])}")
    value = 10**5000
    with pytest.raises(ExecutionError, match="output_chars"):
        p.run([value], limits=ExecutionLimits(output_chars=3))
    if 0 < getattr(sys, "get_int_max_str_digits", lambda: 0)() <= 5000:
        with pytest.raises(ExecutionError, match="rendering") as error:
            p.run([value])
        assert error.value.span is not None and error.value.span.line == 2
        with pytest.raises(ExecutionError, match="rendering"):
            compile_source("FUNC A(V0[:b])=>(){}").run([value])


def test_nested_output_exact_limit():
    program = compile_source("MAIN A()=>(){DISPLAY(LIST<s>('x','y')) DISPLAY(123)}")
    output: list[str] = []
    size = len(format_value(["x", "y"])) + 3
    with pytest.raises(ExecutionError, match="output_chars"):
        program.run(output=output.append, limits=ExecutionLimits(output_chars=size - 1))
    assert output == ["['x', 'y']"]
    program.run(output=output.append, limits=ExecutionLimits(output_chars=size))
    assert output[-1] == "123"
