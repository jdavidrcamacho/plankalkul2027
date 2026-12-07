from __future__ import annotations

import json
import math
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any, cast

import pytest

from plankalkul import (
    ExecutionError,
    ModuleError,
    ModuleResolver,
    ModuleSource,
    ParseError,
    SemanticError,
    ast,
    execute,
    load,
    load_module,
    load_package,
    parse,
    parse_source,
    validate,
)


@lru_cache(maxsize=None)
def standard_module(module):
    """Load immutable bundled sources once; each execution still validates them."""
    return load_package("plankalkul", f"resources/stdlib/{module}")


def mapping_resolver(sources: dict[str, tuple[str, str]]):
    """Return a resolver backed by normalized-specifier test data."""

    def resolve(importer: str, specifier: str) -> ModuleSource:
        identity, source = sources[specifier]
        return ModuleSource(identity, source)

    return resolve


def test_parser_retains_top_level_selective_imports_without_loading():
    source_file = parse_source("""
        IMPORT 'math/factorial' { Factorial => LocalFactorial; Helper => LocalHelper }
        FUNC Main() => () {}
        """)

    assert source_file.imports == (
        ast.Import(
            "math/factorial",
            (
                ast.ImportName("Factorial", "LocalFactorial"),
                ast.ImportName("Helper", "LocalHelper"),
            ),
            2,
            9,
        ),
    )
    with pytest.raises(SemanticError, match="imports require load"):
        parse(
            (
                "IMPORT 'library' { Helper => LocalHelper } FUNC "
                "Main()=>(){LocalHelper()=>()}"
            )
        )
    with pytest.raises(SemanticError, match="unresolved imports require load"):
        validate(source_file)


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("IMPORT 'a' FUNC Main()=>(){}", "requires a selective plan list"),
        ("IMPORT 'a' {} FUNC Main()=>(){}", "select at least one plan"),
        (
            "IMPORT 'a' { P } FUNC Main()=>(){}",
            "imported plan 'P' requires a local name",
        ),
        (
            "IMPORT 'a' { P => Q; R => Q } FUNC Main()=>(){}",
            "duplicate imported name 'Q'",
        ),
        (
            "FUNC Main()=>(){} IMPORT 'a' { P => Q }",
            "imports must appear before every plan",
        ),
    ],
)
def test_parser_rejects_invalid_import_declarations(source: str, message: str):
    with pytest.raises(ParseError, match=message):
        parse_source(source)


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("IMPORT 'a' { P => UseP }", "expected a plan after imports"),
        ("IMPORT '' { P => UseP } FUNC Main()=>(){}", "import path cannot be empty"),
        (
            "IMPORT 'a' { P => UseP; } FUNC Main()=>(){}",
            "expected an imported plan name after ';'",
        ),
    ],
)
def test_parser_reports_import_boundary_errors(source: str, message: str):
    with pytest.raises(ParseError, match=message):
        parse_source(source)


def test_virtual_modules_support_aliases_generic_shapes_and_multiple_results():
    root = """
        IMPORT 'library' { CopyAndCount => Inspect }
        FUNC Main(V0[:m*X]) => (R0[:m*X], R1[:u]) {
            Inspect(V0[:m*X]) => (R0[:m*X], R1[:u])
        }
        """
    library = """
        FUNC CopyAndCount(V0[:n*X]) => (R0[:n*X], R1[:u]) {
            V0[:n*X] => R0[:n*X]
            N(V0[:n*X]) => R1[:u]
        }
        """
    linked = load_module(
        root,
        identity="root.plkk",
        resolver=mapping_resolver({"library.plkk": ("library.plkk", library)}),
    )
    argument: Any = [1, 2, 3]

    _, outputs = execute(linked, [argument], plan="Main")

    assert outputs == [[1, 2, 3], 3]
    assert outputs[0] is not argument
    assert linked.entry_plans == ("Main",)
    imported_name = next(plan.name for plan in linked.plans if plan.name != "Main")
    with pytest.raises(ExecutionError, match="entry plan"):
        execute(linked, [argument], plan=imported_name)


