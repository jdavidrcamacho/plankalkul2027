import math

import pytest

from plankalkul import (
    ExecutionError,
    Memory,
    SemanticError,
)
from plankalkul import ast as plankalkul_ast
from plankalkul import (
    execute,
    parse,
    parse_source,
    validate,
)


def test_accepts_numeric_promotion_boolean_conditions_and_arrays():
    programs = [
        "FUNC Mixed(V0[:i],V1[:f])=>R0[:f]{V0[:i]+V1[:f]=>R0[:f]}",
        "FUNC Choose(V0[:b])=>R0[:i]{V0[:b]->1=>R0[:i]}",
        ("FUNC Pick(V0[:m*n*X])=>R0[:X]{V0[0:n*X][0:X]=>R0[:X]}"),
        "FUNC Less(V0[:X],V1[:X])=>R0[:b]{V0[:X]<V1[:X]=>R0[:b]}",
        "FUNC Compare()=>R0[:b]{1<=2&2>=1&1!=2=>R0[:b]}",
        "FUNC Length(V0[:m*n*X])=>R0[:i]{N(V0[:m*n*X])=>R0[:i]}",
    ]

    for source in programs:
        validate(parse(source))


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (
            "FUNC Bad(V0[:i])=>R0[:i]{V0[:f]=>R0[:i]}",
            "register 'V0' has inconsistent annotations i and f",
        ),
        (
            "FUNC Bad(V0[:f])=>R0[:i]{V0[:f]=>R0[:i]}",
            "assignment cannot store f in i",
        ),
        (
            "FUNC Bad()=>R0[:i]{1/2=>R0[:i]}",
            "assignment cannot store f in i",
        ),
        (
            "FUNC Bad()=>R0[:i]{#t=>R0[:i]}",
            "assignment has incompatible types i and b",
        ),
        (
            "FUNC Bad()=>R0[:i]{#t+1=>R0[:i]}",
            "requires a numeric type, got b",
        ),
        (
            "FUNC Bad()=>R0[:b]{!1=>R0[:b]}",
            "operator '!' requires type b, got i",
        ),
        (
            "FUNC Bad()=>R0[:b]{1&#t=>R0[:b]}",
            "operator '&' requires type b, got i",
        ),
        (
            "FUNC Bad()=>R0[:b]{#f|1=>R0[:b]}",
            "operator '\\|' requires type b, got i",
        ),
        (
            "FUNC Bad()=>R0[:b]{#t<=#f=>R0[:b]}",
            "operator '<=' requires a numeric type, got b",
        ),
        (
            "FUNC Bad(V0[:i])=>R0[:i]{N(V0[:i])=>R0[:i]}",
            "N\\(\\) requires an array or string, got i",
        ),
        (
            "FUNC Bad()=>R0[:i]{1->1=>R0[:i]}",
            "condition requires type b, got i",
        ),
        (
            "FUNC Bad(V0[:m*i])=>R0[:i]{V0[#t:i]=>R0[:i]}",
            "array index requires an integer type, got b",
        ),
        (
            "FUNC Bad(V0[:m*n*X])=>R0[:X]{V0[0:X][0:X]=>R0[:X]}",
            "indexed 'V0' is annotated X, expected n\\*X",
        ),
        (
            "FUNC Bad(V0[:f])=>R0[:i]{W1(V0[:f])=>Z0[:i]{} 0=>R0[:i]}",
            "W1 expression requires an integer type, got f",
        ),
        (
            "FUNC Bad(V0[:i])=>R0[:i]{W1(V0[:i])=>Z0[:f]{} 0=>R0[:i]}",
            "W1 loop variable requires an integer type, got f",
        ),
        (
            "FUNC Bad(V0[:m*i])=>R0[:m*n*i]{V0[:m*i]=>R0[:m*n*i]}",
            "assignment cannot store m\\*i in m\\*n\\*i",
        ),
        (
            "FUNC Bad()=>R0[:i]{1=>Z0[:X] #t=>Z1[:X] 0=>R0[:i]}",
            "incompatible types i and b",
        ),
    ],
)
def test_rejects_static_type_errors(source: str, message: str):
    with pytest.raises(SemanticError, match=message):
        validate(parse(source))


