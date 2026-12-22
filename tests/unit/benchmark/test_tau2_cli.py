"""``python -m support_ops.tau2``: τ²'s CLI with ``support_ops`` defaults filled in."""

import pytest

pytest.importorskip("tau2", reason="tau2-bench is not installed")

from support_ops import config
from support_ops.tau2 import cli


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    values: dict[str, object] = {}
    monkeypatch.setattr(config, "get_settings", lambda: config.Settings(_env_file=None, **values))
    return values


def test_run_requires_a_user_simulator_model(settings: dict[str, object]) -> None:
    assert isinstance(cli._prepare_run_args(["--domain", "retail"]), str)


def test_run_defaults_the_agent_and_models_from_configuration(
    settings: dict[str, object],
) -> None:
    settings.update(agent_model="gemini-x", user_sim_model="gemini/gemini-x")

    assert cli._prepare_run_args(["--domain", "retail"]) == [
        "--domain",
        "retail",
        "--agent",
        "support_ops",
        "--agent-llm",
        "gemini-x",
        "--user-llm",
        "gemini/gemini-x",
    ]


def test_explicit_flags_are_kept(settings: dict[str, object]) -> None:
    args = ["--agent=llm_agent", "--agent-llm", "a", "--user-llm=b"]

    assert cli._prepare_run_args(list(args)) == args


def test_missing_user_model_exits_with_usage_error(
    settings: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["run", "--domain", "retail"]) == 2
    assert "USER_SIM_MODEL" in capsys.readouterr().err
