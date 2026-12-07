from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

from plankalkul import ParseError, SemanticError, ast, parse, parse_source
from plankalkul.keywords import RESERVED_WORDS
from plankalkul.lexer import tokenize

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
TUTORIAL_DIRECTORIES = ("basics", "control-flow", "data-structures", "text")
TUTORIAL_EXAMPLES = sorted(
    path
    for directory in TUTORIAL_DIRECTORIES
    for path in (EXAMPLES / directory).glob("*.plkk")
)


@pytest.mark.parametrize(
    "path",
    TUTORIAL_EXAMPLES,
    ids=lambda path: path.stem,
)
def test_parses_example_programs(path: Path):
    source = parse_source(path.read_text(encoding="utf-8"))
    assert all(isinstance(plan.body, ast.Block) for plan in source.plans)
    assert any(plan.kind == "MAIN" for plan in source.plans)


def test_source_file_contains_named_and_historically_numbered_plans():
    source_file = parse_source("""
        FUNC Identity(V0[:i]) => R0[:i] { V0[:i] => R0[:i] }
        FUNC P1.1(V0[:i]) => R0[:i] { V0[:i] + 1 => R0[:i] }
        """)

    assert isinstance(source_file, ast.SourceFile)
    assert [plan.name for plan in source_file.plans] == ["Identity", "P1.1"]
    assert (
        parse(
            """
        FUNC Identity(V0[:i]) => R0[:i] { V0[:i] => R0[:i] }
        FUNC P1.1(V0[:i]) => R0[:i] { V0[:i] + 1 => R0[:i] }
        """,
            plan="P1.1",
        )
        == source_file.plans[1]
    )


def test_constant_declaration_requires_parentheses_and_reference_stays_bare():
    source = parse_source(
        "CONS Pi()=>R0[:f]{3.14=>R0[:f]} " "MAIN RoundPi()=>R0[:f]{Pi-0.14=>R0[:f]}"
    )
    main = source.plans[1]
    assert isinstance(main.body, ast.Block)
    assignment = main.body.statements[0]
    assert isinstance(assignment, ast.Assignment)
    assert isinstance(assignment.value, ast.Binary)
    assert isinstance(assignment.value.left, ast.ConstantReference)
    assert assignment.value.left.name == "Pi"

    with pytest.raises(ParseError, match="empty parameter list"):
        parse_source("CONS Pi=>R0[:f]{3.14=>R0[:f]}")
    with pytest.raises(ParseError, match="empty parameter list"):
        parse_source("CONS Pi(V0[:f])=>R0[:f]{V0[:f]=>R0[:f]}")


def test_plan_call_and_multiple_result_targets_have_explicit_ast_node():
    source_file = parse_source("""
        FUNC Pair(V0[:i]) => (R0[:i], R1[:i]) {}
        FUNC Main(V0[:i]) => (R0[:i], R1[:i]) {
            Pair(V0[:i] + 1) => (R0[:i], R1[:i])
        }
        """)
    main = source_file.plans[1]
    assert isinstance(main.body, ast.Block)
    call = main.body.statements[0]

    assert isinstance(call, ast.Call)
    assert call.plan == "Pair"
    assert len(call.arguments) == 1
    assert len(call.targets) == 2


def test_multi_plan_source_requires_explicit_selection():
    source = "FUNC First()=>R0[:i]{1=>R0[:i]} FUNC Second()=>R0[:i]{2=>R0[:i]}"

    with pytest.raises(SemanticError, match="multiple plans \\(First, Second\\)"):
        parse(source)
    with pytest.raises(
        SemanticError,
        match="plan 'Missing' was not found; available plans: First, Second",
    ):
        parse(source, plan="Missing")


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("", "expected a plan"),
        (
            "FUNC Same()=>R0[:i]{} FUNC Same()=>R0[:i]{}",
            "duplicate plan name 'Same'",
        ),
        (
            "FUNC P1.1()=>R0[:i]{} FUNC P1.1()=>R0[:i]{}",
            "duplicate plan name 'P1.1'",
        ),
    ],
)
def test_rejects_invalid_source_file_plan_collections(source: str, message: str):
    with pytest.raises(ParseError, match=message):
        parse_source(source)


