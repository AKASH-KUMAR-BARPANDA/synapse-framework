"""Runtime dispatcher for the optional ``synapse-turbo`` Rust/PyO3 accelerator."""

from __future__ import annotations

import importlib
import os
import threading
from types import ModuleType
from typing import Any

TURBO_ABI_VERSION: int = 1

_DISABLE_VALUES = frozenset({"0", "false", "off", "no", "disable", "disabled"})
_REQUIRE_VALUES = frozenset({"1", "true", "on", "yes", "require", "required"})

_lock = threading.Lock()
_cached_module: ModuleType | None = None
_import_attempted: bool = False
_last_error: str | None = None


def _env_mode() -> str:
    raw = os.getenv("SYNAPSE_TURBO")
    return (raw if raw is not None else "auto").strip().lower() or "auto"


def _load_turbo_module() -> tuple[ModuleType | None, str | None]:
    global _cached_module, _import_attempted, _last_error

    if _import_attempted:
        return _cached_module, _last_error

    with _lock:
        if _import_attempted:
            return _cached_module, _last_error
        try:
            mod = importlib.import_module("synapse_turbo")
        except ImportError as exc:
            _cached_module = None
            _last_error = str(exc)
            _import_attempted = True
            return None, _last_error

        mod_abi = getattr(mod, "TURBO_ABI_VERSION", None)
        if mod_abi != TURBO_ABI_VERSION:
            _cached_module = None
            _last_error = (
                f"synapse_turbo ABI version mismatch: expected {TURBO_ABI_VERSION}, "
                f"got {mod_abi!r}"
            )
            _import_attempted = True
            return None, _last_error

        _cached_module = mod
        _last_error = None
        _import_attempted = True
        return _cached_module, None


def get_turbo() -> ModuleType | None:
    """Returns the ``synapse_turbo`` extension module when enabled and compatible.

    Behavior is controlled by ``SYNAPSE_TURBO``:
    - ``"0"``, ``"false"``, ``"off"``, ``"no"``, ``"disable"``, ``"disabled"``:
      Forces pure-Python fallback by returning ``None``.
    - ``"1"``, ``"true"``, ``"on"``, ``"yes"``, ``"require"``, ``"required"``:
      Raises ``ImportError`` if ``synapse_turbo`` is unavailable or ABI-incompatible.
    - ``"auto"`` (default): Returns ``synapse_turbo`` if installed, else ``None``.
    """
    mode = _env_mode()
    if mode in _DISABLE_VALUES:
        return None

    mod, err = _load_turbo_module()
    if mod is None and mode in _REQUIRE_VALUES:
        detail = f" ({err})" if err else ""
        raise ImportError(
            "SYNAPSE_TURBO requires 'synapse-turbo', which is not available"
            f"{detail}. Install with: pip install \"synapse-framework[turbo]\""
        )
    return mod


def has_turbo() -> bool:
    """Returns True when the native ``synapse_turbo`` accelerator is active."""
    try:
        return get_turbo() is not None
    except ImportError:
        return False


def accel_status() -> dict[str, Any]:
    """Returns structured diagnostics about the active acceleration backend."""
    mode = _env_mode()
    if mode in _DISABLE_VALUES:
        return {
            "available": False,
            "enabled": False,
            "mode": mode,
            "backend": "python",
            "abi_version": TURBO_ABI_VERSION,
            "turbo_abi_version": None,
            "version": None,
            "features": [],
            "disabled_by_env": True,
        }

    mod, err = _load_turbo_module()
    if mod is None:
        return {
            "available": False,
            "enabled": False,
            "mode": mode,
            "backend": "python",
            "abi_version": TURBO_ABI_VERSION,
            "turbo_abi_version": None,
            "version": None,
            "features": [],
            "error": err,
        }

    features_raw = getattr(mod, "TURBO_FEATURES", ())
    return {
        "available": True,
        "enabled": True,
        "mode": mode,
        "backend": "rust",
        "abi_version": TURBO_ABI_VERSION,
        "turbo_abi_version": getattr(mod, "TURBO_ABI_VERSION", None),
        "version": getattr(mod, "__version__", None),
        "features": list(features_raw),
    }


__all__ = [
    "TURBO_ABI_VERSION",
    "accel_status",
    "get_turbo",
    "has_turbo",
]
