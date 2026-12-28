import pytest

from plankalkul import ExecutionError, SemanticError, compile_source


def test_error_location():
    with pytest.raises(SemanticError) as caught:
        compile_source("MAIN A()=>R0[:i]{\n #t=>R0[:i]}")
    assert caught.value.span is not None
    assert caught.value.span.line == 2
    with pytest.raises(ExecutionError) as runtime:
        compile_source("MAIN A()=>(){\n DISPLAY(1/0)}").run()
    assert "line 2, column 2" in runtime.value.diagnostic()
