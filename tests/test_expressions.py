import math

import pytest

from plankalkul import ExecutionError, ParseError, compile_source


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
