from plankalkul import execute, load_package


def test_load_package_resolves_distributed_plkk_resources():
    linked = load_package("plankalkul", "resources/module_example/main")

    assert execute(linked, [7], plan="Main")[1] == [14]