def test_nested_diamond_imports_link_each_canonical_module_once():
    root = """
        IMPORT 'left' { Left => UseLeft }
        IMPORT 'right' { Right => UseRight }
        FUNC Main(V0[:i]) => (R0[:i], R1[:i]) {
            UseLeft(V0[:i]) => R0[:i]
            UseRight(V0[:i]) => R1[:i]
        }
        """
    left = """
        IMPORT 'shared' { Increment => AddOne }
        FUNC Left(V0[:i]) => R0[:i] { AddOne(V0[:i]) => R0[:i] }
        """
    right = """
        IMPORT 'shared' { Increment => AddOne }
        FUNC Right(V0[:i]) => R0[:i] { AddOne(V0[:i]) => R0[:i] }
        """
    shared = "FUNC Increment(V0[:i])=>R0[:i]{V0[:i]+1=>R0[:i]}"
    resolver = mapping_resolver(
        {
            "left.plkk": ("left.plkk", left),
            "right.plkk": ("right.plkk", right),
            "shared.plkk": ("shared.plkk", shared),
        }
    )

    linked = load_module(root, identity="root.plkk", resolver=resolver)

    assert execute(linked, [4], plan="Main")[1] == [5, 5]
    assert sum(plan.name.endswith("::Increment") for plan in linked.plans) == 1


@pytest.mark.parametrize(
    ("root", "sources", "message"),
    [
        (
            "IMPORT 'lib' { Missing => UseMissing } FUNC Main()=>(){}",
            {"lib.plkk": ("lib.plkk", "FUNC Present()=>(){}")},
            "imports unknown plan 'Missing'",
        ),
        (
            "IMPORT 'lib' { Helper => Main } FUNC Main()=>(){}",
            {"lib.plkk": ("lib.plkk", "FUNC Helper()=>(){}")},
            "name collision for 'Main'",
        ),
        (
            "IMPORT 'one' { A => Same } IMPORT 'two' { B => Same } FUNC Main()=>(){}",
            {
                "one.plkk": ("one.plkk", "FUNC A()=>(){}"),
                "two.plkk": ("two.plkk", "FUNC B()=>(){}"),
            },
            "name collision for 'Same'",
        ),
        (
            "FUNC Main()=>(){Unknown()=>()}",
            {},
            "calls unknown local or imported plan 'Unknown'",
        ),
    ],
)
def test_linker_rejects_visibility_and_name_errors(root, sources, message):
    with pytest.raises(ModuleError, match=message):
        load_module(root, identity="root.plkk", resolver=mapping_resolver(sources))


def test_virtual_loader_reports_complete_import_cycles():
    root = "IMPORT 'a' { A => UseA } FUNC Main()=>(){UseA()=>()}"
    a = "IMPORT 'b' { B => UseB } FUNC A()=>(){UseB()=>()}"
    b = "IMPORT 'root' { Main => UseMain } FUNC B()=>(){UseMain()=>()}"
    resolver = mapping_resolver(
        {
            "a.plkk": ("a.plkk", a),
            "b.plkk": ("b.plkk", b),
            "root.plkk": ("root.plkk", root),
        }
    )

    with pytest.raises(
        ModuleError,
        match=r"root\.plkk -> a\.plkk -> b\.plkk -> root\.plkk",
    ):
        load_module(root, identity="root.plkk", resolver=resolver)


def test_load_module_requires_an_explicit_resolver_for_imports():
    with pytest.raises(ModuleError, match="no module resolver was provided"):
        load_module("IMPORT 'a' { A => UseA } FUNC Main()=>(){UseA()=>()}")


def test_virtual_loader_wraps_imported_parse_errors():
    resolver = mapping_resolver({"bad.plkk": ("bad.plkk", "not a plan")})

    with pytest.raises(
        ModuleError, match=r"module 'bad\.plkk'.*declarations must begin"
    ):
        load_module(
            "IMPORT 'bad' { Bad => UseBad } FUNC Main()=>(){}", resolver=resolver
        )


def test_virtual_loader_rejects_invalid_resolver_results():
    def wrong_type(importer: str, specifier: str) -> object:
        return object()

    with pytest.raises(ModuleError, match="did not return ModuleSource"):
        load_module(
            "IMPORT 'bad' { Bad => UseBad } FUNC Main()=>(){}",
            resolver=cast(ModuleResolver, wrong_type),
        )


def test_virtual_loader_wraps_resolver_exceptions():
    def broken(importer: str, specifier: str) -> ModuleSource:
        raise RuntimeError("resolver failed")

    with pytest.raises(ModuleError, match="cannot import 'bad'.*resolver failed"):
        load_module("IMPORT 'bad' { Bad => UseBad } FUNC Main()=>(){}", resolver=broken)


