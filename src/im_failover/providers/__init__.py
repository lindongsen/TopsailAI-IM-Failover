"""IM providers: one module per IM, registered at import time.

Author: DawsonLin
Purpose: Import every provider module so its registration runs, and expose the
registry entry points the rest of the component uses.

Adding an IM means adding one module here that implements `ImProvider` and
calling `register(...)` at import time, then adding its import line below.
"""

from __future__ import annotations

from . import weixin  # noqa: F401 - imported for its registration side effect
from .base import ImProvider, Probe
from .registry import (
    DEFAULT_PROVIDER,
    ProviderError,
    available,
    get_provider,
    register,
)

__all__ = [
    "DEFAULT_PROVIDER",
    "ImProvider",
    "Probe",
    "ProviderError",
    "available",
    "get_provider",
    "register",
]
