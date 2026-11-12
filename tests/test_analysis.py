"""Behavioral tests for the fixed functional-process mapping rule."""

from dataclasses import FrozenInstanceError
from pathlib import Path
from textwrap import dedent

import pytest

from qosmic import AnalysisError, FP_RULE_ID, analyze_functional_processes


def write_source(root: Path, name: str, source: str) -> Path:
    """Write a source fixture and return its path."""
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dedent(source).lstrip("\n"), encoding="utf-8")
    return path


def by_name(result):
    return {process.name: process for process in result.functional_processes}


def test_definitions_recursion_and_repeated_calls(tmp_path):
    path = write_source(
        tmp_path,
        "program.py",
        """
        def unused():
            pass
        def outer():
            def inner():
                inner()
            inner()
            inner()
        async def service():
            outer()
        outer()
        """,
    )
    result = analyze_functional_processes([path])
    processes = by_name(result)
    assert result.rule_id == FP_RULE_ID
    assert result.confirmed_fp_count == 4
    assert not result.has_unresolved_calls
    assert set(processes) == {"unused", "outer", "outer.inner", "service"}
    assert processes["unused"].evidence == ()
    assert len(processes["outer.inner"].evidence) == 3
    assert len(processes["outer"].evidence) == 2
    assert processes["outer.inner"].definition.line == 4
    assert processes["outer.inner"].definition.column == 4
    assert processes["outer.inner"].callable_type_verified
    with pytest.raises(FrozenInstanceError):
        result.rule_id = "custom"


def test_external_aliases_and_decorators_are_deduplicated(tmp_path):
    path = write_source(
        tmp_path,
        "quantum.py",
        """
        import missing_quantum as qml
        from missing_quantum import expval as expectation
        from missing_quantum import decorate
        from missing_quantum import unused
        @qml.qnode(qml.device())
        @decorate
        async def circuit():
            qml.expval()
            expectation()
        circuit()
        """,
    )
    result = analyze_functional_processes([path])
    processes = by_name(result)
    assert set(processes) == {
        "circuit",
        "missing_quantum.qnode",
        "missing_quantum.device",
        "missing_quantum.decorate",
        "missing_quantum.expval",
    }
    assert not result.has_unresolved_calls
    assert len(processes["missing_quantum.expval"].evidence) == 2
    qnode = processes["missing_quantum.qnode"]
    assert qnode.classification == "external"
    assert qnode.definition is None
    assert not qnode.callable_type_verified
    assert qnode.evidence[0].kind == "decorator"
    assert processes["missing_quantum.device"].evidence[0].kind == "call"
    assert processes["circuit"].evidence[0].expression == "circuit()"


def test_classes_methods_receivers_and_constructors(tmp_path):
    path = write_source(
        tmp_path,
        "classes.py",
        """
        class Service:
            def __init__(self):
                self.run()
            def run(self):
                self.run()
            @classmethod
            def create(cls):
                cls.run()
            @staticmethod
            def independent(self):
                self.run()
        Service()
        Service.run(None)
        """,
    )
    result = analyze_functional_processes([path])
    processes = by_name(result)
    assert set(processes) == {
        "Service.__init__",
        "Service.run",
        "Service.create",
        "Service.independent",
    }
    assert len(processes["Service.run"].evidence) == 4
    assert len(result.unresolved_calls) == 1
    assert result.unresolved_calls[0].evidence.enclosing_scope == "Service.independent"


def test_builtins_lambdas_and_annotations(tmp_path):
    path = write_source(
        tmp_path,
        "excluded.py",
        """
        import builtins as b
        from builtins import len as length
        import missing_types as types
        def operation(x: types.input()) -> types.output():
            print(length([]), b.len([]))
        annotation: types.marker() = 0
        type Alias = types.alias()
        (lambda: operation(None))()
        """,
    )
    result = analyze_functional_processes([path])
    assert set(by_name(result)) == {"operation"}
    assert not result.has_unresolved_calls
    assert len(by_name(result)["operation"].evidence) == 1


def test_called_imported_constructor_has_unverified_type(tmp_path):
    path = write_source(tmp_path, "main.py", "from unknown import Service\nService()")
    (process,) = analyze_functional_processes([path]).functional_processes
    assert process.name == "unknown.Service"
    assert not process.callable_type_verified