def test_virtual_loader_rejects_empty_canonical_identity():
    resolver = mapping_resolver({"bad.plkk": ("", "FUNC Bad()=>(){}")})

    with pytest.raises(ModuleError, match="empty canonical identity"):
        load_module(
            "IMPORT 'bad' { Bad => UseBad } FUNC Main()=>(){}", resolver=resolver
        )


def test_filesystem_loader_resolves_extensionless_relative_imports(tmp_path: Path):
    project = tmp_path / "project"
    app = project / "app"
    library = project / "library"
    app.mkdir(parents=True)
    library.mkdir()
    (library / "factorial.plkk").write_text(
        (
            "FUNC Factorial(V0[:i])=>R0[:i]{1=>Z0[:i] "
            "W1(V0[:i])=>n{Z0[:i]*(n+1)=>Z0[:i]} Z0[:i]=>R0[:i]}"
        ),
        encoding="utf-8",
    )
    root = app / "main.plkk"
    root.write_text(
        (
            "IMPORT '../library/factorial' { Factorial => "
            "ComputeFactorial } FUNC "
            "Main(V0[:i])=>R0[:i]{ComputeFactorial(V0[:i])=>R0[:i]}"
        ),
        encoding="utf-8",
    )

    linked = load(root, import_root=project)

    assert execute(linked, [5], plan="Main")[1] == [120]


def test_filesystem_loader_rejects_root_escape_and_symlink_escape(tmp_path: Path):
    project = tmp_path / "project"
    project.mkdir()
    outside = tmp_path / "outside.plkk"
    outside.write_text("FUNC Outside()=>(){}", encoding="utf-8")
    root = project / "main.plkk"
    root.write_text(
        "IMPORT '../outside.plkk' { Outside => UseOutside } FUNC Main()=>(){}",
        encoding="utf-8",
    )

    with pytest.raises(ModuleError, match="escapes import root"):
        load(root)

    link = project / "linked.plkk"
    link.symlink_to(outside)
    root.write_text(
        "IMPORT 'linked.plkk' { Outside => UseOutside } FUNC Main()=>(){}",
        encoding="utf-8",
    )
    with pytest.raises(ModuleError, match="escapes import root"):
        load(root)


@pytest.mark.parametrize("specifier", ["/absolute.plkk", "C:/absolute.plkk"])
def test_loader_rejects_absolute_imports(specifier: str):
    with pytest.raises(ModuleError, match="absolute import path"):
        load_module(
            f"IMPORT '{specifier}' {{ P => UseP }} FUNC Main()=>(){{}}",
            resolver=mapping_resolver({}),
        )


@pytest.mark.parametrize("extension", [".plk", ".txt", ".PLKK"])
def test_loader_rejects_non_plkk_import_extensions(tmp_path: Path, extension: str):
    root = tmp_path / "main.plkk"
    root.write_text(
        f"IMPORT 'library{extension}' {{ P => UseP }} FUNC Main()=>(){{}}",
        encoding="utf-8",
    )

    with pytest.raises(ModuleError, match=r"must use the \.plkk extension"):
        load(root)


def test_filesystem_loader_rejects_non_plkk_symlink_target(tmp_path: Path):
    target = tmp_path / "library.plk"
    target.write_text("FUNC P()=>(){}", encoding="utf-8")
    (tmp_path / "library.plkk").symlink_to(target)
    root = tmp_path / "main.plkk"
    root.write_text(
        "IMPORT 'library' { P => UseP } FUNC Main()=>(){}", encoding="utf-8"
    )

    with pytest.raises(ModuleError, match="resolved file must use the .plkk extension"):
        load(root)


def test_filesystem_loader_rejects_directory_module(tmp_path: Path):
    (tmp_path / "library.plkk").mkdir()
    root = tmp_path / "main.plkk"
    root.write_text(
        "IMPORT 'library' { P => UseP } FUNC Main()=>(){}", encoding="utf-8"
    )

    with pytest.raises(ModuleError, match="is not a regular file"):
        load(root)


def test_loader_rejects_invalid_root_file_and_import_root(tmp_path: Path):
    with pytest.raises(ModuleError, match="root source must use the .plkk extension"):
        load(tmp_path / "main.plk")
    with pytest.raises(ModuleError, match="cannot load root module"):
        load(tmp_path / "missing.plkk")

    root = tmp_path / "main.plkk"
    root.write_text("FUNC Main()=>(){}", encoding="utf-8")
    with pytest.raises(ModuleError, match="import root is not a directory"):
        load(root, import_root=tmp_path / "missing-directory")


