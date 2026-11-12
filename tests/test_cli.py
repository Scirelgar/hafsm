"""Behavioral tests for the functional-process identification command."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from qosmic import FP_RULE_ID, analyze_functional_processes
from qosmic.cli import app

runner = CliRunner()


def test_command_help_and_required_paths():
    root = runner.invoke(app, ["--help"])
    assert root.exit_code == 0
    assert "fpid" in root.stdout
    assert "Hello, World!" not in root.stdout

    no_command = runner.invoke(app, [])
    assert no_command.exit_code == 2
    assert "Usage:" in no_command.output

    help_result = runner.invoke(app, ["fpid", "--help"])
    assert help_result.exit_code == 0
    assert "paths" in help_result.stdout
    assert "required" in help_result.stdout

    missing_paths = runner.invoke(app, ["fpid"])
    assert missing_paths.exit_code == 2
    assert "Missing argument" in missing_paths.stderr


def test_json_inventory_and_unresolved_calls(tmp_path):
    source = tmp_path / "app.py"
    source.write_text(
        "from service import send\ndef run(callback):\n    send()\n    callback()\n",
        encoding="utf-8",
    )
    analysis = analyze_functional_processes([source])

    result = runner.invoke(app, ["fpid", str(source)])

    assert result.exit_code == 0
    assert result.stderr == ""
    report = json.loads(result.stdout)
    assert report == analysis.to_dict()
    assert report["rule_id"] == FP_RULE_ID
    assert report["selected_files"] == [str(source.resolve())]
    assert report["confirmed_fp_count"] == 2
    assert report["has_unresolved_calls"] is True
    processes = {item["name"]: item for item in report["functional_processes"]}
    assert processes["run"]["classification"] == "implemented"
    assert processes["run"]["definition"] == {
        "path": str(source.resolve()),
        "line": 2,
        "column": 0,
    }
    external = processes["service.send"]
    assert external["classification"] == "external"
    assert external["definition"] is None
    assert external["callable_type_verified"] is False
    assert external["evidence"] == [
        {
            "location": {"path": str(source.resolve()), "line": 3, "column": 4},
            "expression": "send()",
            "enclosing_scope": "run",
            "kind": "call",
        }
    ]
    (unresolved,) = report["unresolved_calls"]
    assert unresolved["evidence"]["expression"] == "callback()"
    assert unresolved["evidence"]["location"] == {
        "path": str(source.resolve()),
        "line": 4,
        "column": 4,
    }
    assert unresolved["reason"] == analysis.unresolved_calls[0].reason
    assert result.stdout.endswith("\n")


def test_json_resolves_methods_on_assigned_constructor_instances(tmp_path):
    source = tmp_path / "circuit.py"
    source.write_text(
        "from qiskit import QuantumCircuit\n"
        "def build():\n"
        "    qc = QuantumCircuit(1)\n"
        "    qc.rx(0.1, 0)\n"
        "    qc.rz(0.2, 0)\n",
        encoding="utf-8",
    )
    result = runner.invoke(app, ["fpid", str(source)])
    assert result.exit_code == 0
    assert result.stderr == ""
    report = json.loads(result.stdout)
    assert report == analyze_functional_processes([source]).to_dict()
    assert report["confirmed_fp_count"] == 4
    assert report["has_unresolved_calls"] is False
    assert report["unresolved_calls"] == []
    processes = {item["name"]: item for item in report["functional_processes"]}
    assert set(processes) == {
        "build",
        "qiskit.QuantumCircuit",
        "qiskit.QuantumCircuit.rx",
        "qiskit.QuantumCircuit.rz",
    }
    rx = processes["qiskit.QuantumCircuit.rx"]
    assert rx["identity"] == "external:qiskit.QuantumCircuit.rx"
    assert rx["callable_type_verified"] is False
    assert rx["evidence"] == [
        {
            "location": {"path": str(source.resolve()), "line": 4, "column": 4},
            "expression": "qc.rx(0.1, 0)",
            "enclosing_scope": "build",
            "kind": "call",
        }
    ]


@pytest.mark.parametrize("selection", ["file", "directory", "multiple", "overlap"])
def test_selected_paths_and_deduplication(tmp_path, selection):
    directory = tmp_path / "application scope"
    directory.mkdir()
    first = directory / "first script.py"
    second = directory / "second.py"
    first.write_text("def first(): pass\n", encoding="utf-8")
    second.write_text("def second(): pass\n", encoding="utf-8")
    selections = {
        "file": [first],
        "directory": [directory],
        "multiple": [first, second],
        "overlap": [directory, first, directory],
    }

    result = runner.invoke(app, ["fpid", *map(str, selections[selection])])

    count = 1 if selection == "file" else 2
    assert result.exit_code == 0
    report = json.loads(result.stdout)
    assert len(report["selected_files"]) == count
    assert report["confirmed_fp_count"] == count
    names = [item["name"] for item in report["functional_processes"]]
    assert names.count("first") == 1
    assert names.count("second") == count - 1


def test_relative_path(tmp_path, monkeypatch):
    source = tmp_path / "app.py"
    source.write_text("def run(): pass\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(app, ["fpid", "app.py"])

    assert result.exit_code == 0
    report = json.loads(result.stdout)
    assert report["functional_processes"][0]["definition"] == {
        "path": str(source.resolve()),
        "line": 1,
        "column": 0,
    }


def test_valid_source_with_no_processes(tmp_path):
    source = tmp_path / "empty.py"
    source.write_text("print('hello')\n", encoding="utf-8")

    result = runner.invoke(app, ["fpid", str(source)])

    assert result.exit_code == 0
    report = json.loads(result.stdout)
    assert report["confirmed_fp_count"] == 0
    assert report["has_unresolved_calls"] is False
    assert report["functional_processes"] == []
    assert report["unresolved_calls"] == []


@pytest.mark.parametrize(
    "kind, code",
    [
        ("missing", "invalid_path"),
        ("unsupported", "unsupported_file"),
        ("empty", "empty_scope"),
        ("syntax", "syntax_error"),
    ],
)
def test_analysis_errors_have_no_partial_inventory(tmp_path, kind, code):
    good = tmp_path / "good.py"
    good.write_text("def good(): pass\n", encoding="utf-8")
    selected = tmp_path / "selection.py"
    if kind == "unsupported":
        selected = tmp_path / "notes.txt"
        selected.write_text("notes", encoding="utf-8")
    elif kind == "empty":
        selected = tmp_path / "empty"
        selected.mkdir()
    elif kind == "syntax":
        selected.write_text("def broken(:\n", encoding="utf-8")
    paths = [selected] if kind == "empty" else [good, selected]

    result = runner.invoke(app, ["fpid", *map(str, paths)])

    assert result.exit_code == 1
    assert result.stdout == ""
    (issue,) = json.loads(result.stderr)["issues"]
    assert issue["code"] == code
    assert set(issue) == {"code", "path", "message", "line", "column"}
    if kind == "empty":
        assert issue["path"] is None
        assert issue["message"] == "No Python files selected"
    else:
        assert issue["path"] == str(selected.resolve())
    if kind == "syntax":
        assert issue["line"] == 1
        assert issue["column"] == 12
        assert "invalid syntax" in issue["message"]
    else:
        assert issue["line"] is None
        assert issue["column"] is None
    assert "Traceback" not in result.stderr


def test_all_analysis_issues_are_reported(tmp_path):
    first = tmp_path / "first.py"
    second = tmp_path / "second.py"
    first.write_text("def broken(:\n", encoding="utf-8")
    second.write_bytes(b"# coding: ascii\n\xff")

    result = runner.invoke(app, ["fpid", str(tmp_path)])

    assert result.exit_code == 1
    assert result.stdout == ""
    issues = json.loads(result.stderr)["issues"]
    assert {issue["code"] for issue in issues} == {"syntax_error", "decode_error"}
    assert {issue["path"] for issue in issues} == {
        str(first.resolve()),
        str(second.resolve()),
    }


@pytest.mark.parametrize("existing", [False, True])
def test_output_file(tmp_path, monkeypatch, existing):
    source = tmp_path / "app.py"
    source.write_text("def café(): pass\ncafé()\n", encoding="utf-8")
    output = tmp_path / "report with spaces.json"
    if existing:
        output.write_text("old report", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(app, ["fpid", "app.py", "--output", output.name])

    assert result.exit_code == 0
    assert result.stdout == result.stderr == ""
    text = output.read_text(encoding="utf-8")
    assert text == analyze_functional_processes([source]).to_json() + "\n"
    assert "café" in text
    assert json.loads(text)["confirmed_fp_count"] == 1


@pytest.mark.parametrize("existing", [False, True])
def test_analysis_failure_leaves_output_untouched(tmp_path, existing):
    source = tmp_path / "broken.py"
    source.write_text("def broken(:", encoding="utf-8")
    output = tmp_path / "report.json"
    if existing:
        output.write_bytes(b"old report")

    result = runner.invoke(app, ["fpid", str(source), "--output", str(output)])

    assert result.exit_code == 1
    assert result.stdout == ""
    assert json.loads(result.stderr)["issues"][0]["code"] == "syntax_error"
    assert output.exists() is existing
    if existing:
        assert output.read_bytes() == b"old report"


@pytest.mark.parametrize(
    "kind", ["missing_parent", "directory", "permission", "source"]
)
def test_output_errors(tmp_path, monkeypatch, kind):
    source = tmp_path / "app.py"
    content = "def run(): pass\n"
    source.write_text(content, encoding="utf-8")
    output = tmp_path / "report.json"
    if kind == "missing_parent":
        output = tmp_path / "missing" / "report.json"
    elif kind == "directory":
        output = tmp_path
    elif kind == "source":
        output = source
    else:

        def deny_write(*args, **kwargs):
            raise PermissionError("write denied")

        monkeypatch.setattr(Path, "write_text", deny_write)

    result = runner.invoke(app, ["fpid", str(source), "--output", str(output)])

    assert result.exit_code == 1
    assert result.stdout == ""
    (issue,) = json.loads(result.stderr)["issues"]
    assert issue["code"] == "output_error"
    assert issue["path"] == str(output)
    assert issue["line"] is issue["column"] is None
    assert source.read_text(encoding="utf-8") == content


@pytest.mark.parametrize("link_type", ["symlink", "hardlink"])
def test_output_cannot_overwrite_linked_source(tmp_path, link_type):
    source = tmp_path / "app.py"
    content = "def run(): pass\n"
    source.write_text(content, encoding="utf-8")
    output = tmp_path / "linked.json"
    try:
        if link_type == "symlink":
            output.symlink_to(source)
        else:
            output.hardlink_to(source)
    except OSError:
        pytest.skip("Creating links is unavailable on this host")

    result = runner.invoke(app, ["fpid", str(source), "--output", str(output)])

    assert result.exit_code == 1
    assert result.stdout == ""
    assert json.loads(result.stderr)["issues"][0]["code"] == "output_error"
    assert source.read_text(encoding="utf-8") == content
