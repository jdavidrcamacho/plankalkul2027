"""Rendering contracts for display text and final CLI results."""

import pytest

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
