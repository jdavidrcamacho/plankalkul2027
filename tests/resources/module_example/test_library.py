from plankalkul import execute, load_package


def test_double():
    library = load_package("plankalkul", "resources/module_example/library")
    assert execute(library, [-7], plan="Double")[1] == [-14]
