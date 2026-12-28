import random

import pytest

from plankalkul import ExecutionError, SemanticError, compile_source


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