def test_operator_precedence_and_boolean_literals():
    program = parse("FUNC Precedence()=>R0[:b]{#t=>R0[:b] !(1+2*3=7)=>R0[:b]}")
    assert isinstance(program.body, ast.Block)
    boolean_assignment, assignment = program.body.statements

    assert isinstance(boolean_assignment, ast.Assignment)
    assert isinstance(boolean_assignment.value, ast.Boolean)
    assert boolean_assignment.value.value is True
    assert isinstance(assignment, ast.Assignment)
    assert isinstance(assignment.value, ast.Unary)
    assert assignment.value.operator == "!"


def test_logical_operator_precedence_and_length_expression():
    program = parse("FUNC Logic(V0[:m*i])=>R0[:b]{N(V0[:m*i])>=1|#f&#t=>R0[:b]}")
    assert isinstance(program.body, ast.Block)
    assignment = program.body.statements[0]

    assert isinstance(assignment, ast.Assignment)
    assert isinstance(assignment.value, ast.Binary)
    assert assignment.value.operator == "|"
    assert isinstance(assignment.value.left, ast.Binary)
    assert assignment.value.left.operator == ">="
    assert isinstance(assignment.value.left.left, ast.Length)
    assert isinstance(assignment.value.right, ast.Binary)
    assert assignment.value.right.operator == "&"


def test_guarded_while_and_fin_have_explicit_ast_nodes():
    program = parse("FUNC Stop()=>R0[:i]{W {#t->FIN} 0=>R0[:i]}")
    assert isinstance(program.body, ast.Block)
    loop = program.body.statements[0]

    assert isinstance(loop, ast.While)
    assert isinstance(loop.body, ast.Block)
    clause = loop.body.statements[0]
    assert isinstance(clause, ast.If)
    assert isinstance(clause.body, ast.Fin)


def test_structured_iteration_forms_have_explicit_operators_and_arguments():
    program = parse("""
        FUNC Loops() => R0[:i] {
          W0(2) {}
          W1(3) => i {}
          W2(3) => j {}
          W3(-2, 2) => k {}
          W4(2, -2) => n {}
          W5(-2, 2) => p {}
          0 => R0[:i]
        }
        """)
    assert isinstance(program.body, ast.Block)
    loops = program.body.statements[:6]

    assert [loop.operator for loop in loops if isinstance(loop, ast.For)] == [
        "W0",
        "W1",
        "W2",
        "W3",
        "W4",
        "W5",
    ]
    assert isinstance(loops[0], ast.For) and loops[0].variable is None
    assert all(
        isinstance(loop, ast.For) and loop.variable is not None for loop in loops[1:]
    )
    assert [len(loop.arguments) for loop in loops if isinstance(loop, ast.For)] == [
        1,
        1,
        1,
        2,
        2,
        2,
    ]


def test_collection_literals_operations_and_predicates_have_explicit_ast_nodes():
    program = parse("""
        FUNC Collections(V0[:LIST<i>]) => (R0[:b], R1[:LIST<i>]) {
          2 IN V0[:LIST<i>] => R0[:b]
          SELECT_ALL(item IN V0[:LIST<i>]: item > 1) => R1[:LIST<i>]
          CONCAT(LIST<i>(1), LIST<i>(2)) => Z0[:LIST<i>]
        }
        """)
    assert isinstance(program.inputs[0].accesses[0].type.item, ast.TypeRef)
    assert program.inputs[0].accesses[0].type.collection == "list"
    assert isinstance(program.body, ast.Block)
    membership, selection, assignment = program.body.statements

    assert isinstance(membership, ast.Assignment)
    assert isinstance(membership.value, ast.Binary)
    assert membership.value.operator == "in"
    assert isinstance(selection, ast.Assignment)
    assert isinstance(selection.value, ast.PredicateExpression)
    assert selection.value.operator == "select_all"
    assert selection.value.variable.name == "item"
    assert isinstance(assignment, ast.Assignment)
    assert isinstance(assignment.value, ast.CollectionOperation)
    assert assignment.value.operator == "concat"
    assert all(
        isinstance(argument, ast.CollectionLiteral)
        for argument in assignment.value.arguments
    )


