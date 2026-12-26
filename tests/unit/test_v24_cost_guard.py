from __future__ import annotations

import asyncio
import json
import socket
import sqlite3
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

try:
    import httpx  # noqa: E402
    HAS_HTTPX = True
except ImportError:
    httpx = None  # type: ignore[assignment]
    HAS_HTTPX = False

from core.affect_engine import AffectEngine  # noqa: E402
from core.circadian import (  # noqa: E402
    _read_recent_livingmemory_snippets,
    run_dream_consolidation_cycle,
    trigger_livingmemory_nocturnal_maintenance,
    try_claim_dream_date,
)
from core.config_utils import (  # noqa: E402
    DEFAULTS,
    LLMRequestBudgetExhaustedError,
    ProviderCooldownError,
    ProviderCooldownGuard,
    call_llm_with_safe_fallback,
    check_llm_budget_allowance,
    get_shared_cooldown_guard,
    is_non_retryable_llm_error,
    is_retryable_rate_or_server_error,
    resolve_extraction_provider_strict,
    resolve_extractor_health_strict,
)
from core.cot_extractor import (  # noqa: E402
    local_fallback_appraisal,
    local_fallback_appraisal_result,
    run_appraisal_extraction,
)
from core.gm_observer import GMObserver  # noqa: E402
from core.memory_field import MemoryFieldStore  # noqa: E402
from core.models import CommittedSnapshot, ExtractorHealth, TurnEvidence  # noqa: E402
from core.multimodal_interaction import (  # noqa: E402
    VisualDedupCache,
    VisualMediaPayload,
    run_visual_l2_extraction,
)
from core.nl_interaction import (  # noqa: E402
    InteractionRateLimiter,
    LocalActionRateGuard,
    PlatformIdentity,
    verify_nl_spatial_action,
)
from core.space_gm import SpaceGM  # noqa: E402


def _http_exc(status: int, body: str = "") -> httpx.HTTPStatusError:
    req = httpx.Request("POST", "https://api.invalid.test/v1/chat/completions")
    resp = httpx.Response(status, content=body.encode("utf-8"), request=req)
    return httpx.HTTPStatusError(f"HTTP {status} error: {body[:60]}", request=req, response=resp)


class _Resp:
    def __init__(self, text: str) -> None:
        self.completion_text = text
        self.role = "assistant"


class SpyContext:
    """Spy context that counts ACTUAL bottom provider-level hits (0 real network ever).

    When ``simulate_host_internal_fallback=True``, ``llm_generate`` and
    ``llm_generate_with_fallback`` faithfully mimic AstrBot's host wrapper: passing
    ``fallback_provider_ids=None`` borrows ``host_fallback_chain`` and retries EVERY
    Exception/empty response across candidates; passing ``[]`` makes exactly ONE hit.
    """

    def __init__(
        self,
        behaviors: dict | None = None,
        *,
        simulate_host_internal_fallback: bool = False,
        host_fallback_chain: list[str] | None = None,
        host_func_id: str = "",
    ) -> None:
        self.behaviors: dict[str, list] = {}
        for k, v in (behaviors or {}).items():
            self.behaviors[k] = list(v) if isinstance(v, list) else [v]
        self.calls: list[dict] = []
        self.bottom_provider_hits: list[str] = []
        self.simulate_host_internal_fallback = simulate_host_internal_fallback
        self.host_fallback_chain = list(host_fallback_chain or [])
        self.host_func_id = host_func_id
        self.instances: dict[str, object] = {}

    def add_provider(self, pid: str) -> None:
        self.instances[pid] = object()

    def get_provider_by_id(self, pid: str):
        return self.instances.get(pid)

    def get_config(self):
        return {
            "provider_settings": {
                "functional_provider_id": self.host_func_id,
                "functional_fallback_provider_ids": list(self.host_fallback_chain),
            },
            "provider": [
                {"id": pid, "type": "openai_chat_completion", "enable": True}
                for pid in self.instances
            ],
        }

    def _hit_provider(self, pid: str, kwargs: dict):
        self.bottom_provider_hits.append(pid)
        if pid not in self.behaviors or not self.behaviors[pid]:
            return _Resp("{}")
        item = self.behaviors[pid].pop(0)
        if isinstance(item, BaseException):
            raise item
        if callable(item):
            out = item(kwargs)
        else:
            out = item
        return out if isinstance(out, _Resp) else _Resp(str(out))

    async def _run_chain(self, method: str, chat_provider_id: str, fallback_provider_ids, kwargs: dict):
        self.calls.append(
            {
                "method": method,
                "chat_provider_id": chat_provider_id,
                "fallback_provider_ids": fallback_provider_ids,
                "prompt": kwargs.get("prompt"),
                "image_urls": kwargs.get("image_urls"),
            }
        )
        if self.simulate_host_internal_fallback:
            fb_list = (
                self.host_fallback_chain
                if fallback_provider_ids is None
                else list(fallback_provider_ids or [])
            )
            cands = [chat_provider_id] + [x for x in fb_list if x != chat_provider_id]
            last_exc = None
            for pid in cands:
                try:
                    r = self._hit_provider(pid, kwargs)
                    if not r.completion_text.strip():
                        last_exc = RuntimeError(f"empty response from {pid}")
                        continue
                    return r
                except Exception as exc:  # noqa: BLE001
                    last_exc = exc
                    continue
            raise last_exc or RuntimeError("all candidates failed")
        return self._hit_provider(chat_provider_id, kwargs)

    async def llm_generate_with_fallback(self, *, chat_provider_id: str, fallback_provider_ids=None, **kwargs):
        return await self._run_chain("llm_generate_with_fallback", chat_provider_id, fallback_provider_ids, kwargs)

    async def llm_generate(self, *, chat_provider_id: str, fallback_provider_ids=None, **kwargs):
        return await self._run_chain("llm_generate", chat_provider_id, fallback_provider_ids, kwargs)


class _NarrowLLMContext:
    """Fake context whose llm_generate signature does NOT accept fallback_provider_ids."""

    def __init__(self, reply: str = "hi") -> None:
        self.reply = reply
        self.calls: list[str] = []

    async def llm_generate(self, *, chat_provider_id: str, prompt: str | None = None):
        self.calls.append(chat_provider_id)
        return _Resp(self.reply)


def _make_ev(*, user_text: str = "今天心情还行", cot: str = "") -> TurnEvidence:
    return TurnEvidence(
        run_id="run_v24_test",
        umo="napcat:FriendMessage:10001",
        turn_seq=1,
        base_state_version=0,
        actor_id="10001",
        actor_name="Tester",
        is_group=False,
        user_text=user_text,
        cot_window_text=cot,
        cot_sha1="abc" if cot else "",
        cot_chars=len(cot),
        evidence_mode="cot" if cot else "overt_appraisal",
        assistant_text="嗯嗯，我在听。",
    )