def test_float_annotation_accepts_integer_and_float_values():
    program = parse("FUNC Identity(V0[:f])=>R0[:f]{V0[:f]=>R0[:f]}")

    memory, outputs = execute(program, [3])

    assert outputs == [3.0]
    assert isinstance(outputs[0], float)
    assert memory.values["V0"] == 3.0
    assert isinstance(memory.values["V0"], float)
    assert memory.values["R0"] == 3.0
    assert isinstance(memory.values["R0"], float)
    assert execute(program, [3.5])[1] == [3.5]


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (
            "FUNC Bad()=>R0[:i]{W0(1.5){} 0=>R0[:i]}",
            "W0 expression requires an integer type, got f",
        ),
        (
            "FUNC Bad()=>R0[:i]{W3(0, 1.5)=>item{} 0=>R0[:i]}",
            "W3 endpoint 2 requires an integer type, got f",
        ),
        (
            "FUNC Bad()=>R0[:i]{W2('abc')=>Z0[:i]{} 0=>R0[:i]}",
            "W2 loop variable has incompatible types i and c",
        ),
    ],
)
def test_structured_iteration_rejects_invalid_types(source: str, message: str):
    with pytest.raises(SemanticError, match=message):
        validate(parse(source))


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (
            "FUNC Bad()=>R0[:LIST<i>]{SET<i>(1)=>R0[:LIST<i>]}",
            "cannot store SET<i> in LIST<i>",
        ),
        (
            "FUNC Bad()=>R0[:b]{FORALL(x IN LIST<i>(1):x+1)=>R0[:b]}",
            "FORALL\\(\\) predicate requires type b",
        ),
        (
            "FUNC Bad()=>R0[:b]{'x' IN LIST<i>(1)=>R0[:b]}",
            "operator 'in' has incompatible types",
        ),
        (
            "FUNC Bad()=>R0[:i]{FIRST(SET<i>(1))=>R0[:i]}",
            "FIRST\\(\\) requires a list",
        ),
        (
            "FUNC Bad()=>R0[:b]{MINIMUM(LIST<b>(#t))=>R0[:b]}",
            "MINIMUM\\(\\) requires a numeric type",
        ),
        (
            "FUNC Bad()=>R0[:SET<m*i>]{SET<m*i>()=>R0[:SET<m*i>]}",
            "set elements cannot be arrays",
        ),
        (
            "FUNC Bad()=>R0[:SET<i>]{CONCAT(SET<i>(1),LIST<i>(2))=>R0[:SET<i>]}",
            "CONCAT\\(\\) has incompatible types",
        ),
        (
            "FUNC Bad(V0[:SET<i>])=>R0[:i]{V0[0:i]=>R0[:i]}",
            "cannot index unordered set type",
        ),
    ],
)
def test_collection_expressions_reject_incompatible_static_types(
    source: str, message: str
):
    with pytest.raises(SemanticError, match=message):
        validate(parse(source))


def test_float_defaults_and_array_leaves_use_binary64_values():
    scalar = parse("FUNC Default()=>R0[:f]{}")
    array = parse("FUNC Copy(V0[:m*f])=>R0[:m*f]{V0[:m*f]=>R0[:m*f]}")

    scalar_memory, scalar_outputs = execute(scalar)
    array_memory, array_outputs = execute(array, [[1, 2.5]])

    assert scalar_outputs == [0.0]
    assert isinstance(scalar_memory.values["R0"], float)
    assert array_outputs == [[1.0, 2.5]]
    assert isinstance(array_outputs[0], list)
    assert all(isinstance(value, float) for value in array_outputs[0])
    assert array_memory.values["V0"] == [1.0, 2.5]


def test_integer_outside_binary64_range_is_rejected_at_float_storage():
    program = parse("FUNC Identity(V0[:f])=>R0[:f]{V0[:f]=>R0[:f]}")

    with pytest.raises(
        ExecutionError,
        match="input V0 cannot convert .* to a finite binary64 value",
    ):
        execute(program, [10**400])


def test_integer_is_rounded_when_stored_as_binary64():
    program = parse("FUNC Identity(V0[:f])=>R0[:f]{V0[:f]=>R0[:f]}")

    memory, outputs = execute(program, [9_007_199_254_740_993])

    assert outputs == [9_007_199_254_740_992.0]
    assert memory.values["V0"] == 9_007_199_254_740_992.0


def test_floating_point_source_literals_execute_and_promote_arithmetic():
    program = parse("FUNC Literals()=>R0[:f]{1+2.5e1-0.5=>R0[:f]}")

    assert execute(program)[1] == [25.5]


