"""JSON contracts for analysis records."""

import json

from qosmic import FP_RULE_ID, AnalysisResult, analyze_functional_processes


def test_complete_result_serialization(tmp_path):
    source = tmp_path / "café.py"
    source.write_text(
        "from service import decorate, send\n"
        "@decorate\n"
        "def café(callback):\n"
        "    send('été')\n"
        "    callback()\n"
        "café(None)\n",
        encoding="utf-8",
    )
    result = analyze_functional_processes([source])
    report = result.to_dict()
    path = str(source.resolve())

    assert set(report) == {
        "selected_files",
        "functional_processes",
        "unresolved_calls",
        "rule_id",
        "confirmed_fp_count",
        "has_unresolved_calls",
    }
    assert report["selected_files"] == [path]
    assert report["rule_id"] == FP_RULE_ID
    assert report["confirmed_fp_count"] == 3
    assert report["has_unresolved_calls"] is True
    processes = {item["name"]: item for item in report["functional_processes"]}
    assert processes["café"] == {
        "identity": f"implemented:{path}:3:0",
        "name": "café",
        "classification": "implemented",
        "definition": {"path": path, "line": 3, "column": 0},
        "evidence": [
            {
                "location": {"path": path, "line": 6, "column": 0},
                "expression": "café(None)",
                "enclosing_scope": "<module>",
                "kind": "call",
            }
        ],
        "callable_type_verified": True,
    }
    assert processes["service.decorate"] == {
        "identity": "external:service.decorate",
        "name": "service.decorate",
        "classification": "external",
        "definition": None,
        "evidence": [
            {
                "location": {"path": path, "line": 2, "column": 1},
                "expression": "decorate",
                "enclosing_scope": "<module>",
                "kind": "decorator",
            }
        ],
        "callable_type_verified": False,
    }
    assert processes["service.send"]["evidence"][0]["expression"] == "send('été')"
    (unresolved,) = report["unresolved_calls"]
    assert unresolved == {
        "evidence": {
            "location": {"path": path, "line": 5, "column": 4},
            "expression": "callback()",
            "enclosing_scope": "café",
            "kind": "call",
        },
        "reason": "Parameter target is unknown",
    }
    text = result.to_json()
    assert json.loads(text) == report
    assert "café" in text and "été" in text
    assert "\n  " in text
    assert result.to_json() == text


def test_empty_result_serialization():
    result = AnalysisResult((), (), ())

    assert result.to_dict() == {
        "selected_files": [],
        "functional_processes": [],
        "unresolved_calls": [],
        "rule_id": FP_RULE_ID,
        "confirmed_fp_count": 0,
        "has_unresolved_calls": False,
    }
    assert json.loads(result.to_json()) == result.to_dict()
