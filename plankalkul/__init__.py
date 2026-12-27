"""Parser and interpreter."""

from .ast import SourceSpan
from .errors import ExecutionError, ModuleError, ParseError, SemanticError
from .expressions import compile_expression, evaluate_expression
from .limits import ExecutionLimits
from .loader import ModuleResolver, ModuleSource, load, load_module, load_package
from .parser import Parser, parse, parse_expression, parse_source, syntax_errors
from .runtime import CompiledProgram, Memory, TraceEvent, compile_source, execute
from .semantic import validate

__all__ = [
    "SourceSpan",
    "parse_expression",
    "compile_expression",
    "evaluate_expression",
    "CompiledProgram",
    "compile_source",
    "ExecutionLimits",
    "ExecutionError",
    "Memory",
    "TraceEvent",
    "ModuleError",
    "ModuleResolver",
    "ModuleSource",
    "ParseError",
    "Parser",
    "SemanticError",
    "execute",
    "load",
    "load_module",
    "load_package",
    "parse",
    "parse_source",
    "syntax_errors",
    "validate",
]
