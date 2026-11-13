"""Resolve call-result receivers only when their types are established."""

import json
from textwrap import dedent
from types import MappingProxyType

import pytest
from typer.testing import CliRunner

from qosmic import analyze_functional_processes
from qosmic.cli import app

IMPORTS = (
    "from qiskit.primitives import StatevectorEstimator as Estimator\n"
    "from numpy.random import RandomState\n"
)


def analyze(tmp_path, source):
    """Analyze a single source fixture without executing it."""
    path = tmp_path / "chains.py"
    path.write_text(dedent(source), encoding="utf-8")
    return analyze_functional_processes([path])


def processes(result):
    return {item.name: item for item in result.functional_processes}


@pytest.mark.parametrize(
    "imports, constructor, target",
    [
        (
            "from qiskit import QuantumCircuit as QC",
            "QC(1)",
            "qiskit.QuantumCircuit.rx",
        ),
        (
            "import qiskit.circuit as circuit",
            "circuit.QuantumCircuit(1)",
            "qiskit.circuit.QuantumCircuit.rx",
        ),
        (
            "from numpy.random import RandomState as Rng",
            "Rng(seed=156)",
            "numpy.random.RandomState.rand",
        ),
        (
            "import numpy as np",
            "np.random.RandomState(156)",
            "numpy.random.RandomState.rand",
        ),
    ],
)
def test_constructor_chains_preserve_identity_and_evidence(
    tmp_path, imports, constructor, target
):
    method = "rx(0.1, 0)" if target.endswith(".rx") else "rand(2)"
    expression = f"{constructor}.{method}"
    result = analyze(tmp_path, f"{imports}\n{expression}\n{expression}\n")
    items = processes(result)
    assert not result.has_unresolved_calls
    assert result.confirmed_fp_count == 2
    assert len(items[target.rsplit(".", 1)[0]].evidence) == 2
    assert items[target].identity == f"external:{target}"
    assert not items[target].callable_type_verified
    assert [e.location.line for e in items[target].evidence] == [2, 3]
    assert [e.expression for e in items[target].evidence] == [expression, expression]


@pytest.mark.parametrize("assigned", [False, True])
def test_documented_method_result_chains(tmp_path, assigned):
    body = (
        "estimator = Estimator()\njob = estimator.run(pubs=[])\njob.result()\n"
        if assigned
        else "Estimator().run(pubs=[]).result()\n"
    )
    result = analyze(tmp_path, IMPORTS + body)
    items = processes(result)
    assert not result.has_unresolved_calls
    assert set(items) == {
        "qiskit.primitives.StatevectorEstimator",
        "qiskit.primitives.StatevectorEstimator.run",
        "qiskit.primitives.PrimitiveJob.result",
    }
    assert all(len(item.evidence) == 1 for item in items.values())
    assert all(not item.callable_type_verified for item in items.values())
    result_evidence = items["qiskit.primitives.PrimitiveJob.result"].evidence[0]
    assert result_evidence.expression == ("job.result()" if assigned else body.strip())
    if not assigned:
        assert all(
            e.location.line == 3 for item in items.values() for e in item.evidence
        )
        assert all(
            e.location.column == 0 for item in items.values() for e in item.evidence
        )


def test_original_multiline_chain_keeps_inner_and_outer_spans(tmp_path):
    result = analyze(
        tmp_path,
        IMPORTS + "estimator = Estimator()\n"
        "value = estimator.run(\n    pubs=[],\n).result()\n",
    )
    items = processes(result)
    inner = items["qiskit.primitives.StatevectorEstimator.run"].evidence
    outer = items["qiskit.primitives.PrimitiveJob.result"].evidence
    assert len(inner) == len(outer) == 1
    assert inner[0].location == outer[0].location
    assert inner[0].location.line == 4
    assert inner[0].location.column == 8
    assert inner[0].expression == "estimator.run(\n    pubs=[],\n)"
    assert outer[0].expression == inner[0].expression + ".result()"


