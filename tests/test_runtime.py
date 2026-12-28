from __future__ import annotations

import ast
import math
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from typing import Any
from unittest.mock import patch

import pytest

from plankalkul import (
    ExecutionError,
    Memory,
    SemanticError,
    TraceEvent,
)
from plankalkul import ast as plankalkul_ast
from plankalkul import (
    compile_expression,
    compile_source,
    execute,
    load_module,
    loader,
    parse,
    parse_source,
)
from plankalkul.runtime import Interpreter, Value
from plankalkul.semantic import analyze_source

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
TUTORIAL_DIRECTORIES = ("basics", "control-flow", "data-structures", "text")


def tutorial_examples() -> list[Path]:
    """Return standalone tutorial sources in stable path order."""
    return sorted(
        path
        for directory in TUTORIAL_DIRECTORIES
        for path in (EXAMPLES / directory).glob("*.plkk")
    )


def example_cases() -> list[Any]:
    cases: list[Any] = []
    for source_path in tutorial_examples():
        relative = source_path.relative_to(EXAMPLES)
        result_path = (FIXTURES / relative).with_suffix(".res")
        if not result_path.exists():
            continue
        for line_number, row in enumerate(
            result_path.read_text(encoding="utf-8").splitlines(), 1
        ):
            raw_inputs, raw_outputs = row.split("=>", maxsplit=1)
            cases.append(
                pytest.param(
                    source_path,
                    ast.literal_eval(raw_inputs.strip()),
                    ast.literal_eval(raw_outputs.strip()),
                    id=f"{source_path.stem}-{line_number}",
                )
            )
    return cases


def example_error_cases() -> list[Any]:
    """Collect expected runtime failures for all bundled examples."""
    cases: list[Any] = []
    for source_path in tutorial_examples():
        relative = source_path.relative_to(EXAMPLES)
        error_path = (FIXTURES / relative).with_suffix(".err")
        if not error_path.exists():
            continue
        for line_number, row in enumerate(
            error_path.read_text(encoding="utf-8").splitlines(), 1
        ):
            raw_inputs, expected_error = row.split("=>", maxsplit=1)
            cases.append(
                pytest.param(
                    source_path,
                    ast.literal_eval(raw_inputs.strip()),
                    expected_error.strip(),
                    id=f"{source_path.stem}-error-{line_number}",
                )
            )
    return cases


@pytest.mark.parametrize(("source_path", "inputs", "expected"), example_cases())
def test_example_results(source_path: Path, inputs: list[Any], expected: list[Any]):
    program = parse_source(source_path.read_text(encoding="utf-8"))
    name = next(plan.name for plan in program.plans if plan.kind == "FUNC")
    _, actual = execute(program, inputs, plan=name)

    assert actual == expected


@pytest.mark.parametrize(
    ("source_path", "inputs", "expected_error"), example_error_cases()
)
def test_example_errors(source_path: Path, inputs: list[Any], expected_error: str):
    program = parse_source(source_path.read_text(encoding="utf-8"))
    name = next(plan.name for plan in program.plans if plan.kind == "FUNC")

    with pytest.raises(ExecutionError) as caught:
        execute(program, inputs, plan=name)

    assert str(caught.value) == expected_error


def test_for_loop_can_iterate_over_array_values():
    program = parse("""
        FUNC Last(V0[:m*X]) => R0[:X] {
          W1(V0[:m*X]) => Z0[:X] {
            Z0[:X] => R0[:X]
          }
        }
        """)
    _, outputs = execute(program, [[4, 8, 15]])

    assert outputs == [15]


def test_w0_repeats_without_exposing_an_index():
    program = parse("""
        FUNC Repeat() => R0[:i] {
          0 => Z0[:i]
          W0(3) { Z0[:i] + 1 => Z0[:i] }
          Z0[:i] => R0[:i]
        }
        """)

    _, outputs = execute(program, [])

    assert outputs == [3]


@pytest.mark.parametrize(
    ("operator", "start", "stop", "expected"),
    [
        ("W3", -2, 2, -2),
        ("W3", 2, -2, 0),
        ("W4", 2, -2, 2),
        ("W4", -2, 2, 0),
        ("W5", -2, 2, -2),
        ("W5", 2, -2, 2),
        ("W5", 2, 2, 0),
    ],
)
def test_bounded_iteration_is_half_open_and_directional(
    operator: str, start: int, stop: int, expected: int
):
    program = parse(f"""
        FUNC Sum() => R0[:i] {{
          0 => Z0[:i]
          {operator}({start}, {stop}) => item {{
            Z0[:i] + item => Z0[:i]
          }}
          Z0[:i] => R0[:i]
        }}
        """)

    _, outputs = execute(program, [])

    assert outputs == [expected]


def test_w2_numeric_iteration_counts_down_inclusively_to_one():
    program = parse("""
        FUNC Countdown(V0[:m*i]) => R0[:m*i] {
          V0[:m*i] => Z0[:m*i]
          0 => Z1[:i]
          W2(m) => item {
            item => Z0[Z1[:i]:i]
            Z1[:i] + 1 => Z1[:i]
          }
          Z0[:m*i] => R0[:m*i]
        }
        """)

    _, outputs = execute(program, [[0, 0, 0]])

    assert outputs == [[3, 2, 1]]


def test_w1_and_w2_traverse_string_snapshots_forward_and_reverse():
    program = parse("""
        FUNC Traverse(V0[:s]) => (R0[:s], R1[:s]) {
          '' => Z0[:s]
          '' => Z1[:s]
          W1(V0[:s]) => character { Z0[:s] + character => Z0[:s] }
          W2(V0[:s]) => character { Z1[:s] + character => Z1[:s] }
          Z0[:s] => R0[:s]
          Z1[:s] => R1[:s]
        }
        """)

    _, outputs = execute(program, ["abc"])

    assert outputs == ["abc", "cba"]


def test_w1_and_w2_traverse_arrays_forward_and_reverse():
    program = parse("""
        FUNC Traverse(V0[:m*i]) => (R0[:i], R1[:i]) {
          0 => Z0[:i]
          0 => Z1[:i]
          W1(V0[:m*i]) => item { Z0[:i] * 10 + item => Z0[:i] }
          W2(V0[:m*i]) => item { Z1[:i] * 10 + item => Z1[:i] }
          Z0[:i] => R0[:i]
          Z1[:i] => R1[:i]
        }
        """)

    _, outputs = execute(program, [[1, 2, 3]])

    assert outputs == [123, 321]


def test_sequence_loop_values_retain_recursive_element_types():
    program = parse("""
        FUNC SumFirst(V0[:m*(i,b)]) => R0[:i] {
          0 => Z0[:i]
          W1(V0[:m*(i,b)]) => pair {
            Z0[:i] + pair[0:i] => Z0[:i]
          }
          Z0[:i] => R0[:i]
        }
        """)

    _, outputs = execute(program, [[(2, True), (5, False)]])

    assert outputs == [7]


def test_sequence_traversal_uses_an_entry_snapshot():
    program = parse("""
        FUNC Snapshot(V0[:m*i]) => R0[:i] {
          V0[:m*i] => Z0[:m*i]
          0 => Z1[:i]
          W1(Z0[:m*i]) => item {
            Z1[:i] + item => Z1[:i]
            9 => Z0[1:i]
          }
          Z1[:i] => R0[:i]
        }
        """)

    _, outputs = execute(program, [[1, 2, 3]])

    assert outputs == [6]


def test_nested_lexical_loop_variables_shadow_without_leaking():
    program = parse("""
        FUNC Nested() => R0[:i] {
          0 => Z0[:i]
          W1(2) => item {
            W1(3) => item { Z0[:i] + 1 => Z0[:i] }
            Z0[:i] + item => Z0[:i]
          }
          Z0[:i] => R0[:i]
        }
        """)

    memory, outputs = execute(program, [])

    assert outputs == [7]
    assert "item" not in memory.values


def test_lexical_loop_values_can_be_passed_to_plans_by_value():
    source_file = parse_source("""
        FUNC Double(V0[:u]) => R0[:u] { V0[:u] * 2 => R0[:u] }
        FUNC Main() => R0[:u] {
          0 => Z0[:u]
          W1(4) => item { Double(item) => Z0[:u] }
          Z0[:u] => R0[:u]
        }
        """)

    _, outputs = execute(source_file, [], plan="Main")

    assert outputs == [6]


