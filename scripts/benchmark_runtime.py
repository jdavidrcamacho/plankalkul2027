"""Measure checked vector, matrix and sorting workloads without compilation time."""

from statistics import median
from time import perf_counter

from plankalkul import compile_source, load_package
from plankalkul.runtime import Value


def benchmark(module: str, plan: str, inputs: list[Value], expected: Value) -> float:
    """Check each run and report the median of five measurements."""
    program = compile_source(load_package("plankalkul", f"resources/stdlib/{module}"))
    times = []
    for _ in range(5):
        start = perf_counter()
        _, results = program.run(inputs, plan=plan)
        times.append(perf_counter() - start)
        if results != [expected]:
            raise RuntimeError(f"{plan} produced incorrect results")
    duration = median(times)
    print(f"{plan} {duration:.6f} seconds")
    return duration


def main() -> None:
    """Flag quadratic growth while tolerating runner speed differences."""
    times = []
    for size in (256, 2048):
        vector: list[Value] = [1.0] * size
        times.append(
            benchmark("linear-algebra", "VectorAdd", [vector, vector], [2.0] * size)
        )
    if times[1] > 28 * times[0]:
        raise RuntimeError("VectorAdd grew more than 28x for 8x the input")
    matrix: list[Value] = [[1.0] * 10 for _ in range(10)]
    benchmark(
        "linear-algebra",
        "MatrixMultiply",
        [matrix, matrix],
        [[10.0] * 10 for _ in range(10)],
    )
    benchmark("sorting", "HeapSort", [list(range(100, 0, -1))], list(range(1, 101)))


if __name__ == "__main__":
    main()
