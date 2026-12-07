import pytest

from plankalkul import (
    ExecutionError,
    SemanticError,
    execute,
    parse,
    parse_source,
    validate,
)


def test_accepts_declared_inputs_mutable_intermediates_and_results():
    program = parse("FUNC Identity(V0[:i])=>R0[:i]{V0[:i]=>Z0[:i] Z0[:i]=>R0[:i]}")

    validate(program)
    _, outputs = execute(program, [7])

    assert outputs == [7]


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("FUNC Bad(Z0[:i])=>R0[:i]{}", "input 'Z0' must be a V register"),
        ("FUNC Bad()=>Z0[:i]{}", "output 'Z0' must be an R register"),
        (
            "FUNC Bad(V0[:i],V0[:i])=>R0[:i]{}",
            "input registers must be unique",
        ),
        (
            "FUNC Bad()=>(R0[:i],R0[:i]){}",
            "output registers must be unique",
        ),
        (
            "FUNC Bad(V0[0:i])=>R0[:i]{}",
            "input 'V0' must declare a complete register",
        ),
        (
            "FUNC Bad()=>R0[0:i]{}",
            "output 'R0' must declare a complete register",
        ),
        (
            "FUNC Bad(V0[:i][:i])=>R0[:i]{}",
            "input 'V0' must declare a complete register",
        ),
        (
            "FUNC Bad()=>R0[:i]{V0[:i]=>R0[:i]}",
            "input register 'V0' is not declared",
        ),
        (
            "FUNC Bad(V0[:i])=>R0[:i]{1=>V0[:i]}",
            "input register 'V0' is read-only",
        ),
        (
            "FUNC Bad()=>R0[:i]{1=>R1[:i]}",
            "result register 'R1' is not declared",
        ),
        (
            "FUNC Bad()=>R0[:i]{1=>R0[:i] R0[:i]=>Z0[:i]}",
            "result register 'R0' is write-only",
        ),
        (
            "FUNC Bad()=>R0[:i]{1=>m}",
            "assignment target 'm' must be a Z or R register",
        ),
        (
            "FUNC Bad()=>R0[:i]{W1(1)=>R0[:i]{1=>Z0[:i]}}",
            "loop variable 'R0' must be a Z register",
        ),
        (
            "FUNC Bad()=>R0[:i]{FIN}",
            "Fin may only appear inside a W loop",
        ),
        (
            "FUNC Bad()=>R0[:i]{W {1=>Z0[:i]}}",
            "W body may contain only guarded commands and Fin",
        ),
    ],
)
def test_rejects_invalid_register_roles(source: str, message: str):
    with pytest.raises(SemanticError, match=message):
        validate(parse(source))


def test_execution_automatically_validates_register_roles():
    program = parse("FUNC Bad(V0[:i])=>R0[:i]{1=>V0[:i]}")

    with pytest.raises(SemanticError, match="input register 'V0' is read-only"):
        execute(program, [0])


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (
            "FUNC Bad()=>R0[:i]{W1(1)=>item{item=>item} 0=>R0[:i]}",
            "lexical loop variable 'item' is read-only",
        ),
        (
            "FUNC Bad()=>R0[:i]{W1(1)=>item{} item=>R0[:i]}",
            "not a dimension or active lexical loop variable",
        ),
        (
            "FUNC Bad()=>R0[:i]{W1(1)=>item[:i]{} 0=>R0[:i]}",
            "must be an unannotated lowercase name or a Z register",
        ),
    ],
)
def test_lexical_loop_variables_are_read_only_scoped_names(source: str, message: str):
    with pytest.raises(SemanticError, match=message):
        validate(parse(source))


def test_predicate_binding_is_not_visible_after_its_expression():
    program = parse("""
        FUNC Bad() => R0[:i] {
          FORALL(item IN LIST<i>(1): item > 0) => Z0[:b]
          item => R0[:i]
        }
        """)

    with pytest.raises(
        SemanticError, match="not a dimension or active lexical loop variable"
    ):
        validate(program)