def test_loader_reports_missing_files(tmp_path: Path):
    missing = tmp_path / "missing-root.plkk"
    missing.write_text(
        """
IMPORT 'absent' { P => UseP } FUNC Main()=>(){}""",
        encoding="utf-8",
    )
    with pytest.raises(ModuleError, match="cannot import 'absent\\.plkk'") as caught:
        load(missing)

    message = str(caught.value)
    assert str(missing.resolve()) in message
    assert "import 'absent' at line 2, column 1" in message
    assert "selected plan(s) P" in message


@pytest.mark.parametrize("depth", [0, 1, 2])
@pytest.mark.parametrize("invalid_bytes", [b"\xff", b"\xe2\x82"])
def test_filesystem_loader_reports_invalid_utf8_with_import_context(
    tmp_path: Path, depth: int, invalid_bytes: bytes
):
    paths = [tmp_path / f"module{index}.plkk" for index in range(depth + 1)]
    for index, path in enumerate(paths[:-1]):
        path.write_text(
            f"\nIMPORT 'module{index + 1}' {{ Main => Imported }} FUNC Main()=>(){{}}",
            encoding="utf-8",
        )
    paths[-1].write_bytes(b"Main()=>(){} // " + invalid_bytes)

    with pytest.raises(ModuleError) as caught:
        load(paths[0])

    message = str(caught.value)
    assert "cannot read" in message
    assert "utf-8" in message
    assert str(paths[-1].resolve()) in message
    for index, path in enumerate(paths[:-1]):
        assert str(path.resolve()) in message
        assert f"import 'module{index + 1}' at line 2, column 1" in message
    if depth:
        assert "selected plan(s) Main" in message
    else:
        assert "module '<root>'" in message
    cause = caught.value.__cause__
    while isinstance(cause, ModuleError):
        cause = cause.__cause__
    assert isinstance(cause, UnicodeDecodeError)


def test_load_package_resolves_distributed_plkk_resources():
    linked = load_package("plankalkul", "resources/module_example/main")

    assert execute(linked, [7], plan="Main")[1] == [14]


def test_each_load_call_observes_current_resolver_contents():
    root = (
        "IMPORT 'value' { Value => GetValue } FUNC Main()=>R0[:i]{GetValue()=>R0[:i]}"
    )
    current = {"source": "FUNC Value()=>R0[:i]{1=>R0[:i]}"}

    def resolver(importer: str, specifier: str) -> ModuleSource:
        return ModuleSource("value.plkk", current["source"])

    assert execute(load_module(root, resolver=resolver), plan="Main")[1] == [1]
    current["source"] = "FUNC Value()=>R0[:i]{2=>R0[:i]}"
    assert execute(load_module(root, resolver=resolver), plan="Main")[1] == [2]


@pytest.mark.parametrize(
    ("relative", "inputs", "outputs"),
    [
        ("use-factorial.plkk", [6], [720]),
    ],
)
def test_module_examples(relative: str, inputs: list[Any], outputs: list[Any]):
    example = Path(__file__).resolve().parents[1] / "examples" / "modules" / relative

    assert execute(load(example), inputs, plan="Main")[1] == outputs


def test_imported_array_alias_and_indexed_write_keep_element_restrictions(tmp_path):
    (tmp_path / "types.plkk").write_text(
        "TYPE Positive=u WHERE value>0 FUNC Empty()=>(){}"
    )
    source = tmp_path / "main.plkk"
    source.write_text("""IMPORT TYPE 'types' {Positive=>Count}
        FUNC Copy(V0[:m*Count])=>R0[:m*Count]{
            V0[:m*Count]=>Z0[:m*Count]
            0=>Z0[0:u]
            Z0[:m*Count]=>R0[:m*Count]
        }""")
    with pytest.raises(ExecutionError, match="Positive"):
        execute(load(source), [[1, 2]])


def test_display_in_an_imported_plan_uses_the_callers_output(tmp_path):
    (tmp_path / "library.plkk").write_text("FUNC Echo()=>(){DISPLAY('imported')}")
    root = tmp_path / "main.plkk"
    root.write_text("IMPORT 'library' {Echo=>Echo} FUNC Main()=>(){Echo()=>()}")
    lines: list[str] = []
    execute(load(root), output=lines.append)
    assert lines == ["imported"]


