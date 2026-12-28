from plankalkul.type_model import common_base, scalar_assignable


def test_numeric_widening_and_storage_compatibility():
    assert common_base("i", "u") == "i"
    assert common_base("f", "i") == common_base("i", "f") == "f"
    assert common_base("b", "i") is None
    assert scalar_assignable("f", "i")
    assert not scalar_assignable("i", "f")
