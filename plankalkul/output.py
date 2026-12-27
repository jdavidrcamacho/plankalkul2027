"""Text rendering shared by display statements and CLI results."""

from __future__ import annotations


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
    return str(value)


def error_label(*, color: bool = False) -> str:
    """Return the standard CLI/REPL error label, optionally in ANSI red."""
    label = "PLANKALKUL ERROR:\n"
    return f"\033[31m{label}\033[0m" if color else label