def test_validation_checks_every_plan_in_a_source_file():
    source_file = parse_source("""
        FUNC Good()=>R0[:i]{1=>R0[:i]}
        FUNC Bad(V0[:i])=>R0[:i]{1=>V0[:i]}
        """)

    with pytest.raises(SemanticError, match="input register 'V0' is read-only"):
        validate(source_file)


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (
            "FUNC Main()=>R0[:i]{Missing()=>R0[:i]}",
            "calls unknown plan 'Missing'",
        ),
        (
            "FUNC One(V0[:i])=>R0[:i]{} FUNC Main()=>R0[:i]{One()=>R0[:i]}",
            "expects 1 argument",
        ),
        (
            "FUNC Pair()=> (R0[:i],R1[:i]){} FUNC Main()=>R0[:i]{Pair()=>R0[:i]}",
            "returns 2 value",
        ),
        (
            "FUNC Bool(V0[:b])=>R0[:b]{} FUNC Main()=>R0[:b]{Bool(1)=>R0[:b]}",
            "call to 'Bool' cannot store i in b",
        ),
        (
            (
                "FUNC Numeric(V0[:X])=>R0[:X]{V0[:X]+V0[:X]=>R0[:X]} FUNC "
                "Main(V0[:b])=>R0[:b]{Numeric(V0[:b])=>R0[:b]}"
            ),
            "call to 'Numeric' requires a numeric type, got b",
        ),
        (
            (
                "FUNC OnlyInt(V0[:X])=>R0[:i]{V0[:X]=>R0[:i]} FUNC "
                "Main()=>R0[:i]{OnlyInt(#t)=>R0[:i]}"
            ),
            "call to 'OnlyInt' has incompatible types i and b",
        ),
        (
            "FUNC Make()=>R0[:X]{1=>R0[:X]} FUNC Main()=>R0[:b]{Make()=>R0[:b]}",
            "result from 'Make' has incompatible types i and b",
        ),
        (
            (
                "FUNC Numeric(V0[:X])=>R0[:X]{V0[:X]+V0[:X]=>R0[:X]} FUNC "
                "Wrapper(V0[:X])=>R0[:X]{Numeric(V0[:X])=>R0[:X]} FUNC "
                "Main(V0[:b])=>R0[:b]{Wrapper(V0[:b])=>R0[:b]}"
            ),
            "call to 'Wrapper' requires a numeric type, got b",
        ),
        (
            "FUNC A()=>R0[:i]{B()=>R0[:i]} FUNC B()=>R0[:i]{A()=>R0[:i]}",
            "recursive plan calls are not supported: A -> B -> A",
        ),
    ],
)
def test_rejects_invalid_plan_calls(source: str, message: str):
    with pytest.raises(SemanticError, match=message):
        validate(parse_source(source))


def test_plan_call_generics_widen_mixed_numeric_arguments_in_either_order():
    source_file = parse_source("""
        FUNC Pair(V0[:X], V1[:X]) => R0[:X] {
            V0[:X] => R0[:X]
        }
        FUNC IntegerFirst(V0[:i], V1[:f]) => R0[:f] {
            Pair(V0[:i], V1[:f]) => R0[:f]
        }
        FUNC FloatFirst(V0[:f], V1[:i]) => R0[:f] {
            Pair(V0[:f], V1[:i]) => R0[:f]
        }
        """)

    validate(source_file)
    assert execute(source_file, [1, 2.5], plan="IntegerFirst")[1] == [1.0]
    assert execute(source_file, [2.5, 1], plan="FloatFirst")[1] == [2.5]


