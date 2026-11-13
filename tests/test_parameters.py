"""Conservative receiver inference from parameter evidence."""

import json
from dataclasses import FrozenInstanceError
from textwrap import dedent, indent

import pytest
from typer.testing import CliRunner

from qosmic import CallCandidate, analyze_functional_processes
from qosmic.cli import app

IMPORTS = (
    "from qiskit import QuantumCircuit as QC\n"
    "from qiskit.primitives import StatevectorEstimator as Estimator\n"
)


def analyze(tmp_path, source):
    """Analyze one source fixture without executing its contents."""
    path = tmp_path / "example.py"
    path.write_text(dedent(source), encoding="utf-8")
    return analyze_functional_processes([path])


def processes(result):
    return {process.name: process for process in result.functional_processes}


@pytest.mark.parametrize(
    "signature, invocation",
    [
        ("qc", "use(QC(1))"),
        ("qc: QC", "use(qc=QC(1))"),
        ("qc: 'QC'", "use(QC(1))"),
        ("qc: 'qiskit.circuit.QuantumCircuit'", "use(QC(1))"),
        ("qc, /", "use(QC(1))"),
        ("*, qc", "use(qc=QC(1))"),
        ("qc=QC(1)", "use()"),
        ("*, qc=QC(1)", "use()"),
        ("qc, *extra, **options", "use(QC(1), 2, option=3)"),
        ("qc=QC(1), /, **options", "use(qc=None)"),
    ],
)
def test_nested_parameter_binding(tmp_path, signature, invocation):
    result = analyze(
        tmp_path,
        IMPORTS + "import qiskit.circuit\n"
        "def outer():\n"
        f"    def use({signature}):\n"
        "        qc.rx(0.1, 0)\n"
        f"    {invocation}\n",
    )
    assert not result.has_unresolved_calls
    rx = processes(result)["qiskit.QuantumCircuit.rx"]
    assert not rx.callable_type_verified
    assert rx.evidence[0].enclosing_scope == "outer.use"


def test_assigned_arguments_defaults_and_acyclic_forwarding(tmp_path):
    result = analyze(
        tmp_path,
        IMPORTS + "def outer():\n"
        "    qc = QC(1)\n"
        "    def receive(circuit):\n"
        "        circuit.rx(0.1, 0)\n"
        "    def forward(circuit=qc):\n"
        "        receive(circuit)\n"
        "    forward()\n"
        "    forward(qc)\n",
    )
    assert not result.has_unresolved_calls
    assert len(processes(result)["qiskit.QuantumCircuit.rx"].evidence) == 1


@pytest.mark.parametrize(
    "use",
    [
        "use()\nuse(QC(1))",  # Invalid first invocation prevents confirmation.
        "use(unknown)",
        "use(QC(1))\nuse(unknown)",
        "use(*values)",
        "use(**values)",
        "use(QC(1), qc=QC(1))",
        "use(QC(1), extra=1)",
        "use(QC(1))\nreturn use",
        "use(QC(1))\nregister(use)",
        "use(QC(1))\nalias = use",
        "use(QC(1))\ncallbacks = [use]",
        "use(QC(1))\nobj.callback = use",
        "",  # Annotation alone is a candidate, even on an unused nested function.
    ],
)
def test_unknown_or_escaping_callers_keep_candidates(tmp_path, use):
    result = analyze(
        tmp_path,
        IMPORTS + "def outer():\n"
        "    def use(qc: QC):\n"
        "        qc.rx(0.1, 0)\n" + indent(use, "    "),
    )
    assert "qiskit.QuantumCircuit.rx" not in processes(result)
    unresolved = next(
        c for c in result.unresolved_calls if c.evidence.expression == "qc.rx(0.1, 0)"
    )
    assert unresolved.candidates[0].name == "qiskit.QuantumCircuit.rx"
    assert "annotation" in unresolved.candidates[0].sources


@pytest.mark.parametrize("write", ["qc = QC(1)", "del qc", "qc += replacement"])
def test_parameter_writes_prevent_confirmation(tmp_path, write):
    result = analyze(
        tmp_path,
        IMPORTS + "def outer():\n"
        "    def use(qc: QC):\n"
        f"        {write}\n"
        "        qc.rx(0.1, 0)\n"
        "    use(QC(1))\n",
    )
    assert "qiskit.QuantumCircuit.rx" not in processes(result)
    assert result.has_unresolved_calls


@pytest.mark.parametrize("condition", ["@decorate\n", ""])
def test_public_and_decorated_functions_stay_unconfirmed(tmp_path, condition):
    result = analyze(
        tmp_path,
        IMPORTS + condition + "def use(qc: QC = QC(1)):\n    qc.rx(0.1, 0)\nuse()\n",
    )
    assert "qiskit.QuantumCircuit.rx" not in processes(result)
    call = next(
        c for c in result.unresolved_calls if c.evidence.expression == "qc.rx(0.1, 0)"
    )
    assert call.candidates[0].sources == ("annotation", "default")


