"""Immutable records returned by the functional-process analyzer."""

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

FP_RULE_ID = "python-functions-and-methods-v1"


def _json_value(value: object) -> object:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


def _record_dict(record: object) -> dict[str, object]:
    return {key: _json_value(value) for key, value in asdict(record).items()}


@dataclass(frozen=True)
class SourceLocation:
    """A source position: one-based line and zero-based UTF-8 byte column."""

    path: Path
    line: int
    column: int


@dataclass(frozen=True)
class CallEvidence:
    """An explicit call or decorator reference supporting an FP."""

    location: SourceLocation
    expression: str
    enclosing_scope: str
    kind: Literal["call", "decorator"]


@dataclass(frozen=True)
class FunctionalProcess:
    """One implemented callable or explicitly referenced external service."""

    identity: str
    name: str
    classification: Literal["implemented", "external"]
    definition: SourceLocation | None
    evidence: tuple[CallEvidence, ...]
    callable_type_verified: bool


@dataclass(frozen=True)
class CallCandidate:
    """A possible call target that supplies no confirmed call evidence."""

    identity: str
    name: str
    sources: tuple[
        Literal["annotation", "default", "argument", "callback_argument"], ...
    ]


@dataclass(frozen=True)
class UnresolvedCall:
    """A call whose unique target cannot be established statically."""

    evidence: CallEvidence
    reason: str
    candidates: tuple[CallCandidate, ...] = ()


@dataclass(frozen=True)
class AnalysisResult:
    """An FP inventory; unresolved calls are excluded from its count."""

    selected_files: tuple[Path, ...]
    functional_processes: tuple[FunctionalProcess, ...]
    unresolved_calls: tuple[UnresolvedCall, ...]
    rule_id: str = FP_RULE_ID

    @property
    def confirmed_fp_count(self) -> int:
        """Return the number of identified, distinct functional processes."""
        return len(self.functional_processes)

    @property
    def has_unresolved_calls(self) -> bool:
        """Return whether the count omits calls requiring further resolution."""
        return bool(self.unresolved_calls)

    def to_dict(self) -> dict[str, object]:
        """Return all result fields and derived counts as JSON-compatible values."""
        report = _record_dict(self)
        for call in report["unresolved_calls"]:
            if not call["candidates"]:
                del call["candidates"]
        return {
            **report,
            "confirmed_fp_count": self.confirmed_fp_count,
            "has_unresolved_calls": self.has_unresolved_calls,
        }

    def to_json(self) -> str:
        """Return indented JSON, preserving Unicode source text and paths."""
        return json.dumps(self.to_dict(), indent=2, ensure_ascii=False)


@dataclass(frozen=True)
class AnalysisIssue:
    """A fatal problem preventing analysis or report output."""

    code: Literal[
        "invalid_path",
        "unsupported_file",
        "empty_scope",
        "read_error",
        "decode_error",
        "syntax_error",
        "output_error",
    ]
    path: Path | None
    message: str
    line: int | None = None
    column: int | None = None

    def to_dict(self) -> dict[str, object]:
        """Return the issue fields as JSON-compatible values."""
        return _record_dict(self)


class AnalysisError(ValueError):
    """Input failure with structured issues and no partial measurement."""

    def __init__(self, issues: tuple[AnalysisIssue, ...]) -> None:
        """Store input issues and construct a human-readable explanation."""
        self.issues = issues
        super().__init__(
            "\n".join(f"{issue.path or '<scope>'}: {issue.message}" for issue in issues)
        )
