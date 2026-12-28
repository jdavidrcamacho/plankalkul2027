import random
from functools import cache

import pytest

from plankalkul import (
    ExecutionError,
    ExecutionLimits,
    compile_source,
    execute,
    load_package,
)
from plankalkul.runtime import Value


@cache
def sorting_module():
    """Share the linked sorting source across cases, keeping execution independent."""
    return load_package("plankalkul", "resources/stdlib/sorting")


@pytest.mark.parametrize(
    "values,expected",
    [
        ([], []),
        ([3, 2, 1], [3]),
        ([1, 3, 2, 3, 4], [1, 3, 3, 4]),
        ([1.5, 0.5, 2.5], [1.5, 2.5]),
        (["apple", "pear", "orange", "pear"], ["apple", "pear", "pear"]),
    ],
)
def test_stalin_sort_filters_numeric_and_string_lists(values, expected):
    linked = sorting_module()
    result = execute(linked, [values], plan="StalinSort")[1][0]
    assert isinstance(result, list)
    assert result == expected
    if result:
        assert type(result[0]) is type(values[0])


@pytest.mark.parametrize(
    "plan",
    ["SelectionSort", "InsertionSort", "HeapSort", "MergeSort", "QuickSort"],
)
@pytest.mark.parametrize(
    "values,expected",
    [
        ([], []),
        ([7], [7]),
        ([4, 1, 3, 1, 2], [1, 1, 2, 3, 4]),
        ([1.5, -2.0, 1.5, 0.0], [-2.0, 0.0, 1.5, 1.5]),
        (["pear", "apple", "pear", "orange"], ["apple", "orange", "pear", "pear"]),
    ],
)
def test_comparison_sorts_order_lists_without_changing_input(plan, values, expected):
    linked = sorting_module()
    original = values.copy()
    result = execute(linked, [values], plan=plan)[1][0]
    assert result == expected
    assert values == original


@pytest.mark.parametrize("plan", ["CountingSort", "RadixSort"])
@pytest.mark.parametrize(
    "values,expected",
    [
        ([], []),
        ([0], [0]),
        ([4, 1, 3, 1, 2, 0], [0, 1, 1, 2, 3, 4]),
        ([1024, 7, 255, 16, 0], [0, 7, 16, 255, 1024]),
    ],
)
def test_integer_sorts_order_nonnegative_lists_without_changing_input(
    plan, values, expected
):
    linked = sorting_module()
    original = values.copy()
    result = execute(linked, [values], plan=plan)[1][0]
    assert result == expected
    assert values == original


def test_counting_sort_supports_negative_integers():
    linked = sorting_module()
    assert execute(linked, [[3, -2, 0, -2]], plan="CountingSort")[1][0] == [
        -2,
        -2,
        0,
        3,
    ]


def test_counting_sort_rejects_ranges_over_one_million():
    linked = sorting_module()
    with pytest.raises(ExecutionError, match="CountingRange"):
        execute(linked, [[0, 1000000]], plan="CountingSort")


def test_radix_sort_rejects_negative_integers():
    linked = sorting_module()
    with pytest.raises(ExecutionError, match="NonNegativeInteger"):
        execute(linked, [[0, -1]], plan="RadixSort")


def test_integer_sorts():
    program = compile_source(sorting_module())
    rng = random.Random(27)
    for plan in ["CountingSort", "RadixSort", "HeapSort"]:
        values = [rng.randrange(16) for _ in range(16)]
        if plan == "RadixSort":
            values.extend([2**100 + 1, 2**100])
        assert program.run(
            [list[Value](values)], plan=plan, limits=ExecutionLimits(steps=50000)
        )[1] == [sorted(values)]


@pytest.mark.parametrize("plan", ["CountingSort", "RadixSort"])
def test_sort_without_growing_buckets(plan):
    program = compile_source(sorting_module())
    original = [9, 1, 1, 0, 7] * 40
    result = program.run(
        [list[Value](original)], plan=plan, limits=ExecutionLimits(allocation_units=20)
    )[1]
    assert result == [sorted(original)]
