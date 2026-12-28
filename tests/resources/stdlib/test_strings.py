import pytest

from plankalkul import ExecutionError, execute, load_package


@pytest.mark.parametrize(
    "plan,inputs", [("SplitString", ["a", ""]), ("ReplaceString", ["a", "", "b"])]
)
def test_standard_strings_reject_empty_separators(plan, inputs):
    linked = load_package("plankalkul", "resources/stdlib/strings")
    with pytest.raises(ExecutionError, match="NonemptyString"):
        execute(linked, inputs, plan=plan)
