from typer.testing import CliRunner

from marlowe.cli import app


def test_scan_command_is_registered() -> None:
    result = CliRunner().invoke(app, ["scan", "--help"])
    assert result.exit_code == 0
    assert "--once" in result.output