def test_imports_never_expand_scope_or_execute_code(tmp_path):
    marker = tmp_path / "executed.txt"
    outside = write_source(
        tmp_path,
        "outside.py",
        "def helper():\n    pass\ndef hidden():\n    pass\n",
    )
    main = write_source(
        tmp_path,
        "main.py",
        f"""
        import missing_dependency
        from outside import helper
        open({str(marker)!r}, 'w').write('executed')
        helper()
        """,
    )
    result = analyze_functional_processes([main])
    assert result.selected_files == (main.resolve(),)
    assert set(by_name(result)) == {"outside.helper"}
    assert not marker.exists()
    # Even a malformed dependency cannot affect a measurement outside its scope.
    outside.write_text("this is not valid Python !!!", encoding="utf-8")
    assert analyze_functional_processes([main]) == result


def test_selected_modules_relative_imports_and_reexports(tmp_path):
    write_source(tmp_path, "pkg/__init__.py", "from .worker import work as public")
    worker = write_source(
        tmp_path,
        "pkg/worker.py",
        """
        def work():
            pass
        class Service:
            def run(self):
                pass
        """,
    )
    main = write_source(
        tmp_path,
        "pkg/main.py",
        """
        import pkg.worker as worker
        import pkg.worker
        from pkg.worker import work
        from .worker import work as relative
        from . import worker as local
        from pkg import public
        from pkg.worker import Service
        worker.work()
        pkg.worker.work()
        work()
        relative()
        local.work()
        public()
        Service()
        Service.run(None)
        """,
    )
    result = analyze_functional_processes([tmp_path])
    processes = by_name(result)
    assert set(processes) == {"work", "Service.run"}
    assert processes["work"].definition.path == worker
    assert len(processes["work"].evidence) == 6
    assert len(processes["Service.run"].evidence) == 1
    assert all(item.location.path == main for item in processes["work"].evidence)
    assert not result.has_unresolved_calls


def test_different_definitions_with_same_name_are_not_merged(tmp_path):
    write_source(tmp_path, "a.py", "def run():\n    run()")
    write_source(tmp_path, "b.py", "def run():\n    run()")
    result = analyze_functional_processes([tmp_path])
    assert result.confirmed_fp_count == 2
    assert len({process.identity for process in result.functional_processes}) == 2
    assert all(len(process.evidence) == 1 for process in result.functional_processes)


@pytest.mark.parametrize(
    "source, expected",
    [
        ("def apply(callback):\n    callback()", "callback()"),
        (
            "from lib import factory\nbackend = factory()\nbackend.run()",
            "backend.run()",
        ),
        ("from lib import factory\nfactory()()", "factory()()"),
        ("from lib import *\nrun()", "run()"),
        ("from lib import run\nrun = replacement\nrun()", "run()"),
        ("def run():\n    pass\nalias = run\nalias()", "alias()"),
        ("def run():\n    pass\ndef run():\n    pass\nrun()", "run()"),
        ("import lib\ndef f(lib):\n    lib.run()", "lib.run()"),
        ("def f():\n    global run\n    run()", "run()"),
        ("def f():\n    len = callback\n    len()", "len()"),
    ],
)
def test_unresolved_calls_are_reported_separately(tmp_path, source, expected):
    path = write_source(tmp_path, "dynamic.py", source)
    result = analyze_functional_processes([path])
    assert result.has_unresolved_calls
    (unresolved,) = result.unresolved_calls
    assert unresolved.evidence.expression == expected
    assert unresolved.reason
    assert all(expected != process.name for process in result.functional_processes)


def test_ambiguous_module_names_and_cyclic_reexports(tmp_path):
    write_source(tmp_path, "one/helper.py", "def run():\n    pass")
    write_source(tmp_path, "two/helper.py", "def run():\n    pass")
    write_source(tmp_path, "a.py", "from b import run")
    write_source(tmp_path, "b.py", "from a import run")
    write_source(
        tmp_path, "main.py", "import helper\nfrom a import run\nhelper.run()\nrun()"
    )
    result = analyze_functional_processes([tmp_path])
    assert result.confirmed_fp_count == 2
    assert {call.reason for call in result.unresolved_calls} == {
        "Import matches multiple selected modules",
        "Cyclic source binding",
    }


def test_function_lookup_skips_class_namespace(tmp_path):
    path = write_source(
        tmp_path,
        "lexical.py",
        """
        def run():
            pass
        class Service:
            def run(self):
                pass
            def call(self):
                run()
                self.run()
        """,
    )
    result = analyze_functional_processes([path])
    assert len(by_name(result)["run"].evidence) == 1
    assert len(by_name(result)["Service.run"].evidence) == 1


def test_comprehensions_and_lambdas_have_separate_bindings(tmp_path):
    path = write_source(
        tmp_path,
        "scopes.py",
        """
        from lib import run
        [run() for run in callbacks]
        (lambda run: run())(callback)
        run()
        """,
    )
    result = analyze_functional_processes([path])
    assert len(by_name(result)["lib.run"].evidence) == 1
    assert len(result.unresolved_calls) == 2


