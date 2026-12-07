"""Named structural type and value-restriction conformance tests."""

from __future__ import annotations

from typing import Any

import pytest

from plankalkul import (
    ExecutionError,
    ModuleError,
    ModuleSource,
    SemanticError,
    execute,
    load_module,
    parse,
    parse_source,
    validate,
)
from plankalkul.runtime import Value


def test_aliases_cover_nested_structural_types_and_remain_structural():
    program = parse("""
        TYPE Positive = u WHERE value > 0
        TYPE Point = (Positive, Positive)
        TYPE Points = LIST<Point> WHERE N(value) > 0
        FUNC Copy(V0[:Points]) => R0[:LIST<(u, u)>] {
            V0[:Points] => R0[:LIST<(u, u)>]
        }
        """)

    assert execute(program, [[(2, 3), (4, 5)]])[1] == [[(2, 3), (4, 5)]]


@pytest.mark.parametrize(
    ("argument", "restriction"),
    [
        ([], "Points"),
        ([(0, 3)], "Positive"),
        ([(2, -1)], "expects a non-negative integer"),
    ],
)
def test_restrictions_and_unsigned_base_are_checked_at_runtime(
    argument: Any, restriction: str
):
    program = parse("""
        TYPE Positive = u WHERE value > 0
        TYPE Point = (Positive, Positive)
        TYPE Points = LIST<Point> WHERE N(value) > 0
        FUNC Copy(V0[:Points]) => R0[:Points] { V0[:Points] => R0[:Points] }
        """)

    with pytest.raises(ExecutionError, match=restriction):
        execute(program, [argument])


def test_indexed_assignment_rechecks_whole_value_restriction():
    program = parse("""
        TYPE OrderedPair = (i, i) WHERE value[0:i] < value[1:i]
        FUNC Break(V0[:OrderedPair]) => R0[:OrderedPair] {
            V0[:OrderedPair] => Z0[:OrderedPair]
            9 => Z0[0:i]
            Z0[:OrderedPair] => R0[:OrderedPair]
        }
        """)

    with pytest.raises(ExecutionError, match="restriction 'OrderedPair'"):
        execute(program, [(1, 2)])


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (
            "TYPE Bad = i WHERE value FUNC BadPlan()=>R0[:Bad]{1=>R0[:Bad]}",
            "restriction 'Bad' requires type b",
        ),
        (
            "TYPE Bad = i WHERE V0[:i]>0 FUNC BadPlan()=>R0[:Bad]{1=>R0[:Bad]}",
            "type restrictions may reference only",
        ),
        (
            "TYPE A = Missing FUNC Bad()=>R0[:A]{1=>R0[:A]}",
            "unknown type 'Missing'",
        ),
        (
            "TYPE A = B TYPE B = A FUNC Bad()=>R0[:A]{1=>R0[:A]}",
            "cyclic type definitions: A -> B -> A",
        ),
        (
            "TYPE X7 = i FUNC Bad()=>R0[:i]{1=>R0[:i]}",
            "must not use a generic X name",
        ),
    ],
)
def test_invalid_named_types_are_rejected(source: str, message: str):
    with pytest.raises(SemanticError, match=message):
        validate(parse(source))


def test_named_types_support_symbolic_arrays_and_generics():
    program = parse("""
        TYPE Row = n*X
        FUNC Copy(V0[:m*Row]) => R0[:m*n*X] {
            V0[:m*Row] => R0[:m*n*X]
        }
        """)

    assert execute(program, [[[1, 2], [3, 4]]])[1] == [[[1, 2], [3, 4]]]


def test_aliases_support_finite_sets_and_predicate_local_bindings():
    program = parse("""
        TYPE Choices = SET<(i, b)>
        TYPE AllPositive = LIST<i> WHERE FORALL(item IN value: item > 0)
        FUNC Copy(V0[:Choices], V1[:AllPositive]) =>
            (R0[:Choices], R1[:AllPositive]) {
          V0[:Choices] => R0[:Choices]
          V1[:AllPositive] => R1[:AllPositive]
        }
        """)

    choices: set[Any] = {(1, True), (2, False)}
    assert execute(program, [choices, [1, 2]])[1] == [choices, [1, 2]]
    with pytest.raises(ExecutionError, match="restriction 'AllPositive'"):
        execute(program, [choices, [1, 0]])