def test_source_constructor_chain_reuses_implemented_method(tmp_path):
    result = analyze(
        tmp_path,
        "class Service:\n"
        "    def __init__(self): pass\n"
        "    def run(self): pass\n"
        "Service().run()\n",
    )
    items = processes(result)
    assert set(items) == {"Service.__init__", "Service.run"}
    assert not items["Service.__init__"].evidence
    assert items["Service.run"].callable_type_verified
    assert items["Service.run"].evidence[0].expression == "Service().run()"
    assert not result.has_unresolved_calls


@pytest.mark.parametrize(
    "body",
    [
        "est = Estimator()\njob = est.run(pubs=[])\nuse(job)",
        "use(Estimator().run(pubs=[]))",
        "use()",
    ],
)
def test_known_returns_flow_through_parameters_and_defaults(tmp_path, body):
    from textwrap import indent

    result = analyze(
        tmp_path,
        IMPORTS + "def outer():\n"
        "    def use(job=Estimator().run(pubs=[])):\n        job.result()\n"
        + indent(body, "    ")
        + "\n",
    )
    assert not result.has_unresolved_calls
    assert len(processes(result)["qiskit.primitives.PrimitiveJob.result"].evidence) == 1


def test_chain_uses_confirmed_parameter_receiver(tmp_path):
    result = analyze(
        tmp_path,
        IMPORTS + "from scipy.optimize import minimize\n"
        "def vqe():\n    estimator = Estimator()\n"
        "    def cost(params, estimator: Estimator):\n"
        "        estimator.run(pubs=[]).result()\n"
        "    minimize(cost, x0=[], args=(estimator,))\n",
    )
    assert not result.has_unresolved_calls
    assert "qiskit.primitives.PrimitiveJob.result" in processes(result)
    assert processes(result)["vqe.cost"].evidence == ()


def test_candidate_receiver_chain_stays_unconfirmed(tmp_path):
    result = analyze(
        tmp_path,
        IMPORTS + "def use(estimator: Estimator):\n"
        "    estimator.run(pubs=[]).result()\n",
    )
    assert set(processes(result)) == {"use"}
    assert len(result.unresolved_calls) == 2
    candidates = {
        call.evidence.expression: call.candidates[0] for call in result.unresolved_calls
    }
    assert (
        candidates["estimator.run(pubs=[]).result()"].name
        == "qiskit.primitives.PrimitiveJob.result"
    )
    assert (
        candidates["estimator.run(pubs=[])"].name
        == "qiskit.primitives.StatevectorEstimator.run"
    )
    assert all(c.sources == ("annotation",) for c in candidates.values())


@pytest.mark.parametrize(
    "source, expression",
    [
        ("from unknown import factory\nfactory().run()", "factory().run()"),
        ("from unknown import factory\nfactory()()", "factory()()"),
        (
            "class S:\n    def run(self): pass\n"
            "def factory() -> S:\n    return S()\nfactory().run()",
            "factory().run()",
        ),
        (
            "class S:\n    def run(self): pass\n"
            "    def make(self): return S()\nS().make().run()",
            "S().make().run()",
        ),
        ("RandomState().rand(2).sum()", "RandomState().rand(2).sum()"),
        (
            "Estimator().run([]).result().other()",
            "Estimator().run([]).result().other()",
        ),
        ("Estimator().run([]).data.result()", "Estimator().run([]).data.result()"),
        ("Estimator().run([])[0].result()", "Estimator().run([])[0].result()"),
        ("Estimator().unknown().result()", "Estimator().unknown().result()"),
        ("Estimator().run([])()", "Estimator().run([])()"),
        (
            "from other import RandomState\nRandomState().rand(2)",
            "RandomState().rand(2)",
        ),
        (
            "Estimator = replacement\nEstimator().run([]).result()",
            "Estimator().run([]).result()",
        ),
        (
            "class S:\n    def __new__(cls): pass\n    def run(self): pass\nS().run()",
            "S().run()",
        ),
    ],
)
def test_unknown_intermediate_values_stay_unresolved(tmp_path, source, expression):
    result = analyze(tmp_path, IMPORTS + source + "\n")
    assert expression in {call.evidence.expression for call in result.unresolved_calls}