def test_dynamic_list_operations_preserve_order_and_duplicates():
    program = parse("""
        FUNC Lists(V0[:LIST<i>]) => (
          R0[:u], R1[:i], R2[:i], R3[:i], R4[:i],
          R5[:LIST<i>], R6[:LIST<i>]
        ) {
          LENGTH(V0[:LIST<i>]) => R0[:u]
          FIRST(V0[:LIST<i>]) => R1[:i]
          LAST(V0[:LIST<i>]) => R2[:i]
          MINIMUM(V0[:LIST<i>]) => R3[:i]
          MAXIMUM(V0[:LIST<i>]) => R4[:i]
          INSERT(V0[:LIST<i>], 1, 9) => R5[:LIST<i>]
          CONCAT(V0[:LIST<i>], LIST<i>(2, 4)) => R6[:LIST<i>]
        }
        """)

    _, outputs = execute(program, [[3, 1, 3]])

    assert outputs == [3, 3, 3, 1, 3, [3, 9, 1, 3], [3, 1, 3, 2, 4]]


def test_dynamic_lists_support_checked_component_reads_and_writes():
    program = parse("""
        FUNC Components(V0[:LIST<i>]) => (R0[:i], R1[:LIST<i>]) {
          V0[:LIST<i>] => Z0[:LIST<i>]
          V0[1:i] => R0[:i]
          9 => Z0[1:i]
          Z0[:LIST<i>] => R1[:LIST<i>]
        }
        """)

    _, outputs = execute(program, [[1, 2, 3]])

    assert outputs == [2, [1, 9, 3]]


def test_sets_are_duplicate_free_and_compare_without_order():
    program = parse("""
        FUNC Sets() => (R0[:SET<i>], R1[:b], R2[:u]) {
          SET<i>(3, 1, 3, 2) => R0[:SET<i>]
          SET<i>(1, 2, 3) = SET<i>(3, 2, 1) => R1[:b]
          LENGTH(SET<i>(3, 1, 3, 2)) => R2[:u]
        }
        """)

    _, outputs = execute(program, [])

    assert outputs == [{1, 2, 3}, True, 3]


def test_set_equality_uses_recursive_declared_element_semantics():
    program = parse("""
        FUNC Compare() => (R0[:b], R1[:b], R2[:b], R3[:b]) {
          SET<8.0>(255) = SET<i>(-1) => R0[:b]
          -1 IN SET<8.0>(255) => R1[:b]
          SET<(8.0,b)>((255,#t)) = SET<(i,b)>((-1,#t)) => R2[:b]
          SET<8.0>(255) = SET<i>(-1,255) => R3[:b]
        }
        """)

    _, outputs = execute(program, [])

    assert outputs == [True, True, True, False]


def test_quantifiers_membership_and_selection_use_lexical_bindings():
    program = parse("""
        FUNC Predicates(V0[:LIST<i>]) => (
          R0[:b], R1[:b], R2[:b], R3[:i], R4[:LIST<i>], R5[:SET<i>]
        ) {
          2 IN V0[:LIST<i>] => R0[:b]
          FORALL(item IN V0[:LIST<i>]: item > 0) => R1[:b]
          EXISTS(item IN V0[:LIST<i>]: item = 3) => R2[:b]
          SELECT_ONE(item IN V0[:LIST<i>]: item = 2) => R3[:i]
          SELECT_ALL(item IN V0[:LIST<i>]: item > 1) => R4[:LIST<i>]
          SELECT_ALL(item IN SET<i>(1, 2, 3): item > 1) => R5[:SET<i>]
        }
        """)

    memory, outputs = execute(program, [[1, 2, 3, 3]])

    assert outputs == [True, True, True, 2, [2, 3, 3], {2, 3}]
    assert "item" not in memory.values


def test_empty_quantifiers_have_standard_vacuous_truth_semantics():
    program = parse("""
        FUNC Empty() => (R0[:b], R1[:b], R2[:LIST<i>]) {
          FORALL(item IN LIST<i>(): item > 0) => R0[:b]
          EXISTS(item IN LIST<i>(): item > 0) => R1[:b]
          SELECT_ALL(item IN LIST<i>(): item > 0) => R2[:LIST<i>]
        }
        """)

    _, outputs = execute(program, [])

    assert outputs == [True, False, []]


def test_numbered_loops_traverse_dynamic_lists_forward_and_reverse():
    program = parse("""
        FUNC Traverse(V0[:LIST<i>]) => (R0[:LIST<i>], R1[:LIST<i>]) {
          LIST<i>() => Z0[:LIST<i>]
          LIST<i>() => Z1[:LIST<i>]
          W1(V0[:LIST<i>]) => item {
            CONCAT(Z0[:LIST<i>], LIST<i>(item)) => Z0[:LIST<i>]
          }
          W2(V0[:LIST<i>]) => item {
            CONCAT(Z1[:LIST<i>], LIST<i>(item)) => Z1[:LIST<i>]
          }
          Z0[:LIST<i>] => R0[:LIST<i>]
          Z1[:LIST<i>] => R1[:LIST<i>]
        }
        """)

    _, outputs = execute(program, [[1, 2, 2, 3]])

    assert outputs == [[1, 2, 2, 3], [3, 2, 2, 1]]


def test_dynamic_collections_cross_plan_boundaries_by_value():
    source_file = parse_source("""
        FUNC Add(V0[:LIST<i>]) => R0[:LIST<i>] {
          CONCAT(V0[:LIST<i>], LIST<i>(3)) => R0[:LIST<i>]
        }
        FUNC Main(V0[:LIST<i>]) => R0[:LIST<i>] {
          Add(V0[:LIST<i>]) => R0[:LIST<i>]
        }
        """)
    argument: Any = [1, 2]

    _, outputs = execute(source_file, [argument], plan="Main")

    assert outputs == [[1, 2, 3]]
    assert argument == [1, 2]


@pytest.mark.parametrize(
    ("item_type", "left", "right", "expected"),
    [
        ("i", {1, 2}, {2, 3}, {1, 2, 3}),
        ("s", {"a"}, {"a", "b"}, {"a", "b"}),
        ("b", {True}, {False}, {True, False}),
        ("(i,b)", {(1, True)}, {(1, True), (2, False)}, {(1, True), (2, False)}),
        ("4.0", {15}, {15, 1}, {15, 1}),
        ("i", set(), set(), set()),
    ],
)
def test_concat_sets_returns_union_without_mutating_inputs(
    item_type, left, right, expected
):
    program = parse(
        f"FUNC Combine(V0[:SET<{item_type}>],V1[:SET<{item_type}>])"
        f"=>R0[:SET<{item_type}>]{{"
        f"CONCAT(V0[:SET<{item_type}>],V1[:SET<{item_type}>])=>R0[:SET<{item_type}>]}}"
    )
    before = (left.copy(), right.copy())
    result = execute(program, [left, right])[1][0]
    assert result == expected
    assert result is not left and result is not right
    assert (left, right) == before


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (
            "FUNC P()=>R0[:i]{FIRST(LIST<i>())=>R0[:i]}",
            "FIRST\\(\\) requires a non-empty list",
        ),
        (
            "FUNC P()=>R0[:i]{MINIMUM(SET<i>())=>R0[:i]}",
            "MINIMUM\\(\\) requires a non-empty collection",
        ),
        (
            "FUNC P()=>R0[:i]{SELECT_ONE(x IN LIST<i>(1,2):x>0)=>R0[:i]}",
            "SELECT_ONE\\(\\) requires exactly one match, found 2",
        ),
        (
            "FUNC P()=>R0[:i]{SELECT_ONE(x IN LIST<i>(1,2):x<0)=>R0[:i]}",
            "SELECT_ONE\\(\\) requires exactly one match, found 0",
        ),
        (
            "FUNC P()=>R0[:LIST<i>]{INSERT(LIST<i>(1),2,3)=>R0[:LIST<i>]}",
            "INSERT\\(\\) index 2 is outside 0..1",
        ),
    ],
)
def test_partial_collection_operations_report_runtime_precondition_errors(
    source: str, message: str
):
    with pytest.raises(ExecutionError, match=message):
        execute(parse(source), [])


