from __future__ import annotations

import asyncio
import sys
import unittest
try:
    from PIL import Image as _PILImg
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False
from pathlib import Path
from types import SimpleNamespace

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.config_utils import call_llm_with_safe_fallback, resolve_extractor_provider  # noqa: E402
from core.game_corner import _load_font  # noqa: E402


class _StockAstrBotContext:
    """Mimics unpatched upstream AstrBot 4.30.2 (no functional_provider_id, no fallback_provider_ids)."""

    def __init__(self, *, providers: dict[str, object], failing_ids: set[str] | None = None) -> None:
        self._providers = providers
        self._failing = failing_ids or set()
        self.called_ids: list[str] = []

    def get_config(self):
        return {
            "provider_settings": {},
            "provider": [
                {"id": pid, "type": "openai_chat_completion", "enable": True}
                for pid in self._providers
            ],
        }

    def get_provider_by_id(self, pid: str):
        return self._providers.get(pid)

    def get_all_providers(self):
        return [
            SimpleNamespace(meta=lambda p=pid: SimpleNamespace(id=p, type="openai_chat_completion"))
            for pid in self._providers
        ]

    async def llm_generate(self, *, chat_provider_id: str, prompt: str | None = None, system_prompt: str | None = None, **kwargs):
        self.called_ids.append(chat_provider_id)
        if chat_provider_id in self._failing:
            raise RuntimeError(f"upstream failed on {chat_provider_id}")
        return SimpleNamespace(completion_text=f"ok:{chat_provider_id}", kw=kwargs)


class _PatchedAstrBotContext(_StockAstrBotContext):
    def __init__(self, *, providers: dict[str, object]) -> None:
        super().__init__(providers=providers)
        self.received_fallback = None

    async def llm_generate(
        self,
        *,
        chat_provider_id: str,
        prompt: str | None = None,
        system_prompt: str | None = None,
        fallback_provider_ids: list[str] | None = None,
        **kwargs,
    ):
        self.called_ids.append(chat_provider_id)
        self.received_fallback = fallback_provider_ids
        return SimpleNamespace(completion_text="ok:patched")


class TestV214AlphaHardening(unittest.TestCase):
    def test_01_stock_astrbot_auto_falls_back_to_host_chat_provider(self) -> None:
        ctx = _StockAstrBotContext(providers={"deepseek/chat": object(), "glm/flash": object()})
        h = resolve_extractor_provider(ctx, {})
        self.assertTrue(h.available)
        self.assertEqual(h.source, "auto_host_chat_fallback")
        self.assertEqual(h.provider_id, "deepseek/chat")
        self.assertEqual(h.fallback_ids, ["glm/flash"])

    def test_02_call_llm_performs_real_serial_fallback_on_stock_host(self) -> None:
        ctx = _StockAstrBotContext(
            providers={"primary/bad": object(), "backup/good": object()},
            failing_ids={"primary/bad"},
        )
        resp = asyncio.run(
            call_llm_with_safe_fallback(
                ctx,
                chat_provider_id="primary/bad",
                prompt="hi",
                fallback_provider_ids=["backup/good"],
            )
        )
        self.assertEqual(resp.completion_text, "ok:backup/good")
        self.assertEqual(ctx.called_ids, ["primary/bad", "backup/good"])

    def test_03_call_llm_forwards_native_fallback_on_patched_host(self) -> None:
        ctx = _PatchedAstrBotContext(providers={"primary/ok": object(), "backup/ok": object()})
        resp = asyncio.run(
            call_llm_with_safe_fallback(
                ctx,
                chat_provider_id="primary/ok",
                prompt="hi",
                fallback_provider_ids=["backup/ok"],
            )
        )
        self.assertEqual(resp.completion_text, "ok:patched")
        self.assertEqual(ctx.received_fallback, ["backup/ok"])

    @unittest.skipUnless(PIL_AVAILABLE, 'Pillow required for image rendering test')
    def test_04_requirements_declares_pillow_and_font_loader_safe(self) -> None:
        req = (PLUGIN_ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("Pillow", req)
        font = _load_font(16, bold=True)
        self.assertIsNotNone(font)


if __name__ == "__main__":
    unittest.main(verbosity=2)
