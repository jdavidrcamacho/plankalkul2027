import pytest

from plankalkul import ParseError, parse_source
from plankalkul.keywords import RESERVED_WORDS


@pytest.mark.parametrize("name", sorted(RESERVED_WORDS))
@pytest.mark.parametrize(
    "template",
    [
        "{name}()=>(){{}}",
        "TYPE {name}=i FUNC Main()=>(){{}}",
        "IMPORT 'library' {{ {name}=>Local }} FUNC Main()=>(){{}}",
        "IMPORT 'library' {{ Export=>{name} }} FUNC Main()=>(){{}}",
        "IMPORT TYPE 'library' {{ {name}=>Local }} FUNC Main()=>(){{}}",
        "IMPORT TYPE 'library' {{ Export=>{name} }} FUNC Main()=>(){{}}",
        "FUNC Main()=>(){{W1(1)=>{name}{{}}}}",
    ],
)
def test_reserved_words_cannot_be_declared_or_imported(name, template):
    with pytest.raises(ParseError):
        parse_source(template.format(name=name))
