from importlib.metadata import PackageNotFoundError
from pathlib import Path

import pytest

from plankalkul.cli import build_argument_parser, main


@pytest.mark.parametrize("flag", ["-v", "--version"])
def test_cli_prints_installed_version_without_source(flag, capsys, monkeypatch):
    monkeypatch.setattr("plankalkul.cli.version", lambda name: "1.2.3")
    with pytest.raises(SystemExit) as caught:
        main([flag])
    assert caught.value.code == 0
    assert capsys.readouterr().out == "plankalkul 1.2.3\n"


def test_cli_version_without_installed_metadata(monkeypatch, capsys):
    def missing(name):
        raise PackageNotFoundError(name)

    monkeypatch.setattr("plankalkul.cli.version", missing)
    with pytest.raises(SystemExit) as caught:
        main(["--version"])
    assert caught.value.code == 0
    assert "unknown (package not installed)" in capsys.readouterr().out


@pytest.mark.parametrize("source", ["program", "program.txt", "program.PLKK"])
def test_cli_requires_plkk_extension(source, capsys):
    with pytest.raises(SystemExit) as caught:
        main([source])
    assert caught.value.code == 2
    assert "source file must use the .plkk extension" in capsys.readouterr().err


def test_cli_help(capsys):
    with pytest.raises(SystemExit) as caught:
        main(["--help"])
    assert caught.value.code == 0
    assert "MAIN" in capsys.readouterr().out
    assert build_argument_parser().parse_args(["program.plkk"]).source == Path(
        "program.plkk"
    )


def test_cli_runs_all_main_plans_in_order_and_prints_each_output(tmp_path, capsys):
    source = tmp_path / "program.plkk"
    source.write_text("""
        CONS One() => R0[:f] { 1 => R0[:f] }
        PLAN Add(V0[:f],V1[:f])=>R0[:f]{V0[:f]+V1[:f]=>R0[:f]}
        FUNC Three()=>R0[:f]{Add(One,2)=>R0[:f]}
        MAIN First()=>(R0[:f],R1[:s]){
            DISPLAY('first') Three()=>R0[:f] 'hello'=>R1[:s]
        }
        MAIN Second()=>R0[:LIST<i>]{DISPLAY('second') LIST<i>(1,2)=>R0[:LIST<i>]}
    """)
    assert main([str(source)]) == 0
    assert capsys.readouterr().out == "first\n3.0\n'hello'\nsecond\n[1, 2]\n"


def test_cli_selects_one_main(tmp_path, capsys):
    source = tmp_path / "program.plkk"
    source.write_text("MAIN A()=>R0[:i]{1=>R0[:i]} MAIN B()=>R0[:i]{2=>R0[:i]}")
    assert main([str(source), "--plan", "B"]) == 0
    assert capsys.readouterr().out == "2\n"


@pytest.mark.parametrize(
    "declaration",
    [
        "FUNC Public()=>R0[:i]{1=>R0[:i]}",
        "PLAN Private()=>R0[:i]{1=>R0[:i]}",
        "CONS Constant() =>R0[:f]{1=>R0[:f]}",
    ],
)
def test_cli_requires_main(tmp_path, capsys, declaration):
    source = tmp_path / "library.plkk"
    source.write_text(declaration)
    with pytest.raises(SystemExit) as caught:
        main([str(source)])
    assert caught.value.code == 2
    assert "MAIN" in capsys.readouterr().err


@pytest.mark.parametrize("selection", ["Public", "Missing", "Private"])
def test_cli_cannot_select_a_nonmain(tmp_path, capsys, selection):
    source = tmp_path / "program.plkk"
    source.write_text("FUNC Public()=>(){} PLAN Private()=>(){} MAIN Run()=>(){}")
    with pytest.raises(SystemExit) as caught:
        main([str(source), "--plan", selection])
    assert caught.value.code == 2
    assert "only root MAIN" in capsys.readouterr().err


def test_cli_import_does_not_run_dependency_main_plans(tmp_path, capsys):
    (tmp_path / "lib.plkk").write_text("""
        PLAN Twice(V0[:f])=>R0[:f]{V0[:f]*2=>R0[:f]}
        FUNC Answer()=>R0[:f]{Twice(21)=>R0[:f]}
        MAIN Hidden()=>(){DISPLAY('must not run')}
    """)
    source = tmp_path / "main.plkk"
    source.write_text(
        "IMPORT 'lib' {Answer=>Answer} MAIN Run()=>R0[:f]{Answer()=>R0[:f]}"
    )
    assert main([str(source)]) == 0
    assert capsys.readouterr().out == "42.0\n"


def test_cli_standard_library_from_unrelated_directory(tmp_path, monkeypatch, capsys):
    source = tmp_path / "main.plkk"
    source.write_text(
        (
            "IMPORT 'lib/constants' {Pi=>pi} IMPORT 'lib/math' "
            "{SqRoot=>Root} MAIN Run()=>R0[:f]{Root(9)=>Z0[:f] "
            "Z0[:f]+pi=>R0[:f]}"
        )
    )
    monkeypatch.chdir(tmp_path)
    assert main([str(source)]) == 0
    assert float(capsys.readouterr().out) == pytest.approx(6.141592653589793)


