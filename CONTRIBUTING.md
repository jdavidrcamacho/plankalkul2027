# Contributing to Plankalkül

Thank you for helping improve the language, interpreter, documentation, or
standard library. Keep changes focused and include tests and documentation for
observable behavior.

---
## Development setup

Plankalkül requires Python 3.10 and newer Python 3 releases. Install
[Poetry](https://python-poetry.org/docs/#installation), clone the repository,
and install every dependency group:

```console
poetry install --all-groups
```

Run `make help` to list the supported development commands.

---
## Before submitting a change

Run the checks relevant to the change:

```console
make run-tests
make check-quality
```

Use `make fix-format` before submitting Python changes. Run all example fixtures
with `poetry run python scripts/run_examples.py`. Changes to the VS Code
extension must also pass `make install-editor`.

---
## Language and interpreter changes

- Update the grammar, parser, semantic analysis, type checker, and runtime only
  where the behavior requires it.
- Add tests to the existing module-oriented test files under `tests/`.
- Add or update a small runnable example when it helps teach the feature.
- Update the English learning guide in `documentation/main-eng.tex`.
- Record deliberate departures from historical Plankalkül in
  the English learning guide.
- Run `make build-docs` and review the generated PDF.

---
## Standard-library changes

- Keep library implementations under `plankalkul/resources/stdlib/`.
- Document contracts, restrictions, edge cases, and units in
  `documentation/main-eng.tex`.
- Add one catalog example per exported plan to
  `scripts/library-examples.json`.
- Run `make build-docs`; do not edit generated library-reference files
  manually.
- Add runtime tests and preserve existing inputs unless the documented contract
  explicitly says otherwise.

---
## Documentation changes

Keep the README and other Markdown project documents, English guide, examples,
and generated reference material consistent. Run:

```console
make build-docs
```

The PDF build requires `latexmk` and the LaTeX packages used by the guide.

---
## Merge requests

Explain the problem, the chosen behavior, and how it was verified. Keep commits
focused, avoid unrelated formatting changes, and mention any checks that could
not be run. A merge request is ready when its tests, examples, quality checks,
documentation checks, and applicable editor checks pass in GitHub Actions.