def test_floating_point_source_literal_binds_a_generic_as_f():
    program = parse("FUNC Literal()=>R0[:X]{1.5=>R0[:X]}")

    assert execute(program)[1] == [1.5]


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (
            "FUNC Bad()=>R0[:i]{1.5=>R0[:i]}",
            "assignment cannot store f in i",
        ),
        (
            "FUNC Bad(V0[:m*i])=>R0[:i]{V0[1.5:i]=>R0[:i]}",
            "array index requires an integer type, got f",
        ),
        (
            "FUNC Bad()=>R0[:i]{W1(2.0)=>Z0[:i]{} 0=>R0[:i]}",
            "W1 expression requires an integer type, got f",
        ),
    ],
)
def test_floating_point_literals_obey_static_type_rules(source: str, message: str):
    with pytest.raises(SemanticError, match=message):
        validate(parse(source))


def test_integer_annotation_rejects_boolean_input():
    program = parse("FUNC Identity(V0[:i])=>R0[:i]{V0[:i]=>R0[:i]}")

    with pytest.raises(ExecutionError, match="input V0 expects type i"):
        execute(program, [True])


def test_fixed_width_bit_vectors_accept_integer_patterns_and_equality():
    identity = parse("FUNC Byte(V0[:8.0])=>R0[:8.0]{V0[:8.0]=>R0[:8.0]}")
    equal = parse("FUNC Same(V0[:8.0],V1[:8.0])=>R0[:b]{V0[:8.0]=V1[:8.0]=>R0[:b]}")

    assert execute(identity, [255])[1] == [255]
    assert execute(equal, [42, 42])[1] == [True]


def test_integer_constrained_generic_can_narrow_into_a_bit_vector():
    program = parse("""
        FUNC Narrow(V0[:X]) => R0[:8.0] {
            W1(V0[:X]) => Z0[:i] {}
            V0[:X] => R0[:8.0]
        }
        """)

    assert execute(program, [12])[1] == [12]
    with pytest.raises(ExecutionError, match="fitting 8 bits"):
        execute(program, [256])


@pytest.mark.parametrize("value", [-1, 256, True, 1.0])
def test_fixed_width_bit_vectors_reject_invalid_runtime_patterns(value):
    program = parse("FUNC Byte(V0[:8.0])=>R0[:8.0]{V0[:8.0]=>R0[:8.0]}")

    with pytest.raises(ExecutionError, match="input V0 expects"):
        execute(program, [value])


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (
            "FUNC Bad(V0[:8.0])=>R0[:8.0]{V0[:8.0]+1.0=>R0[:8.0]}",
            "incompatible types 8.0 and f",
        ),
        (
            "FUNC Bad(V0[:8.0])=>R0[:16.0]{V0[:8.0]=>R0[:16.0]}",
            "incompatible types 16.0 and 8.0",
        ),
        (
            "FUNC Bad(V0[:8.0],V1[:16.0])=>R0[:b]{V0[:8.0]=V1[:16.0]=>R0[:b]}",
            "incompatible types 8.0 and 16.0",
        ),
    ],
)
def test_bit_vectors_reject_incompatible_widths_and_floats(source: str, message: str):
    with pytest.raises(SemanticError, match=message):
        validate(parse(source))


@pytest.mark.parametrize(
    ("expression", "input_value", "expected"),
    [
        ("V0[:8.0] + 127", 1, 128),
        ("V0[:8.0] + 1", 255, 0),
        ("V0[:8.0] - 1", 0, 255),
        ("V0[:8.0] * 4", 64, 0),
        ("-V0[:8.0]", 1, 255),
        ("V0[:8.0] / 2", 1, 0),
    ],
)
def test_bit_vector_arithmetic_wraps_to_the_result_width(
    expression: str, input_value: int, expected: int
):
    program = parse(f"FUNC Arithmetic(V0[:8.0])=>R0[:8.0]{{{expression}=>R0[:8.0]}}")

    assert execute(program, [input_value])[1] == [expected]


def test_bit_vector_division_is_signed_and_truncates_toward_zero():
    program = parse("FUNC Divide(V0[:8.0])=>R0[:8.0]{V0[:8.0]/2=>R0[:8.0]}")
    overflow = parse("FUNC Overflow(V0[:8.0])=>R0[:8.0]{V0[:8.0]/-1=>R0[:8.0]}")

    assert execute(program, [249])[1] == [253]  # -7 / 2 = -3
    assert execute(overflow, [128])[1] == [128]  # -128 / -1 wraps to -128


