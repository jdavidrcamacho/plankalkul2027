import pytest

from plankalkul import ExecutionError, execute, load_package


@pytest.mark.parametrize(
    "plan,inputs",
    [
        ("AreaSquare", [-1.0]),
        ("AreaRectangle", [1.0, -1.0]),
        ("AreaTriangle", [-1.0, 1.0]),
        ("AreaCircle", [-1.0]),
    ],
)
def test_standard_geometry_rejects_negative_lengths(plan, inputs):
    linked = load_package("plankalkul", "resources/stdlib/geometry")
    with pytest.raises(ExecutionError, match="NonNegativeLength"):
        execute(linked, inputs, plan=plan)


@pytest.mark.parametrize("sides", [[1.0, 2.0, 4.0], [4.0, 1.0, 2.0], [1.0, 4.0, 2.0]])
def test_triangle_perimeter_rejects_impossible_sides(sides):
    linked = load_package("plankalkul", "resources/stdlib/geometry")
    with pytest.raises(ExecutionError, match="NonNegativeLength"):
        execute(linked, sides, plan="PerimeterTriangle")
