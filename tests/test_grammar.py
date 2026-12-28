from pathlib import Path

from plankalkul.intrinsics import ARITIES


def test_grammar_lists_every_intrinsic():
    grammar = Path(__file__).resolve().parents[1] / "plankalkul/grammar.ebnf"
    rules = grammar.read_text(encoding="utf-8")
    for name in ARITIES:
        assert f'"{name.upper()}"' in rules