def test_tuple_components_can_be_read_and_written():
    program = parse("""
        FUNC SwapFlag(V0[:(i,b)]) => R0[:(i,b)] {
            V0[:(i,b)] => R0[:(i,b)]
            !V0[1:b] => R0[1:b]
        }
        """)

    _, outputs = execute(program, [(4, False)])

    assert outputs == [(4, True)]


def test_json_style_lists_are_normalized_to_tuples_at_boundaries():
    program = parse("""
        FUNC Identity(V0[:(i,b)]) => R0[:(i,b)] {
            V0[:(i,b)] => R0[:(i,b)]
        }
        """)

    _, outputs = execute(program, [[4, True]])

    assert outputs == [(4, True)]


def test_tuples_cross_plan_call_boundaries_by_value():
    source_file = parse_source("""
        FUNC Identity(V0[:(i,m*b)]) => R0[:(i,m*b)] {
            V0[:(i,m*b)] => R0[:(i,m*b)]
        }
        FUNC Main(V0[:(i,m*b)]) => R0[:(i,m*b)] {
            Identity(V0[:(i,m*b)]) => R0[:(i,m*b)]
        }
        """)

    _, outputs = execute(source_file, [(3, [True, False])], plan="Main")

    assert outputs == [(3, [True, False])]


def test_tuple_literals_support_three_components_and_nesting():
    program = parse("""
        FUNC Build(V0[:i]) => R0[:(i,b,(f,i))] {
            (V0[:i], #t, (2.5, 9)) => R0[:(i,b,(f,i))]
        }
        """)

    _, outputs = execute(program, [4])

    assert outputs == [(4, True, (2.5, 9))]


def test_array_of_tuple_component_can_be_updated():
    program = parse("""
        FUNC Update(V0[:n*(i,b)]) => R0[:n*(i,b)] {
            V0[:n*(i,b)] => R0[:n*(i,b)]
            #t => R0[1:(i,b)][1:b]
        }
        """)

    _, outputs = execute(program, [[(1, False), (2, False)]])

    assert outputs == [[(1, False), (2, True)]]


def test_tuple_output_receives_recursive_defaults():
    program = parse("FUNC Default(V0[:n*b])=>R0[:(i,n*b,(b,f))]{}")

    _, outputs = execute(program, [[True, False]])

    assert outputs == [(0, [False, False], (False, 0.0))]


def test_tuple_dimensions_are_reconciled_across_components():
    program = parse(
        "FUNC Identity(V0[:(n*i,n*b)])=>R0[:(n*i,n*b)]{V0[:(n*i,n*b)]=>R0[:(n*i,n*b)]}"
    )

    with pytest.raises(
        ExecutionError, match="dimension 'n' of size 1, but it is already 2"
    ):
        execute(program, [([1, 2], [True])])


@pytest.mark.parametrize("value", [1, (1,), (1, True, 2)])
def test_runtime_rejects_values_with_the_wrong_tuple_shape(value: Any):
    program = parse("FUNC Identity(V0[:(i,b)])=>R0[:(i,b)]{V0[:(i,b)]=>R0[:(i,b)]}")

    with pytest.raises(ExecutionError, match=r"input V0 expects \(i, b\)"):
        execute(program, [value])


def test_repeated_generic_tuple_components_normalize_consistently():
    program = parse("FUNC Identity(V0[:(X,X)])=>R0[:(X,X)]{V0[:(X,X)]=>R0[:(X,X)]}")

    _, outputs = execute(program, [(1, 2.5)])

    assert outputs == [(1.0, 2.5)]


def test_bit_inside_tuple_can_be_updated():
    program = parse("""
        FUNC SetHigh(V0[:(8.0,b)]) => R0[:(8.0,b)] {
            V0[:(8.0,b)] => R0[:(8.0,b)]
            #t => R0[0:8.0][7:b]
        }
        """)

    _, outputs = execute(program, [(1, False)])

    assert outputs == [(129, False)]


def test_structural_equality_preserves_nested_bit_vector_semantics():
    program = parse("""
        FUNC Compare(
            V0[:m*(8.0,(b,8.0))],
            V1[:m*(i,(b,i))]
        ) => (R0[:b], R1[:b]) {
            V0[:m*(8.0,(b,8.0))] = V1[:m*(i,(b,i))] => R0[:b]
            V0[:m*(8.0,(b,8.0))] != V1[:m*(i,(b,i))] => R1[:b]
        }
        """)

    equal = execute(
        program,
        [[(255, (True, 128))], [(-1, (True, -128))]],
    )[1]
    different = execute(
        program,
        [[(255, (True, 128))], [(-1, (True, 127))]],
    )[1]

    assert equal == [True, False]
    assert different == [False, True]


def test_all_signed_bit_vector_operators_execute_at_runtime():
    program = parse("""
        FUNC Operations(V0[:8.0], V1[:8.0]) => (
            R0[:b], R1[:b], R2[:b], R3[:b], R4[:b],
            R5[:8.0], R6[:8.0], R7[:8.0]
        ) {
            V0[:8.0] != V1[:8.0] => R0[:b]
            V0[:8.0] < V1[:8.0] => R1[:b]
            V0[:8.0] > V1[:8.0] => R2[:b]
            V0[:8.0] <= V1[:8.0] => R3[:b]
            V0[:8.0] >= V1[:8.0] => R4[:b]
            V0[:8.0] - V1[:8.0] => R5[:8.0]
            V0[:8.0] * V1[:8.0] => R6[:8.0]
            V0[:8.0] / V1[:8.0] => R7[:8.0]
        }
        """)

    _, outputs = execute(program, [6, 2])

    assert outputs == [True, False, True, False, True, 4, 12, 3]


def test_tuple_default_reports_an_unresolved_inner_dimension():
    program = parse("FUNC Default()=>R0[:(i,n*b)]{}")

    with pytest.raises(ExecutionError, match="dimension 'n' has not been inferred"):
        execute(program)


def test_seeded_dimensions_inside_tuple_types_are_validated():
    program = parse("FUNC Default()=>R0[:(i,n*b)]{}")

    with pytest.raises(ExecutionError, match="dimension 'n' must be non-negative"):
        execute(program, memory=Memory({"n": -1}))


def test_memory_access_and_rendering():
    memory = Memory()
    memory["Z0"] = (1, True)

    assert memory["Z0"] == (1, True)
    assert str(memory) == "{'Z0': (1, True)}"
    with pytest.raises(ExecutionError, match="variable 'Z1' has not been initialized"):
        _ = memory["Z1"]


def test_unicode_text_literals_concatenation_indexing_and_length():
    program = parse("""FUNC Text(V0[:s]) => (R0[:s], R1[:c], R2[:i]) {
        V0[:s] + '\\U00010348\\n' => R0[:s]
        V0[1:c] => R1[:c]
        N(V0[:s]) => R2[:i]
    }""")

    _, outputs = execute(program, ["Aé界"])

    assert outputs == ["Aé界𐍈\n", "é", 3]


def test_character_and_string_concatenation_always_returns_string():
    program = parse("""FUNC Join() => (R0[:s], R1[:s], R2[:s]) {
        'A' + 'B' => R0[:s]
        'A' + 'B' => R1[:s]
        'A' + 'B' => R2[:s]
    }""")

    assert execute(program)[1] == ["AB", "AB", "AB"]


def test_text_ordering_uses_unicode_scalar_sequence_order():
    program = parse("""FUNC Order(V0[:s], V1[:s]) => (
        R0[:b], R1[:b], R2[:b], R3[:b], R4[:b]
    ) {
        V0[:s] < V1[:s] => R0[:b]
        'é' > 'z' => R1[:b]
        V0[:s] <= V1[:s] => R2[:b]
        V1[:s] >= V0[:s] => R3[:b]
        V1[:s] > V0[:s] => R4[:b]
    }""")

    assert execute(program, ["abc", "abd"])[1] == [True, True, True, True, True]


def test_string_character_can_be_replaced_by_dynamic_index():
    program = parse("""FUNC Replace(V0[:s], V1[:i], V2[:c]) => R0[:s] {
        V0[:s] => R0[:s]
        V2[:c] => R0[V1[:i]:c]
    }""")

    assert execute(program, ["café", 3, "界"])[1] == ["caf界"]