@pytest.mark.parametrize(
    "plan,inputs",
    [
        ("AreaSquare", [-1.0]),
        ("AreaRectangle", [1.0, -1.0]),
        ("AreaTriangle", [-1.0, 1.0]),
        ("AreaCircle", [-1.0]),
    ],
)
def test_standard_geometry_rejects_negative_lengths(plan, inputs):
    linked = standard_module("geometry")
    with pytest.raises(ExecutionError, match="NonNegativeLength"):
        execute(linked, inputs, plan=plan)


def test_standard_imports_work_without_a_custom_resolver_and_share_dependencies():
    source = """IMPORT 'lib/lists' {SortList=>Sort}
        IMPORT 'lib/sorting.plkk' {BubbleSort=>Bubble}
        FUNC Main()=>R0[:LIST<f>]{Sort(LIST<f>(3,1,2))=>R0[:LIST<f>]}"""
    linked = load_module(source)
    assert execute(linked)[1] == [[1.0, 2.0, 3.0]]
    assert sum(p.name.endswith("::BubbleSort") for p in linked.plans) == 1
    assert linked.entry_plans == ("Main",)


def test_standard_imports_are_distinct_from_local_modules(tmp_path):
    (tmp_path / "constants.plkk").write_text("FUNC Pi()=>R0[:f]{0.0=>R0[:f]}")
    root = tmp_path / "main.plkk"
    root.write_text("""IMPORT 'constants' {Pi=>LocalPi}
        IMPORT 'lib/constants' {Pi=>StandardPi}
        FUNC Main()=>(R0[:f],R1[:f]){LocalPi()=>R0[:f] StandardPi=>R1[:f]}""")
    assert execute(load(root))[1] == [0.0, 3.141592653589793]


@pytest.mark.parametrize("specifier", ["lib/../constants", "lib/lists/../../constants"])
def test_standard_imports_reject_parent_traversal(specifier):
    with pytest.raises(ModuleError, match="standard-library imports cannot"):
        load_module(f"IMPORT '{specifier}' {{Pi=>Pi}} FUNC Main()=>(){{}}")


def test_standard_imports_report_missing_modules_and_exports():
    with pytest.raises(ModuleError, match="does not exist"):
        load_module("IMPORT 'lib/missing' {Pi=>Pi} FUNC Main()=>(){}")
    with pytest.raises(ModuleError, match="unknown plan 'Missing'"):
        load_module("IMPORT 'lib/constants' {Missing=>Missing} FUNC Main()=>(){}")


def test_standard_math_selective_imports_share_constants():
    source = load_module("""IMPORT 'lib/math' {Exp=>E; Ln=>L; SqRoot=>S; Fact=>F;
        Abs=>A; Pow=>P; ApproxEqual=>Close}
        IMPORT 'lib/constants' {Ln2=>LogTwo}
        FUNC Main()=>(R0[:f],R1[:f],R2[:f],R3[:i],R4[:f],R5[:f],R6[:b]){
            E(0)=>R0[:f] L(1)=>R1[:f] S(4)=>R2[:f] F(5)=>R3[:i]
            A(-3)=>R4[:f] P(2,-2)=>R5[:f]
            LogTwo=>Z0[:f] L(2)=>Z1[:f]
            Close(Z0[:f],Z1[:f],0,0)=>R6[:b]
        }""")
    assert execute(source)[1] == [1.0, 0.0, 2.0, 120, 3.0, 0.25, True]


@pytest.mark.parametrize(
    "values", [[3, 1, 3, 2], [3.5, 1.5, 3.5, 2.5], ["pear", "apple", "pear", "orange"]]
)
def test_standard_list_operations_preserve_types_and_inputs(values):
    from copy import deepcopy

    linked = standard_module("lists")
    original = deepcopy(values)
    cases = [
        ("MinList", [], min(values)),
        ("MaxList", [], max(values)),
        ("LengthList", [], len(values)),
        ("RevertList", [], list(reversed(values))),
        ("SortList", [], sorted(values)),
        ("SliceList", [1, 2], values[1:3]),
        ("SliceList", [2, 2], values[2:3]),
        ("SliceList", [2, 1], []),
        ("SearchList", [values[0]], 0),
        ("SearchList", [values[-1]], 3),
        ("DeduplicateList", [], list(dict.fromkeys(values))),
    ]
    for plan, extra, expected in cases:
        result = execute(linked, [values, *extra], plan=plan)[1][0]
        assert result == expected
        if isinstance(result, list) and result:
            assert type(result[0]) is type(values[0])
        assert values == original


