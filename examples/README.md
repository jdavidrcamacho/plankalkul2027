# Example templates

A `.plkk` file is a **template**. `CONS` defines a **constant plan**, `FUNC` a
**public plan**, `PLAN` a **private plan**, and `MAIN` a **main plan**.

Every public example uses the repository's current `.plkk` syntax. Most templates
include a command and expected output in their opening comments. Runnable
templates provide sample inputs in zero-input main plans. Public plans
remain callable with other inputs through the Python API.

## Included examples

The collection is intentionally small:

- `basics/factorial.plkk` introduces plans, registers, and iteration.
- `control-flow/structured-iteration.plkk` demonstrates all numbered loops.
- `data-structures/array-construction.plkk` builds arrays from runtime sizes.
- `data-structures/collections-and-predicates.plkk` covers lists, sets, and selection.
- `data-structures/named-types.plkk` covers aliases and value restrictions.
- `text/display.plkk` demonstrates immediate text output.
- `modules/use-factorial.plkk` and its helper show selective imports.
- `multiple-plans/arithmetic.plkk` shows plan selection and multiple results.

Run all standalone cases with `poetry run python scripts/run_examples.py`.
Matching inputs and expected
results live under `tests/fixtures/`.