def test_string_indexing_reports_out_of_bounds_reads_and_writes():
    read = parse("FUNC Read(V0[:s])=>R0[:c]{V0[2:c]=>R0[:c]}")
    write = parse("FUNC Write(V0[:s])=>R0[:s]{V0[:s]=>R0[:s] 'X'=>R0[2:c]}")

    with pytest.raises(ExecutionError, match="cannot read index 2 from V0"):
        execute(read, ["a"])
    with pytest.raises(ExecutionError, match="cannot write index 2 in R0"):
        execute(write, ["a"])


@pytest.mark.parametrize("value", ["", "ab"])
def test_character_inputs_require_exactly_one_unicode_scalar(value: str):
    program = parse("FUNC Identity(V0[:c])=>R0[:c]{V0[:c]=>R0[:c]}")

    with pytest.raises(ExecutionError, match="expects one Unicode scalar value"):
        execute(program, [value])


def test_text_defaults_are_nul_character_and_empty_string():
    program = parse("FUNC Default()=>(R0[:c],R1[:s]){}")

    assert execute(program)[1] == ["\0", ""]


def test_text_equality_is_exact_without_implicit_normalization():
    program = parse("FUNC Exact()=>R0[:b]{'é'='e\\u0301'=>R0[:b]}")

    assert execute(program)[1] == [False]


def test_character_arrays_and_strings_are_different_structures():
    program = parse("FUNC Identity(V0[:n*c])=>R0[:n*c]{V0[:n*c]=>R0[:n*c]}")

    assert execute(program, [["A", "界"]])[1] == [["A", "界"]]
    with pytest.raises(ExecutionError, match=r"expects n\*c"):
        execute(program, ["A界"])


def test_text_values_cross_plan_call_boundaries():
    source_file = parse_source("""
        FUNC AddMark(V0[:s]) => R0[:s] { V0[:s] + '!' => R0[:s] }
        FUNC Main(V0[:s]) => R0[:s] { AddMark(V0[:s]) => R0[:s] }
    """)

    assert execute(source_file, ["Olá"], plan="Main")[1] == ["Olá!"]


@pytest.mark.parametrize(
    ("literal", "value", "expected"),
    [("'!'", "A", "!"), ("'done'", "text", "done")],
)
def test_statically_resolved_text_generics_validate_runtime_inputs(
    literal: str, value: str, expected: str
):
    program = parse(f"FUNC Resolved(V0[:X])=>R0[:X]{{{literal}=>R0[:X]}}")

    assert execute(program, [value])[1] == [expected]


def test_unresolved_generic_accepts_a_string_runtime_value():
    program = parse("FUNC Identity(V0[:X])=>R0[:X]{V0[:X]=>R0[:X]}")

    assert execute(program, ["hello"])[1] == ["hello"]


def test_character_input_rejects_non_text_values():
    program = parse("FUNC Identity(V0[:c])=>R0[:c]{V0[:c]=>R0[:c]}")

    with pytest.raises(ExecutionError, match="expects type c"):
        execute(program, [1])


def test_generic_text_input_rejects_surrogates():
    program = parse("FUNC Identity(V0[:X])=>R0[:X]{V0[:X]=>R0[:X]}")

    with pytest.raises(ExecutionError, match="Unicode surrogate code point"):
        execute(program, ["\udfff"])


def test_generic_text_input_rejects_emoji():
    program = parse("FUNC Identity(V0[:X])=>R0[:X]{V0[:X]=>R0[:X]}")

    with pytest.raises(ExecutionError, match="unsupported emoji code point"):
        execute(program, ["hello 😀"])


def test_source_analysis_is_shared_by_calls_constants_and_main_plans():
    source = parse_source("""
        CONS Two() => R0[:f] { 2 => R0[:f] }
        FUNC Double(V0[:f]) => R0[:f] {
            V0[:f] * Two => R0[:f]
        }
        MAIN First() => R0[:f] { Double(3) => R0[:f] }
        MAIN Second() => R0[:f] { Double(4) => R0[:f] }
        """)

    with patch("plankalkul.runtime.analyze_source", wraps=analyze_source) as check:
        assert execute(source)[1] == [6.0, 8.0]

    assert check.call_count == 1


def test_plan_call_returns_multiple_values():
    source_file = parse_source("""
        FUNC Arithmetic(V0[:i], V1[:i]) => (R0[:i], R1[:i]) {
            V0[:i] + V1[:i] => R0[:i]
            V0[:i] - V1[:i] => R1[:i]
        }
        FUNC Main(V0[:i]) => (R0[:i], R1[:i]) {
            Arithmetic(V0[:i], 2) => (R0[:i], R1[:i])
        }
        """)

    _, outputs = execute(source_file, [7], plan="Main")

    assert outputs == [9, 5]


def test_plan_arguments_and_local_registers_are_isolated_by_value():
    source_file = parse_source("""
        FUNC Change(V0[:m*i]) => R0[:m*i] {
            V0[:m*i] => Z0[:m*i]
            99 => Z0[0:i]
            Z0[:m*i] => R0[:m*i]
        }
        FUNC Main(V0[:m*i]) => (R0[:m*i], R1[:m*i]) {
            V0[:m*i] => Z0[:m*i]
            Change(Z0[:m*i]) => Z1[:m*i]
            Z0[:m*i] => R0[:m*i]
            Z1[:m*i] => R1[:m*i]
        }
        """)

    memory, outputs = execute(source_file, [[1, 2]], plan="Main")

    assert outputs == [[1, 2], [99, 2]]
    assert memory.values["Z0"] == [1, 2]


def test_nested_array_accesses_are_executed():
    program = parse("""
        FUNC Pick(V0[:m*n*X]) => R0[:X] {
          V0[1:n*X][2:X] => R0[:X]
        }
        """)
    memory, outputs = execute(program, [[[1, 2, 3], [4, 5, 6]]])

    assert outputs == [6]
    assert memory.values["m"] == 2
    assert memory.values["n"] == 3


def test_boolean_constants_and_while_loop():
    program = parse("""
        FUNC Count() => R0[:i] {
          3 => Z0[:i]
          W {
            Z0[:i] > 0 -> {
              Z0[:i] - 1 => Z0[:i]
            }
          }
          Z0[:i] => R0[:i]
        }
        """)
    _, outputs = execute(program)

    assert outputs == [0]


def test_guarded_while_executes_all_matching_clauses_in_source_order():
    program = parse("""
        FUNC Sweep() => R0[:i] {
            0 => Z0[:i]
            0 => Z1[:i]
            W {
                Z0[:i] < 2 -> Z0[:i] + 1 => Z0[:i]
                Z0[:i] = 1 -> Z1[:i] + 1 => Z1[:i]
            }
            Z1[:i] => R0[:i]
        }
        """)

    assert execute(program)[1] == [1]


def test_guarded_while_stops_when_no_guard_matches():
    program = parse("""
        FUNC NoMatch() => R0[:i] {
            7 => Z0[:i]
            W {
                #f -> 0 => Z0[:i]
            }
            Z0[:i] => R0[:i]
        }
        """)

    assert execute(program)[1] == [7]


def test_fin_immediately_terminates_the_nearest_guarded_while():
    program = parse("""
        FUNC Stop() => R0[:i] {
            0 => Z0[:i]
            W {
                Z0[:i] = 3 -> FIN
                #t -> Z0[:i] + 1 => Z0[:i]
            }
            Z0[:i] => R0[:i]
        }
        """)

    assert execute(program)[1] == [3]


def test_fin_in_a_nested_while_does_not_terminate_the_outer_while():
    program = parse("""
        FUNC Nested() => R0[:i] {
            0 => Z0[:i]
            W {
                Z0[:i] = 0 -> {
                    W {
                        #t -> FIN
                    }
                    1 => Z0[:i]
                }
            }
            Z0[:i] => R0[:i]
        }
        """)

    assert execute(program)[1] == [1]


def test_fin_inside_a_counted_loop_exits_the_nearest_guarded_while():
    program = parse("""
        FUNC Nested() => R0[:i] {
            0 => Z0[:i]
            W {
                #t -> {
                    W1(1) => Z1[:i] {
                        FIN
                    }
                    99 => Z0[:i]
                }
            }
            Z0[:i] => R0[:i]
        }
        """)

    assert execute(program)[1] == [0]