def test_defaults_and_unreachable_bodies_are_still_traversed(tmp_path):
    path = write_source(
        tmp_path,
        "bodies.py",
        """
        from lib import prepare, work
        def unused(value=prepare()):
            if False:
                work()
        """,
    )
    result = analyze_functional_processes([path])
    assert set(by_name(result)) == {"unused", "lib.prepare", "lib.work"}


def test_scope_discovery_is_deterministic_and_deduplicated(tmp_path):
    main = write_source(tmp_path, "src/main.py", "def main():\n    pass")
    write_source(tmp_path, "tests/test_main.py", "def test_main():\n    pass")
    ignored = []
    for name in [
        ".hidden",
        ".venv",
        "venv",
        "env",
        "ENV",
        "__pycache__",
        "build",
        "dist",
    ]:
        ignored.append(
            write_source(tmp_path, f"{name}/ignored.py", "def ignored():\n    pass")
        )
    write_source(tmp_path, "custom_env/ignored.py", "def environment():\n    pass")
    (tmp_path / "custom_env/pyvenv.cfg").write_text("home = python", encoding="utf-8")
    result = analyze_functional_processes([tmp_path, main, tmp_path / "src"])
    assert set(by_name(result)) == {"main", "test_main"}
    assert result == analyze_functional_processes([main, tmp_path])
    assert result.selected_files == tuple(sorted(result.selected_files))
    explicit = analyze_functional_processes([tmp_path, ignored[0]])
    assert set(by_name(explicit)) == {"main", "test_main", "ignored"}


def test_discovery_does_not_follow_links(tmp_path):
    root = tmp_path / "scope"
    root.mkdir()
    write_source(root, "main.py", "def main():\n    pass")
    external = tmp_path / "outside"
    write_source(external, "outside.py", "def outside():\n    pass")
    try:
        (root / "linked_directory").symlink_to(external, target_is_directory=True)
        (root / "linked_file.py").symlink_to(external / "outside.py")
    except OSError:
        pytest.skip("Creating symbolic links is unavailable on this host")
    assert set(by_name(analyze_functional_processes([root]))) == {"main"}
    assert set(by_name(analyze_functional_processes([root / "linked_file.py"]))) == {
        "outside"
    }
    with pytest.raises(AnalysisError):
        analyze_functional_processes([root / "linked_directory"])


@pytest.mark.parametrize("selection", [[], ["missing.py"], ["text.txt"], ["empty"]])
def test_invalid_or_empty_scope(tmp_path, selection):
    (tmp_path / "text.txt").write_text("text", encoding="utf-8")
    (tmp_path / "empty").mkdir()
    with pytest.raises(AnalysisError) as caught:
        analyze_functional_processes([tmp_path / path for path in selection])
    assert caught.value.issues[0].code in {
        "invalid_path",
        "unsupported_file",
        "empty_scope",
    }


def test_parse_errors_prevent_partial_measurement(tmp_path):
    write_source(tmp_path, "good.py", "def good():\n    pass")
    syntax = write_source(tmp_path, "bad.py", "def bad(:")
    encoding = tmp_path / "encoded.py"
    encoding.write_bytes(b"# coding: ascii\n\xff")
    with pytest.raises(AnalysisError) as caught:
        analyze_functional_processes([tmp_path])
    issues = caught.value.issues
    assert {issue.code for issue in issues} == {"decode_error", "syntax_error"}
    assert {issue.path for issue in issues} == {syntax, encoding}
    assert next(issue for issue in issues if issue.code == "syntax_error").line == 1


def test_python_source_encoding_is_respected(tmp_path):
    path = tmp_path / "latin.py"
    path.write_bytes(
        "# coding: latin-1\ndef café():\n    pass\ncafé()".encode("latin-1")
    )
    result = analyze_functional_processes([path])
    assert set(by_name(result)) == {"café"}
    assert not result.has_unresolved_calls


def test_unreadable_source_returns_structured_error(tmp_path, monkeypatch):
    path = write_source(tmp_path, "denied.py", "def denied():\n    pass")

    def deny_read(*args, **kwargs):
        raise PermissionError("read denied")

    monkeypatch.setattr("qosmic._scope.tokenize.open", deny_read)
    with pytest.raises(AnalysisError) as caught:
        analyze_functional_processes([path])
    (issue,) = caught.value.issues
    assert issue.code == "read_error"
    assert issue.path == path


def test_repeated_imports_of_the_same_root_still_resolve(tmp_path):
    path = write_source(
        tmp_path,
        "imports.py",
        "import framework.first\nimport framework.second\nframework.first.run()",
    )
    result = analyze_functional_processes([path])
    assert set(by_name(result)) == {"framework.first.run"}
    assert not result.has_unresolved_calls


