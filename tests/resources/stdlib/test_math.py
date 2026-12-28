import math

from plankalkul import compile_source, load_package


def test_math_differential():
    program = compile_source(load_package("plankalkul", "resources/stdlib/math"))
    for name, reference, values in [
        (
            "Exp",
            math.exp,
            [-746.0, -744.0, -708.0, -0.1, 0.0, 0.1, 708.0, 709.782712893384],
        ),
        ("Sin", math.sin, [-1e6, -math.pi, 0.0, 1.0, 1e6]),
        ("Cos", math.cos, [0.0, math.pi / 2, 1e6]),
        ("Ln", math.log, [5e-324, 1.0, 2.0, 1e300]),
        ("SqRoot", math.sqrt, [5e-324, 1.0, 1e300]),
    ]:
        for x in values:
            actual = program.run([x], plan=name)[1][0]
            assert isinstance(actual, float)
            expected = reference(x)
            assert math.isclose(
                actual, expected, rel_tol=1e-12, abs_tol=8 * math.ulp(expected)
            )