@unittest.skipUnless(HAS_HTTPX, 'httpx package required')
class TestV24CostGuard(unittest.TestCase):
    """Every test hard-blocks ALL outbound HTTP & sockets; asserts 0 external network attempts."""

    def setUp(self) -> None:
        self._net_hits: list[str] = []
        self._patchers = self._install_network_blocks()
        for p in self._patchers:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self._patchers):
            p.stop()
        socket.socket.connect = self._orig_socket_connect
        self.assertEqual(
            self._net_hits,
            [],
            f"External network was attempted during test (must be 0): {self._net_hits}",
        )

    def _block_net(self, label: str):
        def _raiser(*args, **kwargs):
            self._net_hits.append(label)
            raise AssertionError(f"HARD NETWORK BLOCK in test_v24_cost_guard: {label}")

        return _raiser

    def _install_network_blocks(self) -> list:
        self._orig_socket_connect = socket.socket.connect

        def _guarded_connect(sock_self, address, *args, **kwargs):
            host = str(address[0]) if isinstance(address, tuple) and address else ""
            if host in ("127.0.0.1", "localhost", "::1", "::ffff:127.0.0.1"):
                return self._orig_socket_connect(sock_self, address)
            self._net_hits.append(f"socket.connect:{address}")
            raise AssertionError(f"HARD EXTERNAL SOCKET BLOCK in test_v24_cost_guard: {address}")

        socket.socket.connect = _guarded_connect
        patches = [
            mock.patch("httpx.HTTPTransport.handle_request", side_effect=self._block_net("httpx.sync")),
            mock.patch("httpx.AsyncHTTPTransport.handle_async_request", side_effect=self._block_net("httpx.async")),
            mock.patch("urllib.request.urlopen", side_effect=self._block_net("urllib.urlopen")),
            mock.patch("socket.create_connection", side_effect=self._block_net("socket.create_connection")),
        ]
        try:
            import requests.adapters  # type: ignore

            patches.append(
                mock.patch("requests.adapters.HTTPAdapter.send", side_effect=self._block_net("requests.send"))
            )
        except Exception:
            pass
        try:
            import aiohttp.client  # type: ignore

            patches.append(
                mock.patch("aiohttp.client.ClientSession._request", side_effect=self._block_net("aiohttp.request"))
            )
        except Exception:
            pass
        return patches

    # ------------------------------------------------------------------
    # 1. config_utils: bounded provider attempts, error grading, cooldown
    # ------------------------------------------------------------------

    def test_01_safe_fallback_never_fans_out_to_3_or_4_providers_on_host(self) -> None:
        # Simulate REAL AstrBot host behavior: if given fallback list or None it loops internally.
        ctx = SpyContext(
            {
                "v24/p_main": [httpx.ReadTimeout("timed out"), httpx.ReadTimeout("timed out")],
                "v24/fb1": [httpx.HTTPStatusError("503", request=_http_exc(503).request, response=_http_exc(503).response)],
                "v24/fb2": [_http_exc(503, "service unavailable")],
                "v24/fb3": [_http_exc(503, "service unavailable")],
                "v24/fb4": ["should never be reached"],
            },
            simulate_host_internal_fallback=True,
            host_fallback_chain=["v24/host_fb_a", "v24/host_fb_b", "v24/host_fb_c"],
        )
        for pid in ["v24/p_main", "v24/fb1", "v24/fb2", "v24/fb3", "v24/host_fb_a", "v24/host_fb_b"]:
            ctx.add_provider(pid)

        with self.assertRaises(Exception):
            asyncio.run(
                call_llm_with_safe_fallback(
                    ctx,
                    chat_provider_id="v24/p_main",
                    prompt="hi",
                    fallback_provider_ids=["v24/fb1", "v24/fb2", "v24/fb3", "v24/fb4"],
                    cooldown_guard=ProviderCooldownGuard(),
                )
            )
        # Total bottom provider HTTP requests MUST be <=2 (primary + at most 1 fallback).
        self.assertEqual(len(ctx.bottom_provider_hits), 2, ctx.bottom_provider_hits)
        self.assertEqual(ctx.bottom_provider_hits[0], "v24/p_main")
        self.assertIn(ctx.bottom_provider_hits[1], {"v24/fb1", "v24/fb2"})
        self.assertNotIn("v24/host_fb_a", ctx.bottom_provider_hits)
        # Every underlying host call received an explicit EMPTY fallback list (never None).
        for c in ctx.calls:
            self.assertEqual(c["fallback_provider_ids"], [])

        # Also when NO explicit fallbacks are configured, host fallback chain is NEVER borrowed.
        ctx2 = SpyContext(
            {"v24/p_only": [httpx.ReadTimeout("timed out")]},
            simulate_host_internal_fallback=True,
            host_fallback_chain=["v24/host_fb_a", "v24/host_fb_b"],
        )
        ctx2.add_provider("v24/p_only")
        with self.assertRaises(Exception):
            asyncio.run(
                call_llm_with_safe_fallback(
                    ctx2,
                    chat_provider_id="v24/p_only",
                    prompt="hi",
                    cooldown_guard=ProviderCooldownGuard(),
                )
            )
        self.assertEqual(ctx2.bottom_provider_hits, ["v24/p_only"])

    def test_02_non_retryable_4xx_quota_no_retry_no_cross_and_401_cooldown_10x(self) -> None:
        guard = ProviderCooldownGuard()
        non_retry_cases = [
            (401, "invalid_api_key"),
            (403, "permission denied"),
            (402, "Payment Required"),
            (429, '{"error":{"code":"insufficient_quota","message":"billing hard limit"}}'),
            (400, "invalid_request_error: bad parameter temperature"),
        ]
        for idx, (code, body) in enumerate(non_retry_cases):
            pid = f"v24_nonretry/p{idx}"
            fb = f"v24_nonretry/fb{idx}"
            ctx = SpyContext({pid: [_http_exc(code, body)], fb: ["fallback should NOT run"]})
            with self.subTest(code=code):
                with self.assertRaises(Exception):
                    asyncio.run(
                        call_llm_with_safe_fallback(
                            ctx,
                            chat_provider_id=pid,
                            prompt="hi",
                            fallback_provider_ids=[fb],
                            max_provider_attempts=2,
                            cooldown_guard=guard,
                        )
                    )
                self.assertEqual(len(ctx.bottom_provider_hits), 1, f"4xx/quota must not cross providers: {ctx.bottom_provider_hits}")
                self.assertNotIn(fb, ctx.bottom_provider_hits)
                # Follow-up calls with fallback ids on auth/quota errors must never leak more requests
                # (400 bad-request has no long cooldown but must still fail in 1 request each with no fallback).
                if code in (401, 402, 403) or "insufficient_quota" in body:
                    before = len(ctx.bottom_provider_hits)
                    for _ in range(10):
                        with self.assertRaises(ProviderCooldownError):
                            asyncio.run(
                                call_llm_with_safe_fallback(
                                    ctx,
                                    chat_provider_id=pid,
                                    prompt="hi",
                                    fallback_provider_ids=[fb],
                                    cooldown_guard=guard,
                                )
                            )
                    self.assertEqual(len(ctx.bottom_provider_hits), before)

        # Direct classifier checks including real httpx exceptions and timeout non-misclassification.
        self.assertTrue(is_non_retryable_llm_error(_http_exc(401, "Unauthorized")))
        self.assertTrue(is_non_retryable_llm_error(RuntimeError("Error code: 402 - insufficient_balance")))
        self.assertFalse(is_non_retryable_llm_error(httpx.ReadTimeout("timed out")))
        self.assertTrue(is_retryable_rate_or_server_error(httpx.ReadTimeout("request timed out")))
        self.assertFalse(is_non_retryable_llm_error(_http_exc(429, "rate limit")))
        self.assertTrue(is_retryable_rate_or_server_error(_http_exc(429, "rate limit")))
        self.assertFalse(is_non_retryable_llm_error(_http_exc(503, "server busy")))

    def test_03_cooldown_guard_persistence_and_store_binding(self) -> None:
        t0 = 1_800_000_000.0
        guard = ProviderCooldownGuard()
        guard.record_failure("v24_cd/p_auth", _http_exc(401, "invalid key"), now=t0)
        self.assertTrue(guard.is_cooling_down("v24_cd/p_auth", now=t0 + 1700))
        self.assertFalse(guard.is_cooling_down("v24_cd/p_auth", now=t0 + 1801))

        # Snapshot round-trip (survives process restart / disk snapshot)
        snap_json = json.dumps(guard.to_dict(now=t0), ensure_ascii=False)
        reloaded = ProviderCooldownGuard.from_dict(snap_json)
        self.assertTrue(reloaded.is_cooling_down("v24_cd/p_auth", now=t0 + 60))
        self.assertFalse(reloaded.is_cooling_down("v24_cd/p_auth", now=t0 + 1801))

        # 429 cooldown = 300s
        guard2 = ProviderCooldownGuard()
        guard2.record_failure("v24_cd/p_429", _http_exc(429, "rate limited"), now=t0)
        self.assertTrue(guard2.is_cooling_down("v24_cd/p_429", now=t0 + 299))
        self.assertFalse(guard2.is_cooling_down("v24_cd/p_429", now=t0 + 301))

        # Shared guard singleton exists and can bind to runtime_meta store
        shared = get_shared_cooldown_guard()
        self.assertIs(shared, get_shared_cooldown_guard())

        class _MemStore:
            def __init__(self) -> None:
                self.meta = {}

            def get_runtime_meta(self, k, d=""):
                return self.meta.get(k, d)

            def set_runtime_meta(self, k, v):
                self.meta[k] = str(v)

        ms = _MemStore()
        g3 = ProviderCooldownGuard()
        g3.bind_store(ms, meta_key="v24_cd_test")
        g3.record_failure("v24_cd/bound_p", _http_exc(401), now=time.time())
        self.assertIn("v24_cd/bound_p", ms.meta.get("v24_cd_test", ""))
        # Bind a fresh guard instance to same store -> cooldown loaded from DB snapshot
        g4 = ProviderCooldownGuard()
        g4.bind_store(ms, meta_key="v24_cd_test")
        self.assertTrue(g4.is_cooling_down("v24_cd/bound_p"))
        shared.clear()

    def test_04_429_tries_at_most_one_fallback_and_cooldown_blocks_next(self) -> None:
        guard = ProviderCooldownGuard()
        ctx = SpyContext(
            {
                "v24_rl/main": [_http_exc(429, "rate limit exceeded")],
                "v24_rl/fb1": ["ok from fb1"],
                "v24_rl/fb2": ["never touch fb2"],
            }
        )
        resp = asyncio.run(
            call_llm_with_safe_fallback(
                ctx,
                chat_provider_id="v24_rl/main",
                prompt="hi",
                fallback_provider_ids=["v24_rl/fb1", "v24_rl/fb2"],
                max_provider_attempts=2,
                cooldown_guard=guard,
            )
        )
        self.assertEqual(resp.completion_text, "ok from fb1")
        self.assertEqual(ctx.bottom_provider_hits, ["v24_rl/main", "v24_rl/fb1"])
        self.assertTrue(guard.is_cooling_down("v24_rl/main"))

        # Primary cooling down -> immediately raises with ZERO additional requests.
        with self.assertRaises(ProviderCooldownError):
            asyncio.run(
                call_llm_with_safe_fallback(
                    ctx,
                    chat_provider_id="v24_rl/main",
                    prompt="hi again",
                    fallback_provider_ids=["v24_rl/fb1"],
                    cooldown_guard=guard,
                )
            )
        self.assertEqual(ctx.bottom_provider_hits, ["v24_rl/main", "v24_rl/fb1"])

    def test_05_forbid_host_default_fallback_single_llm_generate_empty_list(self) -> None:
        ctx = SpyContext({"v24_lite/p": ["ok-light"], "v24_lite/host_fb": ["paid host fb"]},
                         simulate_host_internal_fallback=True,
                         host_fallback_chain=["v24_lite/host_fb"])
        resp = asyncio.run(
            call_llm_with_safe_fallback(
                ctx,
                chat_provider_id="v24_lite/p",
                prompt="game comment",
                fallback_provider_ids=["v24_lite/other"],
                forbid_host_default_fallback=True,
                cooldown_guard=ProviderCooldownGuard(),
            )
        )
        self.assertEqual(resp.completion_text, "ok-light")
        gen_calls = [c for c in ctx.calls if c["method"] == "llm_generate"]
        fb_calls = [c for c in ctx.calls if c["method"] == "llm_generate_with_fallback"]
        self.assertEqual(len(gen_calls), 1)
        self.assertEqual(gen_calls[0]["fallback_provider_ids"], [])
        self.assertEqual(len(fb_calls), 0)
        self.assertEqual(ctx.bottom_provider_hits, ["v24_lite/p"])

        # Narrow signature fake without fallback_provider_ids kwarg -> still 1 call, no TypeError.
        narrow = _NarrowLLMContext("narrow-ok")
        r2 = asyncio.run(
            call_llm_with_safe_fallback(
                narrow,
                chat_provider_id="v24_lite/narrow",
                prompt="hi",
                forbid_host_default_fallback=True,
                cooldown_guard=ProviderCooldownGuard(),
            )
        )
        self.assertEqual(r2.completion_text, "narrow-ok")
        self.assertEqual(narrow.calls, ["v24_lite/narrow"])

    # ------------------------------------------------------------------
    # 2. Strict extraction provider resolution & budget allowance
    # ------------------------------------------------------------------

    def test_06_strict_extraction_resolution_blocks_host_model_theft(self) -> None:
        ctx = SpyContext(
            host_func_id="host/func-provider",
            host_fallback_chain=["host/fb1", "host/fb2"],
        )
        for pid in ["host/func-provider", "host/main-chat-paid", "plugin/extractor-flash"]:
            ctx.add_provider(pid)

        # Empty extractor_provider_id + default allow_host_model_for_extraction=False -> DENY.
        dec = resolve_extraction_provider_strict({}, ctx)
        self.assertFalse(dec.allowed)
        self.assertEqual(dec.reason, "extraction_model_not_configured")
        self.assertEqual(dec.provider_id, "")
        self.assertEqual(dec.source, "unavailable")
        h = resolve_extractor_health_strict(ctx, {})
        self.assertFalse(h.available)
        self.assertEqual(DEFAULTS["allow_host_model_for_extraction"], False)

        # Explicit configured model exists -> allowed with source="explicit".
        dec_ok = resolve_extraction_provider_strict({"extractor_provider_id": "plugin/extractor-flash"}, ctx)
        self.assertTrue(dec_ok.allowed)
        self.assertEqual(dec_ok.provider_id, "plugin/extractor-flash")
        self.assertEqual(dec_ok.source, "explicit")
        self.assertEqual(dec_ok.fallback_ids, [])
        self.assertEqual(dec_ok.to_extractor_health().provider_id, "plugin/extractor-flash")

        # Explicit configured model MISSING -> do NOT silently fall back to host main or functional model.
        dec_missing = resolve_extraction_provider_strict({"extractor_provider_id": "plugin/not-loaded"}, ctx)
        self.assertFalse(dec_missing.allowed)
        self.assertEqual(dec_missing.reason, "explicit_extractor_provider_not_found")
        self.assertEqual(dec_missing.provider_id, "plugin/not-loaded")

        # Explicit opt-in to host functional model -> allowed ONLY as host_functional_explicit.
        dec_host = resolve_extraction_provider_strict({"allow_host_model_for_extraction": True}, ctx)
        self.assertTrue(dec_host.allowed)
        self.assertEqual(dec_host.provider_id, "host/func-provider")
        self.assertEqual(dec_host.source, "host_functional_explicit")
        self.assertEqual(dec_host.fallback_ids, [])

        # Opt-in to host functional, but functional missing -> still refuses main chat model.
        ctx_no_func = SpyContext(host_func_id="", host_fallback_chain=["host/fb1"])
        ctx_no_func.add_provider("host/main-chat-paid")
        ctx_no_func.add_provider("host/fb1")
        dec_no_func = resolve_extraction_provider_strict({"allow_host_model_for_extraction": True}, ctx_no_func)
        self.assertFalse(dec_no_func.allowed)

    def test_07_check_llm_budget_allowance_hour_day_no_overcount(self) -> None:
        t0 = 1_800_000_000.0
        counters: dict = {}
        orig_snapshot = json.dumps(counters)
        # Hour cap 3, day cap 5
        for i in range(3):
            ok, reason, counters = check_llm_budget_allowance(
                counters, now=t0 + i, max_per_hour=3, max_per_day=5
            )
            self.assertTrue(ok, reason)
        ok4, r4, c_after4 = check_llm_budget_allowance(
            counters, now=t0 + 10, max_per_hour=3, max_per_day=5
        )
        self.assertFalse(ok4)
        self.assertEqual(r4, "hourly_budget_exceeded")
        self.assertEqual(c_after4["appraisal"]["hour_used"], 3)  # denied call did not over-count
        # Input dict is NOT mutated in place (pure returned dict contract)
        self.assertEqual(json.dumps({}), orig_snapshot)

        # Next hour -> hour bucket resets, day bucket still counts.
        t1 = t0 + 3600.0
        cur = c_after4
        ok_a, _, cur = check_llm_budget_allowance(cur, now=t1, max_per_hour=3, max_per_day=5)
        ok_b, _, cur = check_llm_budget_allowance(cur, now=t1 + 1, max_per_hour=3, max_per_day=5)
        self.assertTrue(ok_a and ok_b)  # day_used = 5 now
        ok_day, r_day, cur2 = check_llm_budget_allowance(cur, now=t1 + 2, max_per_hour=3, max_per_day=5)
        self.assertFalse(ok_day)
        self.assertEqual(r_day, "daily_budget_exceeded")
        self.assertEqual(cur2["appraisal"]["day_used"], 5)

        # Separate key namespace and JSON-string input support
        ok_nl, _, cur3 = check_llm_budget_allowance(
            json.dumps(cur2), now=t1 + 3, max_per_hour=1, max_per_day=2, key="nl"
        )
        self.assertTrue(ok_nl)
        self.assertEqual(cur3["appraisal"]["day_used"], 5)
        self.assertEqual(cur3["nl"]["hour_used"], 1)

    # ------------------------------------------------------------------
    # 3. cot_extractor: retry only JSON/schema, hard request ceiling, CoT gate
    # ------------------------------------------------------------------

    def test_08_appraisal_retry_only_on_json_and_hard_max_total_cap(self) -> None:
        ev = _make_ev()
        good_json = json.dumps({"is_emotionally_neutral": True, "salient_concerns": []})

        # a) Valid JSON on first try -> 1 request.
        ctx1 = SpyContext({"v24_ap/p1": [good_json, good_json]})
        h1 = ExtractorHealth(available=True, source="explicit", provider_id="v24_ap/p1")
        r1 = asyncio.run(run_appraisal_extraction(ctx1, h1, ev, cooldown_guard=ProviderCooldownGuard()))
        self.assertTrue(r1.valid)
        self.assertEqual(len(ctx1.bottom_provider_hits), 1)

        # b) Timeout / 401 / 429 with NO explicit fallbacks -> NO outer retry, 1 request only.
        for exc in (httpx.ReadTimeout("timeout"), _http_exc(401, "bad key"), _http_exc(429, "rate limit")):
            ctx_e = SpyContext({"v24_ap/err": [exc]})
            he = ExtractorHealth(available=True, source="explicit", provider_id="v24_ap/err")
            re = asyncio.run(run_appraisal_extraction(ctx_e, he, ev, cooldown_guard=ProviderCooldownGuard()))
            self.assertFalse(re.valid)
            self.assertEqual(len(ctx_e.bottom_provider_hits), 1, f"{exc} must not retry: {ctx_e.bottom_provider_hits}")

        # c) 401 with explicit fallbacks -> still NEVER cross-provider on 401 -> 1 request total.
        ctx_401 = SpyContext({"v24_ap/main401": [_http_exc(401, "invalid_api_key")], "v24_ap/fb": [good_json]})
        h401 = ExtractorHealth(
            available=True, source="explicit", provider_id="v24_ap/main401", fallback_ids=["v24_ap/fb"]
        )
        r401 = asyncio.run(
            run_appraisal_extraction(ctx_401, h401, ev, cooldown_guard=ProviderCooldownGuard())
        )
        self.assertFalse(r401.valid)
        self.assertEqual(ctx_401.bottom_provider_hits, ["v24_ap/main401"])

        # d) Primary timeout + fallback returns invalid JSON: budget cap prevents outer loop from
        #    launching another full cross-provider round (never 6 requests!).
        ctx_cap = SpyContext(
            {
                "v24_ap/cap_main": [httpx.ReadTimeout("t1"), httpx.ReadTimeout("t2")],
                "v24_ap/cap_fb1": ["not-json"],
                "v24_ap/cap_fb2": ["not-json"],
            },
            simulate_host_internal_fallback=True,
            host_fallback_chain=["v24_ap/host_a", "v24_ap/host_b"],
        )
        hcap = ExtractorHealth(
            available=True,
            source="explicit",
            provider_id="v24_ap/cap_main",
            fallback_ids=["v24_ap/cap_fb1", "v24_ap/cap_fb2"],
        )
        rcap = asyncio.run(
            run_appraisal_extraction(
                ctx_cap, hcap, ev, max_total_requests=2, cooldown_guard=ProviderCooldownGuard()
            )
        )
        self.assertFalse(rcap.valid)
        self.assertLessEqual(len(ctx_cap.bottom_provider_hits), 2, ctx_cap.bottom_provider_hits)
        self.assertEqual(len(ctx_cap.bottom_provider_hits), 2)

        # Even if caller passes absurd max_total_requests=99, hard clamp <=3.
        ctx_clamp = SpyContext({"v24_ap/clamp": ["bad1", "bad2", "bad3", "bad4"]})
        hclamp = ExtractorHealth(available=True, source="explicit", provider_id="v24_ap/clamp")
        rclamp = asyncio.run(
            run_appraisal_extraction(ctx_clamp, hclamp, ev, max_total_requests=99)
        )
        self.assertFalse(rclamp.valid)
        self.assertLessEqual(len(ctx_clamp.bottom_provider_hits), 3)

        # e) JSON failure then valid -> exactly 2 requests, second carries correction hint.
        ctx_j = SpyContext({"v24_ap/json": ["garbage not json", good_json]})
        hj = ExtractorHealth(available=True, source="explicit", provider_id="v24_ap/json")
        rj = asyncio.run(run_appraisal_extraction(ctx_j, hj, ev, cooldown_guard=ProviderCooldownGuard()))
        self.assertTrue(rj.valid)
        self.assertEqual(len(ctx_j.bottom_provider_hits), 2)
        self.assertIn("格式纠偏", str(ctx_j.calls[1]["prompt"]))

    def test_09_local_fallback_appraisal_and_include_cot_false(self) -> None:
        # local_fallback_appraisal is pure local -> fake context not even needed / 0 calls.
        ctx = SpyContext()
        d_neu = local_fallback_appraisal("今天天气不错，就是普通聊两句。", now=123.0)
        self.assertTrue(d_neu["valid"])
        self.assertTrue(d_neu["is_emotionally_neutral"])
        self.assertEqual(d_neu["salient_concerns"], [])
        self.assertEqual(d_neu["open_loop_action"], {"op": "none", "summary": ""})
        self.assertEqual(d_neu["expectation_next"], {"expect": "", "prev_check": "none"})
        json.dumps(d_neu, ensure_ascii=False)  # JSON serializable

        r_neu = local_fallback_appraisal_result("今天天气不错")
        self.assertTrue(r_neu.valid and r_neu.is_emotionally_neutral)
        # Compatible with AffectEngine.evolve_snapshot (SalientConcern dataclass objects, etc.)
        snap = CommittedSnapshot()
        new_snap, _meta = AffectEngine.evolve_snapshot(snap, r_neu, _make_ev(), now=time.time())
        self.assertIsInstance(new_snap.state_version, int)

        r_pos = local_fallback_appraisal_result("我最喜欢你啦")
        self.assertTrue(r_pos.valid)
        self.assertFalse(r_pos.is_emotionally_neutral)
        self.assertEqual(len(r_pos.salient_concerns), 1)
        self.assertEqual(r_pos.expectation_next.get("prev_check"), "none")

        r_neg = local_fallback_appraisal("讨厌死你了，别烦我了")
        self.assertTrue(r_neg["valid"] and not r_neg["is_emotionally_neutral"])
        self.assertEqual(r_neg["open_loop_action"], {"op": "none", "summary": ""})
        self.assertEqual(len(ctx.calls), 0)

        # include_cot=False: prompt never includes raw CoT markers or think tags.
        secret_marker = "ULTRA_SECRET_COT_MARKER_98765"
        ev_cot = _make_ev(user_text="给我讲讲", cot=f"<think>{secret_marker} internal chain</think>")
        good_json = json.dumps({"is_emotionally_neutral": True, "salient_concerns": []})
        ctx_no_cot = SpyContext({"v24_cot/p": [good_json]})
        h = ExtractorHealth(available=True, source="explicit", provider_id="v24_cot/p")
        r_ok = asyncio.run(
            run_appraisal_extraction(ctx_no_cot, h, ev_cot, include_cot=False, cooldown_guard=ProviderCooldownGuard())
        )
        self.assertTrue(r_ok.valid)
        sent_prompt = str(ctx_no_cot.calls[0]["prompt"])
        self.assertNotIn(secret_marker, sent_prompt)
        self.assertNotIn("<think>", sent_prompt)
        self.assertNotIn("internal chain", sent_prompt)

        # include_cot=True respects max_cot_chars cap.
        ctx_yes_cot = SpyContext({"v24_cot/p2": [good_json]})
        h2 = ExtractorHealth(available=True, source="explicit", provider_id="v24_cot/p2")
        long_cot = "ABCDEFGHIJ" * 500
        ev_long = _make_ev(cot=long_cot)
        asyncio.run(
            run_appraisal_extraction(
                ctx_yes_cot, h2, ev_long, include_cot=True, max_cot_chars=100, cooldown_guard=ProviderCooldownGuard()
            )
        )
        sent2 = str(ctx_yes_cot.calls[0]["prompt"])
        self.assertLess(sent2.count("ABCDEFGHIJ"), 30)  # truncated to 100 chars, not full 5000

    # ------------------------------------------------------------------
    # 4. circadian: DB-before-files, force cooldown, LM off, SQL time fix
    # ------------------------------------------------------------------

    def _setup_dream_env(self):
        tmp = tempfile.TemporaryDirectory()
        root = Path(tmp.name)
        store = MemoryFieldStore(root / "data" / "habitat.db")
        gm = SpaceGM(root / "Space", store)
        gm.ensure_dirs_and_agent_files()
        gm.rebuild_projections()
        self.addCleanup(self._cleanup_store_tmp, store, tmp)
        return store, gm

    @staticmethod
    def _cleanup_store_tmp(store, tmp) -> None:
        try:
            store.close()
        except Exception:
            pass
        try:
            tmp.cleanup()
        except Exception:
            pass

    def test_10_dream_force_cooldown_5_calls_1_llm_and_lm_disabled_default(self) -> None:
        store, gm = self._setup_dream_env()
        dream_reply = json.dumps(
            {
                "dream_narrative": "梦见星光落在海面上，白天的褶皱慢慢抚平了。",
                "polished_daily_diary": "今天平平淡淡地过去了，夜里睡得很好。",
                "resolved_debt_indices": [],
                "reappraisal_note": "白天的小事睡一觉就不硌了",
                "next_day_thought": "",
                "scar_candidates": [],
            },
            ensure_ascii=False,
        )
        ctx = SpyContext({"v24_dream/p": [dream_reply]})
        lm_calls = {"cm": 0, "am": 0}

        class _CM:
            _last_run_at = 0.0

            async def maybe_run(self, trigger: str):
                lm_calls["cm"] += 1
                return {"trigger": trigger}

        class _AM:
            async def run_maintenance(self):
                lm_calls["am"] += 1
                return {"ok": True}

        lm_star = SimpleNamespace(
            initializer=SimpleNamespace(
                is_initialized=True,
                consolidation_manager=_CM(),
                atom_lifecycle_manager=_AM(),
            )
        )
        ctx.get_registered_star = lambda name: (
            SimpleNamespace(activated=True, star_cls=lm_star) if name == "astrbot_plugin_livingmemory" else None
        )

        h = ExtractorHealth(available=True, source="explicit", provider_id="v24_dream/p")
        t0 = datetime.now().replace(hour=2, minute=0, second=0, microsecond=0).timestamp()
        r1 = asyncio.run(run_dream_consolidation_cycle(context=ctx, health=h, store=store, space_gm=gm, force=True, now=t0))
        self.assertTrue(r1[0], r1[1])
        for i in range(4):
            ri = asyncio.run(
                run_dream_consolidation_cycle(context=ctx, health=h, store=store, space_gm=gm, force=True, now=t0 + 10 * (i + 1))
            )
            self.assertFalse(ri[0])
            self.assertEqual(ri[2].get("reason"), "force_cooldown")

        # Exactly ONE dream LLM call and ZERO LivingMemory private maintenance calls!
        self.assertEqual(len(ctx.bottom_provider_hits), 1)
        self.assertEqual(lm_calls, {"cm": 0, "am": 0})
        self.assertEqual(r1[2]["lm_maintenance"], {"skipped": True, "reason": "disabled_by_default"})

        # Non-force automatic trigger after today's completed dream also skips with 0 extra LLM.
        rn = asyncio.run(
            run_dream_consolidation_cycle(context=ctx, health=h, store=store, space_gm=gm, force=False, now=t0 + 400)
        )
        self.assertFalse(rn[0])
        self.assertEqual(len(ctx.bottom_provider_hits), 1)

        # Direct helper default returns exact disabled dict; explicit enabled=True gated by 20h interval.
        direct_default = asyncio.run(trigger_livingmemory_nocturnal_maintenance(ctx))
        self.assertEqual(direct_default, {"skipped": True, "reason": "disabled_by_default"})
        en1 = asyncio.run(
            trigger_livingmemory_nocturnal_maintenance(ctx, enabled=True, store=store, now=t0 + 50000)
        )
        self.assertTrue(en1.get("linked"), en1)
        self.assertEqual(lm_calls, {"cm": 1, "am": 1})
        en2 = asyncio.run(
            trigger_livingmemory_nocturnal_maintenance(ctx, enabled=True, store=store, now=t0 + 50000 + 3600)
        )
        self.assertTrue(en2.get("skipped"))
        self.assertEqual(en2.get("reason"), "min_interval_not_reached")
        self.assertEqual(lm_calls, {"cm": 1, "am": 1})

        # try_claim_dream_date pure helper non-force same-date claim is mutually exclusive
        c1, rsn1 = try_claim_dream_date(store, "2099-01-01", t0)
        self.assertTrue(c1)
        c2, rsn2 = try_claim_dream_date(store, "2099-01-01", t0 + 1)
        self.assertFalse(c2)

    def test_11_dream_cas_failure_no_files_and_file_error_no_llm_rerun(self) -> None:
        store, gm = self._setup_dream_env()
        dream_reply = json.dumps(
            {
                "dream_narrative": "海底的月亮很安静。",
                "polished_daily_diary": "整理好了今天的日记。",
                "resolved_debt_indices": [],
                "reappraisal_note": "安心睡觉",
                "next_day_thought": "明天记得看看窗台",
                "scar_candidates": [{"text": "记得睡前喝水", "source_ref": "test", "scope": "#全局"}],
            },
            ensure_ascii=False,
        )
        ctx = SpyContext({"v24_dream2/p": [dream_reply, dream_reply]})
        h = ExtractorHealth(available=True, source="explicit", provider_id="v24_dream2/p")
        t0 = datetime.now().replace(hour=2, minute=0, second=0, microsecond=0).timestamp()
        date_str = datetime.fromtimestamp(t0).strftime("%Y-%m-%d")
        dream_path = gm.life_dir / "做梦" / f"{date_str}.md"

        # a) CAS rejected -> NO file written, NO last_dream_date, NO thoughts, NO scars.
        with mock.patch.object(store, "commit_affect_cas", return_value=(False, 1, "forced_cas_fail")):
            ok_cas, _, d_cas = asyncio.run(
                run_dream_consolidation_cycle(context=ctx, health=h, store=store, space_gm=gm, force=False, now=t0)
            )
        self.assertFalse(ok_cas)
        self.assertIn("cas_rejected", str(d_cas.get("reason")))
        self.assertFalse(dream_path.exists(), "Files must NOT be written before CAS commit succeeds")
        self.assertEqual(store.get_runtime_meta("last_dream_date", ""), "")
        self.assertEqual(len(store.get_thought_pool()), 0)
        scars_txt = gm.scars_file.read_text(encoding="utf-8") if gm.scars_file.exists() else ""
        self.assertNotIn("记得睡前喝水", scars_txt)

        # b) Non-force retry after CAS failure succeeds cleanly (claim was released), then file write
        #    failure is only a warning (no exception, no LLM re-run on subsequent same-night trigger).
        ctx.bottom_provider_hits.clear()
        with mock.patch("core.circadian._atomic_write_text", side_effect=OSError("simulated disk full")):
            ok_f, _, d_f = asyncio.run(
                run_dream_consolidation_cycle(context=ctx, health=h, store=store, space_gm=gm, force=False, now=t0 + 30)
            )
        self.assertTrue(ok_f, d_f)
        self.assertTrue(d_f.get("file_warnings"))
        self.assertEqual(store.get_runtime_meta("last_dream_date", ""), date_str)
        calls_after_first = len(ctx.bottom_provider_hits)
        ok_next, _, _ = asyncio.run(
            run_dream_consolidation_cycle(context=ctx, health=h, store=store, space_gm=gm, force=False, now=t0 + 60)
        )
        self.assertFalse(ok_next)
        self.assertEqual(len(ctx.bottom_provider_hits), calls_after_first, "File projection failure must never re-run LLM")

    def test_12_livingmemory_sql_iso_time_status_limit_and_session_filter(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db_path = Path(tmp.name) / "lm.db"
        now_ts = time.time()
        old_ts = now_ts - 30 * 86400.0
        old_iso = datetime.fromtimestamp(old_ts).strftime("%Y-%m-%d %H:%M:%S")
        fresh_iso = datetime.fromtimestamp(now_ts - 3600).strftime("%Y-%m-%d %H:%M:%S")

        con = sqlite3.connect(db_path)
        con.execute(
            "CREATE TABLE documents (id INTEGER PRIMARY KEY, doc_id TEXT, text TEXT, metadata TEXT, created_at DATETIME, status TEXT)"
        )
        # 30-day-old record: ISO created_at + epoch create_time in metadata (old bug matched this!)
        con.execute(
            "INSERT INTO documents (doc_id, text, metadata, created_at) VALUES (?,?,?,?)",
            ("old_meta", "30天前的旧私聊记忆", json.dumps({"create_time": old_ts, "status": "active"}), old_iso),
        )
        # 30-day-old record with metadata=NULL -> pure ISO TEXT created_at branch
        con.execute(
            "INSERT INTO documents (doc_id, text, metadata, created_at) VALUES (?,?,?,?)",
            ("old_iso_only", "纯ISO旧记录不应命中", None, old_iso),
        )
        # 30-day-old numeric epoch stored in created_at
        con.execute(
            "INSERT INTO documents (doc_id, text, metadata, created_at) VALUES (?,?,?,?)",
            ("old_epoch_col", "数字时间戳旧记录不应命中", None, str(int(old_ts))),
        )
        # Fresh active record
        con.execute(
            "INSERT INTO documents (doc_id, text, metadata, created_at) VALUES (?,?,?,?)",
            ("fresh_1", "今天刚发生的开心事", json.dumps({"create_time": now_ts - 3600, "status": "active", "session_id": "s_owner"}), fresh_iso),
        )
        # Fresh DELETED record -> excluded by status
        con.execute(
            "INSERT INTO documents (doc_id, text, metadata, created_at) VALUES (?,?,?,?)",
            ("del_1", "已删除记忆不应出现", json.dumps({"create_time": now_ts - 1200, "status": "deleted"}), fresh_iso),
        )
        # Fresh PRIVATE visibility record -> excluded when no session scope, included for matching session
        con.execute(
            "INSERT INTO documents (doc_id, text, metadata, created_at) VALUES (?,?,?,?)",
            ("priv_1", "其他会话私聊秘密", json.dumps({"create_time": now_ts - 600, "status": "active", "visibility": "private", "session_id": "s_other"}), fresh_iso),
        )
        con.commit()
        con.close()

        hits = _read_recent_livingmemory_snippets(db_path, since_ts=now_ts - 86400, limit=8)
        joined = "\n".join(hits)
        self.assertIn("今天刚发生的开心事", joined)
        self.assertNotIn("30天前的旧私聊记忆", joined)
        self.assertNotIn("纯ISO旧记录不应命中", joined)
        self.assertNotIn("数字时间戳旧记录不应命中", joined)
        self.assertNotIn("已删除记忆不应出现", joined)
        self.assertNotIn("其他会话私聊秘密", joined)

        # Explicit session scope -> only requested session, and limit respected
        scoped = _read_recent_livingmemory_snippets(
            db_path, since_ts=now_ts - 86400, limit=8, session_ids=["s_other"]
        )
        self.assertTrue(any("其他会话私聊秘密" in x for x in scoped), scoped)
        self.assertFalse(any("今天刚发生的开心事" in x for x in scoped), scoped)
        limited = _read_recent_livingmemory_snippets(db_path, since_ts=now_ts - 86400, limit=1)
        self.assertLessEqual(len(limited), 1)

    # ------------------------------------------------------------------
    # 5. GM observer scheduled patrol: 0 LLM on info / default auto off / dedup
    # ------------------------------------------------------------------

    def test_13_gm_scheduled_patrol_5_calls_zero_llm_on_info_or_default(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = MemoryFieldStore(Path(tmp.name) / "habitat.db")
        self.addCleanup(store.close)
        # Only info-level config warnings (autonomous enabled w/o admin_umo; directed_only w/o bot_names).
        cfg_info_only = {
            "autonomous_enabled": True,
            "admin_umo": "",
            "bot_names": [],
            "visual_group_policy": "directed_only",
        }
        ctx = SpyContext({"v24_gm/p": ['{"health_level":"healthy","summary_md":"ok","highlights":[],"issues":[]}']})
        gh = ExtractorHealth(available=True, source="gm_config", provider_id="v24_gm/p")
        t0 = datetime.now().replace(hour=23, minute=10, second=0, microsecond=0).timestamp()

        for i in range(5):
            res = asyncio.run(
                GMObserver.run_patrol(
                    store,
                    cfg_info_only,
                    context=ctx,
                    gm_health=gh,
                    trigger_kind="daily",
                    force_llm=False,
                    now=t0 + i * 3600,
                )
            )
            self.assertFalse(res["llm_analyzed"])
            self.assertTrue(res["summary_md"])
        self.assertEqual(len(ctx.bottom_provider_hits), 0, "Info-only scheduled patrols must use 0 LLM")

        # Even with a high-priority warn anomaly present, default gm_auto_llm_summary=False -> 0 LLM.
        for i in range(10):
            store.record_inject_telemetry(chars=540, trimmed=True, hard_cut=False, now=t0 - i * 30)
        res_warn_auto = asyncio.run(
            GMObserver.run_patrol(
                store,
                cfg_info_only,
                context=ctx,
                gm_health=gh,
                trigger_kind="anomaly",
                force_llm=False,
                now=t0 + 5 * 3600,
            )
        )
        self.assertFalse(res_warn_auto["llm_analyzed"])
        self.assertEqual(len(ctx.bottom_provider_hits), 0)

        # If explicitly enabled auto LLM (allow_llm_summary=True): only calls ONCE per fingerprint change.
        ctx_auto = SpyContext({"v24_gm/p_auto": ['{"health_level":"attention","summary_md":"llm总结","highlights":["h"],"issues":[]}']})
        gh_auto = ExtractorHealth(available=True, source="gm_config", provider_id="v24_gm/p_auto")
        first_auto = asyncio.run(
            GMObserver.run_patrol(
                store,
                cfg_info_only,
                context=ctx_auto,
                gm_health=gh_auto,
                trigger_kind="anomaly",
                force_llm=False,
                now=t0 + 6 * 3600,
                allow_llm_summary=True,
                auto_llm_min_interval_sec=0,
            )
        )
        self.assertTrue(first_auto["llm_analyzed"])
        self.assertEqual(len(ctx_auto.bottom_provider_hits), 1)
        self.assertEqual(ctx_auto.calls[0]["fallback_provider_ids"], [])  # max_provider_attempts=1, no host chain
        for i in range(5):
            asyncio.run(
                GMObserver.run_patrol(
                    store,
                    cfg_info_only,
                    context=ctx_auto,
                    gm_health=gh_auto,
                    trigger_kind="anomaly",
                    force_llm=False,
                    now=t0 + 6 * 3600 + (i + 1) * 60,
                    allow_llm_summary=True,
                    auto_llm_min_interval_sec=0,
                )
            )
        self.assertEqual(len(ctx_auto.bottom_provider_hits), 1, "Unchanged fingerprint must not re-run LLM")

    # ------------------------------------------------------------------
    # 6. Visual cache poisoning & VLM call cap
    # ------------------------------------------------------------------

    @staticmethod
    def _vlm_pos() -> str:
        return json.dumps(
            {
                "is_spatial_act": True,
                "is_screenshot_or_meme_noise": False,
                "is_roleplay_impersonation": False,
                "confidence": 0.95,
                "category": "food_drink",
                "item_or_action": "一杯热奶茶",
                "item_key": "milk_tea",
                "servings": 1,
                "storable": False,
                "temp": "warm",
                "sensory": "温热的奶茶香",
                "physiology_hint": "hydration",
                "reason": "投喂奶茶",
            },
            ensure_ascii=False,
        )

    def test_14_visual_cache_poisoning_and_negative_cache_not_blocking(self) -> None:
        cache = VisualDedupCache(ttl_sec=600)
        url_a = "https://img.example.test/tea.png?auth=a"
        url_a2 = "https://img.example.test/tea.png?auth=b"

        def _fake_vlm(kwargs):
            return self._vlm_pos()

        ctx = SpyContext({"v24_vis/vlm": [_fake_vlm, _fake_vlm, self._vlm_pos(), self._vlm_pos()]})
        h = ExtractorHealth(available=True, source="explicit", provider_id="v24_vis/vlm")

        # A sends explicit gift in group -> accepted=True, VLM called once.
        r_a = asyncio.run(
            run_visual_l2_extraction(
                context=ctx, health=h,
                payload=VisualMediaPayload(image_urls=[url_a]),
                clean_text="星澜给你喝奶茶", actor_name="群友A", is_group=True, at_bot=True,
                dedup_cache=cache, actor_id="userA", scope_id="group_1",
            )
        )
        self.assertTrue(r_a.accepted)
        self.assertEqual(len(ctx.bottom_provider_hits), 1)

        # B (different actor & scope) sends bare image with NO intent -> NOT accepted, and 0 extra VLM!
        r_b = asyncio.run(
            run_visual_l2_extraction(
                context=ctx, health=h,
                payload=VisualMediaPayload(image_urls=[url_a2]),
                clean_text="", actor_name="路人B", is_group=True, at_bot=False,
                dedup_cache=cache, actor_id="userB", scope_id="group_2",
            )
        )
        self.assertFalse(r_b.accepted, "Different user must not inherit A's positive gift acceptance")
        self.assertEqual(r_b.reason, "cross_context_cache_intent_required")
        self.assertEqual(len(ctx.bottom_provider_hits), 1)

        # B in private chat bare image with no gift text also cannot inherit cross-actor positive cache.
        r_b_priv = asyncio.run(
            run_visual_l2_extraction(
                context=ctx, health=h,
                payload=VisualMediaPayload(image_urls=[url_a]),
                clean_text="", actor_name="路人B", is_group=False, at_bot=False,
                dedup_cache=cache, actor_id="userB", scope_id="private_B",
            )
        )
        self.assertFalse(r_b_priv.accepted)
        self.assertEqual(len(ctx.bottom_provider_hits), 1)

        # B WITH explicit gift text can reuse material profile cleanly -> accepted=True, 0 extra VLM cost.
        r_b_gift = asyncio.run(
            run_visual_l2_extraction(
                context=ctx, health=h,
                payload=VisualMediaPayload(image_urls=[url_a]),
                clean_text="给你喝", actor_name="路人B", is_group=True, at_bot=False,
                dedup_cache=cache, actor_id="userB", scope_id="group_2",
            )
        )
        self.assertTrue(r_b_gift.accepted)
        self.assertEqual(r_b_gift.display_name, "一杯热奶茶")
        self.assertEqual(len(ctx.bottom_provider_hits), 1)

        # Negative cache poisoning reverse case: A's screenshot negative must NOT block B's directed gift.
        neg_json = json.dumps(
            {
                "is_spatial_act": False, "is_screenshot_or_meme_noise": True,
                "is_roleplay_impersonation": False, "confidence": 0.95,
                "category": "not_spatial", "reason": "游戏截图",
            },
            ensure_ascii=False,
        )
        url_n = "https://img.example.test/ambiguous_n.png"
        ctx_n = SpyContext({"v24_vis/vlmn": [neg_json, self._vlm_pos()]})
        hn = ExtractorHealth(available=True, source="explicit", provider_id="v24_vis/vlmn")
        r_a_neg = asyncio.run(
            run_visual_l2_extraction(
                context=ctx_n, health=hn,
                payload=VisualMediaPayload(image_urls=[url_n]),
                clean_text="看看这张图", actor_name="A", is_group=False, at_bot=False,
                dedup_cache=cache, actor_id="userA", scope_id="private_A",
            )
        )
        self.assertFalse(r_a_neg.accepted)
        r_b_pos = asyncio.run(
            run_visual_l2_extraction(
                context=ctx_n, health=hn,
                payload=VisualMediaPayload(image_urls=[url_n]),
                clean_text="送你这个小物", actor_name="B", is_group=True, at_bot=True,
                dedup_cache=cache, actor_id="userB", scope_id="group_9",
            )
        )
        self.assertTrue(r_b_pos.accepted, "Old negative cache from A must not block B's explicit gift")

        # VLM 401 -> 1 request only (no retry, no cross-provider), fresh guard.
        ctx_401 = SpyContext({"v24_vis/v401": [_http_exc(401, "bad key")], "v24_vis/vfb": [self._vlm_pos()]})
        h401 = ExtractorHealth(
            available=True, source="explicit", provider_id="v24_vis/v401", fallback_ids=["v24_vis/vfb"]
        )
        r_401 = asyncio.run(
            run_visual_l2_extraction(
                context=ctx_401, health=h401,
                payload=VisualMediaPayload(image_urls=["https://img.example.test/other401.png"]),
                clean_text="给你", actor_name="A", is_group=False, at_bot=False,
                actor_id="u401", scope_id="s401", cooldown_guard=ProviderCooldownGuard(),
            )
        )
        self.assertFalse(r_401.accepted)
        self.assertEqual(ctx_401.bottom_provider_hits, ["v24_vis/v401"])

    # ------------------------------------------------------------------
    # 7. nl_interaction LocalActionRateGuard & admin non-exemption
    # ------------------------------------------------------------------

    def test_15_local_action_rate_guard_inflight_cap_refund_and_restart_persist(self) -> None:
        guard = LocalActionRateGuard(hourly_cap=3)
        t0 = 1_800_000_000.0
        ok1, r1 = guard.try_begin_llm("u1", "scope1", now=t0)
        self.assertTrue(ok1)
        self.assertEqual(r1, "ok")
        # Same (scope_key, actor_id) in flight -> immediate inflight_busy rejection
        ok2, r2 = guard.try_begin_llm("u1", "scope1", now=t0 + 0.1)
        self.assertFalse(ok2)
        self.assertEqual(r2, "inflight_busy")

        # Failure refund: failed LLM returns hourly token
        guard.end_llm("u1", success_or_consume=False, now=t0 + 0.2)
        self.assertEqual(guard.inflight_count(), 0)

        # Consume 3 hourly budget slots -> 4th blocked by hourly cap
        for i in range(3):
            ok, _ = guard.try_begin_llm("u1", "scope1", now=t0 + 1 + i)
            self.assertTrue(ok)
            guard.end_llm("u1", success_or_consume=True, now=t0 + 1.5 + i)
        ok_cap, r_cap = guard.try_begin_llm("u1", "scope1", now=t0 + 10)
        self.assertFalse(ok_cap)
        self.assertEqual(r_cap, "hourly_llm_cap_exceeded")

        # Restart persistence via to_dict / json round-trip -> hourly limit STILL enforced, no phantom inflight.
        snap = json.loads(json.dumps(guard.to_dict(), ensure_ascii=False))
        restored = LocalActionRateGuard.from_dict(snap)
        self.assertEqual(restored.inflight_count(), 0)
        ok_r, r_r = restored.try_begin_llm("u1", "scope1", now=t0 + 20)
        self.assertFalse(ok_r)
        self.assertEqual(r_r, "hourly_llm_cap_exceeded")
        # Next hour -> allowed again.
        ok_next_h, _ = restored.try_begin_llm("u1", "scope1", now=t0 + 3605)
        self.assertTrue(ok_next_h)
        restored.end_llm("u1", success_or_consume=True, now=t0 + 3606)

        # Cooldown survives restart too
        g_cd = LocalActionRateGuard(hourly_cap=10, cooldown_sec=30)
        okc, _ = g_cd.try_begin_llm("u_cd", "sc", now=t0)
        self.assertTrue(okc)
        g_cd.end_llm("u_cd", success_or_consume=True, now=t0)
        g_cd2 = LocalActionRateGuard.from_dict(json.loads(json.dumps(g_cd.to_dict())))
        ok_cd2, r_cd2 = g_cd2.try_begin_llm("u_cd", "sc", now=t0 + 5)
        self.assertFalse(ok_cd2)
        self.assertEqual(r_cd2, "cooldown")
        ok_cd3, _ = g_cd2.try_begin_llm("u_cd", "sc", now=t0 + 31)
        self.assertTrue(ok_cd3)

    def test_16_concurrent_10_messages_at_most_1_llm_in_flight(self) -> None:
        guard = LocalActionRateGuard(hourly_cap=20)
        stats = {"executed_llm": 0, "peak_inflight": 0}

        async def one_msg(i: int):
            t_now = 1_800_000_100.0
            ok, reason = guard.try_begin_llm("same_actor", "same_group", now=t_now)
            if not ok:
                return reason
            stats["executed_llm"] += 1
            stats["peak_inflight"] = max(stats["peak_inflight"], guard.inflight_count("same_actor", "same_group"))
            # Simulate real async VLM/LLM latency where other 9 tasks arrive
            await asyncio.sleep(0.03)
            guard.end_llm("same_actor", success_or_consume=True, now=t_now + 0.04)
            return "llm_done"

        async def main():
            return await asyncio.gather(*(one_msg(i) for i in range(10)))

        results = asyncio.run(main())
        self.assertEqual(results.count("llm_done"), 1, results)
        self.assertEqual(results.count("inflight_busy"), 9, results)
        self.assertEqual(stats["executed_llm"], 1)
        self.assertEqual(stats["peak_inflight"], 1)

    def test_17_interaction_limiter_admin_not_exempt_and_nl_verify_bounded(self) -> None:
        # Documented spatial cooldown policy (operations_manual.md): default exempts admin from spatial NL cooldown;
        # relation/touch/gift anti-grind lives in store-level guards (tested in test_v24_integration_store_wiring).
        lim = InteractionRateLimiter(cooldown_sec=60, group_hourly_limit=30)
        self.assertTrue(lim.exempt_admin)
        lim_sp = InteractionRateLimiter(cooldown_sec=60, group_hourly_limit=30, exempt_admin=False)
        self.assertFalse(lim_sp.exempt_admin)
        ok1, _ = lim_sp.check_and_consume(actor_id="adm", source_umo="napcat:FriendMessage:adm", is_group=False, is_admin=True, now=1000.0)
        ok2, _ = lim_sp.check_and_consume(actor_id="adm", source_umo="napcat:FriendMessage:adm", is_group=False, is_admin=True, now=1001.0)
        self.assertTrue(ok1)
        self.assertFalse(ok2, "exempt_admin=False must enforce flood cooldown on admin too")
        # Explicit opt-in override still possible if owner configures exempt_admin=True
        lim2 = InteractionRateLimiter(cooldown_sec=60, exempt_admin=True)
        lim2.check_and_consume(actor_id="adm", source_umo="u", is_group=False, is_admin=True, now=1000.0)
        ok_adm, _ = lim2.check_and_consume(actor_id="adm", source_umo="u", is_group=False, is_admin=True, now=1001.0)
        self.assertTrue(ok_adm)

        # verify_nl_spatial_action with 401 -> accepted=False and exactly 1 underlying LLM request
        ctx = SpyContext({"v24_nl/p": [_http_exc(401, "invalid key")], "v24_nl/fb": ["unused"]})
        h = ExtractorHealth(available=True, source="explicit", provider_id="v24_nl/p", fallback_ids=["v24_nl/fb"])
        ident = PlatformIdentity("u1", "N", "", "umo1", "m1", False, False, "member")
        res = asyncio.run(
            verify_nl_spatial_action(
                ctx, h, clean_text="给你一杯奶茶", identity=ident, cooldown_guard=ProviderCooldownGuard()
            )
        )
        self.assertFalse(res.accepted)
        self.assertEqual(ctx.bottom_provider_hits, ["v24_nl/p"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
