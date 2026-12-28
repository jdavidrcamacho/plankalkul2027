"""Source formatting, AST inspection, and interactive execution tools."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from dataclasses import fields, is_dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

from . import ast
from .errors import ExecutionError, PlankalkulError
from .expressions import compile_expression
from .loader import ModuleSource, load_module
from .output import error_label, format_value
from .parser import Parser, parse_source
from .runtime import Memory, TraceEvent, compile_source


def inspect_json(value: object) -> str:
    """Render AST nodes or execution snapshots as readable, deterministic JSON.

    Args:
        value: AST, trace event, memory mapping, or nested runtime value.

    Returns:
        JSON including node class names; sets are tagged to distinguish lists.
    """

    def convert(item: Any) -> Any:
        if is_dataclass(item) and not isinstance(item, type):
            return {
                "node": type(item).__name__,
                **{
                    field.name: convert(getattr(item, field.name))
                    for field in fields(item)
                    if field.name != "_environments"
                },
            }
        if isinstance(item, dict):
            return {key: convert(child) for key, child in item.items()}
        if isinstance(item, set):
            return {"set": [convert(child) for child in sorted(item, key=repr)]}
        if isinstance(item, (tuple, list)):
            return [convert(child) for child in item]
        if item is None or isinstance(item, (str, int, float, bool)):
            return item
        return repr(item)

    return json.dumps(convert(value), ensure_ascii=False, indent=2)


def format_source(source: str) -> str:
    """Format valid source with four-space blocks and canonical ASCII operators.

    Args:
        source: Complete source unit; imports are parsed but never loaded.

    Returns:
        Formatted source with comments and literal spellings preserved.

    Raises:
        ParseError: If the source has invalid syntax.
    """
    source = source.replace("\r\n", "\n").replace("\r", "\n")
    parser = Parser(source)
    parser.parse_source()
    output: list[str] = []
    current = ""
    indent = 0
    cursor = 0
    previous = ""

    def flush() -> None:
        nonlocal current, previous
        if current.strip():
            output.append("    " * indent + current.strip())
        current = ""
        previous = ""

    for token in parser.tokens:
        start = token.start
        gap = source[cursor:start]
        # Token locations let us retain comments without interpreting their text.
        for line_index, part in enumerate(gap.split("\n")):
            if line_index:
                flush()
            if "//" in part:
                current += ("  " if current else "") + part[part.index("//") :].rstrip()
        if token.kind == "EOF":
            flush()
            break
        raw = source[start : token.end] if token.kind == "STRING" else token.value
        cursor = token.end
        if raw == "}":
            flush()
            indent -= 1
        space = bool(current) and raw not in {",", ";", ")", "]", ":"}
        if previous in {"(", "[", ":"} or raw in {"(", "["}:
            space = False
        current += (" " if space else "") + raw
        previous = raw
        if raw == "{":
            flush()
            indent += 1
        elif raw == "}":
            flush()
    result = "\n".join(output) + "\n"
    # Locations are metadata, not syntax. Compare the actual token stream to ensure
    # comment handling and whitespace never change a program's meaning.
    formatted = Parser(result)
    if [(t.kind, t.value) for t in formatted.tokens] != [
        (t.kind, t.value) for t in parser.tokens
    ]:
        raise ValueError("formatting would change source tokens")
    formatted.parse_source()
    return result


def run_mains(
    source: ast.SourceFile,
    write: Callable[[str], None] = print,
    *,
    plan: str | None = None,
    trace: Callable[[TraceEvent], None] | None = None,
    inspect_memory: Callable[[str, Memory], None] | None = None,
) -> Memory:
    """Execute selected root MAIN plans.

    Print each result after its MAIN plan finishes.

    Args:
        source: Loaded or directly parsed source.
        write: Destination for DISPLAY and returned values.
        plan: Optional MAIN name to select.
        trace: Optional execution observer.
        inspect_memory: Optional callback for each completed MAIN plan's final memory.

    Returns:
        The last MAIN's independent final memory.

    Raises:
        ExecutionError: If no root MAIN plan matches, or execution fails.
    """
    entries = source.entry_plans
    mains = [
        item
        for item in source.plans
        if item.kind == "MAIN"
        and (entries is None or item.name in entries)
        and (plan is None or item.name == plan)
    ]
    if not mains:
        raise ExecutionError(
            "no matching MAIN plan; only root MAIN plans " "can run from the CLI"
        )
    compiled = compile_source(source)
    for selected in mains:
        memory, outputs = compiled.run(plan=selected.name, output=write, trace=trace)
        for value in outputs:
            write(format_value(value, quote_text=True))
        if inspect_memory is not None:
            inspect_memory(selected.name, memory)
    return memory


def repl(
    source: str = "",
    *,
    root: Path | None = None,
    filename: Path | None = None,
    read: Callable[[str], str] | None = None,
    write: Callable[[str], None] = print,
    trace: Callable[[TraceEvent], None] | None = None,
) -> None:
    """Run a source-buffer REPL; commands run, inspect, format, or clear the buffer.

    Args:
        source: Optional initial source buffer.
        root: Import boundary; defaults to the working directory.
        filename: Optional original source path for resolving relative imports.
        read: Prompt callback; defaults to input(). EOF exits cleanly.
        write: Output callback, including concise recoverable diagnostics.
        trace: Optional execution observer shared by all interactive runs.
    """
    if read is None:
        try:
            import readline  # noqa: F401
        except ImportError:
            pass
        read = input
    root = (root or Path.cwd()).resolve()
    identity = (filename or root / "__repl__.plkk").resolve()
    if not identity.is_relative_to(root):
        raise ValueError("REPL source escapes its root directory")
    memory = Memory()

    def resolve(importer: str, specifier: str) -> ModuleSource:
        path = (Path(importer).parent / specifier).resolve()
        if not path.is_relative_to(root):
            raise ValueError("REPL import escapes its root directory")
        return ModuleSource(str(path), path.read_text(encoding="utf-8"))

    try:
        repl_version = version("Plankalkul2027")
    except PackageNotFoundError:
        repl_version = "unknown"
    write(f"Welcome to Plankalkul2027 {repl_version} REPL.")
    write("")
    lines = [source]
    write("Enter :help to list available commands.")
    while True:
        try:
            line = read("plkk> ")
        except (EOFError, KeyboardInterrupt):
            return
        command, _, argument = line.strip().partition(" ")
        try:
            if command in {":quit", ":q", ":exit"}:
                return
            if command == ":help":
                write(
                    ":run [MAIN], :eval EXPRESSION, :ast, :format, "
                    ":memory, :clear, :quit, :exit"
                )
            elif command == ":clear":
                lines, memory = [], Memory()
            elif command == ":memory":
                write(inspect_json(memory.values))
            elif command == ":ast":
                write(inspect_json(parse_source("".join(lines))))
            elif command == ":format":
                source = format_source("".join(lines))
                lines = [source]
                write(source.rstrip())
            elif command in {":run", ":eval"}:
                text = "".join(lines)
                if command == ":eval":
                    compiled = compile_expression(
                        argument, context=text, identity=str(identity), resolver=resolve
                    )
                    memory, outputs = compiled.run(output=write, trace=trace)
                    write(format_value(outputs[0], quote_text=True))
                else:
                    linked = load_module(text, identity=str(identity), resolver=resolve)
                    memory = run_mains(
                        linked, write, plan=argument or None, trace=trace
                    )
            elif command.startswith(":"):
                write("Unknown command; use :help.")
            else:
                lines.append(line + "\n")
        except (PlankalkulError, OSError, ValueError) as error:
            label = error_label(color=write is print and sys.stdout.isatty())
            message = (
                error.diagnostic() if isinstance(error, PlankalkulError) else str(error)
            )
            write(f"{label} {message}")
        except KeyboardInterrupt:
            write("Interrupted; source buffer retained.")
