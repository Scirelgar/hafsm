"""Command-line interface for qosmic."""

import json
from pathlib import Path
from typing import Annotated

import typer

from qosmic import AnalysisError, AnalysisIssue, analyze_functional_processes

app = typer.Typer(no_args_is_help=True)


@app.callback()
def main() -> None:
    """Automate functional size measurement for Python software."""


def _report_issues(issues: tuple[AnalysisIssue, ...]) -> None:
    typer.echo(
        json.dumps(
            {"issues": [issue.to_dict() for issue in issues]},
            indent=2,
            ensure_ascii=False,
        ),
        err=True,
    )


@app.command()
def fpid(
    paths: Annotated[
        list[Path],
        typer.Argument(
            help="One or more Python files or directories defining the selected scope."
        ),
    ],
    output: Annotated[
        Path | None,
        typer.Option(
            "--output", help="Write UTF-8 JSON to this file instead of stdout."
        ),
    ] = None,
) -> None:
    """Identify functional processes and record the results as JSON.

    Args:
        paths: Python files or directories to analyze together.
        output: Optional report path whose parent directory must already exist.
    """
    try:
        result = analyze_functional_processes(paths)
    except AnalysisError as error:
        _report_issues(error.issues)
        raise typer.Exit(code=1) from None

    report = result.to_json() + "\n"
    if output is None:
        typer.echo(report, nl=False)
        return

    try:
        destination = output.resolve()
        if destination in result.selected_files or (
            destination.exists()
            and any(destination.samefile(source) for source in result.selected_files)
        ):
            raise OSError("Output path refers to a selected source file")
        destination.write_text(report, encoding="utf-8")
    except (OSError, ValueError) as error:
        _report_issues((AnalysisIssue("output_error", output, str(error)),))
        raise typer.Exit(code=1) from None


if __name__ == "__main__":
    app()