def test_plan_calls_propagate_symbolic_shape_constraints_to_callers():
    source_file = parse_source("""
        FUNC First(V0[:m*i], V1[:m*i]) => R0[:m*i] {
            V0[:m*i] => R0[:m*i]
        }
        FUNC Main(V0[:p*i], V1[:q*i]) => R0[:r*i] {
            First(V0[:p*i], V1[:q*i]) => R0[:r*i]
        }
        """)

    assert execute(source_file, [[1, 2], [3, 4]], plan="Main")[1] == [[1, 2]]
    with pytest.raises(
        ExecutionError,
        match="input V1 has dimension 'p' of size 1, but it is already 2",
    ):
        execute(source_file, [[1, 2], [3]], plan="Main")


def test_separate_plan_calls_do_not_share_callee_dimension_bindings():
    source_file = parse_source("""
        FUNC Identity(V0[:m*i]) => R0[:m*i] {
            V0[:m*i] => R0[:m*i]
        }
        FUNC Main(V0[:p*i], V1[:q*i]) => (R0[:p*i], R1[:q*i]) {
            Identity(V0[:p*i]) => R0[:p*i]
            Identity(V1[:q*i]) => R1[:q*i]
        }
        """)

    assert execute(source_file, [[1], [2, 3]], plan="Main")[1] == [
        [1],
        [2, 3],
    ]


def test_definite_assignment_accepts_sequential_intermediate_reads():
    program = parse("FUNC Good()=>R0[:i]{1=>Z0[:i] Z0[:i]+1=>R0[:i]}")

    assert execute(program)[1] == [2]


@pytest.mark.parametrize(
    "source",
    [
        "FUNC Bad()=>R0[:i]{Z0[:i]=>R0[:i]}",
        "FUNC Bad(V0[:b])=>R0[:i]{V0[:b]->1=>Z0[:i] Z0[:i]=>R0[:i]}",
        "FUNC Bad(V0[:i])=>R0[:i]{W1(V0[:i])=>Z1[:i]{1=>Z0[:i]} Z0[:i]=>R0[:i]}",
        "FUNC Bad()=>R0[:i]{1=>Z0[0:i] 0=>R0[:i]}",
    ],
)
def test_definite_assignment_rejects_potentially_uninitialized_reads(
    source: str,
):
    with pytest.raises(SemanticError, match="may be uninitialized"):
        validate(parse(source))


def test_assignment_before_conditional_remains_definite_afterward():
    program = parse(
        "FUNC Good(V0[:b])=>R0[:i]{1=>Z0[:i] V0[:b]->2=>Z0[:i] Z0[:i]=>R0[:i]}"
    )

    assert execute(program, [False])[1] == [1]
    assert execute(program, [True])[1] == [2]


def test_plan_call_complete_target_definitely_assigns_intermediate():
    source_file = parse_source("""
        FUNC One()=>R0[:i]{1=>R0[:i]}
        FUNC Main()=>R0[:i]{One()=>Z0[:i] Z0[:i]=>R0[:i]}
    """)

    assert execute(source_file, plan="Main")[1] == [1]


def test_call_targets_are_definitely_assigned_in_runtime_order():
    source_file = parse_source("""
        FUNC Pair() => (R0[:i], R1[:i]) {
            0 => R0[:i]
            7 => R1[:i]
        }
        FUNC Main(V0[:m*i]) => R0[:m*i] {
            Pair() => (Z0[:i], R0[Z0[:i]:i])
        }
    """)

    assert execute(source_file, [[1, 2]], plan="Main")[1] == [[7, 0]]


@pytest.mark.parametrize(
    "source",
    [
        ("FUNC Bad(V0[:m*i])=>R0[:i]{W1(1)=>Z0[0:i]{} V0[:m*i]=>Z0[:m*i] 0=>R0[:i]}"),
        (
            (
                "FUNC Bad(V0[:m*i])=>R0[:i]{V0[:m*i]=>Z0[:m*i] "
                "W1(1)=>Z0[Z1[:i]:i]{} 0=>R0[:i]}"
            )
        ),
    ],
)
def test_indexed_loop_targets_require_initialized_bases_and_indexes(source: str):
    with pytest.raises(SemanticError, match="may be uninitialized"):
        validate(parse(source))