def test_boolean_constant_is_executed():
    program = parse("FUNC True()=>R0[:b]{#t=>R0[:b]}")
    _, outputs = execute(program)

    assert outputs == [True]


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("#t&#t", True),
        ("#t&#f", False),
        ("#f|#t", True),
        ("#f|#f", False),
        ("#t|#f&#f", True),
    ],
)
def test_boolean_conjunction_and_disjunction(expression: str, expected: bool):
    program = parse(f"FUNC Logic()=>R0[:b]{{{expression}=>R0[:b]}}")

    assert execute(program)[1] == [expected]


@pytest.mark.parametrize(
    ("expression", "expected"),
    [("1<=1", True), ("2>=3", False), ("1!=2", True), ("#t!=#t", False)],
)
def test_extended_comparisons(expression: str, expected: bool):
    program = parse(f"FUNC Compare()=>R0[:b]{{{expression}=>R0[:b]}}")

    assert execute(program)[1] == [expected]


def test_length_returns_the_outermost_array_dimension():
    program = parse(
        (
            "FUNC "
            "Lengths(V0[:m*n*i],V1[:p*i])=>R0[:i]{"
            "N(V0[:m*n*i])+N(V0[0:n*i])+N(V1[:p*i])=>R0[:i]}"
        )
    )

    assert execute(program, [[[1, 2, 3], [4, 5, 6]], []])[1] == [5]


def test_wrong_input_arity_is_an_execution_error():
    program = parse("FUNC Identity(V0[:i])=>R0[:i]{V0[:i]=>R0[:i]}")

    with pytest.raises(ExecutionError, match="expects 1 input"):
        execute(program, [])


def test_factorial_rejects_a_negative_loop_bound():
    source = (EXAMPLES / "basics" / "factorial.plkk").read_text(encoding="utf-8")

    with pytest.raises(
        ExecutionError,
        match="for-loop bound must be non-negative, got -1",
    ):
        execute(parse_source(source), [-1], plan="Factorial")


def test_runtime_uses_ieee_754_binary64_characteristics():
    assert sys.float_info.radix == 2
    assert sys.float_info.mant_dig == 53
    assert sys.float_info.max_exp == 1024
    assert sys.float_info.min_exp == -1021
    assert sys.float_info.rounds == 1


def test_binary_representation_rounding_is_observable_in_arithmetic():
    program = parse("FUNC Rounded()=>R0[:f]{0.1+0.2=>R0[:f]}")

    assert execute(program)[1] == [0.30000000000000004]


def test_literal_underflow_rounds_to_signed_zero():
    positive = parse("FUNC Tiny()=>R0[:f]{1e-400=>R0[:f]}")
    negative = parse("FUNC Tiny()=>R0[:f]{-1e-400=>R0[:f]}")

    positive_value = execute(positive)[1][0]
    negative_value = execute(negative)[1][0]

    assert positive_value == 0.0
    assert negative_value == 0.0
    assert math.copysign(1.0, positive_value) == 1.0
    assert math.copysign(1.0, negative_value) == -1.0


def test_arithmetic_underflow_rounds_to_zero():
    program = parse("FUNC Tiny()=>R0[:f]{1e-300*1e-100=>R0[:f]}")

    assert execute(program)[1] == [0.0]


@pytest.mark.parametrize("operator", ["+", "*"])
def test_floating_point_arithmetic_overflow_is_rejected(operator: str):
    program = parse(f"FUNC Overflow()=>R0[:f]{{1e308{operator}1e308=>R0[:f]}}")

    with pytest.raises(
        ExecutionError,
        match=rf"floating-point operation 1e\+308 \{operator} 1e\+308 "
        rf"produced non-finite result inf",
    ):
        execute(program)


def test_integer_to_float_overflow_is_an_execution_error():
    huge_integer = "1" + "0" * 400
    program = parse(f"FUNC Overflow()=>R0[:f]{{{huge_integer}+1.0=>R0[:f]}}")

    with pytest.raises(ExecutionError, match="cannot evaluate"):
        execute(program)


@pytest.mark.parametrize("value", [math.inf, -math.inf, math.nan])
def test_direct_ast_non_finite_number_is_rejected_before_equality(value: float):
    result = plankalkul_ast.Variable(
        "R0",
        (plankalkul_ast.Access(None, plankalkul_ast.TypeRef((), "b")),),
    )
    number = plankalkul_ast.Number(value)
    program = plankalkul_ast.Program(
        "DirectAst",
        (),
        (result,),
        plankalkul_ast.Block(
            (
                plankalkul_ast.Assignment(
                    plankalkul_ast.Binary("=", number, number), result
                ),
            )
        ),
    )

    with pytest.raises(ExecutionError, match="expected a finite number"):
        execute(program)


def test_mixed_comparisons_do_not_round_the_integer_to_binary64():
    huge_integer = "1" + "0" * 400
    equal = parse("FUNC Compare()=>R0[:b]{9007199254740993=9007199254740992.0=>R0[:b]}")
    ordered = parse(f"FUNC Compare()=>R0[:b]{{{huge_integer}>1e308=>R0[:b]}}")

    assert execute(equal)[1] == [False]
    assert execute(ordered)[1] == [True]


def test_rectangular_nested_arrays_bind_every_dimension():
    program = parse("FUNC Copy(V0[:m*n*p*i])=>R0[:m*n*p*i]{V0[:m*n*p*i]=>R0[:m*n*p*i]}")
    value: Any = [[[1, 2], [3, 4]], [[5, 6], [7, 8]]]

    memory, outputs = execute(program, [value])

    assert outputs == [value]
    assert memory.values["m"] == 2
    assert memory.values["n"] == 2
    assert memory.values["p"] == 2


@pytest.mark.parametrize(
    ("annotation", "value", "dimension", "actual", "expected"),
    [
        ("m*n*i", [[1], [2, 3]], "n", 2, 1),
        ("m*n*p*i", [[[1]], [[2], [3]]], "n", 2, 1),
        ("m*n*p*i", [[[1, 2]], [[3]]], "p", 1, 2),
    ],
)
def test_ragged_arrays_are_rejected_at_every_depth(
    annotation: str,
    value: Any,
    dimension: str,
    actual: int,
    expected: int,
):
    program = parse(f"FUNC Read(V0[:{annotation}])=>R0[:i]{{0=>R0[:i]}}")

    with pytest.raises(
        ExecutionError,
        match=(
            rf"input V0 has dimension '{dimension}' of size {actual}, "
            rf"but it is already {expected}"
        ),
    ):
        execute(program, [value])


def test_shared_dimension_names_must_agree_across_inputs():
    program = parse("FUNC Compare(V0[:m*n*i],V1[:p*n*i])=>R0[:i]{n=>R0[:i]}")

    memory, outputs = execute(program, [[[1, 2]], [[3, 4], [5, 6]]])

    assert outputs == [2]
    assert memory.values["m"] == 1
    assert memory.values["n"] == 2
    assert memory.values["p"] == 2

    with pytest.raises(
        ExecutionError,
        match="input V1 has dimension 'n' of size 3, but it is already 2",
    ):
        execute(program, [[[1, 2]], [[3, 4, 5]]])


def test_repeated_dimension_name_requires_a_square_array():
    program = parse("FUNC Square(V0[:m*m*i])=>R0[:i]{m=>R0[:i]}")

    assert execute(program, [[[1, 2], [3, 4]]])[1] == [2]
    with pytest.raises(
        ExecutionError,
        match="input V0 has dimension 'm' of size 3, but it is already 2",
    ):
        execute(program, [[[1, 2, 3], [4, 5, 6]]])


def test_empty_inner_arrays_bind_the_observable_zero_dimension():
    program = parse("FUNC Shape(V0[:m*n*i])=>R0[:i]{n=>R0[:i]}")

    memory, outputs = execute(program, [[[], []]])

    assert outputs == [0]
    assert memory.values["m"] == 2
    assert memory.values["n"] == 0


def test_empty_outer_array_leaves_deeper_dimensions_for_another_input():
    program = parse("FUNC Shape(V0[:m*n*i],V1[:p*n*i])=>R0[:i]{n=>R0[:i]}")

    memory, outputs = execute(program, [[], [[1, 2, 3]]])

    assert outputs == [3]
    assert memory.values["m"] == 0
    assert memory.values["n"] == 3
    assert memory.values["p"] == 1


def test_empty_outer_array_does_not_conflict_with_known_inner_dimension():
    program = parse("FUNC Shape(V0[:m*n*i])=>R0[:i]{n=>R0[:i]}")

    memory, outputs = execute(program, [[]], memory=Memory({"n": 4}))

    assert outputs == [4]
    assert memory.values["m"] == 0