def test_assigned_lambda_is_excluded_but_its_body_is_analyzed(tmp_path):
    path = write_source(
        tmp_path,
        "lambda.py",
        "from lib import run\ncallback = lambda: run()\ncallback()",
    )
    result = analyze_functional_processes([path])
    assert set(by_name(result)) == {"lib.run"}
    assert len(by_name(result)["lib.run"].evidence) == 1
    (unresolved,) = result.unresolved_calls
    assert unresolved.evidence.expression == "callback()"


def test_global_mutation_prevents_false_resolution_in_other_scopes(tmp_path):
    path = write_source(
        tmp_path,
        "globals.py",
        """
        from lib import run
        def replace():
            global run
            run = callback
        def caller():
            run()
        run()
        """,
    )
    result = analyze_functional_processes([path])
    assert set(by_name(result)) == {"replace", "caller"}
    assert len(result.unresolved_calls) == 2


def test_nonlocal_mutation_prevents_false_resolution(tmp_path):
    path = write_source(
        tmp_path,
        "nonlocals.py",
        """
        def outer():
            from lib import run
            def replace():
                nonlocal run
                run = callback
            run()
        """,
    )
    result = analyze_functional_processes([path])
    assert set(by_name(result)) == {"outer", "outer.replace"}
    assert len(result.unresolved_calls) == 1


def test_assignment_expression_in_comprehension_binds_enclosing_scope(tmp_path):
    path = write_source(
        tmp_path,
        "walrus.py",
        "from lib import run\n[(run := callback) for callback in callbacks]\nrun()",
    )
    result = analyze_functional_processes([path])
    assert result.confirmed_fp_count == 0
    assert len(result.unresolved_calls) == 1


def test_imported_staticmethod_alias_does_not_establish_receiver(tmp_path):
    path = write_source(
        tmp_path,
        "static.py",
        """
        from builtins import staticmethod as static
        class Service:
            def run(self):
                pass
            @static
            def call(self):
                self.run()
        """,
    )
    result = analyze_functional_processes([path])
    assert not by_name(result)["Service.run"].evidence
    assert len(result.unresolved_calls) == 1


def test_unselected_submodules_remain_external_when_parent_is_selected(tmp_path):
    write_source(tmp_path, "pkg/__init__.py", "")
    write_source(
        tmp_path,
        "pkg/main.py",
        """
        from pkg.external import work
        from .external import work as relative
        import pkg.external
        work()
        relative()
        pkg.external.work()
        """,
    )
    result = analyze_functional_processes([tmp_path])
    assert set(by_name(result)) == {"pkg.external.work"}
    assert len(by_name(result)["pkg.external.work"].evidence) == 3
    assert not result.has_unresolved_calls


def test_relative_external_import_without_package_context_is_unresolved(tmp_path):
    path = write_source(tmp_path, "main.py", "from .external import run\nrun()")
    result = analyze_functional_processes([path])
    assert result.confirmed_fp_count == 0
    assert len(result.unresolved_calls) == 1


def test_selected_module_missing_member_is_not_invented_as_external(tmp_path):
    write_source(tmp_path, "helper.py", "")
    write_source(tmp_path, "main.py", "from helper import missing\nmissing()")
    result = analyze_functional_processes([tmp_path])
    assert result.confirmed_fp_count == 0
    assert len(result.unresolved_calls) == 1


def test_calling_self_is_unresolved_instead_of_treated_as_a_constructor(tmp_path):
    path = write_source(
        tmp_path, "main.py", "class Service:\n    def run(self):\n        self()"
    )
    result = analyze_functional_processes([path])
    assert set(by_name(result)) == {"Service.run"}
    assert len(result.unresolved_calls) == 1


def test_wildcard_import_can_shadow_an_explicit_import(tmp_path):
    path = write_source(
        tmp_path, "wildcard.py", "from lib import run\nfrom other import *\nrun()"
    )
    result = analyze_functional_processes([path])
    assert result.confirmed_fp_count == 0
    assert len(result.unresolved_calls) == 1


@pytest.mark.parametrize(
    "imports, expected",
    [
        ("from lib import run\nfrom lib import run", {"lib.run"}),
        ("from lib import run\nfrom other import run", set()),
        ("import lib as run\nimport other as run", set()),
    ],
)
def test_repeated_and_conflicting_import_bindings(tmp_path, imports, expected):
    path = write_source(tmp_path, "imports.py", f"{imports}\nrun()")
    result = analyze_functional_processes([path])
    assert set(by_name(result)) == expected
    assert len(result.unresolved_calls) == (0 if expected else 1)


