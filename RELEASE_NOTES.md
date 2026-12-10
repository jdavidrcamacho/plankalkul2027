# Plankalkül 2027 1.0.0

This is the first planned public release on PyPI. It includes the parser,
type checker, interpreter, and bundled standard library. The `plankalkul`
command can run `.plkk` files, open an interactive REPL, format source, and
inspect execution.

Once the release is available on PyPI, install it with Python 3.10 or later:

```console
python -m pip install plankalkul2027
plankalkul --version
plankalkul hello.plkk
```

Plankalkül 1.x preserves the documented behavior of the language, its standard
library, the CLI, and public Python APIs. A 1.x release may add features and
correct behavior that contradicts the documentation. User-visible corrections
will appear in the release notes. Breaking changes to documented interfaces
are reserved for major releases.
