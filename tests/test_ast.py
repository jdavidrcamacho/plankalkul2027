from plankalkul import ast, parse, parse_source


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


def test_guarded_while_and_fin_have_explicit_ast_nodes():
    program = parse("FUNC Stop()=>R0[:i]{W {#t->FIN} 0=>R0[:i]}")
    assert isinstance(program.body, ast.Block)
    loop = program.body.statements[0]

    assert isinstance(loop, ast.While)
    assert isinstance(loop.body, ast.Block)
    clause = loop.body.statements[0]
    assert isinstance(clause, ast.If)
    assert isinstance(clause.body, ast.Fin)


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


def test_fixed_width_bit_vector_types_are_explicit_ast_annotations():
    program = parse("FUNC Byte(V0[:8.0],V1[:m*16.0])=>R0[:8.0]{V0[:8.0]=>R0[:8.0]}")

    assert program.inputs[0].accesses[0].type == ast.TypeRef((), "8.0")
    assert program.inputs[1].accesses[0].type == ast.TypeRef(("m",), "16.0")