@pytest.mark.parametrize(
    "source_text",
    [
        "MAIN Bad(V0[:i])=>R0[:i]{V0[:i]=>R0[:i]}",
        "Run()=>R0[:i]{1=>R0[:i]}",
        "MAIN Bad()=>R0[:i]{1/0=>R0[:i]}",
    ],
)
def test_cli_language_errors_are_concise(tmp_path, capsys, source_text):
    source = tmp_path / "bad.plkk"
    source.write_text(source_text)
    with pytest.raises(SystemExit) as caught:
        main([str(source)])
    assert caught.value.code == 2
    error = capsys.readouterr().err
    assert error.startswith("PLANKALKUL ERROR:")
    assert "Traceback" not in error
    assert "usage:" not in error


def test_cli_rejects_input_arguments(tmp_path, capsys):
    source = tmp_path / "main.plkk"
    source.write_text("MAIN Run()=>R0[:i]{1=>R0[:i]}")
    with pytest.raises(SystemExit) as caught:
        main([str(source), "1, 2"])
    assert caught.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


def test_cli_invalid_utf8(tmp_path, capsys):
    source = tmp_path / "bad.plkk"
    source.write_bytes(b"\xff")
    with pytest.raises(SystemExit) as caught:
        main([str(source)])
    assert caught.value.code == 2
    assert "utf-8" in capsys.readouterr().err


def test_private_only_root_does_not_run_imported_main(tmp_path, capsys):
    (tmp_path / "library.plkk").write_text(
        "FUNC Value()=>R0[:i]{1=>R0[:i]} " "MAIN Hidden()=>(){DISPLAY('hidden')}"
    )
    root = tmp_path / "root.plkk"
    root.write_text(
        "IMPORT 'library' {Value=>Value} PLAN Local()=>R0[:i]{Value()=>R0[:i]}"
    )
    with pytest.raises(SystemExit):
        main([str(root)])
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "no matching MAIN" in captured.err


def test_ast_mode_does_not_resolve_imports_or_execute(tmp_path, capsys):
    import json

    source = tmp_path / "view.plkk"
    source.write_text("IMPORT 'missing' {Value=>Value} MAIN Run()=>(){DISPLAY('no')}")
    assert main(["--ast", str(source)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["node"] == "SourceFile"
    assert result["imports"][0]["path"] == "missing"


def test_cli_formatter_stdout_check_and_write(tmp_path, capsys):
    source = tmp_path / "format.plkk"
    original = "MAIN Run()=>R0[:i]{2⇒R0[:i]}"
    source.write_text(original)
    assert main(["--format", str(source), "--check"]) == 1
    assert source.read_text() == original
    assert main(["--format", str(source)]) == 0
    formatted = capsys.readouterr().out
    assert "    2 => R0[:i]" in formatted
    assert main(["--format", str(source), "--write"]) == 0
    assert source.read_text() == formatted
    assert main(["--format", str(source), "--check"]) == 0
    source.write_text("MAIN Broken(")
    with pytest.raises(SystemExit):
        main(["--format", str(source), "--write"])
    assert source.read_text() == "MAIN Broken("


def test_trace_and_memory_do_not_mix_with_program_stdout(tmp_path, capsys):
    source = tmp_path / "run.plkk"
    source.write_text("MAIN Run()=>R0[:i]{2=>Z0[:i] Z0[:i]+1=>R0[:i]}")
    assert main([str(source), "--trace", "--memory"]) == 0
    captured = capsys.readouterr()
    assert captured.out == "3\n"
    assert '"phase": "enter"' in captured.err
    assert '"phase": "return"' in captured.err
    assert '"Z0": 2' in captured.err and '"R0": 3' in captured.err


def test_cli_repl_without_file(monkeypatch, capsys):
    lines = iter([":eval 2 × 3", ":quit"])
    monkeypatch.setattr("builtins.input", lambda _: next(lines))
    assert main(["--repl"]) == 0
    assert "6\n" in capsys.readouterr().out


@pytest.mark.parametrize(
    "options",
    [
        [],
        ["--write"],
        ["--ast", "--trace"],
        ["--format", "--memory"],
        ["--repl", "--plan", "Run"],
        ["--repl", "--memory"],
    ],
)
def test_cli_rejects_incompatible_tool_modes(options, tmp_path):
    source = tmp_path / "mode.plkk"
    source.write_text("MAIN Run()=>(){}")
    args = options + ([str(source)] if options else [])
    with pytest.raises(SystemExit) as caught:
        main(args)
    assert caught.value.code == 2


def test_repl_file_resolves_imports_relative_to_file_with_wider_root(
    tmp_path, monkeypatch, capsys
):
    folder = tmp_path / "app"
    folder.mkdir()
    (folder / "helper.plkk").write_text("CONS Value() =>R0[:f]{2=>R0[:f]}")
    source = folder / "main.plkk"
    source.write_text(
        "IMPORT 'helper' {Value=>Value} MAIN Run()=>R0[:f]{Value=>R0[:f]}"
    )
    lines = iter([":run", ":quit"])
    monkeypatch.setattr("builtins.input", lambda _: next(lines))
    assert main([str(source), "--repl", "--import-root", str(tmp_path)]) == 0
    assert "2.0\n" in capsys.readouterr().out
