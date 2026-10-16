# QOSMIC

`qosmic` is a Python command-line interface (CLI) tool for automating the functional size measurement process for hybrid quantum-classical software systems.
It is designed for use in a modern Python development environment and to accelerate research by automating certain steps of the measurement process.

> [!IMPORTANT]
> This project is intended for `uv`. Use `uv sync` to install dependencies and `uv run` to execute project commands.

## Functional Process Identification (CLI)

Use `fpid` with one or more paths to Python files or directories. The paths together define the selected scope; at least one path is required.

```shell
uv run qosmic fpid application/
uv run qosmic fpid src/app.py scripts/
uv run qosmic fpid "path with spaces/app.py"
uv run qosmic fpid --help
```

The command prints the mapping rule, selected-file count, confirmed functional-process (FP) count, and unresolved-call count. Its inventory lists process names, classifications, and definition locations, with evidence locations and an unverified callable-type notice for external services. Unresolved calls are listed with their locations and reasons and are excluded from the FP count.

Locations use `path:line:column`, with one-based lines and zero-based UTF-8 byte columns. Syntax-error diagnostics retain Python's one-based positions.

A successful analysis exits with code `0`, including when there are no FPs or some calls remain unresolved. Analysis failures print structured issue diagnostics to stderr and exit with code `1`, without a partial inventory. Omitting the required paths is a usage error and exits with code `2`.

## Functional Process Identification (Python API)

The same analysis is available as a Python API.
The analysis uses only the Python abstract syntax tree (`ast`): it does not execute any scripts, import any dependencies of the software being measured, or install any quantum framework.

```python
# Example: Identifying functional processes in a Python project
from pathlib import Path

from qosmic import AnalysisError, analyze_functional_processes

try:
    result = analyze_functional_processes([
        Path("application/"),
        Path("scripts/experiment.py"),
    ])
except AnalysisError as error:
    for issue in error.issues:
        print(issue.code, issue.path, issue.message)
else:
    print("Rule:", result.rule_id)
    print("Identified FPs:", result.confirmed_fp_count)
    for fp in result.functional_processes:
        print(fp.name, fp.classification, fp.definition)
        for evidence in fp.evidence:
            print(evidence.location, evidence.expression, evidence.kind)
    for unresolved in result.unresolved_calls:
        print("To resolve:", unresolved.evidence.expression, unresolved.reason)
```

### Script Scope

The scope is exactly the set of selected `.py` files, after recursively expanding directories. Paths are absolute, deduplicated, and sorted. An import never expands this scope; an imported module is analyzed only if its file is already part of the selection.

When discovering subdirectories, the analysis ignores hidden directories, `venv`, `env`, `ENV`, `__pycache__`, `build`, `dist`, and environments identified by `pyvenv.cfg`. It follows neither directory links (including Windows junctions) nor discovered file links. Tests are included when they fall within the scope. An explicitly provided file may be inside an excluded directory or be a file link; its target path is then used. Explicitly provided directory links are rejected.

### Fixed Mapping Rule

The non-configurable rule `python-functions-and-methods-v1` distinguishes **implemented callables**, **external services**, and **excluded constructs**.

Implemented callables are named function and method definitions within scope, each counted once regardless of whether it is called. External services are imported targets explicitly called or used as decorators; aliases and repeated references are grouped by target. Their callable type remains unverified, so an external constructor may be counted as a service.

Excluded constructs are anonymous functions, Python built-ins, class declarations, and recognized class-construction calls. Constructor method definitions remain implemented callables. Analysis is syntactic: function bodies, parameter defaults, and conditional branches are traversed regardless of reachability, while annotations and type alias values are omitted.

Lambda bodies are traversed, but calls through assigned variables remain unresolved, including variables directly assigned a lambda. Assignment aliases are not inferred.

### Results and Resolution Limits

The immutable `AnalysisResult` separates the **FP inventory** from **unresolved calls**. Each `FunctionalProcess` carries its identity, classification, type-verification status, and source evidence. `CallEvidence` identifies the expression and lexical scope of a call or decorator reference. Source locations use one-based lines and zero-based UTF-8 byte columns; definition identities depend on the file, qualified name, and position.

**Static resolution** uses lexical bindings and imports between selected files, including re-exports and methods qualified by their class or its `self`/`cls` receiver. External relative imports require selected package initializers for normalization. **Runtime-dependent resolution** remains unresolved when source bindings are ambiguous or require data-flow or dynamic-dispatch inference. Enclosing bindings affected by `global`/`nonlocal` writes are invalidated conservatively. Runtime mutation, generated wrappers, and implicit protocol calls are not simulated.

`confirmed_fp_count` counts only inventory entries; `has_unresolved_calls` signals omitted targets. A result without unresolved calls still carries the limitations of static resolution and unverified external types. **Input failures**, including an empty scope or unreadable or invalid source, raise `AnalysisError` with structured `AnalysisIssue` records and return no partial measurement. Syntax-error positions follow Python's one-based `SyntaxError` conventions.

## Contributing

### Setup with [`uv`](https://docs.astral.sh/uv/)

<details>
<summary>Instructions for uv</summary>

#### 1) Install dependencies

```bash
uv sync --group dev
```

#### 2) Run the tests

```bash
uv run pytest tests/
```

#### 3) Run quality hooks

```bash
uv tool install pre-commit
uvx pre-commit install
uvx pre-commit run --all-files
```

> [!TIP]
> If you prefer not to install `pre-commit` globally, you can replace `uvx pre-commit ...` with an equivalent command in an environment where `pre-commit` is already installed.

</details>

## Common Usage

- **Development**: work in `src/` for application code and in `tests/` for unit tests.
- **Tests**: run the tests with pytest using `uv run pytest tests/` to check that your code works as expected.
- **Quality**: `pre-commit` hooks run automatically at commit time, with Ruff as the formatter and linter.
- **CI**: on every push to `main` or `dev`, and on every pull request, tests run automatically on GitHub Actions to ensure that merged code passes them.
- **Documentation**: add comments and docstrings (Google Style) to explain how your code works, especially if you work on a team.
- **Type hints**: use type annotations to make code easier for peers and AI to read, if you use AI.

## Additional Resources

### Development Tools

- [pytest documentation](https://docs.pytest.org/en/stable/)
- [pre-commit documentation](https://pre-commit.com/)
- [Ruff documentation](https://docs.astral.sh/ruff/)
- [pre-commit Ruff hooks documentation](https://github.com/astral-sh/ruff-pre-commit)
- [PEP 8 - Style Guide for Python Code](https://www.python.org/dev/peps/pep-0008/)

### Environment Management

- [uv - Documentation](https://docs.astral.sh/uv/)
