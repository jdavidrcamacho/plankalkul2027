import pytest

from plankalkul import ParseError
from plankalkul.lexer import tokenize


def test_lexer_recognizes_new_comparison_and_logical_operators():
    tokens = tokenize("<= >= != & |")

    assert [(token.kind, token.value) for token in tokens] == [
        ("<=", "<="),
        (">=", ">="),
        ("!=", "!="),
        ("&", "&"),
        ("|", "|"),
        ("EOF", ""),
    ]


def test_lexer_recognizes_historical_dotted_plan_identifiers():
    tokens = tokenize("P1 P1.1 P12.3.4 Named")

    assert [(token.kind, token.value) for token in tokens] == [
        ("IDENTIFIER", "P1"),
        ("IDENTIFIER", "P1.1"),
        ("IDENTIFIER", "P12.3.4"),
        ("IDENTIFIER", "Named"),
        ("EOF", ""),
    ]


def test_lexer_distinguishes_integer_and_floating_point_tokens():
    tokens = tokenize("1 2.0 3e4 5.0E-2")

    assert [(token.kind, token.value) for token in tokens] == [
        ("NUMBER", "1"),
        ("FLOAT", "2.0"),
        ("FLOAT", "3e4"),
        ("FLOAT", "5.0E-2"),
        ("EOF", ""),
    ]


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("'first line\nsecond line'", "unterminated string literal"),
        ("'unfinished\\", "unterminated escape sequence"),
    ],
)
def test_reports_unterminated_text_lexemes(source: str, message: str):
    with pytest.raises(ParseError, match=message):
        tokenize(source)