@pytest.mark.parametrize("annotated", [True, False])
def test_conflicting_types_and_unused_default(tmp_path, annotated):
    prefix = "class A:\n    def run(self): pass\nclass B:\n    def run(self): pass\n"
    signature = "obj: A = A()" if annotated else "obj=A()"
    result = analyze(
        tmp_path,
        prefix + "def outer():\n"
        f"    def use({signature}):\n"
        "        obj.run()\n"
        "    use(B())\n",
    )
    items = processes(result)
    assert not items["A.run"].evidence
    if annotated:
        assert not items["B.run"].evidence
        (call,) = result.unresolved_calls
        assert call.reason == "Parameter target evidence conflicts"
        assert {c.name for c in call.candidates} == {"A.run", "B.run"}
    else:
        assert len(items["B.run"].evidence) == 1
        assert not result.has_unresolved_calls


def test_multiple_known_callers_conflict(tmp_path):
    result = analyze(
        tmp_path,
        "class A:\n    def run(self): pass\nclass B:\n    def run(self): pass\n"
        "def outer():\n"
        "    def use(obj):\n        obj.run()\n"
        "    use(A())\n    use(B())\n",
    )
    (call,) = result.unresolved_calls
    assert call.reason == "Parameter target evidence conflicts"
    assert [candidate.name for candidate in call.candidates] == ["A.run", "B.run"]
    assert all(
        not p.evidence for n, p in processes(result).items() if n.endswith(".run")
    )


def test_recursive_parameter_dependencies_remain_unresolved(tmp_path):
    result = analyze(
        tmp_path,
        IMPORTS + "def outer():\n"
        "    def use(qc):\n        use(qc)\n        qc.rx(0.1, 0)\n"
        "    use(QC(1))\n",
    )
    assert "qiskit.QuantumCircuit.rx" not in processes(result)
    assert result.has_unresolved_calls


def test_decorated_nested_function_does_not_confirm_parameters(tmp_path):
    result = analyze(
        tmp_path,
        IMPORTS + "from service import decorate\n"
        "def outer():\n"
        "    @decorate\n    def use(qc: QC):\n        qc.rx(0.1, 0)\n"
        "    use(QC(1))\n",
    )
    assert "qiskit.QuantumCircuit.rx" not in processes(result)
    assert result.unresolved_calls[0].candidates[0].sources == (
        "annotation",
        "argument",
    )


def test_annotation_aliases_compare_by_known_class(tmp_path):
    result = analyze(
        tmp_path,
        IMPORTS + "from qiskit.circuit import QuantumCircuit as Circuit\n"
        "def outer():\n"
        "    def use(qc: Circuit):\n        qc.rx(0.1, 0)\n"
        "    use(QC(1))\n",
    )
    assert not result.has_unresolved_calls
    assert "qiskit.QuantumCircuit.rx" in processes(result)


@pytest.mark.parametrize("callback", [False, True])
def test_function_use_before_definition_is_not_confirmed(tmp_path, callback):
    invocation = (
        "minimize(cost, [], args=(Estimator(),))"
        if callback
        else "cost([], Estimator())"
    )
    result = analyze(
        tmp_path,
        IMPORTS + "from scipy.optimize import minimize\n"
        "def outer():\n"
        f"    {invocation}\n"
        "    def cost(params, est: Estimator):\n        est.run(pubs=[])\n",
    )
    assert "qiskit.primitives.StatevectorEstimator.run" not in processes(result)


def test_conditional_function_definition_is_not_confirmed(tmp_path):
    result = analyze(
        tmp_path,
        IMPORTS + "def outer():\n"
        "    if flag:\n"
        "        def use(qc: QC):\n            qc.rx(0.1, 0)\n"
        "    use(QC(1))\n",
    )
    assert "qiskit.QuantumCircuit.rx" not in processes(result)


def test_keyword_arguments_can_supply_candidate_evidence(tmp_path):
    result = analyze(
        tmp_path,
        IMPORTS + "def use(qc: QC):\n    qc.rx(0.1, 0)\nuse(qc=QC(1))\n",
    )
    (call,) = result.unresolved_calls
    assert call.candidates[0].sources == ("annotation", "argument")


