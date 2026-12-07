"""Unicode text policy shared by parsing and runtime validation."""

from __future__ import annotations

import regex

# Unicode 17 properties are provided by the exactly pinned ``regex`` runtime
# dependency. Extended_Pictographic covers pictographs with current or
# potential emoji presentation. The remaining alternatives exclude components
# that can form emoji without themselves being extended pictographs. ZWJ is
# intentionally not rejected because it also has legitimate non-emoji uses;
# without an accepted pictographic base it cannot form an emoji ZWJ sequence.
_UNSUPPORTED_EMOJI = regex.compile(
    r"[\p{Extended_Pictographic}\p{Regional_Indicator}\p{Emoji_Modifier}"
    r"\u20E3\uFE0F\U000E0020-\U000E007F]",
    regex.VERSION1,
)


def is_surrogate(character: str) -> bool:
    """Return whether one code point is in the Unicode surrogate range.

    Args:
        character: One Python string code point.

    Returns:
        Whether ``character`` is not a Unicode scalar value because it is a
        surrogate code point.
    """
    return 0xD800 <= ord(character) <= 0xDFFF


def is_unsupported_emoji(character: str) -> bool:
    """Return whether one scalar is excluded by the non-emoji text profile.

    Args:
        character: One Unicode scalar value.

    Returns:
        Whether the scalar is an extended pictograph or an emoji-only sequence
        component excluded by this language.
    """
    return _UNSUPPORTED_EMOJI.fullmatch(character) is not None


def first_unsupported_emoji(value: str) -> str | None:
    """Return the first emoji-related scalar in text, if one exists.

    Args:
        value: Text to inspect.

    Returns:
        The first unsupported scalar, or ``None`` when the text conforms.
    """
    match = _UNSUPPORTED_EMOJI.search(value)
    return None if match is None else match.group()