def test_lexer_recognizes_new_comparison_and_logical_operators():
    tokens = tokenize("<= >= != & |")

    assert [(token.kind, token.value) for token in tokens] == [
        ("<=", "<="),
        (">=", ">="),
        ("!=", "!="),
        ("&", "&"),
        ("|", "|"),
        ("EOF", ""),
    ]


def test_lexer_recognizes_historical_dotted_plan_identifiers():
    tokens = tokenize("P1 P1.1 P12.3.4 Named")

    assert [(token.kind, token.value) for token in tokens] == [
        ("IDENTIFIER", "P1"),
        ("IDENTIFIER", "P1.1"),
        ("IDENTIFIER", "P12.3.4"),
        ("IDENTIFIER", "Named"),
        ("EOF", ""),
    ]


def test_fixed_width_bit_vector_types_are_explicit_ast_annotations():
    program = parse("FUNC Byte(V0[:8.0],V1[:m*16.0])=>R0[:8.0]{V0[:8.0]=>R0[:8.0]}")

    assert program.inputs[0].accesses[0].type == ast.TypeRef((), "8.0")
    assert program.inputs[1].accesses[0].type == ast.TypeRef(("m",), "16.0")


@pytest.mark.parametrize("annotation", ["0.0", "00.0", "8.1", "8e1"])
def test_rejects_noncanonical_bit_vector_types(annotation: str):
    with pytest.raises(
        ParseError,
        match="bit-vector types use a positive canonical width such as 8.0",
    ):
        parse(f"FUNC Bad(V0[:{annotation}])=>R0[:i]{{0=>R0[:i]}}")


@pytest.mark.parametrize(
    ("literal", "expected"),
    [
        ("0.0", 0.0),
        ("12.5", 12.5),
        ("1e3", 1000.0),
        ("2.5e-4", 0.00025),
        ("6E+2", 600.0),
        ("9007199254740993.0", 9007199254740992.0),
        ("9007199254740995.0", 9007199254740996.0),
        ("5e-324", math.ulp(0.0)),
        ("1e-400", 0.0),
        ("1.7976931348623157e308", sys.float_info.max),
    ],
)
def test_floating_point_literals(literal: str, expected: float):
    program = parse(f"FUNC Literal()=>R0[:f]{{{literal}=>R0[:f]}}")
    assert isinstance(program.body, ast.Block)
    assignment = program.body.statements[0]

    assert isinstance(assignment, ast.Assignment)
    assert isinstance(assignment.value, ast.Number)
    assert assignment.value.value == expected
    assert isinstance(assignment.value.value, float)


def test_negative_floating_point_literal_uses_unary_negation():
    program = parse("FUNC Negative()=>R0[:f]{-3.25=>R0[:f]}")
    assert isinstance(program.body, ast.Block)
    assignment = program.body.statements[0]

    assert isinstance(assignment, ast.Assignment)
    assert isinstance(assignment.value, ast.Unary)
    assert isinstance(assignment.value.operand, ast.Number)
    assert assignment.value.operand.value == 3.25


def test_lexer_distinguishes_integer_and_floating_point_tokens():
    tokens = tokenize("1 2.0 3e4 5.0E-2")

    assert [(token.kind, token.value) for token in tokens] == [
        ("NUMBER", "1"),
        ("FLOAT", "2.0"),
        ("FLOAT", "3e4"),
        ("FLOAT", "5.0E-2"),
        ("EOF", ""),
    ]