@pytest.mark.parametrize(
    "write",
    ["run = callback", "del run", "from other import run", "def run():\n    pass"],
)
@pytest.mark.parametrize("declaration", ["global", "nonlocal"])
def test_nested_enclosing_writes_invalidate_binding(tmp_path, declaration, write):
    from textwrap import indent

    mutation = f"{declaration} run\n{write}"
    body = (
        f"def outer():\n    def replace():\n{indent(mutation, '        ')}\n    run()\n"
    )
    if declaration == "global":
        source = "from lib import run\n" + body
    else:
        source = body.replace(
            "def outer():\n", "def outer():\n    from lib import run\n"
        )
    path = write_source(tmp_path, "writes.py", source)
    result = analyze_functional_processes([path])
    assert all(
        process.classification == "implemented"
        for process in result.functional_processes
    )
    (unresolved,) = result.unresolved_calls
    assert unresolved.evidence.expression == "run()"


def test_nested_comprehension_walrus_does_not_mutate_iteration_binding(tmp_path):
    path = write_source(
        tmp_path,
        "nested.py",
        """
        from lib import run, callback
        [[(run := callback) for callback in callbacks] for group in groups]
        run()
        callback()
        """,
    )
    result = analyze_functional_processes([path])
    assert set(by_name(result)) == {"lib.callback"}
    (unresolved,) = result.unresolved_calls
    assert unresolved.evidence.expression == "run()"


@pytest.mark.parametrize(
    "imports, decorator",
    [
        ("import builtins as b", "b.staticmethod"),
        ("from builtins import staticmethod as static", "static"),
    ],
)
def test_staticmethod_aliases_preserve_parameter_uncertainty(
    tmp_path, imports, decorator
):
    path = write_source(
        tmp_path,
        "static.py",
        f"{imports}\nclass Service:\n"
        "    def run(self):\n        pass\n"
        f"    @{decorator}\n"
        "    def call(self):\n        self.run()\n",
    )
    result = analyze_functional_processes([path])
    assert not by_name(result)["Service.run"].evidence
    (unresolved,) = result.unresolved_calls
    assert unresolved.evidence.expression == "self.run()"


def test_rebound_lambda_stays_unresolved_and_both_bodies_are_analyzed(tmp_path):
    path = write_source(
        tmp_path,
        "lambda.py",
        "from lib import first, second\n"
        "callback = lambda: first()\ncallback = lambda: second()\ncallback()",
    )
    result = analyze_functional_processes([path])
    assert set(by_name(result)) == {"lib.first", "lib.second"}
    (unresolved,) = result.unresolved_calls
    assert unresolved.evidence.expression == "callback()"


def test_package_reexport_and_unselected_submodule_remain_distinct(tmp_path):
    write_source(tmp_path, "pkg/__init__.py", "from lib import work as public")
    write_source(
        tmp_path,
        "main.py",
        "from pkg import public\nfrom pkg.external import work\npublic()\nwork()",
    )
    result = analyze_functional_processes([tmp_path])
    assert set(by_name(result)) == {"lib.work", "pkg.external.work"}
    assert not result.has_unresolved_calls


def test_missing_package_attribute_is_not_assumed_to_be_a_submodule(tmp_path):
    write_source(tmp_path, "pkg/__init__.py", "")
    write_source(tmp_path, "main.py", "import pkg\npkg.missing.run()")
    result = analyze_functional_processes([tmp_path])
    assert result.confirmed_fp_count == 0
    assert len(result.unresolved_calls) == 1


def test_selected_relative_module_resolves_without_package_initializer(tmp_path):
    write_source(tmp_path, "helper.py", "def run():\n    pass")
    write_source(tmp_path, "main.py", "from .helper import run\nrun()")
    result = analyze_functional_processes([tmp_path])
    assert set(by_name(result)) == {"run"}
    assert not result.has_unresolved_calls


