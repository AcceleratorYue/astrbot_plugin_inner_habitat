"""Pure standard-library unit tests (zero real AstrBot host dependency).

This package's ``__init__.py`` installs a complete lightweight AstrBot host facade into
``sys.modules`` BEFORE any unit test module imports ``main.py`` or ``core/*``.

To guarantee the stubs are actually used (and never bypassed):
- Always discover unit tests with top_level_dir set to repo root, e.g.
  ``python -m unittest discover -s tests/unit -t . -p "test_*.py"`` (or ``python scripts/run_tests.py unit``).
  Omitting ``-t .`` makes unittest import modules as top-level ``test_*`` and SKIP this file.
- Stub ``astrbot`` and ``astrbot.core`` packages carry ``__path__ = []`` so Python cannot fall back to a
  real AstrBot installation in site-packages. Unit tests must never import ``astrbot.core.*`` host internals;
  genuinely host-coupled tests belong in ``tests/integration/``.
"""
from __future__ import annotations

import importlib.util
import re
import sys
import tempfile
import types
from pathlib import Path
from types import SimpleNamespace


class _NoopLogger:
    def debug(self, *_args, **_kwargs) -> None:
        return None

    def info(self, *_args, **_kwargs) -> None:
        return None

    def warning(self, *_args, **_kwargs) -> None:
        return None

    def warn(self, *_args, **_kwargs) -> None:
        return None

    def error(self, *_args, **_kwargs) -> None:
        return None

    def exception(self, *_args, **_kwargs) -> None:
        return None

    def critical(self, *_args, **_kwargs) -> None:
        return None


class _LLMToolRegistry:
    def __init__(self) -> None:
        self.func_list: list[Any] = []  # type: ignore[name-defined]


def _new_llm_tool_registry() -> _LLMToolRegistry:
    reg = _LLMToolRegistry()
    reg.func_list = []
    return reg


llm_tools = _new_llm_tool_registry()


def _parse_docstring(text: str):
    params = []
    for line in str(text or "").splitlines():
        m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)\s*[:：]", line)
        if m:
            params.append(SimpleNamespace(arg_name=m.group(1), type_name=m.group(2)))
    return SimpleNamespace(params=params)


docstring_parser = SimpleNamespace(parse=_parse_docstring)


# ---- Decorator implementations (defined at module top so __module__ == "tests.unit") ----


def llm_tool(name: str | None = None, *_args, **_kwargs):
    """Stub of filter.llm_tool: keep function callable, attach .name and register in llm_tools.func_list."""

    def _deco(fn):
        tname = str(name or getattr(fn, "__name__", "tool"))
        fn.name = tname  # type: ignore[attr-defined]
        fn.description = str(getattr(fn, "__doc__", "") or "").strip()  # type: ignore[attr-defined]
        llm_tools.func_list = [t for t in llm_tools.func_list if getattr(t, "name", "") != tname]
        llm_tools.func_list.append(SimpleNamespace(name=tname, func=fn, description=fn.description))
        return fn

    return _deco


def _passthrough_deco(*args, **kwargs):
    if len(args) == 1 and callable(args[0]) and not kwargs:
        return args[0]

    def _deco(fn):
        return fn

    return _deco


class _CommandGroup:
    """Mirror AstrBot's CommandGroup decorator surface: `.command(name)` returns sub-fn unchanged."""

    def __init__(self, fn, name: str):
        self.func = fn
        self.name = str(name)
        self.__name__ = getattr(fn, "__name__", str(name))
        self.__doc__ = getattr(fn, "__doc__", None)
        self.sub_commands: dict[str, Any] = {}

    def command(self, name: str | None = None, *_args, **_kwargs):
        def _deco(subfn):
            key = str(name or getattr(subfn, "__name__", "sub"))
            self.sub_commands[key] = subfn
            return subfn

        return _deco

    def __call__(self, *args, **kwargs):
        return self.func(*args, **kwargs)


def command_group(name: str = "", *_args, **_kwargs):
    def _deco(fn):
        return _CommandGroup(fn, name or getattr(fn, "__name__", "group"))

    return _deco


command = _passthrough_deco
permission_type = _passthrough_deco
event_message_type = _passthrough_deco
on_llm_request = _passthrough_deco
on_llm_response = _passthrough_deco
on_decorating_result = _passthrough_deco
on_using_llm_tool = _passthrough_deco

PermissionType = SimpleNamespace(ADMIN="admin", MEMBER="member", GROUP_ADMIN="group_admin", GROUP_OWNER="group_owner")
EventMessageType = SimpleNamespace(ALL="all", PRIVATE_MESSAGE="private_message", GROUP_MESSAGE="group_message", OTHER_MESSAGE="other_message")


# ---- Message & provider value objects ----


class AstrMessageEvent:  # type-annotation facade
    pass


class Plain:
    def __init__(self, text: str = ""):
        self.text = str(text)


class Image:
    def __init__(self, file: str = ""):
        self.file = str(file)

    @classmethod
    def fromFileSystem(cls, path: str):
        return cls(file=str(path))

    @classmethod
    def fromURL(cls, url: str):
        return cls(file=str(url))


class LLMResponse:
    def __init__(self, completion_text: str = "", *args, **kwargs):
        self.completion_text = completion_text
        self.role = kwargs.get("role", "assistant")


