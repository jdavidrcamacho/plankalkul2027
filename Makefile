.PHONY: help install-plankalkul run-tests build-docs fix-format check-quality install-editor

help:
	@echo "Available targets:"
	@echo "  install-plankalkul    - Install Plankalkül in editable mode."
	@echo "  install-editor        - Test, build, and install the VS Code extension."
	@echo "  build-docs            - Build the English PDF guide."
	@echo "  run-tests             - Run unit tests"
	@echo "  fix-format            - Format Python source and tests"
	@echo "  check-quality         - Check formatting, linting, typing, and docstrings"

install-plankalkul:
	python -m pip install -e .

run-tests:
	poetry run pytest

build-docs:
	poetry run python scripts/check_documentation_links.py
	poetry run python scripts/build_library_reference.py
	latexmk -g -cd -pdf -interaction=nonstopmode -halt-on-error -jobname=Plankalkul-manual documentation/main-eng.tex

fix-format:
	poetry run black plankalkul/ scripts/ tests/
	poetry run isort plankalkul/ scripts/ tests/

check-quality:
	poetry run black --check plankalkul/ scripts/ tests/
	poetry run isort --check-only plankalkul/ scripts/ tests/
	poetry run flake8 --statistics plankalkul/ scripts/ tests/
	poetry run mypy plankalkul/ scripts/ tests/
	poetry run pydocstyle plankalkul/ scripts/

install-editor:
	npm --prefix editors/vscode ci
	npm --prefix editors/vscode test
	npm --prefix editors/vscode run package
	code --install-extension editors/vscode/plankalkul-0.1.1.vsix --force
