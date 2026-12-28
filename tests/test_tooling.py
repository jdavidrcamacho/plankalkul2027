"""Contracts for the source formatter, AST viewer, and interactive buffer."""

import json
from pathlib import Path

import pytest

from plankalkul import execute, parse_source
from plankalkul.errors import ParseError
from plankalkul.lexer import tokenize
from plankalkul.runtime import TraceEvent
from plankalkul.tooling import format_source, inspect_json, repl


def test_formatter_preserves_comments_literals_and_behavior():
    source = (
        "// ⇒ stays a comment\nCONS A()⇒R0[:f]{2⇒R0[:f]}\n"
        "MAIN Run()=>(R0[:s],R1[:f]){'a // b \\' ⇒'⇒R0[:s] A×3⇒R1[:f]} // tail"
    )
    result = format_source(source)
    assert "// ⇒ stays a comment" in result
    assert "'a // b \\' ⇒'" in result
    assert "// tail" in result
    assert "    2 => R0[:f]" in result
    assert format_source(result) == result
    assert execute(parse_source(result))[1] == execute(parse_source(source))[1]


def test_formatter_preserves_unicode_line_separator_in_literals_and_comments():
    source = (
        "MAIN Run()=>R0[:s]{\n"
        "  // keep\u2028this comment\n"
        "  'first\u2028second'=>R0[:s]\n"
        "}\n"
    )
    result = format_source(source)
    assert "// keep\u2028this comment" in result
    assert "'first\u2028second'" in result
    assert execute(parse_source(result))[1] == ["first\u2028second"]
    assert format_source(result) == result


def test_formatter_preserves_all_bundled_source_tokens():
    root = Path(__file__).resolve().parents[1]
    for directory in (root / "examples", root / "plankalkul/resources"):
        for path in directory.rglob("*.plkk"):
            if "invalid" in path.parts:
                continue
            source = path.read_text()
            formatted = format_source(source)
            assert [(t.kind, t.value) for t in tokenize(formatted)] == [
                (t.kind, t.value) for t in tokenize(source)
            ], path
            assert format_source(formatted) == formatted, path


def test_formatter_rejects_invalid_source():
    with pytest.raises(ParseError):
        format_source("MAIN Broken(")


def test_ast_viewer_identifies_nodes_and_declaration_kinds():
    result = json.loads(inspect_json(parse_source("CONS Pi() =>R0[:f]{3=>R0[:f]}")))
    assert result["node"] == "SourceFile"
    assert result["plans"][0]["kind"] == "CONS"
    assert result["plans"][0]["body"]["node"] == "Block"
    assert json.loads(inspect_json({"R0": {3, 1}})) == {"R0": {"set": [1, 3]}}


def test_repl_runs_inspects_evaluates_and_recovers(tmp_path, monkeypatch):
    monkeypatch.setattr("plankalkul.tooling.version", lambda _: "0.12.3")
    (tmp_path / "helper.plkk").write_text(
        "FUNC Double(V0[:i])=>R0[:i]{V0[:i]*2=>R0[:i]}"
    )
    lines = iter(
        [
            "IMPORT 'helper' {Double=>Double}",
            "MAIN Run()=>R0[:i]{Double(3)=>R0[:i]}",
            ":run",
            ":memory",
            ":ast",
            ":format",
            ":eval 2 + 3",
            ":eval 1/0",
            ":unknown",
            ":clear",
            ":memory",
            ":eval LIST<s>('a', 'b')",
            ":exit",
        ]
    )
    output: list[str] = []
    repl(root=tmp_path, read=lambda _: next(lines), write=output.append)
    assert output[:3] == [
        "Welcome to Plankalkul2027 0.12.3 REPL.",
        "",
        "Enter :help to list available commands.",
    ]
    assert "6" in output and "5" in output and "['a', 'b']" in output
    assert any('"R0": 6' in text for text in output)
    assert any('"node": "SourceFile"' in text for text in output)
    assert any(text.startswith("PLANKALKUL ERROR:") for text in output)
    assert "Unknown command; use :help." in output
    assert "{}" in output


def test_repl_handles_eof_and_rejects_import_escape(tmp_path):
    lines = iter(["IMPORT '../outside' {X=>X}", "MAIN Run()=>(){X()=>()}", ":run"])
    output: list[str] = []

    def read(_):
        try:
            return next(lines)
        except StopIteration:
            raise EOFError from None

    repl(root=tmp_path, read=read, write=output.append)
    assert any("escapes its root" in text for text in output)


@pytest.mark.parametrize("eol", ["\r", "\n", "\r\n"])
def test_spans_and_formatter(eol):
    source = f"MAIN A()=>(){{// comment{eol} DISPLAY('a\\n') {eol}}}"
    event_log: list[TraceEvent] = []
    program = parse_source(source, filename="é.plkk")
    execute(program, trace=event_log.append, trace_memory=False, output=lambda _: None)
    event = next(e for e in event_log if e.statement == "Display")
    assert event.span is not None
    assert (
        event.span.filename,
        event.span.line,
        event.span.column,
        event.span.end_column,
    ) == ("é.plkk", 2, 2, 16)
    assert not any(e.memory for e in event_log)
    formatted = format_source(source)
    assert format_source(formatted) == formatted
    assert [(t.kind, t.value) for t in tokenize(source)] == [
        (t.kind, t.value) for t in tokenize(formatted)
    ]
