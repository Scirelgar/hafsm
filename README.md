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
uv run qosmic fpid application/ --output analysis.json
uv run qosmic fpid --help
```

The command prints one indented JSON document to stdout. Use `--output PATH` to save UTF-8 JSON to a file instead, with no stdout output. The parent directory must exist. Existing reports are overwritten, but selected source files cannot be used as output destinations.

The JSON contains `rule_id`, `selected_files` (absolute path strings), `confirmed_fp_count`, `has_unresolved_calls`, `functional_processes`, and `unresolved_calls`. Each functional process includes `identity`, `name`, `classification`, `definition`, `evidence`, and `callable_type_verified`. Definitions are location objects or `null` for external services. Evidence includes `location`, `expression`, `enclosing_scope`, and `kind` (`call` or `decorator`) for both implemented and external processes. Unresolved entries contain `evidence` and `reason` and are excluded from the FP count. An unresolved parameter call can also contain a nonempty `candidates` array, described below. Empty collections are JSON arrays.

Locations are objects containing `path`, `line`, and `column`, with one-based lines and zero-based UTF-8 byte columns. Syntax-error diagnostics retain Python's one-based positions.

A successful analysis exits with code `0`, including when there are no FPs or some calls remain unresolved. Analysis failures print one JSON object, `{"issues": [...]}`, to stderr and exit with code `1`, without a partial inventory or changes to an existing report. Each issue includes `code`, `path`, `message`, `line`, and `column`; absent values are `null`. File-output failures use the same structure with code `output_error` and exit with code `1`. Omitting the required paths is a usage error and exits with code `2`. Help and usage errors retain their standard text formatting.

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
    print(result.to_json())
    Path("analysis.json").write_text(result.to_json() + "\n", encoding="utf-8")
    report = result.to_dict()  # JSON-compatible values for downstream processing.
```

The analyzer continues to return immutable Python records. `to_dict()` converts all nested records to dictionaries, paths to strings, and tuples to arrays, and includes the derived count and unresolved-call flag. `to_json()` returns the same data as indented JSON with Unicode preserved. Both preserve the analyzer's existing ordering. `AnalysisIssue.to_dict()` also provides JSON-compatible diagnostics for Python callers.

### Script Scope

The scope is exactly the set of selected `.py` files, after recursively expanding directories. Paths are absolute, deduplicated, and sorted. An import never expands this scope; an imported module is analyzed only if its file is already part of the selection.

When discovering subdirectories, the analysis ignores hidden directories, `venv`, `env`, `ENV`, `__pycache__`, `build`, `dist`, and environments identified by `pyvenv.cfg`. It follows neither directory links (including Windows junctions) nor discovered file links. Tests are included when they fall within the scope. An explicitly provided file may be inside an excluded directory or be a file link; its target path is then used. Explicitly provided directory links are rejected.

### Fixed Mapping Rule

The non-configurable rule `python-functions-and-methods-v1` distinguishes **implemented callables**, **external services**, and **excluded constructs**.

Implemented callables are named function and method definitions within scope, each counted once regardless of whether it is called. External services are imported targets explicitly called or used as decorators; aliases and repeated references are grouped by target. Their callable type remains unverified, so an external constructor may be counted as a service.

Excluded constructs are anonymous functions, Python built-ins, class declarations, and recognized class-construction calls. Constructor method definitions remain implemented callables. Analysis is syntactic: function bodies, parameter defaults, and conditional branches are traversed regardless of reachability. Annotations and type alias values are excluded from call evidence; supported parameter annotations can supply candidate receiver types without evaluation.

Lambda bodies are traversed, but calls through assigned callable aliases remain unresolved, including variables directly assigned a lambda. Assignment aliases are not inferred. Direct constructor assignments can establish receivers for subsequent method calls as described below.

### Results and Resolution Limits

The immutable `AnalysisResult` separates the **FP inventory** from **unresolved calls**. Each `FunctionalProcess` carries its identity, classification, type-verification status, and source evidence. `CallEvidence` identifies the expression and lexical scope of a call or decorator reference. Source locations use one-based lines and zero-based UTF-8 byte columns; definition identities depend on the file, qualified name, and position.

