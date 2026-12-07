"""Errors raised while parsing and executing programs."""


class PlankalkulError(Exception):
    """Base class for language errors."""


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
