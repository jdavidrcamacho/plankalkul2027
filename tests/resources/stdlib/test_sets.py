import pytest

from plankalkul import ExecutionError, execute, load_package


@pytest.mark.parametrize(
    "plan", ["UnionSet", "IntersectionSet", "DifferenceSet", "IsSubset"]
)
@pytest.mark.parametrize(
    "inputs", [[{1}, {"a"}], [1, {1}], [{True}, {1}], [{(1, 2)}, {(1, 2)}]]
)
def test_standard_sets_reject_incompatible_inputs(plan, inputs):
    linked = load_package("plankalkul", "resources/stdlib/sets")
    with pytest.raises(ExecutionError):
        execute(linked, inputs, plan=plan)