@pytest.mark.parametrize(
    "imports, constructor, target",
    [
        (
            "from qiskit import QuantumCircuit",
            "QuantumCircuit",
            "qiskit.QuantumCircuit",
        ),
        ("from qiskit import QuantumCircuit as QC", "QC", "qiskit.QuantumCircuit"),
        ("import qiskit as q", "q.QuantumCircuit", "qiskit.QuantumCircuit"),
        (
            "from qiskit.circuit import QuantumCircuit as QC",
            "QC",
            "qiskit.circuit.QuantumCircuit",
        ),
        (
            "import qiskit.circuit as circuit",
            "circuit.QuantumCircuit",
            "qiskit.circuit.QuantumCircuit",
        ),
    ],
)
@pytest.mark.parametrize("annotation", ["", ": missing_annotations.marker()"])
def test_external_constructor_assignments_group_method_evidence(
    tmp_path, imports, constructor, target, annotation
):
    path = write_source(
        tmp_path,
        "circuit.py",
        f"{imports}\n"
        "def build():\n"
        f"    qc{annotation} = {constructor}(1)\n"
        "    qc.rx(0.1, 0)\n"
        "    qc.rz(0.2, 0)\n"
        "    qc.rx(0.3, 0)\n"
        f"    other = {constructor}(1)\n"
        "    other.rx(0.4, 0)\n",
    )
    result = analyze_functional_processes([path])
    processes = by_name(result)
    assert set(processes) == {"build", target, f"{target}.rx", f"{target}.rz"}
    assert result.confirmed_fp_count == 4
    assert not result.has_unresolved_calls
    assert len(processes[target].evidence) == 2
    rx = processes[f"{target}.rx"]
    assert rx.identity == f"external:{target}.rx"
    assert rx.classification == "external"
    assert rx.definition is None
    assert not rx.callable_type_verified
    assert not processes[target].callable_type_verified
    assert [item.location.line for item in rx.evidence] == [4, 6, 8]
    assert all(item.location.column == 4 for item in rx.evidence)
    assert all(item.enclosing_scope == "build" for item in rx.evidence)


@pytest.mark.parametrize("style", ["local", "import", "module", "reexport"])
@pytest.mark.parametrize("bases", ["", "(object)"])
def test_selected_class_instances_reuse_method_identity(tmp_path, style, bases):
    definition = (
        f"class Service{bases}:\n"
        "    def __init__(self):\n"
        "        raise AssertionError('Source must not execute')\n"
        "    def run(self):\n"
        "        pass\n"
    )
    if style == "local":
        prefix, constructor = definition, "Service"
        selection = [tmp_path / "main.py"]
        helper = tmp_path / "main.py"
    else:
        helper = write_source(tmp_path, "pkg/service.py", definition)
        write_source(
            tmp_path, "pkg/__init__.py", "from .service import Service as Public"
        )
        prefix, constructor = {
            "import": ("from pkg.service import Service as S\n", "S"),
            "module": ("import pkg.service as service\n", "service.Service"),
            "reexport": ("from pkg import Public\n", "Public"),
        }[style]
        selection = [tmp_path]
    write_source(
        tmp_path,
        "main.py",
        prefix + "def build():\n"
        f"    first = {constructor}()\n"
        f"    second = {constructor}()\n"
        "    first.run()\n"
        "    second.run()\n"
        f"    {constructor}.run(None)\n",
    )
    result = analyze_functional_processes(selection)
    processes = by_name(result)
    assert set(processes) == {"Service.__init__", "Service.run", "build"}
    assert not result.has_unresolved_calls
    assert processes["Service.__init__"].evidence == ()
    run = processes["Service.run"]
    assert run.definition.path == helper.resolve()
    assert run.classification == "implemented"
    assert run.callable_type_verified
    assert len(run.evidence) == 3


