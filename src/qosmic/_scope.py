"""Discover and parse only the Python files explicitly selected for analysis."""

import ast
import os
import tokenize
from collections.abc import Sequence
from pathlib import Path

from qosmic.models import AnalysisError, AnalysisIssue

_EXCLUDED_DIRECTORIES = {"venv", "env", "ENV", "__pycache__", "build", "dist"}


def _directory_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def discover_files(paths: Sequence[Path]) -> tuple[Path, ...]:
    """Expand a selection without following directory or discovered file links."""
    files: set[Path] = set()
    issues: list[AnalysisIssue] = []

    def walk_error(error: OSError) -> None:
        issues.append(
            AnalysisIssue(
                "read_error",
                Path(error.filename) if error.filename else None,
                str(error),
            )
        )

    for selected in paths:
        path = Path(selected).absolute()
        try:
            resolved = path.resolve(strict=True)
            if resolved.is_file():
                if path.suffix != ".py":
                    issues.append(
                        AnalysisIssue("unsupported_file", path, "Expected a .py file")
                    )
                else:
                    files.add(resolved)
            elif resolved.is_dir():
                if _directory_link(path):
                    issues.append(
                        AnalysisIssue(
                            "invalid_path", path, "Directory links are not supported"
                        )
                    )
                    continue
                for root, directories, filenames in os.walk(
                    resolved, onerror=walk_error, followlinks=False
                ):
                    directory = Path(root)
                    directories[:] = sorted(
                        name
                        for name in directories
                        if not name.startswith(".")
                        and name not in _EXCLUDED_DIRECTORIES
                        and not _directory_link(directory / name)
                        and not (directory / name / "pyvenv.cfg").is_file()
                    )
                    for name in sorted(filenames):
                        candidate = directory / name
                        if candidate.suffix == ".py" and not candidate.is_symlink():
                            files.add(candidate.resolve(strict=True))
            else:
                issues.append(
                    AnalysisIssue("invalid_path", path, "Expected a file or directory")
                )
        except OSError as error:
            issues.append(AnalysisIssue("invalid_path", path, str(error)))
    if issues:
        raise AnalysisError(tuple(issues))
    if not files:
        raise AnalysisError(
            (AnalysisIssue("empty_scope", None, "No Python files selected"),)
        )
    return tuple(sorted(files))


def parse_files(files: tuple[Path, ...]) -> dict[Path, tuple[str, ast.Module]]:
    """Read declared Python encodings and parse all files before analysis."""
    parsed: dict[Path, tuple[str, ast.Module]] = {}
    issues: list[AnalysisIssue] = []
    for path in files:
        try:
            with tokenize.open(path) as source_file:
                source = source_file.read()
        except (UnicodeError, LookupError, SyntaxError) as error:
            issues.append(AnalysisIssue("decode_error", path, str(error)))
            continue
        except OSError as error:
            issues.append(AnalysisIssue("read_error", path, str(error)))
            continue
        try:
            parsed[path] = source, ast.parse(source, filename=str(path))
        except SyntaxError as error:
            issues.append(
                AnalysisIssue(
                    "syntax_error", path, error.msg, error.lineno, error.offset
                )
            )
    if issues:
        raise AnalysisError(tuple(issues))
    return parsed
