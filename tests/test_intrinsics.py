from plankalkul import evaluate_expression


def test_unique_structural_values():
    assert evaluate_expression(
        "UNIQUE_LIST(LIST<LIST<i>>(LIST<i>(1),LIST<i>(2),LIST<i>(1)))"
    ) == [[1], [2]]
    assert evaluate_expression(
        "UNIQUE_LIST(LIST<SET<i>>(SET<i>(1,2),SET<i>(2,1)))"
    ) == [{1, 2}]
