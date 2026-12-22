"""τ²-bench integration: episode context, policy index, confirmation gate and agent adapter.

Importing this package points ``TAU2_DATA_DIR`` at the vendored data (unless already set)
before any ``tau2`` module is imported, because τ² reads it at import time.
"""

from support_ops.tau2.data import ensure_data_dir

ensure_data_dir()