def test_bit_vector_ordering_uses_signed_twos_complement_values():
    less = parse("FUNC Less(V0[:8.0],V1[:8.0])=>R0[:b]{V0[:8.0]<V1[:8.0]=>R0[:b]}")
    equal = parse("FUNC Equal(V0[:8.0])=>R0[:b]{V0[:8.0]=-1=>R0[:b]}")

    assert execute(less, [255, 0])[1] == [True]
    assert execute(less, [127, 128])[1] == [False]
    assert execute(equal, [255])[1] == [True]


def test_bit_vector_division_by_zero_is_an_execution_error():
    program = parse("FUNC Divide(V0[:8.0])=>R0[:8.0]{V0[:8.0]/0=>R0[:8.0]}")

    with pytest.raises(ExecutionError, match="cannot evaluate 1 / 0 as 8.0"):
        execute(program, [1])


def test_bit_vector_components_use_boolean_annotations_and_lsb_zero_indexing():
    read = parse("FUNC LowBit(V0[:8.0])=>R0[:b]{V0[0:b]=>R0[:b]}")
    write = parse("FUNC SetBit()=>R0[:8.0]{#t=>R0[3:b]}")

    assert execute(read, [5])[1] == [True]
    assert execute(read, [4])[1] == [False]
    assert execute(write)[1] == [8]


def test_bit_vector_component_annotations_and_bounds_are_checked():
    with pytest.raises(
        SemanticError,
        match="indexed 'V0' is annotated i, expected b",
    ):
        validate(parse("FUNC Bad(V0[:8.0])=>R0[:i]{V0[0:i]=>R0[:i]}"))

    read = parse("FUNC BadIndex(V0[:8.0])=>R0[:b]{V0[8:b]=>R0[:b]}")
    write = parse("FUNC BadIndex()=>R0[:8.0]{#t=>R0[8:b]}")
    with pytest.raises(ExecutionError, match="bit index 8 is outside 8.0"):
        execute(read, [0])
    with pytest.raises(ExecutionError, match="bit index 8 is outside 8.0"):
        execute(write)


def test_arrays_of_bit_vectors_validate_leaves_and_support_bit_access():
    program = parse("FUNC TopBit(V0[:m*8.0])=>R0[:b]{V0[1:8.0][7:b]=>R0[:b]}")
    update = parse("""
        FUNC SetBit(V0[:m*8.0]) => R0[:m*8.0] {
            V0[:m*8.0] => R0[:m*8.0]
            #t => R0[1:8.0][0:b]
        }
        """)

    assert execute(program, [[0, 128]])[1] == [True]
    assert execute(update, [[0, 0]])[1] == [[0, 1]]
    with pytest.raises(ExecutionError, match="input V0 expects"):
        execute(program, [[0, 256]])


def test_array_annotations_check_rank_and_every_leaf():
    program = parse("FUNC Copy(V0[:m*n*i])=>R0[:m*n*i]{V0[:m*n*i]=>R0[:m*n*i]}")

    with pytest.raises(ExecutionError, match="input V0 expects n\\*i"):
        execute(program, [[1, 2]])
    with pytest.raises(ExecutionError, match="input V0 expects type i"):
        execute(program, [[[1, True]]])


def test_numeric_generics_widen_from_integer_to_float():
    program = parse("FUNC Add(V0[:X],V1[:X])=>R0[:X]{V0[:X]+V1[:X]=>R0[:X]}")

    memory, outputs = execute(program, [1, 2.5])

    assert outputs == [3.5]
    assert memory.values["V0"] == 1.0
    assert isinstance(memory.values["V0"], float)


def test_mixed_numeric_generic_array_normalizes_every_leaf_after_widening():
    program = parse("FUNC Copy(V0[:m*X])=>R0[:m*X]{V0[:m*X]=>R0[:m*X]}")

    memory, outputs = execute(program, [[1, 2.5]])

    assert outputs == [[1.0, 2.5]]
    assert isinstance(outputs[0], list)
    assert all(isinstance(value, float) for value in outputs[0])
    assert memory.values["V0"] == [1.0, 2.5]


def test_static_generic_binding_can_widen_from_integer_to_float():
    program = parse("FUNC Widen(V0[:f])=>R0[:X]{1=>Z0[:X] V0[:f]=>R0[:X]}")

    assert execute(program, [2.5])[1] == [2.5]


def test_numeric_generic_rejects_boolean_value():
    program = parse("FUNC Double(V0[:X])=>R0[:X]{V0[:X]+V0[:X]=>R0[:X]}")

    with pytest.raises(ExecutionError, match="generic X to be numeric"):
        execute(program, [True])


