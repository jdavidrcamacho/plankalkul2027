# Plankalkül 2027

[![GitHub Actions](https://github.com/jdavidrcamacho/plankalkul2027/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/jdavidrcamacho/plankalkul2027/actions/workflows/ci.yml)
[![version](https://img.shields.io/badge/dynamic/toml?url=https%3A%2F%2Fraw.githubusercontent.com%2Fjdavidrcamacho%2Fplankalkul2027%2Fmain%2Fpyproject.toml&query=%24.project.version&label=version&color=blue)](pyproject.toml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)
[![license: GPL v3](https://img.shields.io/badge/license-GPLv3-blue.svg)](LICENSE)

Plankalkül 2027 is a modern implementation of Konrad Zuse's Plankalkül programming
language using a practical one-dimensional syntax. It includes a parser,
semantic and type analysis, an interpreter, developer tools, a standard
library, and a VS Code extension.

The implementation started based on the works of
[Bruines (2010)](https://www.cs.ru.nl/bachelors-theses/2010/Bram_Bruines___0213837___Plankalkul.pdf) and [Hovestar/Plankalkul](https://github.com/Hovestar/Plankalkul) but as we progressed we made many more additions and changes to simplify and modernize the languange.

---
## Documentation

- [English manual](documentation/Plankalkul-manual.pdf): language syntax, types,
  execution, errors, tools, standard-library contracts and full plan catalog,
  historical differences, and known limitations.
- [Example index](examples/README.md).


---
## Installation

Plankalkül 2027 requires Python 3.10 or newer releases. The distribution is named
`Plankalkul2027`, while the command and Python module are named `plankalkul`.

Once you have cloned the repository, you can install it with:

```console
python -m pip install .
plankalkul --version
```

For editable development installation, use:

```console
python -m pip install -e .
```

---
## Quick start

Create `hello.plkk`:

```text
MAIN Hello() => R0[:s] {
    DISPLAY('Hello, world!')
    'done' => R0[:s]
}
```

Run it:

```console
plankalkul hello.plkk
```

Templates use the `.plkk` extension and execute zero-input `MAIN` plans.
See the [English manual](documentation/Plankalkul-manual.pdf) for plans,
registers, imports, types, collections, and loops.

Useful commands:

```console
plankalkul --help
plankalkul --repl
plankalkul example.plkk --ast
plankalkul example.plkk --format
```

See the [English manual](documentation/Plankalkul-manual.pdf) for all options.

---
## Editor support

##### VS Code

The local [VS Code extension](editors/vscode/README.md) provides syntax
highlighting, bracket matching, and comment toggling for `.plkk` files.
It can be installed with the command

```console
make install-editor
```
##### Gedit

A syntax highlighting file for Gedit is also available [here](editors/gedit/plankalkul.lang). To use it you need to copy it to the correct folder. First find your GtkSourceView version
Check your system directory to see which version Gedit is actually using by running this command in your terminal:

```console
ls -d /usr/share/gtksourceview-*
```

The output will list the installed versions, such as /usr/share/gtksourceview-3.0, /usr/share/gtksourceview-4, or /usr/share/gtksourceview-5.

Once you know your version, create the corresponding hidden folder in your home directory. For example, if you saw gtksourceview-4 in the previous step, run:

```console
mkdir -p ~/.local/share/gtksourceview-4/language-specs/
```

Just replace the 4 with 3.0 or 5 based on your system, move your `plankalkul.lang` file, close all open Gedit windows, and reopen Gedit to apply the changes.

---
## Development

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup, project-specific
change requirements, and merge-request guidance. Install Poetry and the project
dependencies, then run:

```console
poetry install --all-groups
make run-tests
make check-quality
```

Use `make help` for the complete command list. Run all example fixtures with
`poetry run python scripts/run_examples.py`.

---
## Roadmap

The long-term goal is a modernized implementation of the Plankalkül language starting by using the ideas used in the version known as [Plankalkül 2000](https://www.researchgate.net/publication/250809396_Plankalkul_The_First_High-Level_Programming_Language_and_its_Implementation), followed by the more distinctive list, set, and predicate
features described by Zuse and formalised by Bruines.

Sections 1 through 12 are complete. Sections 10 and 11 track the
remaining tooling and standard-library work required before a public 1.0
release in section 13. Section 14 contains optional post-1.0 historical research.

### 1. Strengthen the current language core

- [x] Enforce the roles of `V` inputs, mutable `Z` intermediates, and `R` results.
- [x] Add type checking for Boolean, numeric, generic, and array annotations.
- [x] Require integer bounds passed to `W1` to be non-negative.
- [x] Validate every dimension of nested arrays, define empty-array dimension
semantics, and reject ragged arrays, invalid dimensions, and negative indexes.
- [x] Add floating-point source literals and define their lexical syntax.
- [x] Define floating-point representation and arithmetic semantics, including
precision, rounding, underflow, overflow, and non-finite values such as infinity
and `NaN`.
- [x] Add `<=`, `>=`, `!=`, Boolean conjunction and disjunction, and `N(ARRAY)`.
- [x] Replace the current approximate `W` behaviour with guarded repetition and
an explicit `FIN` termination statement.
- [x] Document any intentional differences from historical Plankalkül introduced by chapter 1.

### 2. Add plans and function calls

- [x] Allow a template to contain multiple numbered or named plans.
- [x] Add plan calls, multiple return values, and call-by-value arguments.
- [x] Give each invocation its own local memory frame.
- [x] Type-check plan-call arguments and return values against plan signatures.
- [x] Initially prohibit recursion, matching the documented language.
- [x] Document any intentional differences from historical Plankalkül introduced by chapter 2.

### 3. Expand the structural type system

- [x] Add fixed-width bit vectors such as `8.0`.
- [x] Implement two's-complement arithmetic and defined overflow behaviour.
- [x] Add heterogeneous tuples, arrays of tuples, and tuples containing arrays.
- [x] Define `c` as a non-emoji Unicode-scalar character type and add `s` for
strings.
- [x] Design and implement text support, including the meaning of `c`, Unicode
character representation, character and string literals, escape syntax, string
storage, indexing, length, comparison, concatenation, and Python/CLI
interoperability.
- [x] Use a Unicode 17 text profile that rejects emoji pictographs and emoji-only
sequence components while retaining multilingual text.
- [x] Enforce a consistent current annotation for every variable throughout a plan.
- [x] Add static symbolic shape constraints across assignments, comparisons, and
plan signatures while retaining runtime checks for input-dependent dimensions.
- [x] Add definite-assignment analysis for `Z` registers across blocks,
conditionals, and loops so potentially uninitialized reads can be rejected
before execution.
- [x] Add natural/unsigned integer types or numeric refinement annotations for
general non-negative constraints.
- [x] Consider whole-program type inference; retain explicit plan-interface and
register annotations while using local expression, generic, and shape inference.
- [x] Document any intentional differences from historical Plankalkül introduced by chapter 3.
- [x] Add `ARRAY<m*T>(size, initializer)` and multidimensional constructors,
including empty arrays and independent copies of nested initializers.
- [x] Defer result storage until its observable dimensions are known. Bind sizes
from constructed values, preserve fixed shapes, and reject unresolved outputs.

### 4. Declaration kinds and CLI execution

- [x] Require `CONS`, `FUNC`, `PLAN`, or `MAIN` on every declaration.
- [x] Export only CONS and FUNC; keep PLAN private to its module.
- [x] Reference zero-input, float-result constant plan values without parentheses.
- [x] Run zero-input main plans in source order and print their results.
- [x] Allow `--plan` to select one main plan; remove the old CLI input field.
- [x] Update libraries, examples, tests, editor support, and the English PDF guide.

### 5. Complete structured iteration

- [x] Implement `W0` through `W5`.
- [x] Add lexically scoped loop variables and reliable nested-loop behaviour.
- [x] Support ascending, descending, and bounded iteration.
- [x] Add forward and reverse traversal of sequences.
- [x] Document any intentional differences from historical Plankalkül introduced by chapter 5.

### 6. Add lists, sets, and predicates

- [x] Add membership, universal quantification, and existential quantification.
- [x] Support selecting one matching element or all matching elements.
- [x] Distinguish sets from sequences that preserve order and duplicates.
- [x] Add dynamic list operations `LENGTH`, `FIRST`, `LAST`, `MINIMUM`,
`MAXIMUM`, `INSERT`, and `CONCAT`.
- [x] Define a readable linear ASCII syntax for the original mathematical operators.
- [x] Document any intentional differences from historical Plankalkül introduced by chapter 6.

### 7. Add modules and cross-file plan imports

- [x] Define an explicit import grammar, including where imports may appear,
quoted relative paths, selective imports, and required local names.
- [x] Define module identity and deterministic path resolution, including
`.plkk` extension handling, canonical paths, and a configurable project or
import root.
- [x] Define a safe import-root policy for absolute paths, `..` traversal, and
symbolic links so loaders cannot unintentionally escape a configured project.
- [x] Add a filesystem-aware loader API while keeping `parse()` and
`parse_source()` free of implicit filesystem access, and let embedders provide a
resolver for virtual or in-memory modules.
- [x] Define plan visibility and export rules, and use required local import
names to reject or disambiguate duplicate plan names.
- [x] Load each canonical module once, support nested and diamond-shaped import
graphs, and reject direct or indirect cycles with a diagnostic showing the
complete cycle.
- [x] Resolve and type-check calls across module boundaries while preserving
call-by-value arguments, multiple results, isolated invocation frames, generic
types, and symbolic dimensions.
- [x] Define root-module and entry-plan behaviour for the CLI and Python API,
including whether an imported plan may be selected directly as an entry point.
- [x] Produce source-aware diagnostics for missing or inaccessible files,
invalid extensions, name collisions, and cycles, identifying the importing
file, imported path, and relevant plan name.
- [x] Add examples and conformance tests for importing `Factorial`, nested and
diamond imports, local names, collisions, missing files, and cyclic dependencies.
- [x] Define caching and reload semantics, and ensure imported `.plkk` resources
are included correctly when applications are packaged or distributed.
- [x] Document the module system and any intentional differences from
historical Plankalkül introduced by chapter 7.

### 9. Complete named structural types and restrictions

- [x] Define source syntax for named structural types and reusable aliases over
scalars, tuples, arrays, dynamic lists, and finite sets.
- [x] Define user-declared restrictions and their relationship to existing
refinements such as `u`, including where checks are static or runtime-dependent.
- [x] Define type visibility across modules and selective imports without
silently changing the chapter 7 plan-import rules.
- [x] Resolve aliases in plan signatures, register annotations, generics, and
symbolic shapes, and reject duplicate, unknown, or cyclic type declarations.
- [x] Preserve type names in diagnostics while checking their expanded
structural contracts at Python and CLI boundaries.
- [x] Add examples and tests for nested named structures, restricted values,
cross-module use, invalid cycles, and failed runtime restrictions.
- [x] Document the relationship to historical Plankalkül type constructions
and every intentional difference introduced by chapter 9.
- [x] Preserve array-element and whole-array restriction scope through aliases,
nested arrays, indexed access, and type imports.
- [x] Require consistent recursive restrictions across complete annotations of
each register. Indexed access retains its established storage contract; values
remain structurally compatible between different registers and plan interfaces.
- [x] Support component-by-component construction of restricted results. Track
incomplete components, check whole-value predicates on completion, validate
subsequent mutations, and reject incomplete publication or call results.

### 10. Improve tooling and distribution

- [x] Add Unicode operator aliases, an AST viewer, a formatter, and a REPL.
- [x] Add execution tracing and memory inspection.
- [x] Add `DISPLAY(expression)` for output during execution, including loops.
Define text and collection formatting, preserve execution order and final CLI
result printing, and provide Python output callbacks, documentation, and tests.
- [x] Provide editor highlighting or language-server support for `.plkk` templates.
Implemented as a locally installable VS Code syntax-highlighting extension.
- [x] Add continuous integration for tests, examples, quality checks, coverage,
and tagged package builds.
- [x] Test supported Python versions (3.10 through 3.14) in CI. Run unit
tests and examples on each, and verify installation, CLI version reporting,
and packaged resource loading from a built wheel outside the checkout.
Extend the matrix when a new stable Python version is released.
- [x] Convert invalid UTF-8 source decoding failures into contextual
`ModuleError` diagnostics for root and imported files, preserving nested import
context and reporting CLI errors without a traceback.
- [x] Add a license.
- [x] Add contribution guidance.
- [x] Provide `make build-docs` for the English PDF guide.
- [x] Check complete standard-library reference coverage and freshness in CI.
- [x] Add general documentation link checking and publish the PDF as a CI artifact.
- [x] Use `Plankalkul2027` as the distribution name; keep the `plankalkul`
command and module.
- [x] Document modern tooling and Unicode aliases as repository extensions.

### 11. Improve plankalkul libraries

- [x] Create library for sorting algorithms at `stdlib/sorting.plkk`.
    - [x] Implement bubble sort.
    - [x] Implement selection sort.
    - [x] Implement insertion sort.
    - [x] Implement heap sort using iterative sift-down.
    - [x] Implement iterative bottom-up merge sort.
    - [x] Implement iterative quicksort with an explicit stack of index ranges.
    - [x] Implement counting sort for integers with a bounded value range.
    - [x] Implement radix sort for nonnegative integers with exact digit extraction.
- [x] Complete the constants module at `plankalkul/resources/stdlib/constants.plkk`.
    - [x] Add all mathematical constants from the Wikipedia references.
    - [x] Add all physical constants from the Wikipedia reference.
- [x] Improve/add/rename operations at `stdlib/geometry.plkk`.
    - [x] Add operations for area, perimeter, and volume of common shapes.
- [x] Improve/add/rename lists operations at `stdlib/lists.plkk`.
    - [x] Add operations for reverse, slice, search, count, and remove duplicates.
- [x] Create library for string operations at `stdlib/strings.plkk`.
    - [x] Add operations for find, replace, split, join, and trim.
- [x] Create library for sets operations at `stdlib/sets.plkk`.
    - [x] Add operations for union, intersection, difference, and subset checking.
- [x] Create library for mathematical operations at `stdlib/math.plkk`.
    - [x] Add factorial, absolute value, integer powers, square root, and approximate equality.
    - [x] Add natural logarithm, and base-10 logarithm (`Ln`, `Log`).
    - [x] Add minimum, maximum, and range clamping (`Min`, `Max`, `Clamp`).
    - [x] Add rounding operations with explicit rounding rules (`Floor`, `Ceil`, `Round`, `Trunc`).
    - [x] Add integer remainder (`Mod`), greatest common divisor (`Gcd`), and least common multiple (`Lcm`).
    - [x] Add trigonometric operations in radians (`Sin`, `Cos`, `Tan`).
    - [x] Add numerically stable hypotenuse calculation (`Hypot`).
    - [x] Add logarithms with an arbitrary valid base (`LogBase`).
- [x] Create library for statistics operations at `stdlib/statistics.plkk`.
    - [x] Add operations for mean, median, mode, variance, and standard deviation.
- [x] Create library for matrices and vectors operations at `stdlib/linear-algebra.plkk`.
    - [x] Add operations for vector addition, dot product, matrix addition transpose, and multiplication.
- [x] Document any intentional differences from historical Plankalkül introduced by chapter 11.
- [x] Complete the chapter 11 release milestone.

### 12. Improve language

- [x] Use "main plan" for `MAIN` declarations. A template can contain four
plan kinds: public, constant, private, and main.
- [x] Require an empty parameter list in constant plan declarations, for example
`CONS Pi() => R0[:f] { 3.14 => R0[:f] }`. Constant values remain bare references
inside public, private, and main plans, for example `Pi - 0.14`.
- [x] Require declared plan names to start with a capital letter, for example
`MAIN RoundPi`, not `MAIN roundPi`.
    - [x] Allow imported plans to use local names beginning with either lowercase
    or uppercase letters, for example `IMPORT 'math' {Factorial => calculateFactorial}`.
- [x] Document any intentional differences from historical Plankalkül introduced by chapter 12.
- [x] Bump plankalkul version to 0.12.0.

### 13. Publish Plankalkul 1.0 on PyPI

- [x] Confirm that sections 1–12 are complete.
- [ ] Define the compatibility guarantees for version 1.0.
- [ ] Confirm that `plankalkul2027` is available on PyPI and TestPyPI or that
  the maintainers control the existing projects. Keep `plankalkul` as the
  installed command and Python import name.
- [ ] Set the release version to `1.0.0` in `pyproject.toml`, update the
  lock file and any version references, and prepare release notes.
- [ ] Review the package metadata, including the license, project links,
  supported Python versions, and runtime dependencies. Verify that `regex`
  can be installed from PyPI on the supported Python versions and platforms.
- [ ] Build a wheel and source distribution in CI. Install Twine in the
  release job and run `twine check --strict dist/*`. Verify that both
  artifacts install in clean environments outside the checkout and include
  the grammar, bundled standard library, and `plankalkul` command.
- [ ] Configure PyPI and TestPyPI Trusted Publishers for the GitHub Actions
  workflow, using a pending publisher for each new project. Use separate
  GitHub environments for each index. Publish the artifacts from the build
  job with the PyPA publishing action and grant `id-token: write` only to
  the publishing jobs. Restrict production publishing to protected release
  tags. [PyPI Trusted Publishing guide](https://docs.pypi.org/trusted-publishers/using-a-publisher/)
- [ ] Publish a release candidate such as `1.0.0rc1` to TestPyPI. Install
  the candidate from TestPyPI in a fresh virtual environment with its runtime
  dependencies installed from PyPI. Smoke-test `plankalkul --version`, a
  representative program, the REPL, and a standard-library import.
- [ ] Tag `v1.0.0` after CI and the TestPyPI rehearsal pass. Publish the
  validated wheel and source distribution for that tag to PyPI, then verify
  `python -m pip install plankalkul2027==1.0.0` and the CLI from a clean
  virtual environment.
- [ ] Update the README to show `python -m pip install plankalkul2027` for
  users and publish the GitHub release notes after the PyPI install passes.

### 14. Investigate remaining historical extensions

These optional extensions may be investigated after the public 1.0 release;
they are not prerequisites for running or publishing the current language.
[Bruines section 2.9](https://www.cs.ru.nl/bachelors-theses/2010/Bram_Bruines___0213837___Plankalkul.pdf)
identifies both function templates and `W6` outside his formalized subset.

- [ ] Specify plan parameters and function templates, allowing a plan to receive
another plan as an argument. Define signature checking, module visibility,
call-by-value behaviour for data, and enforcement of the existing recursion ban;
add a sourced example of a plan using a supplied predicate or operation.
- [ ] Investigate list-consuming `W6` against Zuse's manuscript before adopting
syntax or semantics. Bruines explicitly leaves its behaviour unformalized;
record whether current list traversal provides an equivalent adaptation or a
distinct operation is needed, with sourced tests for any addition.
- [ ] Document adopted semantics and deliberate differences in the historical
differences guide.
- [ ] Document any intentional differences from historical Plankalkül introduced by chapter 14.
- [ ] Bump plankalkul version to 1.1.0.

---
## AI disclaimer

This project uses AI-assisted development tools.
AI agents handled many tasks, while a human reviewed the output, resolved conflicts, and had the final word on the code in this repository. The human maintainers retain final decision-making authority and responsibility.
