import pytest

from plankalkul import compile_source, execute, load_package


@pytest.mark.parametrize(
    "values", [[3, 1, 3, 2], [3.5, 1.5, 3.5, 2.5], ["pear", "apple", "pear", "orange"]]
)
def test_standard_list_operations_preserve_types_and_inputs(values):
    from copy import deepcopy

    linked = load_package("plankalkul", "resources/stdlib/lists")
    original = deepcopy(values)
    cases = [
        ("MinList", [], min(values)),
        ("MaxList", [], max(values)),
        ("LengthList", [], len(values)),
        ("RevertList", [], list(reversed(values))),
        ("SortList", [], sorted(values)),
        ("SliceList", [1, 2], values[1:3]),
        ("SliceList", [2, 2], values[2:3]),
        ("SliceList", [2, 1], []),
        ("SearchList", [values[0]], 0),
        ("SearchList", [values[-1]], 3),
        ("DeduplicateList", [], list(dict.fromkeys(values))),
    ]
    for plan, extra, expected in cases:
        result = execute(linked, [values, *extra], plan=plan)[1][0]
        assert result == expected
        if isinstance(result, list) and result:
            assert type(result[0]) is type(values[0])
        assert values == original


def test_sum_list_preserves_small_terms():
    lists = compile_source(load_package("plankalkul", "resources/stdlib/lists"))
    assert lists.run([[1e20, 1.0, -1e20]], plan="SumList")[1] == [1.0]
