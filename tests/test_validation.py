from plankalkul import compile_source
from plankalkul.runtime import Value


def test_nested_concrete_validation():
    nested = "LIST<" * 24 + "i" + ">" * 24
    value: Value = 1
    for _ in range(24):
        value = [value]
    program = compile_source(
        f"FUNC Test(V0[:{nested}])=>R0[:{nested}]{{V0[:{nested}]=>R0[:{nested}]}}"
    )
    assert program.run([value])[1] == [value]