@pytest.mark.parametrize(
    "imports, function",
    [
        ("from scipy.optimize import minimize", "minimize"),
        ("from scipy.optimize import minimize as optimize", "optimize"),
        ("import scipy.optimize as optimization", "optimization.minimize"),
    ],
)
@pytest.mark.parametrize(
    "arguments",
    [
        "cost, x0=[], args=(qc, est), method='SLSQP'",
        "fun=cost, x0=[], args=(qc, est)",
        "cost, [], (qc, est), 'BFGS'",
        "cost, [], args=(qc, est), method=None",
    ],
)
def test_scipy_objective_argument_mapping(tmp_path, imports, function, arguments):
    result = analyze(
        tmp_path,
        IMPORTS + imports + "\ndef vqe():\n"
        "    qc = QC(1)\n    est = Estimator(seed=156)\n"
        "    def cost(params, circuit: QC, estimator: Estimator):\n"
        "        circuit.rx(0.1, 0)\n        estimator.run(pubs=[])\n"
        f"    {function}({arguments})\n",
    )
    items = processes(result)
    assert not result.has_unresolved_calls
    assert "qiskit.QuantumCircuit.rx" in items
    assert "qiskit.primitives.StatevectorEstimator.run" in items
    assert items["vqe.cost"].evidence == ()
    assert len(items["scipy.optimize.minimize"].evidence) == 1


@pytest.mark.parametrize(
    "invocation",
    [
        "minimize(cost, [], args=extra)",
        "minimize(cost, [], args=[est])",
        "minimize(cost, [], args=(*extra,))",
        "minimize(cost, [], args=(est,), method=custom)",
        "minimize(cost, [], args=(est,), method='not-a-solver')",
        "minimize(cost, [], args=(est,), **options)",
        "minimize(cost, [], args=(unknown,))",
        "minimize(cost, [], args=())",
        "other(cost, [], args=(est,))",
        "minimize(lambda x: cost(x, est), [], args=(est,))",
    ],
)
def test_unsupported_callback_mapping_stays_unresolved(tmp_path, invocation):
    result = analyze(
        tmp_path,
        IMPORTS + "from scipy.optimize import minimize\nfrom custom import other\n"
        "def outer():\n    est = Estimator()\n"
        "    def cost(params, estimator: Estimator):\n"
        "        estimator.run(pubs=[])\n"
        f"    {invocation}\n",
    )
    assert "qiskit.primitives.StatevectorEstimator.run" not in processes(result)
    assert result.has_unresolved_calls


def test_scipy_omitted_args_uses_captured_default(tmp_path):
    result = analyze(
        tmp_path,
        IMPORTS + "from scipy.optimize import minimize\n"
        "def outer():\n    estimator = Estimator()\n"
        "    def cost(params, estimator=estimator):\n"
        "        estimator.run(pubs=[])\n"
        "    minimize(cost, x0=[])\n",
    )
    assert not result.has_unresolved_calls
    assert "qiskit.primitives.StatevectorEstimator.run" in processes(result)


@pytest.mark.parametrize(
    "hint", ["types.marker()", "QC | None", "list[QC]", "'invalid ['"]
)
def test_unsupported_annotations_are_not_evaluated_or_counted(tmp_path, hint):
    result = analyze(
        tmp_path,
        IMPORTS + "import missing_types as types\n"
        f"def use(qc: {hint}):\n    qc.rx(0.1, 0)\n",
    )
    assert set(processes(result)) == {"use"}
    assert result.unresolved_calls[0].candidates == ()


def test_candidate_json_contract_and_immutability(tmp_path):
    result = analyze(
        tmp_path,
        IMPORTS + "def use(qc: QC = QC(1)):\n    qc.rx(0.1, 0)\n",
    )
    (call,) = result.unresolved_calls
    candidate = call.candidates[0]
    assert isinstance(candidate, CallCandidate)
    with pytest.raises(FrozenInstanceError):
        candidate.name = "other"
    expected = {
        "identity": "external:qiskit.QuantumCircuit.rx",
        "name": "qiskit.QuantumCircuit.rx",
        "sources": ["annotation", "default"],
    }
    report = result.to_dict()
    assert report["unresolved_calls"][0]["candidates"] == [expected]
    assert report["confirmed_fp_count"] == 2  # Definition + actual default constructor.
    assert "qiskit.QuantumCircuit.rx" not in processes(result)
    assert json.loads(result.to_json()) == report
    assert analyze_functional_processes(list(result.selected_files)) == result
    response = CliRunner().invoke(app, ["fpid", str(result.selected_files[0])])
    assert response.exit_code == 0
    assert json.loads(response.stdout) == report


def test_parameter_analysis_never_imports_or_expands_scope(tmp_path, monkeypatch):
    import builtins

    original_import = builtins.__import__

    def guard(name, *args, **kwargs):
        if name.split(".")[0] in {"qiskit", "scipy"}:
            raise AssertionError("Target dependency imported")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guard)
    (tmp_path / "qiskit.py").write_text("invalid Python !!!", encoding="utf-8")
    result = analyze(
        tmp_path,
        IMPORTS + "from scipy.optimize import minimize\n"
        "def outer():\n"
        "    def cost(params, estimator: Estimator = Estimator()):\n"
        "        estimator.run(pubs=[])\n"
        "    minimize(cost, x0=[])\n",
    )
    assert len(result.selected_files) == 1
    assert not result.has_unresolved_calls
