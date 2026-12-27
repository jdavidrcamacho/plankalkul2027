"""Errors raised while parsing and executing programs."""

from .ast import SourceSpan


class PlankalkulError(Exception):
    """Base class for language errors."""

    span: SourceSpan | None = None

    def locate(self, span: SourceSpan | None) -> None:
        """Keep the innermost known location while propagating an error."""
        if self.span is None and span is not None:
            self.span = span

    def diagnostic(self) -> str:
        """Render a source location without changing the exception message."""
        if self.span is None:
            return str(self)
        span = self.span
        prefix = f"{span.filename}: " if span.filename else ""
        return f"{prefix}{self} at line {span.line}, column {span.column}"


class ParseError(PlankalkulError):
    """A syntax error with a location in the source program."""

    def __init__(self, message: str, line: int, column: int):
        """Create a syntax error at a one-based line and column.

        Args:
            message: Human-readable description of the syntax problem.
            line: One-based source line.
            column: One-based source column.
        """
        super().__init__(f"{message} at line {line}, column {column}")
        self.message = message
        self.line = line
        self.column = column


class SemanticError(PlankalkulError):
    """An error in the meaning of a syntactically valid program."""


class ModuleError(PlankalkulError):
    """An error while resolving or linking a module graph."""


class ExecutionError(PlankalkulError):
    """An error produced while interpreting a valid program."""
