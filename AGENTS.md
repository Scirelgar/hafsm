# Repository Guidelines

## Project Structure & Module Organization

This repository is a Python CLI tool that helps automate functional size measurement process according to a hardcoded set of mapping rules. No asset directory currently exists. Dependency metadata and pytest configuration belong in `pyproject.toml`, with resolved versions in `uv.lock`. GitHub Actions workflows live in `.github/workflows/`.

## Build, Test, and Development Commands

Use Python 3.14 or newer and run commands from the repository root:

- `uv sync --locked --group dev`: install the locked application and development dependencies, matching CI.
- `uv run pytest tests/`: execute all unit tests.
- `uv run ruff check .`: check Python code for lint errors.
- `uv run ruff format .`: format Python code consistently.
- `uvx pre-commit install`: install Git hooks locally.
- `uvx pre-commit run --all-files`: run the configured Ruff lint and formatting hooks; these can modify files.

There is no separate build command configured. When changing dependencies, update `pyproject.toml` and regenerate `uv.lock` with `uv lock`.

## Coding Style & Naming Conventions

Use four-space indentation, `snake_case` for modules, functions, and variables, and `PascalCase` for classes. Follow Ruff formatting and lint rules; no custom Ruff configuration is currently defined. Add type annotations and concise Google-style docstrings for public functions. Keep application logic in `src/` and test code in `tests/`.

## Testing Guidelines

Use pytest with files named `test_*.py`, functions named `test_*`, and optional classes named `Test*`. Pytest adds `src/` to its import path, so tests can use imports such as `from main import sum`. Parametrize related inputs, including boundary cases, and add regression tests for bug fixes. No coverage threshold is configured. Run the full suite before submitting changes; CI uses Python 3.14.

## Commit & Pull Request Guidelines

Git history currently contains only `Initial commit`, so no established commit convention exists. Use short, imperative subjects describing one focused change. Pull requests should explain the change, link relevant issues, and report validation commands and results. Update documentation when behavior or setup changes, and ensure applicable CI checks pass before merging.

## Resources

[typer](https://typer.tiangolo.com/) - CLI framework used for argument parsing, help, and validation.
[typer testing](https://typer.tiangolo.com/tutorial/testing/) - testing guide for Typer applications.
[pytest](https://docs.pytest.org/en/stable/) - testing framework for Python.