def test_generic_array_index_rejects_float_value():
    program = parse("FUNC Pick(V0[:X],V1[:m*i])=>R0[:i]{V1[V0[:X]:i]=>R0[:i]}")

    with pytest.raises(ExecutionError, match="generic X to be integer"):
        execute(program, [0.5, [1]])


def test_same_generic_name_rejects_boolean_and_numeric_values():
    program = parse("FUNC First(V0[:X],V1[:X])=>R0[:X]{V0[:X]=>R0[:X]}")

    with pytest.raises(ExecutionError, match="binds generic X as both b and i"):
        execute(program, [True, 1])


def test_boolean_generic_outputs_receive_boolean_defaults():
    scalar = parse("FUNC Default(V0[:X])=>R0[:X]{}")
    array = parse("FUNC Default(V0[:m*X])=>R0[:m*X]{}")

    assert execute(scalar, [True])[1] == [False]
    assert execute(array, [[True, False]])[1] == [[False, False]]


def test_different_generic_names_are_independent():
    program = parse("FUNC First(V0[:X0],V1[:X1])=>R0[:X0]{V0[:X0]=>R0[:X0]}")

    assert execute(program, [True, 1])[1] == [True]


def test_seeded_memory_is_checked_when_read():
    program = parse("FUNC Read()=>R0[:i]{Z0[:i]=>R0[:i]}")

    with pytest.raises(SemanticError, match="Z0.*may be uninitialized"):
        execute(program, memory=Memory({"Z0": False}))


def test_seeded_result_is_checked_before_it_is_returned():
    program = parse("FUNC Default()=>R0[:i]{}")

    with pytest.raises(ExecutionError, match="value read from R0 expects type i"):
        execute(program, memory=Memory({"R0": False}))


@pytest.mark.parametrize("value", [math.inf, -math.inf, math.nan])
def test_non_finite_float_inputs_are_rejected(value: float):
    program = parse("FUNC Identity(V0[:f])=>R0[:f]{V0[:f]=>R0[:f]}")

    with pytest.raises(
        ExecutionError,
        match="input V0 requires a finite floating-point value",
    ):
        execute(program, [value])


def test_non_finite_generic_and_array_inputs_are_rejected():
    generic = parse("FUNC Identity(V0[:X])=>R0[:X]{V0[:X]=>R0[:X]}")
    array = parse("FUNC Identity(V0[:m*f])=>R0[:m*f]{V0[:m*f]=>R0[:m*f]}")

    with pytest.raises(
        ExecutionError,
        match="input V0 requires a finite floating-point value",
    ):
        execute(generic, [math.nan])
    with pytest.raises(
        ExecutionError,
        match="input V0 requires a finite floating-point value",
    ):
        execute(array, [[1.0, math.inf]])


def test_non_finite_seeded_result_is_rejected():
    program = parse("FUNC Seeded()=>R0[:f]{}")

    with pytest.raises(
        ExecutionError,
        match="value read from R0 requires a finite floating-point value",
    ):
        execute(program, memory=Memory({"R0": math.inf}))


def test_integer_seeded_in_float_result_is_normalized_before_returning():
    program = parse("FUNC Seeded()=>R0[:f]{}")

    memory, outputs = execute(program, memory=Memory({"R0": 3}))

    assert outputs == [3.0]
    assert isinstance(outputs[0], float)
    assert memory.values["R0"] == 3.0
    assert isinstance(memory.values["R0"], float)


def test_empty_guarded_while_does_not_require_a_produced_value():
    program = parse("FUNC Empty()=>R0[:b]{W {} #t=>R0[:b]}")

    assert execute(program)[1] == [True]


def test_unsigned_integer_accepts_only_non_negative_runtime_values():
    program = parse("FUNC Identity(V0[:u])=>R0[:u]{V0[:u]=>R0[:u]}")

    assert execute(program, [0])[1] == [0]
    assert execute(program, [2**100])[1] == [2**100]
    with pytest.raises(ExecutionError, match="expects a non-negative integer"):
        execute(program, [-1])
    with pytest.raises(ExecutionError, match="expects a non-negative integer"):
        execute(program, [True])