def test_empty_output_does_not_require_an_unobservable_inner_dimension():
    program = parse("FUNC Copy(V0[:m*n*i])=>R0[:m*n*i]{V0[:m*n*i]=>R0[:m*n*i]}")

    memory, outputs = execute(program, [[]])

    assert outputs == [[]]
    assert memory.values["m"] == 0
    assert "n" not in memory.values


def test_empty_default_output_does_not_require_an_unobservable_inner_dimension():
    program = parse("FUNC Default()=>R0[:m*n*i]{}")

    memory, outputs = execute(program, memory=Memory({"m": 0}))

    assert outputs == [[]]
    assert memory.values["R0"] == []
    assert "n" not in memory.values


def test_nonempty_default_output_requires_its_observable_inner_dimension():
    program = parse("FUNC Default()=>R0[:m*n*i]{}")

    with pytest.raises(ExecutionError, match="dimension 'n' has not been inferred"):
        execute(program, memory=Memory({"m": 2}))


def test_known_empty_dimensions_construct_a_rectangular_default_result():
    program = parse("FUNC Default()=>R0[:m*n*i]{}")

    memory, outputs = execute(program, memory=Memory({"m": 2, "n": 0}))

    assert outputs == [[[], []]]
    assert memory.values["R0"] == [[], []]


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (-1, "dimension 'm' must be non-negative, got -1"),
        (True, "dimension 'm' must be an integer"),
        (1.5, "dimension 'm' must be an integer"),
        ([1], "dimension 'm' must be an integer"),
    ],
)
def test_invalid_seeded_dimension_values_are_rejected(value: object, message: str):
    program = parse("FUNC Default()=>R0[:m*i]{}")

    with pytest.raises(ExecutionError, match=message):
        execute(program, memory=Memory({"m": value}))  # type: ignore[dict-item]


def test_invalid_seeded_dimension_is_rejected_during_input_reconciliation():
    program = parse("FUNC Read(V0[:m*i])=>R0[:i]{m=>R0[:i]}")

    with pytest.raises(
        ExecutionError, match="dimension 'm' must be non-negative, got -1"
    ):
        execute(program, [[1]], memory=Memory({"m": -1}))


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (-1, "dimension 'n' must be non-negative, got -1"),
        (True, "dimension 'n' must be an integer"),
        (1.5, "dimension 'n' must be an integer"),
        ([1], "dimension 'n' must be an integer"),
    ],
)
def test_invalid_seeded_inner_dimension_is_rejected_behind_empty_outer_array(
    value: object, message: str
):
    program = parse("FUNC Shape(V0[:m*n*i])=>R0[:i]{m=>R0[:i]}")

    with pytest.raises(ExecutionError, match=message):
        execute(program, [[]], memory=Memory({"n": value}))  # type: ignore[dict-item]


def test_negative_array_read_is_rejected():
    program = parse("FUNC Last(V0[:m*i])=>R0[:i]{V0[-1:i]=>R0[:i]}")

    with pytest.raises(
        ExecutionError, match="array index must be non-negative, got -1"
    ):
        execute(program, [[1, 2]])


def test_negative_array_write_is_rejected():
    program = parse(
        "FUNC Write(V0[:m*i])=>R0[:i]{V0[:m*i]=>Z0[:m*i] 0=>Z0[-1:i] 0=>R0[:i]}"
    )

    with pytest.raises(
        ExecutionError, match="array index must be non-negative, got -1"
    ):
        execute(program, [[1, 2]])


def test_positive_out_of_range_array_read_and_write_are_rejected():
    read = parse("FUNC Read(V0[:m*i])=>R0[:i]{V0[2:i]=>R0[:i]}")
    write = parse(
        "FUNC Write(V0[:m*i])=>R0[:i]{V0[:m*i]=>Z0[:m*i] 0=>Z0[2:i] 0=>R0[:i]}"
    )

    with pytest.raises(ExecutionError, match="cannot read index 2 from V0"):
        execute(read, [[1]])
    with pytest.raises(ExecutionError, match="cannot write index 2 in Z0"):
        execute(write, [[1]])


def test_indexed_array_assignment_constrains_its_source_dimension():
    program = parse(
        (
            "FUNC "
            "Replace(V0[:m*n*i],V1[:p*i])=>R0[:m*n*i]{V0[:m*n*i]=>Z0[:m*n*i]"
            " V1[:p*i]=>Z0[0:n*i] Z0[:m*n*i]=>R0[:m*n*i]}"
        )
    )

    with pytest.raises(
        ExecutionError,
        match="input V1 has dimension 'n' of size 3, but it is already 2",
    ):
        execute(program, [[[1, 2], [3, 4]], [5, 6, 7]])


def test_array_comparison_statically_constrains_symbolic_dimensions():
    program = parse("FUNC Same(V0[:m*i],V1[:n*i])=>R0[:b]{V0[:m*i]=V1[:n*i]=>R0[:b]}")

    assert execute(program, [[1, 2], [1, 2]])[1] == [True]
    with pytest.raises(
        ExecutionError,
        match="input V1 has dimension 'm' of size 1, but it is already 2",
    ):
        execute(program, [[1, 2], [1]])


def test_assignment_constraint_initializes_an_aliased_result_shape():
    program = parse("FUNC Copy(V0[:m*i])=>R0[:n*i]{V0[:m*i]=>R0[:n*i]}")

    memory, outputs = execute(program, [[1, 2, 3]])

    assert outputs == [[1, 2, 3]]
    assert memory.values["m"] == 3
    assert memory.values["n"] == 3


def test_shape_constraints_apply_inside_tuple_components():
    program = parse(
        (
            "FUNC "
            "Same(V0[:(m*i,n*b)],V1[:(p*i,q*b)])=>R0[:b]{"
            "V0[:(m*i,n*b)]=V1[:(p*i,q*b)]=>R0[:b]}"
        )
    )

    with pytest.raises(
        ExecutionError,
        match="input V1 has dimension 'm' of size 1, but it is already 2",
    ):
        execute(program, [([1, 2], [True]), ([1], [False])])


def test_seeded_aliases_must_satisfy_static_shape_constraints():
    program = parse("FUNC Same(V0[:m*i],V1[:n*i])=>R0[:b]{V0[:m*i]=V1[:n*i]=>R0[:b]}")

    with pytest.raises(ExecutionError, match="conflicting seeded dimensions"):
        execute(
            program,
            [[1, 2], [1, 2]],
            memory=Memory({"m": 2, "n": 3}),
        )


def test_indexed_array_assignment_accepts_the_declared_dimension():
    program = parse(
        (
            "FUNC "
            "Replace(V0[:m*n*i],V1[:p*i])=>R0[:m*n*i]{V0[:m*n*i]=>Z0[:m*n*i]"
            " V1[:p*i]=>Z0[0:n*i] Z0[:m*n*i]=>R0[:m*n*i]}"
        )
    )

    _, outputs = execute(program, [[[1, 2], [3, 4]], [5, 6]])

    assert outputs == [[[5, 6], [3, 4]]]


def test_ragged_seeded_register_is_checked_when_read():
    program = parse("FUNC Read()=>R0[:i]{Z0[:m*n*i]=>Z1[:m*n*i] 0=>R0[:i]}")

    with pytest.raises(SemanticError, match="Z0.*may be uninitialized"):
        execute(program, memory=Memory({"Z0": [[1], [2, 3]]}))


def test_ragged_seeded_result_is_checked_before_returning():
    program = parse("FUNC Default()=>R0[:m*n*i]{}")
    memory = Memory({"R0": [[1], [2, 3]], "m": 2, "n": 1})

    with pytest.raises(
        ExecutionError,
        match="value read from R0 has dimension 'n' of size 2, but it is already 1",
    ):
        execute(program, memory=memory)


@pytest.mark.parametrize("size", [0, 1, 4])
def test_constructs_an_output_from_a_scalar_size(size):
    program = parse("FUNC Build(V0[:i])=>R0[:m*i]{ARRAY<m*i>(V0[:i],7)=>R0[:m*i]}")
    memory, outputs = execute(program, [size])
    assert outputs == [[7] * size]
    assert memory.values["m"] == size


