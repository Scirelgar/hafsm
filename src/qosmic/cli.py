"""Command-line interface for qosmic."""

import typer

app = typer.Typer()


@app.command()
def main():
    """Main entry point for qosmic."""
    print("Hello, World!")


if __name__ == "__main__":
    app()