**Static resolution** uses lexical bindings and imports between selected files, including re-exports and methods qualified by their class or its `self`/`cls` receiver. External relative imports require selected package initializers for normalization. **Runtime-dependent resolution** remains unresolved when source bindings are ambiguous or require data-flow or dynamic-dispatch inference. Enclosing bindings affected by `global`/`nonlocal` writes are invalidated conservatively. Runtime mutation, generated wrappers, and implicit protocol calls are not simulated.

`confirmed_fp_count` counts only inventory entries; `has_unresolved_calls` signals omitted targets. A result without unresolved calls still carries the limitations of static resolution and unverified external types. **Input failures**, including an empty scope or unreadable or invalid source, raise `AnalysisError` with structured `AnalysisIssue` records and return no partial measurement. Syntax-error positions follow Python's one-based `SyntaxError` conventions.

### Constructor Assignments

A direct assignment such as `qc = QuantumCircuit(1)` can establish the receiver for a later call such as `qc.rx(0.1, 0)`. Annotated assignments with a constructor value are supported too; the annotation itself is ignored. The assignment must be directly in a module or function body, the receiver must have exactly one binding, and the method reference must follow the complete assignment in the same lexical scope. A conflicting write or deletion anywhere in that scope invalidates the receiver for all calls. These same restrictions apply to assignments from known call results, described below.

Constructor evidence comes from ordinary classes in selected files, including import aliases and re-exports, or from a small built-in catalog. Source classes must be undecorated, have no class keywords or bases other than the resolved built-in `object`, and define none of `__new__`, `__getattribute__`, or `__getattr__`. Constructor bindings must be unconditional and precede construction; bindings in enclosing scopes must precede the intervening function/class definitions. Selected imported modules are checked independently of the importing file's source positions.