def test_definite_assignment_ignores_unreachable_clauses_after_fin():
    program = parse("""
        FUNC Good() => R0[:i] {
            W {
                FIN
                #t -> Z0[:i] => R0[:i]
            }
            1 => R0[:i]
        }
    """)

    assert execute(program)[1] == [1]


def test_plan_call_unifies_distinct_caller_generics_used_for_one_parameter_type():
    source_file = parse_source("""
        FUNC First(V0[:X], V1[:X]) => R0[:X] {
            V0[:X] => R0[:X]
        }
        FUNC Main(V0[:X0], V1[:X1]) => R0[:X0] {
            First(V0[:X0], V1[:X1]) => R0[:X0]
        }
        """)

    with pytest.raises(ExecutionError, match="binds generic X1 as both b and i"):
        execute(source_file, [True, 1], plan="Main")


def test_float_parameter_does_not_force_a_numeric_caller_generic_to_float():
    source_file = parse_source("""
        FUNC AcceptFloat(V0[:f]) => () {}
        FUNC Main(V0[:X]) => R0[:X] {
            AcceptFloat(V0[:X]) => ()
            V0[:X] => R0[:X]
        }
        """)

    memory, outputs = execute(source_file, [1], plan="Main")

    assert outputs == [1]
    assert memory.values["V0"] == 1
    assert type(memory.values["V0"]) is int


def test_plan_calls_check_bit_vector_arguments_and_results():
    source_file = parse_source("""
        FUNC Byte(V0[:8.0]) => R0[:8.0] {
            V0[:8.0] => R0[:8.0]
        }
        FUNC Main() => R0[:8.0] {
            Byte(255) => R0[:8.0]
        }
        """)

    assert execute(source_file, plan="Main")[1] == [255]

    invalid_result = parse_source("""
        FUNC Byte(V0[:8.0]) => R0[:8.0] {
            V0[:8.0] => R0[:8.0]
        }
        FUNC Main() => R0[:i] {
            Byte(1) => R0[:i]
        }
        """)
    with pytest.raises(SemanticError, match="cannot store 8.0 in i"):
        validate(invalid_result)


def test_constructor_sizes_and_initializer_require_initialized_registers():
    for expression in ["ARRAY<m*i>(Z0[:i],0)", "ARRAY<m*i>(2,Z0[:i])"]:
        with pytest.raises(SemanticError, match="uninitialized"):
            validate(parse(f"FUNC Build()=>R0[:m*i]{{{expression}=>R0[:m*i]}}"))


@pytest.mark.parametrize(
    "source",
    [
        "FUNC Main()=>R0[:i]{DISPLAY(R0[:i])}",
        "FUNC Main()=>(){DISPLAY(Z0[:i])}",
        "FUNC Main()=>(){DISPLAY(V0[:i])}",
        "FUNC Main()=>(){W{DISPLAY(1)}}",
        "FUNC Main()=>(){#f->DISPLAY(1) DISPLAY(item)}",
    ],
)
def test_display_obeys_register_scope_and_guarded_body_rules(source):
    with pytest.raises(SemanticError):
        validate(parse(source))


def test_python_ast_cannot_bypass_reserved_plan_names():
    from dataclasses import replace

    program = replace(parse("FUNC Main()=>(){}"), name="LENGTH")
    with pytest.raises(SemanticError, match="reserved"):
        validate(program)


def test_python_ast_cannot_bypass_plan_name_capitalization():
    from dataclasses import replace

    program = replace(parse("FUNC Main()=>(){}"), name="main")
    with pytest.raises(
        SemanticError, match="plan names must start with a capital letter"
    ):
        validate(program)


def test_type_predicates_do_not_hide_uninitialized_reads():
    with pytest.raises(SemanticError, match="uninitialized"):
        validate(parse("FUNC Check()=>R0[:b]{IS_INTEGER(Z0[:i])=>R0[:b]}"))
