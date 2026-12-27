"""Tokenizer for the flattened, one-dimensional notation."""

from __future__ import annotations

from dataclasses import dataclass, field

from .errors import ParseError
from .text import is_surrogate, is_unsupported_emoji


@dataclass(frozen=True)
class Token:
    """A lexical token and its starting location in the source.

    Attributes:
        kind: Parser-facing token category.
        value: Token text, decoded for text literals; EOF uses an empty string.
        line: One-based source line where the token starts.
        column: One-based source column where the token starts.
        start: Zero-based source character offset.
        end: Exclusive offset after the original spelling, before decoding.
    """

    kind: str
    value: str
    line: int
    column: int
    start: int = field(default=0, compare=False)
    end: int = field(default=0, compare=False)


ESCAPES = {
    "\\": "\\",
    "'": "'",
    '"': '"',
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "b": "\b",
    "f": "\f",
    "0": "\0",
}
TWO_CHARACTER_TOKENS = {"=>", "->", "<=", ">=", "!="}
ONE_CHARACTER_TOKENS = set("()[]{},;:+-*/<>=!&|")
ASCII_DIGITS = set("0123456789")
UNICODE_OPERATORS = {
    "⇒": "=>",
    "→": "->",
    "≤": "<=",
    "≥": ">=",
    "≠": "!=",
    "∧": "&",
    "∨": "|",
    "¬": "!",
    "×": "*",
    "÷": "/",
    "−": "-",
    "∈": "IN",
}


def tokenize(source: str) -> list[Token]:
    """Convert source text to tokens and append an explicit EOF token.

    Args:
        source: Complete Plankalkül source text.

    Returns:
        Tokens in source order, ending with exactly one ``EOF`` token.

    Raises:
        ParseError: If the source contains an unrecognized character.
    """
    tokens: list[Token] = []
    index = 0
    line = 1
    column = 1

    while index < len(source):
        start = index
        char = source[index]

        if char.isspace():
            if char in "\r\n":
                if source.startswith("\r\n", index):
                    index += 1
                line += 1
                column = 1
            else:
                column += 1
            index += 1
            continue

        if source.startswith("//", index):
            while index < len(source) and source[index] not in "\r\n":
                index += 1
                column += 1
            continue

        if char == '"':
            raise ParseError("text literals must use single quotes", line, column)

        if char == "'":
            quote = char
            kind = "STRING"
            start_line = line
            start_column = column
            index += 1
            column += 1
            value: list[str] = []
            while index < len(source) and source[index] != quote:
                current = source[index]
                if current in "\r\n":
                    raise ParseError(
                        f"unterminated {kind.lower()} literal",
                        start_line,
                        start_column,
                    )
                if ord(current) < 0x20:
                    raise ParseError(
                        "control characters in text literals must be escaped",
                        line,
                        column,
                    )
                if current == "\\":
                    decoded, consumed = _decode_escape(source, index, line, column)
                    if is_unsupported_emoji(decoded):
                        raise ParseError(
                            "emoji are not supported in text literals",
                            line,
                            column,
                        )
                    value.append(decoded)
                    index += consumed
                    column += consumed
                    continue
                if is_surrogate(current):
                    raise ParseError(
                        "text literals cannot contain Unicode surrogate code points",
                        line,
                        column,
                    )
                if is_unsupported_emoji(current):
                    raise ParseError(
                        "emoji are not supported in text literals",
                        line,
                        column,
                    )
                value.append(current)
                index += 1
                column += 1
            if index >= len(source):
                raise ParseError(
                    f"unterminated {kind.lower()} literal",
                    start_line,
                    start_column,
                )
            index += 1
            column += 1
            tokens.append(
                Token(kind, "".join(value), start_line, start_column, start, index)
            )
            continue

        if char in UNICODE_OPERATORS:
            operator = UNICODE_OPERATORS[char]
            kind = "IDENTIFIER" if operator == "IN" else operator
            tokens.append(Token(kind, operator, line, column, start, index + 1))
            index += 1
            column += 1
            continue

        pair = source[index : index + 2]
        if pair in TWO_CHARACTER_TOKENS:
            tokens.append(Token(pair, pair, line, column, start, index + 2))
            index += 2
            column += 2
            continue

        if pair in {"#t", "#f"}:
            tokens.append(Token("BOOLEAN", pair, line, column, start, index + 2))
            index += 2
            column += 2
            continue

        if char in ONE_CHARACTER_TOKENS:
            tokens.append(Token(char, char, line, column, start, index + 1))
            index += 1
            column += 1
            continue

        if char in ASCII_DIGITS:
            start = index
            start_column = column
            while index < len(source) and source[index] in ASCII_DIGITS:
                index += 1
                column += 1

            is_float = False
            if index < len(source) and source[index] == ".":
                is_float = True
                index += 1
                column += 1
                if index >= len(source) or source[index] not in ASCII_DIGITS:
                    raise ParseError(
                        "floating-point literal requires digits after the "
                        "decimal point",
                        line,
                        start_column,
                    )
                while index < len(source) and source[index] in ASCII_DIGITS:
                    index += 1
                    column += 1

            if index < len(source) and source[index] in "eE":
                is_float = True
                index += 1
                column += 1
                if index < len(source) and source[index] in "+-":
                    index += 1
                    column += 1
                if index >= len(source) or source[index] not in ASCII_DIGITS:
                    raise ParseError(
                        "floating-point literal requires digits in the exponent",
                        line,
                        start_column,
                    )
                while index < len(source) and source[index] in ASCII_DIGITS:
                    index += 1
                    column += 1

            kind = "FLOAT" if is_float else "NUMBER"
            tokens.append(
                Token(kind, source[start:index], line, start_column, start, index)
            )
            continue

        if char.isalpha() or char == "_":
            start = index
            start_column = column
            while index < len(source) and (
                source[index].isalnum() or source[index] == "_"
            ):
                index += 1
                column += 1
            identifier = source[start:index]
            if identifier.startswith("P") and identifier[1:].isdigit():
                while (
                    index + 1 < len(source)
                    and source[index] == "."
                    and source[index + 1] in ASCII_DIGITS
                ):
                    index += 1
                    column += 1
                    while index < len(source) and source[index] in ASCII_DIGITS:
                        index += 1
                        column += 1
            tokens.append(
                Token(
                    "IDENTIFIER", source[start:index], line, start_column, start, index
                )
            )
            continue

        raise ParseError(f"unexpected character {char!r}", line, column)

    tokens.append(Token("EOF", "", line, column, index, index))
    return tokens


def _decode_escape(source: str, index: int, line: int, column: int) -> tuple[str, int]:
    """Decode one backslash escape and return its value and source width."""
    if index + 1 >= len(source):
        raise ParseError("unterminated escape sequence", line, column)
    marker = source[index + 1]
    if marker in ESCAPES:
        return ESCAPES[marker], 2
    if marker not in {"u", "U"}:
        raise ParseError(f"unknown escape sequence \\{marker}", line, column)
    digits = 4 if marker == "u" else 8
    end = index + 2 + digits
    spelling = source[index + 2 : end]
    if len(spelling) != digits or any(
        char not in "0123456789abcdefABCDEF" for char in spelling
    ):
        raise ParseError(
            f"\\{marker} escape requires exactly {digits} hexadecimal digits",
            line,
            column,
        )
    code_point = int(spelling, 16)
    if code_point > 0x10FFFF or 0xD800 <= code_point <= 0xDFFF:
        raise ParseError("escape is not a Unicode scalar value", line, column)
    return chr(code_point), 2 + digits