@pytest.mark.parametrize(
    "body, expression",
    [
        ("qc.rx(0.1, 0)\nqc = QC(1)", "qc.rx(0.1, 0)"),
        ("qc.rx(0.1, 0); qc = QC(1)", "qc.rx(0.1, 0)"),
        ("qc = QC(qc.rx(0.1, 0))", "qc.rx(0.1, 0)"),
        ("qc = QC(1)\nqc = QC(2)\nqc.rx(0.1, 0)", "qc.rx(0.1, 0)"),
        ("qc = QC(1)\nqc.rx(0.1, 0)\ndel qc", "qc.rx(0.1, 0)"),
        ("qc = QC(1)\nqc += replacement\nqc.rx(0.1, 0)", "qc.rx(0.1, 0)"),
        ("if flag:\n    qc = QC(1)\nqc.rx(0.1, 0)", "qc.rx(0.1, 0)"),
        ("for item in items:\n    qc = QC(1)\nqc.rx(0.1, 0)", "qc.rx(0.1, 0)"),
        ("while flag:\n    qc = QC(1)\nqc.rx(0.1, 0)", "qc.rx(0.1, 0)"),
        (
            "try:\n    qc = QC(1)\nexcept Exception:\n    pass\nqc.rx(0.1, 0)",
            "qc.rx(0.1, 0)",
        ),
        ("with resource:\n    qc = QC(1)\nqc.rx(0.1, 0)", "qc.rx(0.1, 0)"),
        (
            "match item:\n    case 1:\n        qc = QC(1)\nqc.rx(0.1, 0)",
            "qc.rx(0.1, 0)",
        ),
        ("qc = other = QC(1)\nqc.rx(0.1, 0)", "qc.rx(0.1, 0)"),
        ("qc, other = QC(1)\nqc.rx(0.1, 0)", "qc.rx(0.1, 0)"),
        ("(qc := QC(1))\nqc.rx(0.1, 0)", "qc.rx(0.1, 0)"),
        ("qc: QC\nqc.rx(0.1, 0)", "qc.rx(0.1, 0)"),
        ("qc = QC(1)\nother = qc\nother.rx(0.1, 0)", "other.rx(0.1, 0)"),
        ("Alias = QC\nqc = Alias(1)\nqc.rx(0.1, 0)", "qc.rx(0.1, 0)"),
        ("qc = QC(1)\nqc.rx.__call__(0.1, 0)", "qc.rx.__call__(0.1, 0)"),
        ("qc = QC(1)\nqc()", "qc()"),
        ("qc = QC(1)\ndef use():\n    qc.rx(0.1, 0)", "qc.rx(0.1, 0)"),
        ("def use(qc):\n    qc.rx(0.1, 0)", "qc.rx(0.1, 0)"),
        (
            "def build(QC):\n    qc = QC(1)\n    qc.rx(0.1, 0)",
            "qc.rx(0.1, 0)",
        ),
        (
            "qc = QC(1)\ndef use(qc=qc):\n    qc.rx(0.1, 0)",
            "qc.rx(0.1, 0)",
        ),
        ("QC(1).rx(0.1, 0)", "QC(1).rx(0.1, 0)"),
    ],
)
def test_unsupported_instance_assignments_stay_unresolved(tmp_path, body, expression):
    path = write_source(
        tmp_path, "unsupported.py", "from qiskit import QuantumCircuit as QC\n" + body
    )
    result = analyze_functional_processes([path])
    assert expression in {item.evidence.expression for item in result.unresolved_calls}
    assert "qiskit.QuantumCircuit.rx" not in by_name(result)


@pytest.mark.parametrize(
    "imports",
    [
        "if flag:\n    from qiskit import QuantumCircuit as QC",
        "try:\n    from qiskit import QuantumCircuit as QC\nexcept ImportError:\n    pass",
        "from qiskit import QuantumCircuit as QC\nfrom other import QC",
        "from unknown import QuantumCircuit as QC",
        "from qiskit import make_circuit as QC",
        "from qiskit import QuantumCircuit as QC\nQC = replacement",
    ],
)
def test_uncertain_constructor_bindings_do_not_infer_instances(tmp_path, imports):
    path = write_source(tmp_path, "imports.py", imports + "\nqc = QC(1)\nqc.rx(0.1, 0)")
    result = analyze_functional_processes([path])
    assert result.unresolved_calls[-1].evidence.expression == "qc.rx(0.1, 0)"
    assert "qiskit.QuantumCircuit.rx" not in by_name(result)


@pytest.mark.parametrize(
    "imports",
    [
        "from qiskit import QuantumCircuit as QC\nfrom qiskit import QuantumCircuit as QC",
        "if flag:\n    from qiskit import QuantumCircuit as QC\n"
        "from qiskit import QuantumCircuit as QC",
        "from qiskit import QuantumCircuit as QC\n"
        "if flag:\n    from qiskit import QuantumCircuit as QC",
        "import qiskit.circuit\nimport qiskit.quantum_info\n"
        "from qiskit import QuantumCircuit as QC",
    ],
)
def test_repeated_constructor_imports_keep_unconditional_evidence(tmp_path, imports):
    path = write_source(tmp_path, "imports.py", imports + "\nqc = QC(1); qc.rx(0.1, 0)")
    result = analyze_functional_processes([path])
    assert not result.has_unresolved_calls
    assert "qiskit.QuantumCircuit.rx" in by_name(result)


@pytest.mark.parametrize(
    "source",
    [
        "qc = QC(1)\nfrom qiskit import QuantumCircuit as QC\nqc.rx(0.1, 0)",
        "def build():\n    qc = QC(1)\n    qc.rx(0.1, 0)\n"
        "from qiskit import QuantumCircuit as QC",
        "qc = Service()\nclass Service:\n    def run(self): pass\nqc.run()",
    ],
)
def test_later_constructor_bindings_do_not_infer_instances(tmp_path, source):
    result = analyze_functional_processes([write_source(tmp_path, "later.py", source)])
    assert result.unresolved_calls[-1].evidence.expression in {
        "qc.rx(0.1, 0)",
        "qc.run()",
    }