def test_standard_string_list_imports_and_empty_typed_results():
    linked = load_module("""
        IMPORT 'lib/lists' {MinList=>Min; MaxList=>Max; SortList=>Sort;
            RevertList=>Reverse; SliceList=>Slice; DeduplicateList=>Unique;
            SearchList=>Search; LengthList=>Size}
        FUNC Main() => (R0[:s], R1[:s], R2[:LIST<s>], R3[:LIST<s>],
                   R4[:LIST<s>], R5[:LIST<s>], R6[:i], R7[:i]) {
            Min(LIST<s>('pear', 'apple')) => R0[:s]
            Max(LIST<s>('pear', 'apple')) => R1[:s]
            Sort(LIST<s>('pear', 'apple')) => R2[:LIST<s>]
            Reverse(LIST<s>()) => R3[:LIST<s>]
            Slice(LIST<s>(), 1, 0) => R4[:LIST<s>]
            Unique(LIST<s>()) => R5[:LIST<s>]
            Search(LIST<s>(), 'pear') => R6[:i]
            Size(LIST<s>()) => R7[:i]
        }
    """)
    assert execute(linked)[1] == ["apple", "pear", ["apple", "pear"], [], [], [], -1, 0]


@pytest.mark.parametrize("sides", [[1.0, 2.0, 4.0], [4.0, 1.0, 2.0], [1.0, 4.0, 2.0]])
def test_triangle_perimeter_rejects_impossible_sides(sides):
    linked = standard_module("geometry")
    with pytest.raises(ExecutionError, match="NonNegativeLength"):
        execute(linked, sides, plan="PerimeterTriangle")


@pytest.mark.parametrize(
    "values,expected",
    [
        ([], []),
        ([3, 2, 1], [3]),
        ([1, 3, 2, 3, 4], [1, 3, 3, 4]),
        ([1.5, 0.5, 2.5], [1.5, 2.5]),
        (["apple", "pear", "orange", "pear"], ["apple", "pear", "pear"]),
    ],
)
def test_stalin_sort_filters_numeric_and_string_lists(values, expected):
    linked = standard_module("sorting")
    result = execute(linked, [values], plan="StalinSort")[1][0]
    assert isinstance(result, list)
    assert result == expected
    if result:
        assert type(result[0]) is type(values[0])


@pytest.mark.parametrize(
    "plan",
    ["SelectionSort", "InsertionSort", "HeapSort", "MergeSort", "QuickSort"],
)
@pytest.mark.parametrize(
    "values,expected",
    [
        ([], []),
        ([7], [7]),
        ([4, 1, 3, 1, 2], [1, 1, 2, 3, 4]),
        ([1.5, -2.0, 1.5, 0.0], [-2.0, 0.0, 1.5, 1.5]),
        (["pear", "apple", "pear", "orange"], ["apple", "orange", "pear", "pear"]),
    ],
)
def test_comparison_sorts_order_lists_without_changing_input(plan, values, expected):
    linked = standard_module("sorting")
    original = values.copy()
    result = execute(linked, [values], plan=plan)[1][0]
    assert result == expected
    assert values == original


@pytest.mark.parametrize("plan", ["CountingSort", "RadixSort"])
@pytest.mark.parametrize(
    "values,expected",
    [
        ([], []),
        ([0], [0]),
        ([4, 1, 3, 1, 2, 0], [0, 1, 1, 2, 3, 4]),
        ([1024, 7, 255, 16, 0], [0, 7, 16, 255, 1024]),
    ],
)
def test_integer_sorts_order_nonnegative_lists_without_changing_input(
    plan, values, expected
):
    linked = standard_module("sorting")
    original = values.copy()
    result = execute(linked, [values], plan=plan)[1][0]
    assert result == expected
    assert values == original


def test_counting_sort_supports_negative_integers():
    linked = standard_module("sorting")
    assert execute(linked, [[3, -2, 0, -2]], plan="CountingSort")[1][0] == [
        -2,
        -2,
        0,
        3,
    ]


def test_counting_sort_rejects_ranges_over_one_million():
    linked = standard_module("sorting")
    with pytest.raises(ExecutionError, match="CountingRange"):
        execute(linked, [[0, 1000000]], plan="CountingSort")


def test_radix_sort_rejects_negative_integers():
    linked = standard_module("sorting")
    with pytest.raises(ExecutionError, match="NonNegativeInteger"):
        execute(linked, [[0, -1]], plan="RadixSort")


