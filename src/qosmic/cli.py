"""Command-line interface for qosmic."""

from pathlib import Path
from typing import Annotated

import typer

from qosmic import AnalysisError, SourceLocation, analyze_functional_processes

app = typer.Typer(no_args_is_help=True)


@app.callback()
def main() -> None:
    """Automate functional size measurement for Python software."""


def _format_location(location: SourceLocation) -> str:
    return f"{location.path}:{location.line}:{location.column}"


@app.command()
def fpid(
    paths: Annotated[
        list[Path],
        typer.Argument(
            help="One or more Python files or directories defining the selected scope."
        ),
    ],
) -> None:
    """Identify functional processes in the selected scope.

    Args:
        paths: Python files or directories to analyze together.
    """
    try:
        result = analyze_functional_processes(paths)
    except AnalysisError as error:
        for issue in error.issues:
            location = str(issue.path) if issue.path is not None else "<scope>"
            if issue.line is not None:
                location += f":{issue.line}"
                if issue.column is not None:
                    location += f":{issue.column}"
            typer.echo(f"{issue.code}: {location}: {issue.message}", err=True)
        raise typer.Exit(code=1) from None

    typer.echo(f"Rule: {result.rule_id}")
    typer.echo(f"Selected files: {len(result.selected_files)}")
    typer.echo(f"Confirmed FPs: {result.confirmed_fp_count}")
    typer.echo(
        f"Unresolved calls: {len(result.unresolved_calls)} (excluded from FP count)"
    )
    typer.echo("\nFunctional processes:")
    if not result.functional_processes:
        typer.echo("  None")
    for process in result.functional_processes:
        typer.echo(f"  {process.name} [{process.classification}]")
        if process.definition is not None:
            typer.echo(f"    Definition: {_format_location(process.definition)}")
        if not process.callable_type_verified:
            typer.echo("    Callable type: unverified")
        if process.classification == "external":
            for evidence in process.evidence:
                typer.echo(
                    f"    {evidence.kind}: {evidence.expression} "
                    f"at {_format_location(evidence.location)}"
                )

    if result.has_unresolved_calls:
        typer.echo("\nUnresolved calls (excluded from FP count):")
        for unresolved in result.unresolved_calls:
            evidence = unresolved.evidence
            typer.echo(
                f"  {evidence.expression} at {_format_location(evidence.location)}"
                f": {unresolved.reason}"
            )


if __name__ == "__main__":
    app()
