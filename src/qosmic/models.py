"""Immutable records returned by the functional-process analyzer."""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

FP_RULE_ID = "python-functions-and-methods-v1"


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
class UnresolvedCall:
    """A call whose unique target cannot be established statically."""

    evidence: CallEvidence
    reason: str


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


@dataclass(frozen=True)
class AnalysisIssue:
    """A fatal input problem preventing a complete analysis."""

    code: Literal[
        "invalid_path",
        "unsupported_file",
        "empty_scope",
        "read_error",
        "decode_error",
        "syntax_error",
    ]
    path: Path | None
    message: str
    line: int | None = None
    column: int | None = None


class AnalysisError(ValueError):
    """Input failure with structured issues and no partial measurement."""

    def __init__(self, issues: tuple[AnalysisIssue, ...]) -> None:
        """Store input issues and construct a human-readable explanation."""
        self.issues = issues
        super().__init__(
            "\n".join(f"{issue.path or '<scope>'}: {issue.message}" for issue in issues)
        )