LIBRARY_EXAMPLES = json.loads(
    (Path(__file__).resolve().parents[1] / "scripts/library-examples.json").read_text(),
    object_hook=lambda value: set(value["set"]) if set(value) == {"set"} else value,
)


# Documentation coverage below checks all names; execute one example per module.
@pytest.mark.parametrize(
    "example",
    list({row["module"]: row for row in LIBRARY_EXAMPLES}.values()),
    ids=lambda row: row["module"],
)
def test_documented_standard_library_examples(example):
    linked = standard_module(example["module"])
    result = execute(linked, example["inputs"], plan=example["plan"])[1][0]
    expected = example["expected"]
    if isinstance(expected, float):
        assert result == pytest.approx(expected, rel=1e-12, abs=1e-15)
    else:
        assert result == expected


def test_documented_examples_cover_every_nonconstant_library_plan():
    root = Path(__file__).resolve().parents[1] / "plankalkul/resources/stdlib"
    exported = {
        (path.stem, plan.name)
        for path in root.glob("*.plkk")
        if path.stem != "constants"
        for plan in parse_source(path.read_text()).plans
    }
    documented = {(row["module"], row["plan"]) for row in LIBRARY_EXAMPLES}
    assert len(documented) == len(LIBRARY_EXAMPLES)
    assert documented == exported
    for row in LIBRARY_EXAMPLES:
        assert len(row["parameters_en"]) == len(row["inputs"])


@pytest.mark.parametrize(
    "plan,inputs", [("SplitString", ["a", ""]), ("ReplaceString", ["a", "", "b"])]
)
def test_standard_strings_reject_empty_separators(plan, inputs):
    linked = standard_module("strings")
    with pytest.raises(ExecutionError, match="NonemptyString"):
        execute(linked, inputs, plan=plan)


@pytest.mark.parametrize(
    "plan", ["UnionSet", "IntersectionSet", "DifferenceSet", "IsSubset"]
)
@pytest.mark.parametrize(
    "inputs", [[{1}, {"a"}], [1, {1}], [{True}, {1}], [{(1, 2)}, {(1, 2)}]]
)
def test_standard_sets_reject_incompatible_inputs(plan, inputs):
    linked = standard_module("sets")
    with pytest.raises(ExecutionError):
        execute(linked, inputs, plan=plan)


def test_string_and_set_plans_support_selective_imports():
    linked = load_module("""
        IMPORT 'lib/strings' {ReplaceString=>Replace; FindString=>Find}
        IMPORT 'lib/sets' {UnionSet=>Union; IsSubset=>Included}
        FUNC Main()=>(R0[:s],R1[:i],R2[:SET<s>],R3[:b]) {
            Replace('one two one','one','three')=>R0[:s]
            Find('banana','ana')=>R1[:i]
            Union(SET<s>('a'),SET<s>('b'))=>R2[:SET<s>]
            Included(SET<i>(),SET<i>(1))=>R3[:b]
        }
    """)
    assert execute(linked)[1] == ["three two three", 1, {"a", "b"}, True]


def test_standard_math_trigonometry_imports_use_shared_pi():
    source = load_module("""
        IMPORT 'lib/math' {Sin=>S; Cos=>C; Tan=>T}
        IMPORT 'lib/constants' {Pi=>Pi}
        FUNC Main()=>(R0[:f],R1[:f],R2[:f]){
            Pi=>Z0[:f]
            S(Z0[:f]/6)=>R0[:f] C(Z0[:f]/3)=>R1[:f] T(Z0[:f]/4)=>R2[:f]
        }
    """)
    assert execute(source)[1] == pytest.approx([0.5, 0.5, 1.0], abs=2e-15)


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
    source = standard_module("linear-algebra")
    with pytest.raises(ExecutionError):
        execute(source, inputs, plan=plan)


def test_new_numerical_modules_support_selective_imports():
    source = load_module("""
        IMPORT 'lib/math' {Hypot=>H; LogBase=>L}
        IMPORT 'lib/statistics' {Mean=>Average; StdDev=>Deviation}
        IMPORT 'lib/linear-algebra' {Transpose=>T; MatrixMultiply=>Product}
        FUNC Main()=>(R0[:f],R1[:f],R2[:f],R3[:f],R4[:m*n*f]){
            H(3,4)=>R0[:f] L(8,2)=>R1[:f]
            Average(LIST<f>(1,2,3))=>R2[:f] Deviation(LIST<f>(2,2))=>R3[:f]
            ARRAY<m*n*f>(2,2,1.0)=>Z0[:m*n*f]
            T(Z0[:m*n*f])=>Z1[:n*m*f]
            Product(Z0[:m*n*f],Z1[:n*m*f])=>R4[:m*n*f]
        }
    """)
    result = execute(source)[1]
    assert result[:4] == pytest.approx([5, 3, 2, 0])
    assert result[4] == [[2, 2], [2, 2]]