def test_constructs_independent_nested_cells_and_binds_empty_inner_shape():
    program = parse("""FUNC Build()=>R0[:m*n*LIST<i>]{
        ARRAY<m*n*LIST<i>>(2,3,LIST<i>(1))=>Z0[:m*n*LIST<i>]
        9=>Z0[0:n*LIST<i>][0:LIST<i>][0:i]
        Z0[:m*n*LIST<i>]=>R0[:m*n*LIST<i>]
    }""")
    assert execute(program)[1] == [[[[9], [1], [1]], [[1], [1], [1]]]]
    empty = parse("FUNC Build()=>R0[:m*n*i]{ARRAY<m*n*i>(0,4,0)=>R0[:m*n*i]}")
    memory, outputs = execute(empty)
    assert outputs == [[]]
    assert memory.values["n"] == 4


def test_rejects_negative_sizes_and_shape_changes():
    with pytest.raises(ExecutionError):
        execute(parse("FUNC Build()=>R0[:m*i]{ARRAY<m*i>(-1,0)=>R0[:m*i]}"))
    program = parse("""FUNC Build()=>R0[:m*i]{
        ARRAY<m*i>(2,0)=>Z0[:m*i]
        ARRAY<m*i>(3,0)=>R0[:m*i]
    }""")
    with pytest.raises(ExecutionError):
        execute(program)


def test_deferred_result_can_be_filled_after_size_binding():
    program = parse("""FUNC Build()=>R0[:m*i]{
        ARRAY<m*i>(2,0)=>Z0[:m*i]
        5=>R0[0:i] 6=>R0[1:i]
    }""")
    assert execute(program)[1] == [[5, 6]]


def test_unresolved_nonempty_result_shape_still_fails():
    with pytest.raises(ExecutionError, match="has not been inferred"):
        execute(parse("FUNC Build()=>R0[:m*i]{}"))


def test_constructor_initializer_is_checked_even_for_empty_arrays():
    program = parse("""TYPE Positive=u WHERE value>0
        FUNC Build()=>R0[:m*Positive]{ARRAY<m*Positive>(0,0)=>R0[:m*Positive]}
    """)
    with pytest.raises(ExecutionError, match="Positive"):
        execute(program)


def test_constructor_expression_can_be_traversed_directly():
    program = parse("""FUNC Build()=>R0[:i]{
        0=>Z0[:i]
        W1(ARRAY<m*i>(3,2))=>item{Z0[:i]+item=>Z0[:i]}
        Z0[:i]=>R0[:i]
    }""")
    assert execute(program)[1] == [6]


def test_restricted_tuple_can_be_built_component_by_component():
    program = parse("""TYPE Positive=u WHERE value>0
        FUNC Build() => R0[:(Positive,Positive)] {1=>R0[0:u] 2=>R0[1:u]}
    """)
    assert execute(program)[1] == [(1, 2)]


def test_restricted_array_can_be_built_after_dimensions_are_bound():
    program = parse("""TYPE Positive=u WHERE value>0
        FUNC Build() => R0[:m*Positive] {
            ARRAY<m*i>(3,0)=>Z0[:m*i]
            W1(3)=>index {index+1=>R0[index:u]}
        }
    """)
    assert execute(program)[1] == [[1, 2, 3]]


def test_whole_value_predicate_waits_for_complete_construction():
    program = parse("""TYPE Ordered=(i,i) WHERE value[0:i]<value[1:i]
        FUNC Build()=>R0[:Ordered]{1=>R0[0:i] 2=>R0[1:i]}
    """)
    assert execute(program)[1] == [(1, 2)]
    bad = parse("""TYPE Ordered=(i,i) WHERE value[0:i]<value[1:i]
        FUNC Build()=>R0[:Ordered]{2=>R0[0:i] 1=>R0[1:i]}
    """)
    with pytest.raises(ExecutionError, match="Ordered"):
        execute(bad)


def test_partial_result_cannot_be_published_or_returned_from_a_call():
    source = """TYPE Positive=u WHERE value>0
        FUNC Build()=>R0[:(Positive,Positive)]{1=>R0[0:u]}
        FUNC Main()=>R0[:(u,u)]{Build()=>R0[:(u,u)]}
    """
    with pytest.raises(ExecutionError, match="incomplete construction"):
        execute(parse_source(source), plan="Main")


def test_completed_result_mutations_recheck_the_whole_value():
    program = parse("""TYPE Ordered=(i,i) WHERE value[0:i]<value[1:i]
        FUNC Build()=>R0[:Ordered]{1=>R0[0:i] 2=>R0[1:i] 3=>R0[0:i]}
    """)
    with pytest.raises(ExecutionError, match="Ordered"):
        execute(program)


def test_constructor_preserves_structural_compatibility_and_restricted_cells():
    program = parse("""TYPE Positive=u WHERE value>0
        FUNC Build()=>R0[:m*u]{ARRAY<m*Positive>(2,1)=>R0[:m*u]}
    """)
    assert execute(program)[1] == [[1, 1]]


def test_nested_tuple_array_result_accepts_whole_component_writes():
    program = parse("""TYPE Positive=u WHERE value>0
        FUNC Build()=>R0[:(m*Positive,LIST<Positive>)]{
            ARRAY<m*Positive>(2,1)=>R0[0:m*Positive]
            LIST<Positive>(2,3)=>R0[1:LIST<Positive>]
        }""")
    assert execute(program)[1] == [([1, 1], [2, 3])]


def test_array_constructor_checks_whole_array_restrictions():
    program = parse("""TYPE Nonempty=m*i WHERE N(value)>0
        FUNC Build(V0[:u])=>R0[:Nonempty]{ARRAY<Nonempty>(V0[:u],1)=>R0[:Nonempty]}
    """)
    assert execute(program, [2])[1] == [[1, 1]]
    with pytest.raises(ExecutionError, match="Nonempty"):
        execute(program, [0])


def test_display_prints_text_and_loop_values_in_execution_order(capsys):
    program = parse("""FUNC Main(V0[:LIST<i>])=>R0[:i]{
        DISPLAY('Hello world')
        W1(V0[:LIST<i>])=>value{DISPLAY(value)}
        #f->DISPLAY('not reached')
        9=>R0[:i]
    }""")
    assert execute(program, [[3, 5, 6]])[1] == [9]
    assert capsys.readouterr().out == "Hello world\n3\n5\n6\n"


def test_display_callback_is_shared_by_plan_calls_and_excludes_final_results(capsys):
    source = parse_source("""FUNC Child(V0[:s])=>R0[:i]{DISPLAY(V0[:s]) 4=>R0[:i]}
        FUNC Main()=>R0[:i]{DISPLAY('before') Child('child')=>R0[:i] DISPLAY('after')}
    """)
    lines: list[str] = []
    assert execute(source, plan="Main", output=lines.append)[1] == [4]
    assert lines == ["before", "child", "after"]
    assert capsys.readouterr().out == ""


def test_display_output_is_not_rolled_back_after_a_runtime_error(capsys):
    program = parse("FUNC Main()=>(){DISPLAY('before') DISPLAY(1/0) DISPLAY('after')}")
    with pytest.raises(ExecutionError):
        execute(program)
    assert capsys.readouterr().out == "before\n"


def test_display_inside_guarded_repetition():
    lines: list[str] = []
    program = parse("""FUNC Main()=>(){
        0=>Z0[:i]
        W{Z0[:i]<2 -> {DISPLAY(Z0[:i]) Z0[:i]+1=>Z0[:i]}}
    }""")
    execute(program, output=lines.append)
    assert lines == ["0", "1"]


def test_single_quoted_character_literal_in_typed_contexts():
    source = """FUNC Main()=>(R0[:c],R1[:LIST<c>],R2[:b],R3[:s]){
        'a'=>Z0[:c]
        Z0[:c]=>R0[:c]
        LIST<c>('a','b')=>R1[:LIST<c>]
        Z0[:c]<'b'=>R2[:b]
        'a'=>R3[:s]
    }"""
    assert execute(parse(source))[1] == ["a", ["a", "b"], True, "a"]


