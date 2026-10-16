"""Behavioral tests for the functional-process identification command."""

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


def test_readable_inventory_and_unresolved_calls(tmp_path):
    source = tmp_path / "app.py"
    source.write_text(
        "from service import send\ndef run(callback):\n    send()\n    callback()\n",
        encoding="utf-8",
    )
    analysis = analyze_functional_processes([source])

    result = runner.invoke(app, ["fpid", str(source)])

    assert result.exit_code == 0
    assert result.stderr == ""
    assert f"Rule: {FP_RULE_ID}" in result.stdout
    assert "Selected files: 1" in result.stdout
    assert "Confirmed FPs: 2" in result.stdout
    assert "run [implemented]" in result.stdout
    assert f"Definition: {source.resolve()}:2:0" in result.stdout
    assert "service.send [external]" in result.stdout
    assert "Callable type: unverified" in result.stdout
    assert f"call: send() at {source.resolve()}:3:4" in result.stdout
    assert "Unresolved calls: 1 (excluded from FP count)" in result.stdout
    assert f"callback() at {source.resolve()}:4:4" in result.stdout
    assert analysis.unresolved_calls[0].reason in result.stdout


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
    assert f"Selected files: {count}" in result.stdout
    assert f"Confirmed FPs: {count}" in result.stdout
    assert result.stdout.count("first [implemented]") == 1
    assert result.stdout.count("second [implemented]") == count - 1


def test_relative_path(tmp_path, monkeypatch):
    source = tmp_path / "app.py"
    source.write_text("def run(): pass\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(app, ["fpid", "app.py"])

    assert result.exit_code == 0
    assert f"Definition: {source.resolve()}:1:0" in result.stdout


def test_valid_source_with_no_processes(tmp_path):
    source = tmp_path / "empty.py"
    source.write_text("print('hello')\n", encoding="utf-8")

    result = runner.invoke(app, ["fpid", str(source)])

    assert result.exit_code == 0
    assert "Confirmed FPs: 0" in result.stdout
    assert "Unresolved calls: 0" in result.stdout
    assert "Functional processes:\n  None" in result.stdout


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
    assert code in result.stderr
    if kind == "empty":
        assert "<scope>" in result.stderr
        assert "No Python files selected" in result.stderr
    else:
        assert str(selected.resolve()) in result.stderr
    if kind == "syntax":
        assert f"{selected.resolve()}:1:12" in result.stderr
        assert "invalid syntax" in result.stderr
    assert "Traceback" not in result.stderr


def test_all_analysis_issues_are_reported(tmp_path):
    first = tmp_path / "first.py"
    second = tmp_path / "second.py"
    first.write_text("def broken(:\n", encoding="utf-8")
    second.write_bytes(b"# coding: ascii\n\xff")

    result = runner.invoke(app, ["fpid", str(tmp_path)])

    assert result.exit_code == 1
    assert result.stdout == ""
    assert "syntax_error" in result.stderr
    assert "decode_error" in result.stderr
    assert str(first.resolve()) in result.stderr
    assert str(second.resolve()) in result.stderr