def test_empty_input_output_lists_and_comments():
    program = parse("""
        FUNC Empty() => () {
          // A block may be empty.
        }
        """)

    assert program.inputs == ()
    assert program.outputs == ()


def test_nested_array_accesses():
    program = parse("FUNC Nested(V0[:m*n*X])=>R0[:X]{V0[1:n*X][2:X]=>R0[:X]}")
    assert isinstance(program.body, ast.Block)
    assignment = program.body.statements[0]

    assert isinstance(assignment, ast.Assignment)
    assert isinstance(assignment.value, ast.Variable)
    assert len(assignment.value.accesses) == 2


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("FUNC Bad(V0[:i])=>R0[:i]{1 R0[:i]}", "expected '->' or '=>'"),
        ("FUNC Bad(V[:i])=>R0[:i]{}", "register variables must be named"),
        ("FUNC Bad(V0[:wat])=>R0[:i]{}", "unknown type"),
        ("FUNC Bad(V0[:i])=>R0[:i]{} trailing", "declarations must begin"),
        ("FUNC Bad()=>R0[:i]{W #t->FIN}", "W requires a guarded block"),
        ("FUNC Bad(V0[:i])=>R0[:i]{1<2<3->R0[:i]}", "cannot be chained"),
        ("FUNC Bad()=>R0[:i]{1<=2!=3->0=>R0[:i]}", "cannot be chained"),
        (
            "FUNC Bad()=>R0[:f]{1.=>R0[:f]}",
            "floating-point literal requires digits after the decimal point",
        ),
        ("FUNC Bad()=>R0[:f]{.5=>R0[:f]}", "unexpected character '.'"),
        (
            "FUNC Bad()=>R0[:f]{1e=>R0[:f]}",
            "floating-point literal requires digits in the exponent",
        ),
        (
            "FUNC Bad()=>R0[:f]{1e+=>R0[:f]}",
            "floating-point literal requires digits in the exponent",
        ),
        (
            "FUNC Bad()=>R0[:f]{1e9999=>R0[:f]}",
            "floating-point literal is out of range",
        ),
        ("FUNC Bad()=>R0[:i]{١=>R0[:i]}", "unexpected character"),
        ("FUNC Bad()=>(){", "expected '}' to close block"),
        ("FUNC Bad()=>R0[:i]{=>R0[:i]}", "expected a value"),
        ("FUNC Bad()=>R0[:i]{FIRST()=>R0[:i]}", "requires 1 argument"),
        (
            "FUNC Bad()=>R0[:b]{EXISTS(Item IN LIST<i>():#t)=>R0[:b]}",
            "binding must be an unannotated lowercase name",
        ),
        (
            "FUNC Bad()=>R0[:b]{EXISTS(item LIST<i>():#t)=>R0[:b]}",
            "requires 'IN' after its binding",
        ),
        ("FUNC Bad()=>R0[:i]{V0=>R0[:i]}", "require an access/type annotation"),
        (
            "FUNC Bad()=>R0[:i]{Foo=>R0[:i]}",
            "dimension variables must contain lowercase letters only",
        ),
    ],
)
def test_reports_invalid_syntax_with_location(source: str, message: str):
    with pytest.raises(ParseError, match=message) as caught:
        parse(source)

    assert caught.value.line >= 1
    assert caught.value.column >= 1


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("'first line\nsecond line'", "unterminated string literal"),
        ("'unfinished\\", "unterminated escape sequence"),
    ],
)
def test_reports_unterminated_text_lexemes(source: str, message: str):
    with pytest.raises(ParseError, match=message):
        tokenize(source)


