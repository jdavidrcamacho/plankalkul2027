import math
import sys

import pytest

from plankalkul import ExecutionError, execute, load_package


@pytest.mark.parametrize(
    "plan,inputs",
    [
        ("VectorAdd", [[1], [1, 2]]),
        ("DotProduct", [[1, 2], [1]]),
        ("MatrixMultiply", [[[1, 2]], [[1, 2]]]),
        ("DotProduct", [[math.inf], [1]]),
        ("VectorAdd", [[sys.float_info.max], [sys.float_info.max]]),
    ],
)
def test_standard_linear_algebra_rejects_invalid_inputs(plan, inputs):
    source = load_package("plankalkul", "resources/stdlib/linear-algebra")
    with pytest.raises(ExecutionError):
        execute(source, inputs, plan=plan)