class ProviderRequest:
    def __init__(self, prompt: str = "", image_urls=None, func_tool=None, contexts=None, system_prompt: str = "", **kwargs):
        self.prompt = prompt
        self.image_urls = list(image_urls or [])
        self.func_tool = func_tool
        self.contexts = list(contexts or [])
        self.system_prompt = system_prompt
        for k, v in kwargs.items():
            setattr(self, k, v)


class Context:
    pass


class Star:
    def __init__(self, context=None, *args, **kwargs):
        self.context = context

    def _get_data_dir(self):
        p = Path(tempfile.gettempdir()) / "ih_unit_star_data"
        p.mkdir(parents=True, exist_ok=True)
        return p


class StarTools:
    @staticmethod
    def get_data_dir(name: str = "") -> Path:
        p = Path(tempfile.gettempdir()) / "ih_unit_star_data" / (str(name) or "plugin")
        p.mkdir(parents=True, exist_ok=True)
        return p


class GreedyStr(str):
    pass


# ---- Module registry installer ----


def _pkg_module(name: str, **attrs) -> types.ModuleType:
    m = types.ModuleType(name)
    m.__path__ = []  # Block fallback lookup into any real installed AstrBot package!
    for k, v in attrs.items():
        setattr(m, k, v)
    sys.modules[name] = m
    return m


def install_unit_stubs() -> None:
    """Install complete pure-Python AstrBot stubs; block real AstrBot host package imports."""
    root_pkg = _pkg_module("astrbot")
    api_mod = _pkg_module("astrbot.api", logger=_NoopLogger())
    root_pkg.api = api_mod

    filter_mod = _pkg_module(
        "astrbot.api.event.filter",
        llm_tool=llm_tool,
        command=command,
        command_group=command_group,
        permission_type=permission_type,
        PermissionType=PermissionType,
        EventMessageType=EventMessageType,
        event_message_type=event_message_type,
        on_llm_request=on_llm_request,
        on_llm_response=on_llm_response,
        on_decorating_result=on_decorating_result,
        on_using_llm_tool=on_using_llm_tool,
    )
    event_mod = _pkg_module("astrbot.api.event", AstrMessageEvent=AstrMessageEvent, filter=filter_mod)
    api_mod.event = event_mod

    msg_comp_mod = _pkg_module("astrbot.api.message_components", Image=Image, Plain=Plain)
    api_mod.message_components = msg_comp_mod
    prov_mod = _pkg_module("astrbot.api.provider", LLMResponse=LLMResponse, ProviderRequest=ProviderRequest)
    api_mod.provider = prov_mod
    star_mod = _pkg_module("astrbot.api.star", Context=Context, Star=Star, StarTools=StarTools)
    # Note: service_contract / requires_services intentionally omitted here so service_compat.py uses its
    # built-in pure-Python stub branch as designed for bare unit-test environments.
    api_mod.star = star_mod

    def _web_json_response(payload=None, status_code: int = 200, **kwargs):
        return payload if payload is not None else {"status": "ok", "code": status_code}

    def _web_error_response(message: str = "error", status_code: int = 400, data=None, **kwargs):
        return {"status": "error", "message": message, "code": status_code, "data": data}

    web_mod = _pkg_module(
        "astrbot.api.web",
        json_response=_web_json_response,
        error_response=_web_error_response,
        request=None,
    )
    api_mod.web = web_mod

    class AgentSessionRef:
        def __init__(self, runtime: str = "astrbot", session_id: str = "", **kwargs):
            self.runtime = runtime
            self.session_id = session_id
            for k, v in kwargs.items():
                setattr(self, k, v)

    class MessageSession:
        def __init__(self, platform_id: str = "", session_id: str = "", **kwargs):
            self.platform_id = platform_id
            self.session_id = session_id
            for k, v in kwargs.items():
                setattr(self, k, v)

        @classmethod
        def from_str(cls, umo: str):
            s = str(umo or "")
            parts = s.split(":")
            pid = parts[0] if parts else ""
            sid = parts[-1] if len(parts) >= 3 else s
            obj = cls(platform_id=pid, session_id=sid)
            obj.umo = s
            return obj

        def __str__(self) -> str:
            return getattr(self, "umo", f"{self.platform_id}:{self.session_id}")

    class AgentWakeupEvent:
        def __init__(self, **kwargs):
            self._extras: dict = {}
            for k, v in kwargs.items():
                setattr(self, k, v)
            self.message_str = str(kwargs.get("prompt") or "")
            sess = kwargs.get("session")
            self.unified_msg_origin = getattr(sess, "umo", "") if sess is not None else ""

        def get_message_str(self) -> str:
            return self.message_str

        def set_extra(self, k: str, v) -> None:
            self._extras[k] = v

        def get_extra(self, k: str, default=None):
            return self._extras.get(k, default)

    _pkg_module("astrbot.core.agent")
    _pkg_module("astrbot.core.agent.events", AgentSessionRef=AgentSessionRef)
    _pkg_module("astrbot.core.platform")
    _pkg_module("astrbot.core.platform.agent_wakeup_event", AgentWakeupEvent=AgentWakeupEvent)
    _pkg_module("astrbot.core.platform.message_session", MessageSession=MessageSession)

    _pkg_module("astrbot.core")
    _pkg_module("astrbot.core.star")
    _pkg_module("astrbot.core.star.filter")
    _pkg_module("astrbot.core.star.filter.command", GreedyStr=GreedyStr)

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
