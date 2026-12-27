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

---
## Distribution builds

Poetry resolves the locked development dependencies and builds the release
artifacts in CI. Setuptools is the PEP 517 backend for pip source installs.
Keep both package data declarations in sync. Run `poetry build` and install
both distributions outside the checkout before releasing.

## Publishing 1.0.0 to PyPI

The release is scheduled for January 1, 2027 at 01:00 Lisbon time. Merge the
release branch into `main` first so GitHub uses the scheduled workflow from
its default branch.

1. In GitHub, verify the `pypi` environment has no required reviewers or wait
   timer. If deployment branches are restricted, allow `main`.
2. Create an active tag ruleset for exactly `v1.0.0`. Restrict updates and
   deletions so the validated tag stays fixed. Leave creation available to the
   maintainer pushing the release tag.
3. In [PyPI account publishing](https://pypi.org/manage/account/publishing/),
   add a pending GitHub publisher for project `plankalkul2027`, owner
   `jdavidrcamacho`, repository `plankalkul2027`, workflow `publish.yml`,
   and environment `pypi`.
4. After the merge, fetch `main` and tag the merged commit. Push `v1.0.0`
   explicitly. In the successful tag run of **CI** (`ci.yml`), confirm the
   `plankalkul-v1.0.0-release` artifact exists. The generic
   `plankalkul-distributions` artifact is used for CI installation checks.
5. On **Publish 1.0.0 to PyPI**, choose **Run workflow** on `main` with
   **publish** unchecked to verify the tag artifact before the release.
   The schedule uploads the validated bundle, installs the resulting public
   package in a clean environment, checks the CLI, and publishes the tagged
   `RELEASE_NOTES.md` as a GitHub Release.

If the protected artifact expires before publication, re-run the original
protected tag CI run with all jobs and check the new artifact with the
unchecked workflow dispatch. If GitHub no longer permits reruns, stop and
review recovery with the maintainer. Keep the tag fixed. A rebuild may have
different archive timestamps and must pass all installation checks again.

If the schedule is missed, run the same workflow on `main` with **publish**
checked once the release time has passed. If an attestation service returns
an HTTP 500 before upload, check PyPI for any uploaded files and retry the
failed job if none exist. If PyPI succeeded and a later job failed, rerun
only the failed jobs. Check both PyPI files and the GitHub Release afterward.