@pytest.mark.parametrize(
    ("literal", "expected"),
    [
        (r"'\n'", "\n"),
        (r"'\u00E9'", "é"),
        (r"'\U00010348'", "𐍈"),
        ("'quote: \" slash: \\\\'", 'quote: " slash: \\'),
        ("''", ""),
    ],
)
def test_parses_character_and_string_escapes(literal: str, expected: str):
    type_name = "c" if literal.startswith("'") else "s"
    program = parse(f"FUNC Literal()=>R0[:{type_name}]{{{literal}=>R0[:{type_name}]}}")
    assert isinstance(program.body, ast.Block)
    assignment = program.body.statements[0]
    assert isinstance(assignment, ast.Assignment)
    assert isinstance(assignment.value, (ast.Character, ast.String))
    assert assignment.value.value == expected


@pytest.mark.parametrize(
    ("literal", "message"),
    [
        (r"'\q'", "unknown escape sequence"),
        (r"'\u123'", "requires exactly 4 hexadecimal digits"),
        (r"'\uD800'", "not a Unicode scalar value"),
        (r"'\U00110000'", "not a Unicode scalar value"),
        (r"'\U0001F600'", "emoji are not supported"),
        ("'raw 😀'", "emoji are not supported"),
        ("'flag 🇵🇹'", "emoji are not supported"),
        ("'keycap 1️⃣'", "emoji are not supported"),
        ("'unterminated", "unterminated string literal"),
        ("'raw\ttab'", "control characters in text literals must be escaped"),
        ("'\ud800'", "cannot contain Unicode surrogate code points"),
    ],
)
def test_rejects_invalid_text_literals(literal: str, message: str):
    with pytest.raises(ParseError, match=message):
        parse(f"FUNC Bad()=>R0[:s]{{{literal}=>R0[:s]}}")


@pytest.mark.parametrize("arguments", ["", "3", "3,"])
def test_array_constructor_requires_sizes_and_initializer(arguments):
    with pytest.raises(ParseError):
        parse(f"FUNC Build()=>R0[:m*i]{{ARRAY<m*i>({arguments})=>R0[:m*i]}}")


def test_parses_display_in_a_conditional_and_loop():
    program = parse("FUNC Main()=>(){W0(2){#t->DISPLAY('hello')}}")
    assert isinstance(program.body, ast.Block)
    loop = program.body.statements[0]
    assert isinstance(loop, ast.For)
    assert isinstance(loop.body, ast.Block)
    conditional = loop.body.statements[0]
    assert isinstance(conditional, ast.If)
    assert isinstance(conditional.body, ast.Display)
    assert conditional.body.value == ast.String("hello")


@pytest.mark.parametrize(
    "statement",
    [
        "DISPLAY()",
        "DISPLAY(1,2)",
        'display -> "hello"',
        "DISPLAY(1)=>Z0[:i]",
        "1+DISPLAY(2)=>Z0[:i]",
    ],
)
def test_display_requires_exactly_one_expression_and_has_no_return_value(statement):
    with pytest.raises(ParseError):
        parse(f"FUNC Main()=>(){{{statement}}}")


@pytest.mark.parametrize(
    "source",
    [
        "FUNC DISPLAY()=>(){}",
        "IMPORT 'library' { Echo=>DISPLAY } FUNC Main()=>(){}",
    ],
)
def test_display_is_reserved_for_the_output_statement(source):
    with pytest.raises(ParseError, match="DISPLAY is reserved"):
        parse_source(source)


@pytest.mark.parametrize("name", sorted(RESERVED_WORDS))
@pytest.mark.parametrize(
    "template",
    [
        "{name}()=>(){{}}",
        "TYPE {name}=i FUNC Main()=>(){{}}",
        "IMPORT 'library' {{ {name}=>Local }} FUNC Main()=>(){{}}",
        "IMPORT 'library' {{ Export=>{name} }} FUNC Main()=>(){{}}",
        "IMPORT TYPE 'library' {{ {name}=>Local }} FUNC Main()=>(){{}}",
        "IMPORT TYPE 'library' {{ Export=>{name} }} FUNC Main()=>(){{}}",
        "FUNC Main()=>(){{W1(1)=>{name}{{}}}}",
    ],
)
def test_reserved_words_cannot_be_declared_or_imported(name, template):
    with pytest.raises(ParseError):
        parse_source(template.format(name=name))