def test_declaration_kinds_and_import_visibility():
    sources = {
        "helper.plkk": (
            "helper",
            """
        CONS Pi() =>R0[:f]{3.0=>R0[:f]}
        PLAN Add(V0[:f])=>R0[:f]{V0[:f]+Pi=>R0[:f]}
        FUNC Public(V0[:f])=>R0[:f]{Add(V0[:f])=>R0[:f]}
        MAIN Hidden()=>R0[:i]{99=>R0[:i]}
    """,
        )
    }
    linked = load_module(
        (
            "IMPORT 'helper' {Pi=>pi; Public=>Public} MAIN "
            "Run()=>R0[:f]{Public(pi)=>R0[:f]}"
        ),
        resolver=mapping_resolver(sources),
    )
    assert execute(linked)[1] == [6.0]
    for private in ("Add", "Hidden"):
        with pytest.raises(ModuleError, match="imports unknown"):
            load_module(
                f"IMPORT 'helper' {{{private}=>Alias}} MAIN Run()=>(){{}}",
                resolver=mapping_resolver(sources),
            )


@pytest.mark.parametrize(
    "source",
    [
        "CONS Bad() =>R0[:i]{1=>R0[:i]}",
        "CONS Bad() =>(R0[:f],R1[:f]){1=>R0[:f] 2=>R1[:f]}",
        "MAIN Bad(V0[:i])=>R0[:i]{V0[:i]=>R0[:i]}",
        "CONS A() =>R0[:f]{1=>R0[:f]} FUNC Bad()=>R0[:f]{A()=>R0[:f]}",
        "FUNC A()=>R0[:f]{1=>R0[:f]} MAIN Bad()=>R0[:f]{A=>R0[:f]}",
        "MAIN A()=>R0[:i]{1=>R0[:i]} FUNC Bad()=>R0[:i]{A()=>R0[:i]}",
        "MAIN A()=>R0[:i]{1=>R0[:i]} MAIN Bad()=>R0[:i]{A()=>R0[:i]}",
        "CONS A() =>R0[:f]{B=>R0[:f]} CONS B() =>R0[:f]{A=>R0[:f]}",
        "CONS A() =>R0[:f]{B()=>R0[:f]} FUNC B()=>R0[:f]{A=>R0[:f]}",
    ],
)
def test_declaration_kind_contracts_reject_invalid_programs(source):
    with pytest.raises(SemanticError):
        load_module(source)


def test_constant_references_work_in_nested_expressions_and_lexical_shadowing():
    source = load_module("""
        CONS Unit() =>R0[:f]{2=>R0[:f]}
        MAIN Run()=>(R0[:LIST<f>],R1[:f]){
            LIST<f>(Unit,Unit+1)=>R0[:LIST<f>]
            0.0=>Z0[:f]
            W1(LIST<f>(4,5))=>unit{Z0[:f]+unit=>Z0[:f]}
            Z0[:f]+Unit=>R1[:f]
        }
    """)
    assert execute(source)[1] == [[2.0, 3.0], 11.0]


def test_constants_can_use_private_helpers_and_forward_references():
    linked = load_module("""
        MAIN Run() => R0[:f] { Result => R0[:f] }
        CONS Result() => R0[:f] { Twice(Base) => R0[:f] }
        PLAN Twice(V0[:f]) => R0[:f] { V0[:f] * 2 => R0[:f] }
        CONS Base() => R0[:f] { 3 => R0[:f] }
    """)
    assert execute(linked)[1] == [6.0]
    assert execute(linked, plan="Result")[1] == [6.0]
    with pytest.raises(ExecutionError, match="not found"):
        execute(linked, plan="Twice")


def test_constants_are_not_allowed_in_type_restrictions():
    with pytest.raises(SemanticError, match="type restrictions may reference only"):
        load_module("""
            TYPE Bounded = f WHERE value < Limit
            CONS Limit() => R0[:f] { 3 => R0[:f] }
            FUNC Value(V0[:Bounded]) => R0[:Bounded] { V0[:Bounded] => R0[:Bounded] }
        """)