The external constructor catalog contains `qiskit.QuantumCircuit` and `qiskit.circuit.QuantumCircuit`, the public import paths documented by [IBM](https://quantum.cloud.ibm.com/docs/en/api/qiskit/qiskit.circuit.QuantumCircuit), plus [`qiskit.primitives.StatevectorEstimator`](https://quantum.cloud.ibm.com/docs/en/api/qiskit/qiskit.primitives.StatevectorEstimator), [`qiskit.primitives.PrimitiveJob`](https://quantum.cloud.ibm.com/docs/en/api/qiskit/qiskit.primitives.PrimitiveJob), and [`numpy.random.RandomState`](https://numpy.org/doc/stable/reference/random/legacy.html). It is maintained in the analyzer and does not import these dependencies. Other imported callables require explicit return metadata to establish instance types. Selected source definitions take precedence over the catalog.

```python
from qiskit import QuantumCircuit as QC

def build():
    qc = QC(1)
    qc.rx(0.1, 0)
    qc.rz(0.2, 0)
```

This example identifies four FPs: `build`, `qiskit.QuantumCircuit`, `qiskit.QuantumCircuit.rx`, and `qiskit.QuantumCircuit.rz`. External identities retain the resolved import path, and all external entries keep `callable_type_verified=false`: catalog membership supplies receiver provenance without verifying each member. Source-defined methods reuse their implemented FP identities; class construction remains excluded and does not add implicit constructor-method evidence.

Only immediate methods on the assigned receiver are resolved. Conditional/loop/exception initialization, assignment aliases, unpacking, chained assignments, walrus assignments, calls through the instance itself, and cross-scope assigned receivers remain unresolved. Parameter arguments and defaults have the additional inference described below. Runtime attribute mutation and generated wrappers retain the general static-analysis limitations above.

### Parameter Evidence

Parameters of an undecorated named nested function can establish method receivers when the function has at least one supported invocation and every use is a direct call or a supported callback registration. All invocations must establish the same receiver type for that parameter. Returning, aliasing, storing, or passing the function to an unsupported API prevents confirmation. Module-level functions and class methods can have unknown external callers, so their parameter evidence remains candidate-only; the existing special handling of `self` and `cls` is unchanged.

Direct calls support positional-only, positional-or-keyword, keyword-only, and default arguments. Effective values can be known constructor/call-result expressions, preceding unambiguous assignments of those values in the caller's scope, or proven parameters forwarded through acyclic calls. An omitted argument uses its default in the defining scope. An explicit override does not conflict with an unused default. Unknown or conflicting arguments, invalid argument binding, caller-side `*args`/`**kwargs`, parameter writes/deletions, and recursive dependencies keep the target unresolved. Variadic parameters themselves remain unknown. Functions and constructor bindings must satisfy the source-order and unconditional-binding checks above.

Simple, dotted, and quoted class annotations can supply candidate types backed by selected ordinary classes or the constructor catalog. Annotations are never evaluated and supply no runtime call evidence. A supported annotation must agree with the actual argument type before confirmation; an annotation or default alone is insufficient. Other annotation forms, including unions and generics, are unsupported.

The built-in callback model recognizes only `scipy.optimize.minimize` (including import aliases) and its documented objective invocation [`fun(x, *args)`](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.minimize.html). It maps an unknown first argument followed by the elements of a literal `args` tuple, or no extra arguments when `args` is omitted. `fun` and `args` can be positional or keyword arguments. The model accepts an omitted/`None` method or a literal built-in solver name; custom/dynamic methods, tuple variables, starred elements, and keyword unpacking are unsupported. Other callback roles such as `jac`, `hess`, and `callback` are not modeled. Synthetic invocations supply argument provenance without adding call evidence to the objective's FP.

Unresolved parameter method calls expose any supported possible targets through frozen `CallCandidate` records, exported from `qosmic`. Each record has `identity`, `name`, and a tuple of `sources`: `annotation`, `default`, `argument`, or `callback_argument`. `UnresolvedCall.candidates` defaults to an empty tuple. JSON includes the `candidates` key only when nonempty, with entries sorted by identity and sources sorted alphabetically:

```json
"candidates": [
  {
    "identity": "external:qiskit.QuantumCircuit.rx",
    "name": "qiskit.QuantumCircuit.rx",
    "sources": ["annotation", "default"]
  }
]
```

Candidate metadata never adds confirmed call evidence or inventory entries. Source-defined methods may already be counted through their definitions, independently of candidate evidence. External targets retain `callable_type_verified=false`. Calls without candidate evidence retain the original JSON shape.

### Chained Calls and Known Return Types

Methods on call results are resolved recursively when every intermediate receiver type is established. A recognized constructor establishes its own instance type, enabling `QuantumCircuit(1).rx(0.1, 0)`, `RandomState(seed=156).rand(2)`, and immediate methods on selected ordinary class instances. Other callees require an entry in the analyzer's immutable external return-type table. The initial entry maps `qiskit.primitives.StatevectorEstimator.run` to `qiskit.primitives.PrimitiveJob`, following [IBM's documented return type](https://quantum.cloud.ibm.com/docs/en/api/qiskit/qiskit.primitives.StatevectorEstimator). That job supplies the documented [`result()` method](https://quantum.cloud.ibm.com/docs/en/api/qiskit/qiskit.primitives.PrimitiveJob).

```python
from qiskit.primitives import StatevectorEstimator

StatevectorEstimator(seed=156).run(pubs=[]).result()
```

This expression identifies three external FPs: the explicit constructor, `qiskit.primitives.StatevectorEstimator.run`, and `qiskit.primitives.PrimitiveJob.result`. Each source call retains its own expression and location. Return inference creates no synthetic constructor calls or duplicate call evidence. The equivalent `job = estimator.run(...)` followed by `job.result()` is supported under the assignment restrictions above; known call results can also supply parameter arguments and defaults.

Return metadata is matched against resolved external targets, including import aliases, rather than short method names. Selected source bindings take precedence for callees and return types. If a parameter receiver has only candidate evidence, that evidence can flow through known return transitions, retaining its original sources; the chain remains unresolved and adds no confirmed FPs.

Unknown factories, source-defined factory/method bodies and their return annotations, arbitrary attribute values, subscripts, and callable returned objects remain unsupported. The table does not describe the return values of `RandomState.rand()` or `PrimitiveJob.result()`, so methods chained beyond those values remain unresolved. All analysis remains static and neither executes target code nor imports its dependencies.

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