def test_unsigned_arithmetic_has_defined_result_types():
    closed = parse(
        (
            "FUNC "
            "Closed(V0[:u],V1[:u])=>(R0[:u],R1[:u]){V0[:u]+V1[:u]=>R0[:u]"
            " V0[:u]*V1[:u]=>R1[:u]}"
        )
    )
    subtraction = parse("FUNC Subtract(V0[:u],V1[:u])=>R0[:i]{V0[:u]-V1[:u]=>R0[:i]}")
    negation = parse("FUNC Negate(V0[:u])=>R0[:i]{-V0[:u]=>R0[:i]}")

    assert execute(closed, [3, 4])[1] == [7, 12]
    assert execute(subtraction, [3, 5])[1] == [-2]
    assert execute(negation, [3])[1] == [-3]


def test_unsigned_targets_refine_integer_expressions_at_runtime():
    positive = parse("FUNC Positive()=>R0[:u]{3=>R0[:u]}")
    negative = parse("FUNC Negative()=>R0[:u]{-1=>R0[:u]}")

    assert execute(positive)[1] == [3]
    with pytest.raises(ExecutionError, match="expects a non-negative integer"):
        execute(negative)


def test_unsigned_values_are_valid_indexes_and_loop_bounds():
    indexed = parse("""
        FUNC Pick(V0[:m*i],V1[:u])=>R0[:i]{
            V0[V1[:u]:i]=>R0[:i]
        }
    """)
    counted = parse("""
        FUNC Count(V0[:u])=>R0[:u]{
            0=>Z0[:u]
            W1(V0[:u])=>Z1[:u]{Z0[:u]+1=>Z0[:u]}
            Z0[:u]=>R0[:u]
        }
    """)

    assert execute(indexed, [[4, 5], 1])[1] == [5]
    assert execute(counted, [3])[1] == [3]


def test_lengths_and_symbolic_dimensions_have_unsigned_static_type():
    length = parse("FUNC Length(V0[:m*i])=>R0[:u]{N(V0[:m*i])=>R0[:u]}")
    dimension = parse("FUNC Dimension(V0[:m*i])=>R0[:u]{m=>R0[:u]}")

    assert execute(length, [[1, 2, 3]])[1] == [3]
    assert execute(dimension, [[1, 2, 3]])[1] == [3]


def test_static_generic_unsigned_refinement_is_checked_at_plan_input():
    source_file = parse_source("""
        FUNC Natural(V0[:u]) => R0[:u] {
            V0[:u] => R0[:u]
        }
        FUNC Wrapper(V0[:X], V1[:b]) => R0[:i] {
            V1[:b] -> Natural(V0[:X]) => Z0[:u]
            0 => R0[:i]
        }
    """)

    assert execute(source_file, [3, False], plan="Wrapper")[1] == [0]
    with pytest.raises(
        ExecutionError,
        match="input V0 expects a non-negative integer",
    ):
        execute(source_file, [-1, False], plan="Wrapper")


def test_tuple_assignment_checks_each_component_type():
    program = parse("FUNC Bad()=>R0[:(i,b)]{(1,2)=>R0[:(i,b)]}")

    with pytest.raises(SemanticError, match="incompatible types b and i"):
        execute(program)


def test_tuple_index_must_be_a_literal_in_range():
    computed = parse("FUNC Bad(V0[:(i,b)],V1[:i])=>R0[:i]{V0[V1[:i]:i]=>R0[:i]}")
    outside = parse("FUNC Bad(V0[:(i,b)])=>R0[:i]{V0[2:i]=>R0[:i]}")

    with pytest.raises(SemanticError, match="tuple indexes must be integer literals"):
        execute(computed, [(1, True), 0])
    with pytest.raises(SemanticError, match="tuple index 2 is outside"):
        execute(outside, [(1, True)])


def test_character_type_composes_inside_tuples():
    program = parse("FUNC First(V0[:(i,c)])=>R0[:c]{V0[1:c]=>R0[:c]}")

    assert execute(program, [(1, "é")])[1] == ["é"]


@pytest.mark.parametrize(
    "literal",
    [
        plankalkul_ast.Character("ab"),
        plankalkul_ast.Character("\ud800"),
        plankalkul_ast.Character("😀"),
        plankalkul_ast.String("flag 🇵🇹"),
    ],
)
def test_direct_ast_cannot_bypass_text_literal_validation(
    literal: plankalkul_ast.Character | plankalkul_ast.String,
):
    result = plankalkul_ast.Variable(
        "R0",
        (plankalkul_ast.Access(None, plankalkul_ast.TypeRef((), "s")),),
    )
    program = plankalkul_ast.Program(
        "Bad",
        (),
        (result,),
        plankalkul_ast.Assignment(literal, result),
    )

    with pytest.raises(SemanticError):
        validate(program)


