"""Execute every bundled Plankalkül example with its recorded input cases."""

from __future__ import annotations

import ast
from pathlib import Path

from plankalkul import ExecutionError, execute, parse, parse_source

PROJECT_ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = PROJECT_ROOT / "examples"
FIXTURES = PROJECT_ROOT / "tests" / "fixtures"
TUTORIAL_DIRECTORIES = ("basics", "control-flow", "data-structures", "text")


def main() -> int:
    """Run every example's successful and expected-error fixture cases.

    Returns:
        Zero when every example produces its recorded output, otherwise one.

    Raises:
        RuntimeError: If an example has no fixture containing runnable inputs.
    """
    example_count = 0
    case_count = 0
    failure_count = 0

    source_paths = sorted(
        path
        for directory in TUTORIAL_DIRECTORIES
        for path in (EXAMPLES / directory).glob("*.plkk")
    )
    for source_path in source_paths:
        relative = source_path.relative_to(EXAMPLES)
        fixture_path = (FIXTURES / relative).with_suffix(".res")
        if not fixture_path.exists():
            raise RuntimeError(f"{relative} has no input fixture")

        plan_path = fixture_path.with_suffix(".plan")
        plan_name = (
            plan_path.read_text(encoding="utf-8").strip()
            if plan_path.exists()
            else None
        )
        source = source_path.read_text(encoding="utf-8")
        executable = parse_source(source) if plan_name is not None else parse(source)
        rows = fixture_path.read_text(encoding="utf-8").splitlines()
        print(f"\n Running {relative}")
        example_count += 1

        for line_number, row in enumerate(rows, 1):
            raw_inputs, raw_expected = row.split("=>", maxsplit=1)
            inputs = ast.literal_eval(raw_inputs.strip())
            expected = ast.literal_eval(raw_expected.strip())
            _, actual = execute(executable, inputs, plan=plan_name)
            case_count += 1

            print(f"- case {line_number}")
            print(f"    input:  {inputs!r}")
            print(f"    output: {actual!r}")
            if actual != expected:
                failure_count += 1
                print(f"    expected: {expected!r}  MISMATCH")

        error_path = fixture_path.with_suffix(".err")
        if not error_path.exists():
            continue
        error_rows = error_path.read_text(encoding="utf-8").splitlines()
        for line_number, row in enumerate(error_rows, 1):
            raw_inputs, expected_error = row.split("=>", maxsplit=1)
            inputs = ast.literal_eval(raw_inputs.strip())
            expected_error = expected_error.strip()
            case_count += 1

            print(f"- error case {line_number}")
            print(f"    input:  {inputs!r}")
            try:
                execute(executable, inputs, plan=plan_name)
            except ExecutionError as error:
                actual_error = str(error)
                print(f"    error:  {actual_error}")
                if actual_error != expected_error:
                    failure_count += 1
                    print(f"    expected: {expected_error}  MISMATCH")
            else:
                failure_count += 1
                print(f"    expected error: {expected_error}  NOT RAISED")

    print(
        f"\nRan {case_count} case(s) from {example_count} example(s): "
        f"{failure_count} failure(s)."
    )
    return 1 if failure_count else 0


if __name__ == "__main__":
    raise SystemExit(main())
