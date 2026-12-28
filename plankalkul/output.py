"""Text rendering shared by display statements and CLI results."""

from __future__ import annotations

from .errors import ExecutionError


def check_output_size(value: object, remaining: int, quoted: bool = False) -> int:
    """Check display length without constructing a potentially large rendering."""
    if isinstance(value, (list, tuple, set)):
        overhead = 2 + max(0, len(value) - 1) * 2
        if isinstance(value, tuple) and len(value) == 1:
            overhead += 1
        if isinstance(value, set) and not value:
            overhead = 5
        remaining -= overhead
        if remaining < 0:
            raise ExecutionError("output_chars limit exceeded")
        for child in value:
            remaining = check_output_size(child, remaining, True)
        return remaining
    if isinstance(value, str):
        remaining -= len(value)
        if quoted and remaining >= 0:
            remaining -= 2
            for char in value:
                if remaining < 0:
                    break
                remaining -= 1 if char == "'" else len(repr(char)) - 3
    else:
        if type(value) is int:
            # 0.30102 is a lower bound for log10(2).
            minimum = max(0, value.bit_length() - 1) * 30102 // 100000 + 1 + (value < 0)
            if minimum > remaining:
                raise ExecutionError("output_chars limit exceeded")
        remaining -= len(format_value(value))
    if remaining < 0:
        raise ExecutionError("output_chars limit exceeded")
    return remaining


def format_value(value: object, *, quote_text: bool = False) -> str:
    """Render a language value with stable collection ordering.

    Args:
        value: Scalar or structured language value to render.
        quote_text: Quote and escape a top-level string, as CLI results do.
            Display statements leave top-level text unchanged. Nested strings
            are always quoted to make collection elements distinguishable.

    Returns:
        Text without an added trailing newline. Sets use sorted rendered items;
        list and tuple order is preserved. Booleans use True and False.
    """
    if isinstance(value, str):
        if not quote_text:
            return value
        quoted = repr(value)
        escaped = quoted[1:-1]
        if quoted.startswith('"'):
            escaped = escaped.replace("'", "\\'")
        return "'" + escaped + "'"
    if isinstance(value, list):
        return (
            "[" + ", ".join(format_value(item, quote_text=True) for item in value) + "]"
        )
    if isinstance(value, tuple):
        items = ", ".join(format_value(item, quote_text=True) for item in value)
        return f"({items},)" if len(value) == 1 else f"({items})"
    if isinstance(value, set):
        if not value:
            return "set()"
        return (
            "{"
            + ", ".join(sorted(format_value(item, quote_text=True) for item in value))
            + "}"
        )
    try:
        return str(value)
    except ValueError as error:
        raise ExecutionError(
            "integer exceeds the host decimal rendering limit"
        ) from error


def error_label(*, color: bool = False) -> str:
    """Return the standard CLI/REPL error label, optionally in ANSI red."""
    label = "PLANKALKUL ERROR:\n"
    return f"\033[31m{label}\033[0m" if color else label