@pytest.mark.parametrize(
    "source",
    [
        "FUNC Bad()=>R0[:c]{'ab'=>R0[:c]}",
        "FUNC Bad(V0[:c])=>R0[:s]{V0[:c]=>R0[:s]}",
        "FUNC Bad(V0[:c],V1[:s])=>R0[:b]{V0[:c]=V1[:s]=>R0[:b]}",
        "FUNC Bad()=>R0[:s]{'x'-'y'=>R0[:s]}",
        "FUNC Bad(V0[:c],V1[:s])=>R0[:b]{V0[:c]<V1[:s]=>R0[:b]}",
    ],
)
def test_character_and_string_types_remain_distinct(source: str):
    with pytest.raises(SemanticError):
        validate(parse(source))


def test_tuple_equality_checks_components_recursively():
    valid = parse(
        "FUNC Equal(V0[:(i,b)],V1[:(i,b)])=>R0[:b]{V0[:(i,b)]=V1[:(i,b)]=>R0[:b]}"
    )
    invalid = parse(
        "FUNC Bad(V0[:(i,b)],V1[:(i,i)])=>R0[:b]{V0[:(i,b)]=V1[:(i,i)]=>R0[:b]}"
    )

    assert execute(valid, [(1, True), (1, True)])[1] == [True]
    with pytest.raises(SemanticError, match="incompatible types b and i"):
        execute(invalid, [(1, True), (1, 1)])


def test_tuple_assignment_rejects_different_arities():
    program = parse("FUNC Bad()=>R0[:(i,b)]{(1,#t,2)=>R0[:(i,b)]}")

    with pytest.raises(SemanticError, match="cannot store"):
        execute(program)


def test_plan_calls_reject_incompatible_tuple_signatures():
    source_file = parse_source("""
        FUNC Callee(V0[:(i,b)]) => R0[:(i,b)] { V0[:(i,b)] => R0[:(i,b)] }
        FUNC Main(V0[:(i,i)]) => R0[:(i,b)] {
            Callee(V0[:(i,i)]) => R0[:(i,b)]
        }
        """)

    with pytest.raises(SemanticError, match="cannot store i in b"):
        execute(source_file, [(1, 2)], plan="Main")


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (
            "FUNC Bad(V0[:(i,b)])=>R0[:i]{N(V0[:(i,b)])=>R0[:i]}",
            r"N\(\) requires an array",
        ),
        (
            "FUNC Bad(V0[:(i,b)])=>R0[:(i,b)]{-V0[:(i,b)]=>R0[:(i,b)]}",
            "requires a numeric type",
        ),
        (
            "FUNC Bad(V0[:(i,b)])=>R0[:b]{!V0[:(i,b)]=>R0[:b]}",
            "requires type b",
        ),
        (
            "FUNC Bad(V0[:n*i],V1[:(i,b)])=>R0[:i]{V0[V1[:(i,b)]:i]=>R0[:i]}",
            "requires an integer type",
        ),
        (
            (
                "FUNC "
                "Bad(V0[:(i,b)],V1[:(i,b,i)])=>R0[:b]{V0[:(i,b)]=V1[:(i,b,i)]=>R0[:b]}"
            ),
            "cannot compare",
        ),
    ],
)
def test_tuple_types_are_rejected_by_inapplicable_scalar_operations(
    source: str, message: str
):
    with pytest.raises(SemanticError, match=message):
        validate(parse(source))


def test_plan_calls_reject_different_tuple_arities():
    source_file = parse_source("""
        FUNC Callee(V0[:(i,b)]) => R0[:(i,b)] { V0[:(i,b)] => R0[:(i,b)] }
        FUNC Main(V0[:(i,b,i)]) => R0[:(i,b)] {
            Callee(V0[:(i,b,i)]) => R0[:(i,b)]
        }
        """)

    with pytest.raises(SemanticError, match="cannot store"):
        execute(source_file, [(1, True, 2)], plan="Main")


@pytest.mark.parametrize("size", ["#t", "1.5"])
def test_rejects_noninteger_size_statically(size):
    with pytest.raises(SemanticError, match="array size"):
        validate(parse(f"FUNC Build()=>R0[:m*i]{{ARRAY<m*i>({size},0)=>R0[:m*i]}}"))


@pytest.mark.parametrize("expression", ["ARRAY<i>(2,0)", "ARRAY<m*n*i>(2,0)"])
def test_requires_one_size_per_dimension(expression):
    with pytest.raises(SemanticError, match="one size per dimension"):
        validate(parse(f"FUNC Build()=>(){{{expression}=>Z0[:m*i]}}"))


