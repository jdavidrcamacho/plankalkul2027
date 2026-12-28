import math
import statistics
import sys

import pytest

from plankalkul import ExecutionError, compile_source, load_package
from plankalkul.runtime import Value


def test_numerical_collections():
    program = compile_source(load_package("plankalkul", "resources/stdlib/statistics"))
    assert program.run([[3.0, 2.0, 2.0, 3.0]], plan="Mode")[1] == [3.0]
    for values in [[-2.0, 2.0], [1e150, -1e150], [1.0]]:
        assert program.run([list[Value](values)], plan="Variance")[1][
            0
        ] == pytest.approx(0 if len(values) == 1 else values[0] ** 2)


def test_statistics_across_binary64():
    program = compile_source(load_package("plankalkul", "resources/stdlib/statistics"))
    largest = sys.float_info.max
    samples = [[1e16, 1.0, -1e16], [1e16, 1e16 + 2], [largest, largest], [0.0, 5e-324]]
    for exponent in range(-540, 512, 7):
        x = math.ldexp(1.0, exponent)
        samples.extend([[x, -x], [x, math.nextafter(x, math.inf), x]])
    for xs in samples:
        inputs: list[Value] = [list[Value](xs)]
        for name, reference in (
            ("Mean", statistics.mean),
            ("Variance", statistics.pvariance),
        ):
            actual = program.run(inputs, plan=name)[1][0]
            assert actual == reference(xs), (name, xs)
    assert program.run([[1e16, 1e16 + 2]], plan="StdDev")[1] == [1.0]
    assert program.run([[largest, -largest]], plan="StdDev")[1] == [largest]
    with pytest.raises(ExecutionError):
        program.run([[largest, -largest]], plan="Variance")
