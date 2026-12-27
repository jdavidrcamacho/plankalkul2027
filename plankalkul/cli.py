"""Command-line interface for parsing and running files."""

from __future__ import annotations

import argparse
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import NoReturn, Sequence

from .errors import PlankalkulError
from .loader import load
from .output import error_label
from .parser import parse_source
from .runtime import Memory, TraceEvent
from .tooling import format_source, inspect_json, repl, run_mains


class _ArgumentParser(argparse.ArgumentParser):
    """Report CLI failures concisely; full usage remains available with --help."""

    def error(self, message: str) -> NoReturn:
        """Print a diagnostic to stderr and exit with status 2.

        Args:
            message: Argument, loading, or execution failure description.

        Raises:
            SystemExit: Always, with exit status 2.
        """
        label = error_label(color=sys.stderr.isatty())
        self.exit(2, f"{label}{message}\n")


def source_path(value: str) -> Path:
    """Validate and construct a Plankalkül source path.

    Args:
        value: Path text supplied on the command line.

    Returns:
        A path whose suffix is ``.plkk``. Existence is checked when it is read.

    Raises:
        argparse.ArgumentTypeError: If ``value`` does not end in ``.plkk``.
    """
    path = Path(value)
    if path.suffix != ".plkk":
        raise argparse.ArgumentTypeError(
            f"source file must use the .plkk extension: {value}"
        )
    return path


def build_argument_parser() -> argparse.ArgumentParser:
    """Build the command-line argument parser.

    Returns:
        A parser configured for a source path and optional MAIN selection.
    """
    parser = _ArgumentParser(
        prog="plankalkul", description="Run a flattened Plankalkül program"
    )
    try:
        package_version = version("Plankalkul2027")
    except PackageNotFoundError:
        package_version = "unknown (package not installed)"
    parser.add_argument(
        "-v",
        "--version",
        action="version",
        version=f"%(prog)s {package_version}",
    )
    parser.add_argument(
        "source", nargs="?", type=source_path, help="path to a .plkk source file"
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--ast", action="store_true", help="print the parsed AST as JSON"
    )
    modes.add_argument("--format", action="store_true", help="format source to stdout")
    modes.add_argument(
        "--repl", action="store_true", help="start an interactive source buffer"
    )
    formatting = parser.add_mutually_exclusive_group()
    formatting.add_argument(
        "--write", action="store_true", help="with --format, update the source file"
    )
    formatting.add_argument(
        "--check",
        action="store_true",
        help="with --format, return 1 if changes are needed",
    )
    parser.add_argument(
        "--trace",
        action="store_true",
        help="write execution snapshots as JSON to stderr",
    )
    parser.add_argument(
        "--memory",
        action="store_true",
        help="write each MAIN plan's final memory to stderr",
    )
    parser.add_argument(
        "--plan",
        help="run only the named MAIN plan (by default all root MAIN plans run)",
    )
    parser.add_argument(
        "--import-root",
        type=Path,
        help="directory that imported modules must remain within",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Parse command-line arguments and execute one source file.

    Args:
        argv: Arguments excluding the executable name. ``None`` uses
            :data:`sys.argv` through :mod:`argparse`.

    Returns:
        Zero after each declared output has been printed.

    Raises:
        SystemExit: If arguments, source text, inputs, or execution are invalid.
    """
    argument_parser = build_argument_parser()
    arguments = argument_parser.parse_intermixed_args(argv)
    if arguments.source is None and not arguments.repl:
        argument_parser.error("a source file is required unless --repl is used")
    if (arguments.write or arguments.check) and not arguments.format:
        argument_parser.error("--write and --check require --format")
    if (arguments.ast or arguments.format) and (
        arguments.plan or arguments.trace or arguments.memory or arguments.import_root
    ):
        argument_parser.error(
            "AST and formatting modes do not accept execution options"
        )
    if arguments.repl and (arguments.plan or arguments.memory):
        argument_parser.error("use :run NAME or :memory inside the REPL")

    def trace(event: TraceEvent) -> None:
        print(inspect_json(event), file=sys.stderr)

    def memory(name: str, state: Memory) -> None:
        print(inspect_json({"plan": name, "memory": state.values}), file=sys.stderr)

    try:
        if arguments.repl or arguments.ast or arguments.format:
            source = (
                arguments.source.read_text(encoding="utf-8")
                if arguments.source is not None
                else ""
            )
            if arguments.repl:
                root = arguments.import_root or (
                    arguments.source.resolve().parent if arguments.source else None
                )
                repl(
                    source,
                    root=root,
                    filename=arguments.source,
                    trace=trace if arguments.trace else None,
                )
            elif arguments.ast:
                print(inspect_json(parse_source(source)))
            else:
                formatted = format_source(source)
                if arguments.check:
                    return int(formatted != source)
                if arguments.write:
                    if formatted != source:
                        arguments.source.write_text(formatted, encoding="utf-8")
                else:
                    print(formatted, end="")
            return 0
        source_file = load(arguments.source, import_root=arguments.import_root)
        run_mains(
            source_file,
            write=lambda value: print(value, flush=True),
            plan=arguments.plan,
            trace=trace if arguments.trace else None,
            inspect_memory=memory if arguments.memory else None,
        )
    except (OSError, SyntaxError, ValueError, PlankalkulError) as error:
        argument_parser.error(
            error.diagnostic() if isinstance(error, PlankalkulError) else str(error)
        )

    return 0
