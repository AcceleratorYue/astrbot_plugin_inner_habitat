"""Pure Python unit tests (zero astrbot dependency required)."""

from __future__ import annotations

import importlib.util
import sys
import types


class _NoopLogger:
    def debug(self, *_args, **_kwargs) -> None:
        return None

    def info(self, *_args, **_kwargs) -> None:
        return None

    def warning(self, *_args, **_kwargs) -> None:
        return None

    def error(self, *_args, **_kwargs) -> None:
        return None

    def exception(self, *_args, **_kwargs) -> None:
        return None


def install_unit_stubs() -> None:
    """Install lightweight pure-Python stubs when running outside real AstrBot runtime."""
    if "astrbot.api" not in sys.modules:
        root_pkg = sys.modules.get("astrbot") or types.ModuleType("astrbot")
        api_mod = types.ModuleType("astrbot.api")
        api_mod.logger = _NoopLogger()  # type: ignore[attr-defined]
        root_pkg.api = api_mod  # type: ignore[attr-defined]
        sys.modules["astrbot"] = root_pkg
        sys.modules["astrbot.api"] = api_mod

    if "aiohttp" not in sys.modules and importlib.util.find_spec("aiohttp") is None:
        aio_mod = types.ModuleType("aiohttp")

        class _ClientTimeout:
            def __init__(self, total: float = 6.0) -> None:
                self.total = total

        class _ClientSession:
            def __init__(self, *args, **kwargs) -> None:
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            def get(self, *args, **kwargs):
                raise RuntimeError("aiohttp network calls disabled in bare unit test")

        aio_mod.ClientTimeout = _ClientTimeout  # type: ignore[attr-defined]
        aio_mod.ClientSession = _ClientSession  # type: ignore[attr-defined]
        sys.modules["aiohttp"] = aio_mod


install_unit_stubs()