@pytest.mark.parametrize("kind", ["CONS", "FUNC", "PLAN", "MAIN"])
def test_plan_names_must_start_with_a_capital_letter(kind):
    with pytest.raises(ParseError, match="plan names must start with a capital letter"):
        parse_source(f"{kind} lower()=>R0[:f]{{1=>R0[:f]}}")


@pytest.mark.parametrize(
    "alias", ["calculateFactorial", "CalculateFactorial", "calculatecfactorial"]
)
def test_imported_plan_local_names_may_start_with_any_letter(alias):
    source = parse_source(f"IMPORT 'math' {{ Factorial=>{alias} }} MAIN Run()=>(){{}}")

    assert source.imports[0].names[0].alias == alias


@pytest.mark.parametrize(
    "expression",
    [
        "length(LIST<i>(1))",
        "first(LIST<i>(1))",
        "last(LIST<i>(1))",
        "minimum(LIST<i>(1))",
        "maximum(LIST<i>(1))",
        "insert(LIST<i>(1),0,2)",
        "concat(LIST<i>(1),LIST<i>(2))",
        "display(1)",
    ],
)
def test_lowercase_spellings_do_not_invoke_builtins(expression):
    with pytest.raises(ParseError):
        parse(f"FUNC Main()=>(){{DISPLAY({expression})}}")


def test_keyword_case_does_not_change_strings_comments_or_user_names():
    program = parse("""// display and length are unchanged text.
        FUNC Length()=>R0[:s]{'display length import'=>R0[:s]}
    """)
    assert program.name == "Length"
    assert isinstance(program.body, ast.Block)
    statement = program.body.statements[0]
    assert isinstance(statement, ast.Assignment)
    assert statement.value == ast.String("display length import")


@pytest.mark.parametrize("literal", ['"hello"', '""', '"a"'])
def test_double_quoted_source_literals_are_rejected(literal):
    with pytest.raises(ParseError, match="single quotes"):
        parse(f"FUNC Bad()=>R0[:s]{{{literal}=>R0[:s]}}")


@pytest.mark.parametrize(
    "literal,value",
    [("''", ""), ("'a'", "a"), ("'hello'", "hello"), (r"'can\'t'", "can't")],
)
def test_single_quoted_literals_are_strings(literal, value):
    program = parse(f"FUNC Text()=>R0[:s]{{{literal}=>R0[:s]}}")
    assert isinstance(program.body, ast.Block)
    statement = program.body.statements[0]
    assert isinstance(statement, ast.Assignment)
    assert statement.value == ast.String(value)


@pytest.mark.parametrize("name", ["IS_STRING", "IS_BOOL", "IS_FLOAT", "IS_INTEGER"])
@pytest.mark.parametrize("arguments", ["", "1,2"])
def test_type_predicates_require_exactly_one_argument(name, arguments):
    with pytest.raises(ParseError, match="requires 1 argument"):
        parse(f"FUNC Check()=>R0[:b]{{{name}({arguments})=>R0[:b]}}")


def test_unicode_operators_keep_ascii_semantics_and_original_locations():
    source = (
        "MAIN Run()=>(R0[:b],R1[:f]){¬#f ∧ (2 ≤ 3) ∨ #f ⇒ R0[:b] −6 ÷ 2 × 3 ⇒ R1[:f]}"
    )
    ascii_source = (
        "MAIN Run()=>(R0[:b],R1[:f]){"
        "!#f & (2 <= 3) | #f => R0[:b] -6 / 2 * 3 => R1[:f]}"
    )
    assert parse_source(source) == parse_source(ascii_source)
    assert tokenize("1 ≤ 2")[2].column == 5
    assert tokenize("3 ∈ LIST<i>(3)")[1].value == "IN"
    assert tokenize("'⇒ ≤' // ≥")[0].value == "⇒ ≤"
