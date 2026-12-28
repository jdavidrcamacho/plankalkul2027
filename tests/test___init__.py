import plankalkul


def test_public_api_exports_resolve():
    assert len(plankalkul.__all__) == len(set(plankalkul.__all__))
    for name in plankalkul.__all__:
        assert hasattr(plankalkul, name), name