def test_types_are_imported_selectively_under_required_local_names():
    root = """
        IMPORT TYPE 'library' { Positive => Count }
        FUNC Main(V0[:Count]) => R0[:Count] { V0[:Count] => R0[:Count] }
        """
    library = """
        TYPE Positive = u WHERE value > 0
        FUNC Library()=>R0[:i]{0=>R0[:i]}
        """

    def resolver(importer: str, specifier: str) -> ModuleSource:
        assert specifier == "library.plkk"
        return ModuleSource("library.plkk", library)

    linked = load_module(root, identity="root.plkk", resolver=resolver)
    assert execute(linked, [2], plan="Main")[1] == [2]
    with pytest.raises(ExecutionError, match="restriction 'Positive'"):
        execute(linked, [0], plan="Main")


def test_plan_imports_do_not_implicitly_import_types():
    root = """
        IMPORT 'library' { Library => UseLibrary }
        FUNC Main(V0[:Positive]) => R0[:Positive] { V0[:Positive] => R0[:Positive] }
        """
    library = "TYPE Positive = u FUNC Library()=>R0[:i]{0=>R0[:i]}"

    def resolver(importer: str, specifier: str) -> ModuleSource:
        return ModuleSource("library.plkk", library)

    with pytest.raises(ModuleError, match="unknown type 'Positive'"):
        load_module(root, identity="root.plkk", resolver=resolver)


def test_type_import_rejects_unknown_exports():
    root = "IMPORT TYPE 'library' { Missing => Local } FUNC Main()=>R0[:i]{0=>R0[:i]}"
    library = "FUNC Library()=>R0[:i]{0=>R0[:i]}"

    def resolver(importer: str, specifier: str) -> ModuleSource:
        return ModuleSource("library.plkk", library)

    with pytest.raises(ModuleError, match="imports unknown type 'Missing'"):
        load_module(root, identity="root.plkk", resolver=resolver)


def test_constructor_can_flow_through_calls_and_aliases():
    program = parse_source(
        """TYPE Vector=m*i
        FUNC Build(V0[:i])=>R0[:Vector]{ARRAY<Vector>(V0[:i],2)=>R0[:Vector]}
        FUNC Main(V0[:i])=>R0[:n*i]{Build(V0[:i])=>R0[:n*i]}
    """,
    )
    assert execute(program, [3], plan="Main")[1] == [[2, 2, 2]]


@pytest.mark.parametrize("values", [[1, 2], []])
def test_array_element_alias_applies_to_each_element(values):
    program = parse("""TYPE Positive=u WHERE value>0
        FUNC Copy(V0[:m*Positive])=>R0[:m*Positive]{V0[:m*Positive]=>R0[:m*Positive]}
    """)
    assert execute(program, [values])[1] == [values]
    with pytest.raises(ExecutionError, match="Positive"):
        execute(program, [[1, 0]])


def test_nested_array_and_whole_row_restrictions_keep_distinct_scopes():
    program = parse("""TYPE Positive=u WHERE value>0
        TYPE Row=n*Positive WHERE N(value)>0
        FUNC Copy(V0[:m*Row])=>R0[:m*Row]{V0[:m*Row]=>R0[:m*Row]}
    """)
    assert execute(program, [[[1, 2], [3, 4]]])[1] == [[[1, 2], [3, 4]]]
    invalid: list[tuple[Value, str]] = [([[]], "Row"), ([[1, 0]], "Positive")]
    for values, name in invalid:
        with pytest.raises(ExecutionError, match=name):
            execute(program, [values])


def test_display_resolves_named_types_inside_its_expression():
    program = parse("""TYPE Positive=u WHERE value>0
        FUNC Main()=>(){DISPLAY(LIST<Positive>(1,2))}
    """)
    lines: list[str] = []
    execute(program, output=lines.append)
    assert lines == ["[1, 2]"]


def test_python_imported_type_mapping_cannot_bypass_reserved_names():
    from plankalkul import ast
    from plankalkul.named_types import resolve_source_types

    with pytest.raises(SemanticError, match="reserved"):
        resolve_source_types(
            parse_source("FUNC Main()=>(){}"), {"LENGTH": ast.TypeRef((), "i")}
        )
