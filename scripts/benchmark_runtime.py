"""Measure checked workloads and reject unexpectedly steep growth."""

import argparse
import json
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from statistics import median
from time import process_time

from plankalkul import CompiledProgram, compile_source, load_package
from plankalkul.runtime import Value


@lru_cache(maxsize=None)
def library(module: str) -> CompiledProgram:
    """Keep compilation outside all timed regions."""
    return compile_source(load_package("plankalkul", f"resources/stdlib/{module}"))


def measure(run: Callable[[], list[Value]], expected: Value) -> float:
    """Validate every run and batch fast workloads to limit timer noise."""
    samples = []
    for _ in range(5):
        count = 0
        start = process_time()
        while True:
            if run() != [expected]:
                raise RuntimeError("incorrect benchmark result")
            count += 1
            elapsed = process_time() - start
            if elapsed >= 0.01:
                break
        samples.append(elapsed / count)
    return median(samples)


def workload(name: str, size: int) -> tuple[Callable[[], list[Value]], Value]:
    """Build deterministic inputs with known results for each size."""
    items: list[Value] = [i % 16 for i in reversed(range(size))]
    inputs: list[Value] = [items]
    expected: Value = items
    if name == "MatrixMultiply":
        matrix: list[Value] = [[1.0] * size for _ in range(size)]
        inputs = [matrix, matrix]
        expected = [[float(size)] * size for _ in range(size)]
        program = library("linear-algebra")
    elif name == "VectorAdd":
        vector: list[Value] = [1.0] * size
        inputs = [vector, vector]
        expected = [2.0] * size
        program = library("linear-algebra")
    elif name in {"CountingSort", "RadixSort", "HeapSort"}:
        expected = sorted(i % 16 for i in range(size))
        program = library("sorting")
    elif name == "Concat":
        program = compile_source(
            "FUNC Concat(V0[:LIST<i>])=>R0[:LIST<i>]{"
            "CONCAT(V0[:LIST<i>],V0[:LIST<i>])=>R0[:LIST<i>]}"
        )
        expected = items + items
    elif name == "Nested":
        nested: list[Value] = [[i, i + 1] for i in range(size)]
        inputs, expected = [nested], nested
        program = compile_source(
            "FUNC Nested(V0[:LIST<LIST<i>>])=>R0[:LIST<LIST<i>>]{"
            "V0[:LIST<LIST<i>>]=>R0[:LIST<LIST<i>>]}"
        )
    else:
        prefix = "TYPE Positive = i WHERE value >= 0 " if name == "Restricted" else ""
        base = "Positive" if prefix else "X"
        program = compile_source(
            prefix + f"FUNC {name}(V0[:n*{base}])=>R0[:n*{base}]"
            f"{{W3(0,n)=>index{{V0[index:{base}]=>R0[index:{base}]}}}}"
        )
    return lambda: program.run(inputs, plan=name, strict_results=True)[1], expected


def main() -> None:
    """Compare median CPU time across three sizes and optionally retain results."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    records = {}
    failures = []
    for name in (
        "VectorAdd",
        "Generic",
        "Restricted",
        "Nested",
        "Concat",
        "HeapSort",
        "CountingSort",
        "RadixSort",
        "MatrixMultiply",
    ):
        sizes = (5, 10, 20) if name == "MatrixMultiply" else (64, 192, 512)
        times = {n: measure(*workload(name, n)) for n in sizes}
        ratio = times[sizes[-1]] / times[sizes[0]]
        # 4x matrix dimension implies 64x work. Heap sort grows as n log n.
        limit = {"MatrixMultiply": 112, "HeapSort": 20}.get(name, 16)
        records[name] = {"seconds": times, "growth": ratio, "limit": limit}
        print(f"{name} {times} growth {ratio:.2f}x")
        if ratio > limit:
            failures.append(name)
    if args.report:
        args.report.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
    if failures:
        raise RuntimeError("excessive growth in " + ", ".join(failures))


if __name__ == "__main__":
    main()
