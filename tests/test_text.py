import pytest

from plankalkul import ExecutionError, execute, parse


def test_text_rejects_surrogate_code_points_at_python_boundary():
    program = parse("FUNC Identity(V0[:s])=>R0[:s]{V0[:s]=>R0[:s]}")

    with pytest.raises(ExecutionError, match="Unicode surrogate code point"):
        execute(program, ["\ud800"])


@pytest.mark.parametrize("value", ["😀", "©", "🇵🇹", "1️⃣"])
def test_text_rejects_emoji_at_python_boundary(value: str):
    program = parse("FUNC Identity(V0[:s])=>R0[:s]{V0[:s]=>R0[:s]}")

    with pytest.raises(ExecutionError, match="unsupported emoji code point"):
        execute(program, [value])