@pytest.mark.parametrize(
    "value,expected",
    [
        ("a", [True, False, False, False]),
        ("hello", [True, False, False, False]),
        ("", [True, False, False, False]),
        (True, [False, True, False, False]),
        (False, [False, True, False, False]),
        (10, [False, False, False, True]),
        (-3, [False, False, False, True]),
        (10.0, [False, False, True, False]),
    ],
)
def test_runtime_type_predicates_on_generic_inputs(value, expected):
    source = """FUNC Check(V0[:X])=>(R0[:b],R1[:b],R2[:b],R3[:b]){
        IS_STRING(V0[:X])=>R0[:b] IS_BOOL(V0[:X])=>R1[:b]
        IS_FLOAT(V0[:X])=>R2[:b] IS_INTEGER(V0[:X])=>R3[:b]}"""
    assert execute(parse(source), [value])[1] == expected


@pytest.mark.parametrize(
    "annotation,value",
    [("LIST<i>", []), ("SET<i>", {1}), ("m*i", [1, 2]), ("(i,s)", (1, "a"))],
)
def test_runtime_type_predicates_do_not_classify_collections_as_scalars(
    annotation, value
):
    source = f"""FUNC Check(V0[:{annotation}])=>R0[:b]{{
        IS_STRING(V0[:{annotation}]) | IS_BOOL(V0[:{annotation}]) |
        IS_FLOAT(V0[:{annotation}]) | IS_INTEGER(V0[:{annotation}]) => R0[:b]}}"""
    assert execute(parse(source), [value])[1] == [False]


def test_runtime_type_predicates_use_coerced_values():
    source = """
        FUNC Check(V0[:f],V1[:c],V2[:u],V3[:8.0])=>(R0[:b],R1[:b],R2[:b],R3[:b]){
        IS_FLOAT(V0[:f])=>R0[:b] IS_STRING(V1[:c])=>R1[:b]
        IS_INTEGER(V2[:u])=>R2[:b] IS_INTEGER(V3[:8.0])=>R3[:b]}"""
    assert execute(parse(source), [10, "a", 2, 255])[1] == [True] * 4


def test_trace_captures_nested_calls_and_independent_memory():
    source = parse_source("""
        CONS Unit() =>R0[:f]{2=>R0[:f]}
        PLAN Double(V0[:f])=>R0[:f]{V0[:f]*2=>R0[:f]}
        MAIN Run()=>R0[:f]{Double(Unit)=>Z0[:f] Z0[:f]+1=>R0[:f]}
    """)
    events: list[TraceEvent] = []
    memory, outputs = execute(source, trace=events.append)
    assert outputs == [5.0]
    assert [
        (event.plan, event.depth) for event in events if event.phase == "enter"
    ] == [
        ("Run", 0),
        ("Unit", 1),
        ("Double", 1),
    ]
    assert events[-1].phase == "return"
    assert events[-1].memory["R0"] == 5.0
    events[-1].memory["R0"] = 99
    assert memory.values["R0"] == 5.0
    assert events[0].memory["R0"] == 0.0


def test_trace_observer_cannot_mutate_execution_values():
    def trace(event):
        for value in event.memory.values():
            if isinstance(value, list):
                value.clear()

    source = parse_source(
        "MAIN Run()=>R0[:LIST<i>]{LIST<i>(1,2)=>Z0[:LIST<i>] "
        "Z0[:LIST<i>]=>R0[:LIST<i>]}"
    )
    assert execute(source, trace=trace)[1] == [[1, 2]]


def test_reuse_resets_results_and_preserves_seed():
    seed = Memory({"Z9": [1]})
    runner = Interpreter(seed)
    runner.run(parse("MAIN A()=>R0[:i]{1=>R0[:i]}"))
    first = runner.memory
    first.values["Z9"] = [2]
    assert runner.run(parse("MAIN B()=>R0[:i]{}")) == [0]
    assert runner.memory["Z9"] == [1]
    assert first["R0"] == 1


def test_restricted_indexed_assignment_is_transactional():
    source = parse("""
        TYPE Ordered = (i,i) WHERE value[0:i] <= value[1:i]
        MAIN A()=>(){(1,2)=>Z0[:Ordered] 3=>Z0[0:i]}
    """)
    runner = Interpreter()
    with pytest.raises(ExecutionError, match="Ordered"):
        runner.run(source)
    assert runner.memory["Z0"] == (1, 2)


def test_generic_widening_and_snapshot():
    source = compile_source("""
        FUNC Widen(V0[:LIST<X>], V1[:X])=>R0[:LIST<X>]{
            V0[:LIST<X>]=>Z0[:LIST<X>]
            V1[:X]=>Z0[0:X]
            Z0[:LIST<X>]=>R0[:LIST<X>]
        }
    """)
    memory, outputs = source.run([[1, 2], 3.5])
    assert outputs == [[3.5, 2.0]]
    assert memory["V0"] == [1, 2]
    assert isinstance(outputs[0], list)
    assert type(outputs[0][1]) is float


def test_seeded_results():
    program = compile_source("MAIN A()=>R0[:i]{}")
    seed = Memory({"R0": 9})
    assert program.run(memory=seed)[1] == [9]
    with pytest.raises(ExecutionError, match="seeded result"):
        program.run(memory=seed, strict_results=True)


def test_strict_subarray_and_repeated_writes():
    program = compile_source("""FUNC A(V0[:m*n*i])=>R0[:m*n*i]{
        V0[0:n*i]=>R0[0:n*i]
        1=>R0[1:n*i][0:i] 1=>R0[1:n*i][0:i]
        2=>R0[1:n*i][1:i]}""")
    assert program.run([[[3, 4], [5, 6]]], strict_results=True)[1] == [[[3, 4], [1, 2]]]
    with pytest.raises(ExecutionError, match="incomplete"):
        program.run([[[3, 4, 5], [6, 7, 8]]], strict_results=True)


def test_element_restriction_still_validates_before_write():
    program = parse(
        """TYPE Positive=i WHERE value>0
    FUNC A(V0[:n*Positive])=>R0[:n*Positive]{
        V0[:n*Positive]=>Z0[:n*Positive] 0=>Z0[0:i] Z0[:n*Positive]=>R0[:n*Positive]}"""
    )
    runner = Interpreter()
    with pytest.raises(ExecutionError, match="Positive"):
        runner.run(program, [[1, 2]])
    assert runner.memory["Z0"] == [1, 2]


def test_reentrant_and_concurrent_frames():
    outer = parse("FUNC A(V0[:i])=>R0[:i]{DISPLAY(1) V0[:i]=>R0[:i]}")
    inner = parse("MAIN B()=>R0[:s]{'nested'=>R0[:s]}")

    def callback(_: str) -> None:
        assert runner.run(inner) == ["nested"]

    runner = Interpreter(output=callback)
    assert runner.run(outer, [42]) == [42]
    assert runner.memory["R0"] == 42
    barrier = Barrier(2)

    def synchronize(_: str) -> None:
        barrier.wait(timeout=5)

    shared = Interpreter(output=synchronize)

    def run(x: int) -> tuple[list[Value], Value]:
        return shared.run(outer, [x]), shared.memory["R0"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(run, [3, 7])) == [([3], 3), ([7], 7)]


def test_recompile_unnecessary_for_new_generic_dimensions():
    compiled = compile_source("FUNC A(V0[:n*X])=>R0[:n*X]{V0[:n*X]=>R0[:n*X]}")
    for values in ([1, 2.5], [True], ["abc", "def", "ghi"]):
        argument = list[Value](values)
        memory, outputs = compiled.run([argument])
        assert outputs == [values]
        assert memory["n"] == len(values)
        assert outputs[0] is not argument
    assert compiled.run([[1, 2.5]])[1] == [[1.0, 2.5]]


def test_compiled_mappings_and_analysis_reuse():
    with patch.object(loader, "analyze_source", wraps=loader.analyze_source) as analyze:
        linked = load_module("MAIN A()=>R0[:i]{1=>R0[:i]}")
        with patch("plankalkul.runtime.analyze_source", side_effect=AssertionError):
            compiled = compile_source(linked)
            assert compiled.run()[1] == [1]
            assert compile_expression("1+2").run()[1] == [3]
        assert analyze.call_count == 2
    env = compiled.environments["A"]
    for mapping in (
        compiled.plans,
        compiled.environments,
        env.registers,
        env.aliases,
        env.dimension_aliases,
        env.generic_requirements,
        env.expression_types,
        env.concrete_generics,
    ):
        with pytest.raises(AttributeError):
            getattr(mapping, "clear")()
    assert compiled.run()[1] == [1]