@pytest.mark.parametrize("first,second", [("Positive", "u"), ("u", "Positive")])
def test_register_cannot_change_its_restriction_contract(first, second):
    with pytest.raises(SemanticError, match="inconsistent restriction"):
        validate(parse(f"""TYPE Positive=u WHERE value>0
            FUNC Bad()=>(){{1=>Z0[:{first}] 0=>Z0[:{second}]}}"""))


def test_nested_register_restrictions_cannot_be_erased():
    source = """TYPE Positive=u WHERE value>0
        FUNC Bad()=>(){(1,2)=>Z0[:(Positive,u)] (0,2)=>Z0[:(u,u)]}"""
    with pytest.raises(SemanticError, match="inconsistent restriction"):
        validate(parse(source))


def test_indexed_annotation_cannot_introduce_an_unestablished_restriction():
    source = """TYPE Positive=u WHERE value>0
        FUNC Bad(V0[:m*u])=>R0[:u]{V0[0:Positive]=>R0[:u]}"""
    with pytest.raises(SemanticError, match="restriction contract"):
        validate(parse(source))


def test_display_type_checks_its_expression_before_any_output(capsys):
    program = parse("FUNC Main()=>(){DISPLAY('before') DISPLAY(#t+1)}")
    with pytest.raises(SemanticError):
        execute(program)
    assert capsys.readouterr().out == ""


def test_type_predicates_reject_invalid_direct_ast():
    program = parse("FUNC Check()=>R0[:b]{IS_INTEGER(1)=>R0[:b]}")
    from dataclasses import replace

    assert isinstance(program.body, plankalkul_ast.Block)
    assignment = program.body.statements[0]
    assert isinstance(assignment, plankalkul_ast.Assignment)
    broken = replace(
        program,
        body=replace(assignment, value=plankalkul_ast.TypePredicate("is_unknown", ())),
    )
    with pytest.raises(SemanticError, match="invalid type predicate"):
        validate(broken)


@pytest.mark.parametrize("operator", ["<", ">", "<=", ">="])
def test_ordered_generics_accept_text_and_reject_booleans(operator):
    program = parse(
        f"FUNC Compare(V0[:X],V1[:X])=>R0[:b]{{V0[:X]{operator}V1[:X]=>R0[:b]}}"
    )
    expected = operator in {"<", "<="}
    assert execute(program, ["apple", "pear"])[1] == [expected]
    assert execute(program, [1, 2.0])[1] == [expected]
    with pytest.raises(ExecutionError, match="ordered"):
        execute(program, [False, True])


def test_ordered_and_boolean_generic_constraints_conflict():
    with pytest.raises(SemanticError, match="ordered and Boolean"):
        validate(
            parse(
                (
                    "FUNC "
                    "Bad(V0[:X],V1[:X])=>(R0[:b],R1[:b]){V0[:X]<V1[:X]=>R0[:b] "
                    "!V0[:X]=>R1[:b]}"
                )
            )
        )


@pytest.mark.parametrize(
    "order", [(0, 1, 2), (0, 2, 1), (1, 0, 2), (1, 2, 0), (2, 0, 1), (2, 1, 0)]
)
@pytest.mark.parametrize("constraint", ["V0[:X]<V1[:X]", "V0[:X]+V1[:X]>0"])
def test_merged_generic_constraints_reject_conflicts_in_any_order(order, constraint):
    statements = [
        f"{constraint}=>R0[:b]",
        "!V2[:X1]=>R1[:b]",
        "V0[:X]=V2[:X1]=>R2[:b]",
    ]
    source = (
        "FUNC Bad(V0[:X],V1[:X],V2[:X1])=>(R0[:b],R1[:b],R2[:b]){"
        + " ".join(statements[index] for index in order)
        + "}"
    )
    with pytest.raises(
        SemanticError, match="cannot be both .* and Boolean|requires type b"
    ):
        validate(parse(source))


@pytest.mark.parametrize(
    "operands",
    ["SET<i>(1),SET<s>('x')", "LIST<i>(1),SET<i>(2)", "SET<i>(1),2"],
)
def test_concat_rejects_incompatible_collections(operands):
    with pytest.raises(SemanticError, match=r"CONCAT\(\)"):
        validate(parse(f"FUNC Bad()=>R0[:SET<i>]{{CONCAT({operands})=>R0[:SET<i>]}}"))
