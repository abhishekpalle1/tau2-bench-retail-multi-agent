"""Location of the vendored τ²-bench data (``data/tau2/domains/retail``)."""

import os
from pathlib import Path

DATA_DIR_ENV = "TAU2_DATA_DIR"
DEFAULT_DATA_DIR = Path(__file__).resolve().parents[3] / "data"


def ensure_data_dir() -> Path:
    """Default ``TAU2_DATA_DIR`` to the repository ``data/`` directory; return the value."""
    os.environ.setdefault(DATA_DIR_ENV, str(DEFAULT_DATA_DIR))
    return Path(os.environ[DATA_DIR_ENV])


def retail_dir() -> Path:
    return ensure_data_dir() / "tau2" / "domains" / "retail"


def load_retail_policy() -> str:
    return (retail_dir() / "policy.md").read_text(encoding="utf-8")
