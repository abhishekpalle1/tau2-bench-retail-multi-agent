"""``python -m support_ops.tau2 run ...``: τ²'s own CLI with the ``support_ops`` agent.

Registers the agent factory, defaults ``--agent support_ops``, fills ``--agent-llm`` from
``AGENT_MODEL`` (results metadata only) and ``--user-llm`` from ``USER_SIM_MODEL`` (τ²'s
defaults are not Gemini), then delegates to ``tau2.cli.main`` inside a tracing session.
"""

import io
import os
import sys
from collections.abc import Sequence

from support_ops.tau2.data import ensure_data_dir

_HELP_FLAGS = frozenset({"-h", "--help"})
_GEMINI_KEY_ENV = "GEMINI_API_KEY"


def _has_flag(args: Sequence[str], flag: str) -> bool:
    return any(arg == flag or arg.startswith(f"{flag}=") for arg in args)


def _prepare_run_args(args: list[str]) -> list[str] | str:
    """Return completed ``run`` arguments, or an error message."""
    from support_ops.config import get_settings
    from support_ops.tau2.agent_adapter import AGENT_NAME

    settings = get_settings()
    completed = list(args)
    if not _has_flag(completed, "--agent"):
        completed += ["--agent", AGENT_NAME]
    if not _has_flag(completed, "--agent-llm") and settings.agent_model:
        completed += ["--agent-llm", settings.agent_model]
    if not _has_flag(completed, "--user-llm"):
        if not settings.user_sim_model:
            return "Set USER_SIM_MODEL (for example gemini/<model>) or pass --user-llm."
        completed += ["--user-llm", settings.user_sim_model]
    # τ²'s user simulator calls Gemini through LiteLLM, which reads the process environment.
    if settings.gemini_api_key is not None and not os.environ.get(_GEMINI_KEY_ENV):
        os.environ[_GEMINI_KEY_ENV] = settings.gemini_api_key.get_secret_value()
    return completed


def _tolerate_unencodable_output() -> None:
    # τ²'s help and logs contain non-ASCII text; a cp1252 Windows console would raise on it.
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="replace")


def main(argv: Sequence[str] | None = None) -> int:
    _tolerate_unencodable_output()
    ensure_data_dir()
    from support_ops.tau2.agent_adapter import register

    register()
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "run" and not _HELP_FLAGS.intersection(args):
        prepared = _prepare_run_args(args[1:])
        if isinstance(prepared, str):
            print(prepared, file=sys.stderr)
            return 2
        args = ["run", *prepared]

    from tau2.cli import main as tau2_main

    from support_ops.config import get_settings
    from support_ops.observability.tracing import tracing_session

    saved_argv = sys.argv
    sys.argv = ["tau2", *args]
    try:
        with tracing_session(get_settings()):
            tau2_main()
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    finally:
        sys.argv = saved_argv
    return 0
