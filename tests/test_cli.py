from typer.testing import CliRunner

from marlowe.cli import app


def test_scan_command_is_registered() -> None:
    result = CliRunner().invoke(app, ["scan", "--help"])
    assert result.exit_code == 0
    assert "--once" in result.output


def test_check_command_is_registered() -> None:
    result = CliRunner().invoke(app, ["check", "--help"])
    assert result.exit_code == 0
    assert "check" in result.output


def test_candidates_command_is_registered() -> None:
    result = CliRunner().invoke(app, ["candidates", "--help"])
    assert result.exit_code == 0
    assert "candidate" in result.output


def test_label_command_is_registered() -> None:
    result = CliRunner().invoke(app, ["label", "--help"])
    assert result.exit_code == 0
    assert "label" in result.output


def test_llm_label_command_is_registered() -> None:
    result = CliRunner().invoke(app, ["llm-label", "--help"])
    assert result.exit_code == 0
    assert "--limit" in result.output


def test_report_command_is_registered() -> None:
    result = CliRunner().invoke(app, ["report", "--help"])
    assert result.exit_code == 0
    assert "precision" in result.output