@pytest.mark.parametrize(
    "body",
    [
        "job.result()\njob = Estimator().run([])",
        "job = Estimator().run([])\njob = replacement\njob.result()",
        "job = Estimator().run([])\njob.result()\ndel job",
        "if flag:\n    job = Estimator().run([])\njob.result()",
        "job = Estimator().run([])\ndef use():\n    job.result()",
        "job = job.result()\njob.result()",
    ],
)
def test_assigned_results_keep_binding_restrictions(tmp_path, body):
    result = analyze(tmp_path, IMPORTS + body + "\n")
    assert "qiskit.primitives.PrimitiveJob.result" not in processes(result)
    assert result.has_unresolved_calls


def test_selected_source_overrides_constructor_catalog(tmp_path):
    (tmp_path / "numpy.py").write_text(
        "class random:\n    def RandomState(): pass\n",
        encoding="utf-8",
    )
    (tmp_path / "main.py").write_text(
        "from numpy.random import RandomState\nRandomState().rand(2)\n",
        encoding="utf-8",
    )
    result = analyze_functional_processes([tmp_path])
    assert "numpy.random.RandomState.rand" not in processes(result)
    assert result.has_unresolved_calls


def test_return_type_lookup_respects_selected_type_definitions(tmp_path, monkeypatch):
    from qosmic import analysis

    monkeypatch.setattr(
        analysis,
        "_EXTERNAL_RETURN_TYPES",
        MappingProxyType({"external_service.start": "helper.Job"}),
    )
    (tmp_path / "helper.py").write_text(
        "class Job:\n    def result(self): pass\n",
        encoding="utf-8",
    )
    (tmp_path / "main.py").write_text(
        "from external_service import start\nstart().result()\n",
        encoding="utf-8",
    )
    result = analyze_functional_processes([tmp_path])
    assert not result.has_unresolved_calls
    assert set(processes(result)) == {"external_service.start", "Job.result"}
    assert processes(result)["Job.result"].evidence[0].expression == "start().result()"


def test_repeated_return_transition_is_not_a_false_cycle(tmp_path, monkeypatch):
    from qosmic import analysis

    monkeypatch.setattr(
        analysis,
        "_EXTERNAL_RETURN_TYPES",
        MappingProxyType(
            {
                "qiskit.primitives.StatevectorEstimator.run": "qiskit.primitives.StatevectorEstimator",
            }
        ),
    )
    result = analyze(tmp_path, IMPORTS + "Estimator().run([]).run([]).run([])\n")
    assert not result.has_unresolved_calls
    assert (
        len(processes(result)["qiskit.primitives.StatevectorEstimator.run"].evidence)
        == 3
    )


def test_cli_chain_report_and_return_table_immutability(tmp_path):
    from qosmic import analysis

    result = analyze(
        tmp_path, IMPORTS + "RandomState(156).rand(2)\nEstimator().run([]).result()\n"
    )
    with pytest.raises(TypeError):
        analysis._EXTERNAL_RETURN_TYPES["unknown.factory"] = "unknown.Type"
    assert result.confirmed_fp_count == 5
    assert not result.has_unresolved_calls
    response = CliRunner().invoke(app, ["fpid", str(result.selected_files[0])])
    assert response.exit_code == 0
    assert json.loads(response.stdout) == result.to_dict()


def test_chains_never_execute_or_import_target_dependencies(tmp_path, monkeypatch):
    import builtins

    original_import = builtins.__import__

    def guard(name, *args, **kwargs):
        if name.split(".")[0] in {"numpy", "qiskit"}:
            raise AssertionError("Dependency import is forbidden")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guard)
    (tmp_path / "numpy.py").write_text("invalid Python !!!", encoding="utf-8")
    marker = tmp_path / "executed.txt"
    result = analyze(
        tmp_path,
        IMPORTS + f"open({str(marker)!r}, 'w')\n"
        "RandomState().rand(2)\nEstimator().run([]).result()\n",
    )
    assert len(result.selected_files) == 1
    assert not marker.exists()
    assert not result.has_unresolved_calls