@pytest.mark.parametrize(
    "definition",
    [
        "@decorate\nclass Service:\n    def run(self): pass",
        "class Service(metaclass=Meta):\n    def run(self): pass",
        "class Base: pass\nclass Service(Base):\n    def run(self): pass",
        "class Service:\n    def __new__(cls): return object()\n"
        "    def run(self): pass",
        "class Service:\n    def __getattribute__(self, name): pass\n"
        "    def run(self): pass",
        "if flag:\n    class Service:\n        def run(self): pass",
        "class Service:\n    if flag:\n        def run(self): pass",
        "def Service(): pass",
    ],
)
def test_dynamic_source_class_construction_stays_unresolved(tmp_path, definition):
    result = analyze_functional_processes(
        [
            write_source(
                tmp_path, "classes.py", definition + "\nobj = Service()\nobj.run()"
            )
        ]
    )
    assert result.unresolved_calls[-1].evidence.expression == "obj.run()"
    assert all(
        not process.evidence
        for process in result.functional_processes
        if process.name.endswith(".run")
    )


@pytest.mark.parametrize("declaration", ["global", "nonlocal"])
def test_enclosing_writes_invalidate_constructed_instances(tmp_path, declaration):
    from textwrap import indent

    body = (
        "qc = QC(1)\n"
        f"def replace():\n    {declaration} qc\n    qc = replacement\n"
        "qc.rx(0.1, 0)\n"
    )
    if declaration == "nonlocal":
        body = "def outer():\n" + indent(body, "    ")
    result = analyze_functional_processes(
        [
            write_source(
                tmp_path,
                "writes.py",
                "from qiskit import QuantumCircuit as QC\n" + body,
            )
        ]
    )
    assert result.unresolved_calls[-1].evidence.expression == "qc.rx(0.1, 0)"
    assert "qiskit.QuantumCircuit.rx" not in by_name(result)


def test_constructor_catalog_never_imports_or_expands_source_scope(
    tmp_path, monkeypatch
):
    import builtins

    original_import = builtins.__import__

    def forbid_qiskit(name, *args, **kwargs):
        if name == "qiskit" or name.startswith("qiskit."):
            raise AssertionError("Dependency imports are forbidden")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", forbid_qiskit)
    write_source(tmp_path, "qiskit.py", "deliberately invalid Python !!!")
    path = write_source(
        tmp_path,
        "main.py",
        "from qiskit import QuantumCircuit\nqc = QuantumCircuit(1)\nqc.rx(0.1, 0)",
    )
    result = analyze_functional_processes([path])
    assert result.selected_files == (path.resolve(),)
    assert not result.has_unresolved_calls
    assert "qiskit.QuantumCircuit.rx" in by_name(result)


def test_selected_definitions_take_precedence_over_catalog(tmp_path):
    write_source(tmp_path, "qiskit.py", "def QuantumCircuit(n): pass")
    write_source(
        tmp_path,
        "main.py",
        "from qiskit import QuantumCircuit\nqc = QuantumCircuit(1)\nqc.rx(0.1, 0)",
    )
    result = analyze_functional_processes([tmp_path])
    assert set(by_name(result)) == {"QuantumCircuit"}
    assert result.unresolved_calls[-1].evidence.expression == "qc.rx(0.1, 0)"


def test_source_instance_call_is_not_mistaken_for_class_construction(tmp_path):
    path = write_source(
        tmp_path,
        "callable.py",
        "class Service:\n"
        "    def __call__(self): pass\n"
        "obj = Service()\n"
        "obj()\n"
        "obj.__call__()\n",
    )
    result = analyze_functional_processes([path])
    assert set(by_name(result)) == {"Service.__call__"}
    assert len(by_name(result)["Service.__call__"].evidence) == 1
    (unresolved,) = result.unresolved_calls
    assert unresolved.evidence.expression == "obj()"


@pytest.mark.parametrize(
    "submodule_import, resolved",
    [
        ("import qiskit.circuit", True),
        ("if flag:\n    import qiskit.circuit", False),
        ("", False),
    ],
)
def test_selected_package_submodule_import_provenance(
    tmp_path, submodule_import, resolved
):
    write_source(tmp_path, "qiskit/__init__.py", "")
    write_source(
        tmp_path,
        "main.py",
        f"import qiskit\n{submodule_import}\n"
        "qc = qiskit.circuit.QuantumCircuit(1)\n"
        "qc.rx(0.1, 0)\n",
    )
    result = analyze_functional_processes([tmp_path])
    assert ("qiskit.circuit.QuantumCircuit.rx" in by_name(result)) is resolved
    if not resolved:
        assert result.unresolved_calls[-1].evidence.expression == "qc.rx(0.1, 0)"
