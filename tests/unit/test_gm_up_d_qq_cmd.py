"""Offline unit tests for /habitat gm QQ-side advisor & proposal commands (zero real LLM)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from astrbot.core.star.filter.command import CommandFilter

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

import astrbot_plugin_inner_habitat.main as ih_main  # type: ignore

WEB_API = "astrbot_plugin_inner_habitat.plugin_api.web_api"
CMD_GM = ih_main.InnerHabitatPlugin.cmd_gm


class _FakeStore:
    def __init__(self, issues=None, total=None, proposals=None):
        self._issues = list(issues or [])
        self._total = len(self._issues) if total is None else total
        self._proposals = list(proposals or [])
        self.issue_queries = []

    def list_gm_issues(self, status="active", limit=8):
        self.issue_queries.append((status, limit))
        return self._issues[:limit], self._total

    def list_gm_proposals(self):
        return list(self._proposals)


class _FakeEvent:
    def __init__(self, message_str="", sender_id="23942", raise_on_get=False):
        self.message_str = message_str
        self._sender_id = sender_id
        self._raise_on_get = raise_on_get

    def get_message_str(self):
        if self._raise_on_get:
            raise RuntimeError("get_message_str failed")
        return self.message_str

    def get_sender_id(self):
        return self._sender_id

    def plain_result(self, text):
        return text


def _make_dummy(gm_available=True, gm_warning="", issues=None, proposals=None):
    gm_h = SimpleNamespace(
        available=gm_available,
        provider_id="test/gm" if gm_available else "",
        warning=gm_warning,
    )
    store = _FakeStore(issues=issues, proposals=proposals)
    return SimpleNamespace(
        _store=store,
        _config={},
        context=SimpleNamespace(name="dummy-ctx"),
        _ensure_ready=lambda: None,
        _refresh_gm_provider=lambda: gm_h,
        _build_gm_tools_svc=lambda: SimpleNamespace(name="tools"),
        _gm_log_path=lambda: None,
        _gm_obs_md_path=lambda: "GM运行观察.md",
        _gm_health=gm_h,
    )


async def _collect(dummy, event, *args, **kwargs):
    return [item async for item in CMD_GM(dummy, event, *args, **kwargs)]


class TestGmUpDQqCommands(unittest.IsolatedAsyncioTestCase):
    async def test_issues_empty_and_populated_and_patrol_compatible(self):
        dummy = _make_dummy()
        out = await _collect(dummy, _FakeEvent("/habitat gm"))
        self.assertEqual(len(out), 1)
        self.assertIn("GM Issue 提案箱当前无未处理隐患", out[0])
        self.assertIn("/habitat gm patrol", out[0])
        self.assertEqual(dummy._store.issue_queries[-1], ("active", 8))

        dummy2 = _make_dummy(issues=[
            {"severity": "high", "issue_id": "iss_1", "title": "预算超支", "occurrences": 3},
        ])
        out2 = await _collect(dummy2, _FakeEvent("/habitat gm issues"), "issues")
        self.assertIn("GM 活跃 Issue 提案箱（共 1 条）", out2[0])
        self.assertIn("[high] iss_1 | 预算超支（命中 3 次）", out2[0])

        dummy._gm_obs_md_path = lambda: "obs.md"
        dummy.run_gm_patrol_now = AsyncMock(return_value={
            "health_level": "good", "llm_analyzed": False, "summary_md": "运行平稳",
        })
        out3 = await _collect(dummy, _FakeEvent("/habitat gm patrol"), "patrol")
        self.assertIn("GM 体检完成 [good]", out3[0])
        self.assertIn("运行平稳", out3[0])

    async def test_proposals_list_pending_first_hints_and_empty(self):
        dummy = _make_dummy(proposals=[])
        out_empty = await _collect(dummy, _FakeEvent("/habitat gm proposals"), "proposals")
        self.assertEqual(out_empty, ["当前暂无 GM 调整提案。"])

        props = [
            {"proposal_id": "prop_old", "action_type": "config_patch", "title": "旧提案", "status": "applied", "summary": ""},
            {"proposal_id": "prop_1", "action_type": "relation_calibrate", "title": "校准关系", "status": "pending", "summary": "摘要"},
        ]
        dummy2 = _make_dummy(proposals=props)
        for op in ("proposals", "prop", "提案"):
            out = await _collect(dummy2, _FakeEvent(f"/habitat gm {op}"), op)
            text = out[0]
            self.assertIn("[pending] prop_1 | relation_calibrate | 校准关系", text)
            self.assertIn("[applied] prop_old | config_patch | 旧提案", text)
            self.assertLess(text.index("prop_1"), text.index("prop_old"))
            self.assertIn("/habitat gm apply <id>", text)
            self.assertIn("dismiss <id>", text)
            self.assertIn("rollback <id>", text)

    async def test_apply_success_failure_and_raw_pid_fallback(self):
        dummy = _make_dummy()
        ok_mock = AsyncMock(return_value=(True, "已更新"))
        with patch(f"{WEB_API}.apply_gm_proposal", new=ok_mock, create=True):
            out = await _collect(dummy, _FakeEvent("/habitat gm apply prop_1"), "apply", "prop_1")
        self.assertEqual(out, ["✅ 已更新"])
        ok_mock.assert_awaited_once_with(dummy, "prop_1")

        fail_mock = AsyncMock(return_value=(False, "不在白名单"))
        with patch(f"{WEB_API}.apply_gm_proposal", new=fail_mock, create=True):
            out_fail = await _collect(dummy, _FakeEvent("/habitat gm apply prop_2"), "apply", "prop_2")
        self.assertEqual(out_fail, ["❌ 不在白名单"])

        raw_mock = AsyncMock(return_value=(True, "已从原文识别"))
        with patch(f"{WEB_API}.apply_gm_proposal", new=raw_mock, create=True):
            out_raw = await _collect(dummy, _FakeEvent("/habitat gm apply prop_raw"), "apply", "")
        self.assertEqual(out_raw[0], "✅ 已从原文识别")
        raw_mock.assert_awaited_once_with(dummy, "prop_raw")

        no_pid_mock = AsyncMock(return_value=(True, "should not run"))
        with patch(f"{WEB_API}.apply_gm_proposal", new=no_pid_mock, create=True):
            out_usage = await _collect(dummy, _FakeEvent("/habitat gm apply"), "apply", "")
        self.assertIn("用法", out_usage[0])
        no_pid_mock.assert_not_awaited()

    async def test_dismiss_and_rollback_dispatch(self):
        dummy = _make_dummy()
        dm_ok = AsyncMock(return_value=(True, "已忽略提案"))
        with patch(f"{WEB_API}.dismiss_gm_proposal", new=dm_ok, create=True):
            out_d = await _collect(dummy, _FakeEvent("/habitat gm dismiss prop_1"), "dismiss", "prop_1")
        self.assertEqual(out_d, ["✅ 已忽略提案"])
        dm_ok.assert_awaited_once_with(dummy, "prop_1")

        dm_no = AsyncMock(return_value=(False, "不存在"))
        with patch(f"{WEB_API}.dismiss_gm_proposal", new=dm_no, create=True):
            out_d_fail = await _collect(dummy, _FakeEvent(), "ignore", "prop_x")
        self.assertEqual(out_d_fail, ["❌ 不存在"])

        rb_ok = AsyncMock(return_value=(True, "已回滚到快照"))
        with patch(f"{WEB_API}.rollback_gm_proposal", new=rb_ok, create=True):
            out_r = await _collect(dummy, _FakeEvent("/habitat gm rollback prop_1"), "rollback", "prop_1")
        self.assertEqual(out_r, ["✅ 已回滚到快照"])
        rb_ok.assert_awaited_once_with(dummy, "prop_1")

        rb_fail = AsyncMock(return_value=(False, "无备份"))
        with patch(f"{WEB_API}.rollback_gm_proposal", new=rb_fail, create=True):
            out_r_fail = await _collect(dummy, _FakeEvent(), "rb", "prop_1")
        self.assertEqual(out_r_fail, ["❌ 无备份"])

    async def test_ask_multitoken_raw_extraction_tool_traces_and_fallback_flag(self):
        dummy = _make_dummy()
        raw = "/habitat gm ask 星澜 今天 怎么不说话"
        ev = _FakeEvent(raw, sender_id="10001")
        chat_ret = {
            "ok": True,
            "reply": "查到原因了",
            "tool_traces": [
                {"tool": "gm_get_system_snapshot"},
                {"name": "gm_inspect_recent_turns"},
                {"tool": "gm_get_system_snapshot"},
            ],
            "provider_id": "test/gm",
        }
        with patch.object(ih_main.GMAdvisor, "chat", new=AsyncMock(return_value=chat_ret)) as chat_mock:
            out = await _collect(dummy, ev, "ask", "星澜")

        self.assertEqual(chat_mock.await_count, 1)
        kw = chat_mock.await_args.kwargs
        self.assertEqual(kw["user_message"], "星澜 今天 怎么不说话")
        self.assertEqual(kw["session_id"], "qq:10001")
        self.assertIs(kw["store"], dummy._store)
        self.assertIs(kw["gm_health"], dummy._gm_health)
        self.assertIn("查到原因了", out[0])
        self.assertIn("gm_get_system_snapshot", out[0])
        self.assertIn("gm_inspect_recent_turns", out[0])
        self.assertEqual(out[0].count("gm_get_system_snapshot"), 1)

        # arg + rest fallback when raw message is unavailable
        chat_ret2 = {"ok": True, "reply": "好的", "tool_traces": [], "degraded_fallback": True, "provider_id": "test/gm"}
        with patch.object(ih_main.GMAdvisor, "chat", new=AsyncMock(return_value=chat_ret2)) as chat_mock2:
            out2 = await _collect(dummy, _FakeEvent(""), "chat", "星澜 今天", "心情 如何")
        self.assertEqual(chat_mock2.await_args.kwargs["user_message"], "星澜 今天 心情 如何")
        self.assertIn("回退内容", out2[0])

        # exception in get_message_str falls back to message_str attribute
        with patch.object(ih_main.GMAdvisor, "chat", new=AsyncMock(return_value=chat_ret)) as chat_mock3:
            await _collect(dummy, _FakeEvent("/habitat gm ask 异常兜底问题", raise_on_get=True), "ask", "")
        self.assertEqual(chat_mock3.await_args.kwargs["user_message"], "异常兜底问题")

        # long reply truncated to <=1800 chars before suffix
        long_ret = {"ok": True, "reply": "长" * 2500, "tool_traces": [], "provider_id": "test/gm"}
        with patch.object(ih_main.GMAdvisor, "chat", new=AsyncMock(return_value=long_ret)):
            out_long = await _collect(dummy, _FakeEvent(), "ask", "问题")
        self.assertEqual(len(out_long[0]), 1800)

        # direct sub=question form
        with patch.object(ih_main.GMAdvisor, "chat", new=AsyncMock(return_value=chat_ret)) as chat_mock4:
            await _collect(dummy, _FakeEvent(""), "帮我看看星澜为什么不爱说话")
        self.assertEqual(chat_mock4.await_args.kwargs["user_message"], "帮我看看星澜为什么不爱说话")

        # failure result without reply
        with patch.object(ih_main.GMAdvisor, "chat", new=AsyncMock(return_value={"ok": False, "reply": ""})):
            out_fail = await _collect(dummy, _FakeEvent(), "ask", "hi")
        self.assertEqual(out_fail, ["GM 暂未能生成回答"])

    async def test_ask_usage_when_empty_and_no_llm_when_model_unavailable(self):
        dummy = _make_dummy()
        with patch.object(ih_main.GMAdvisor, "chat", new=AsyncMock()) as chat_mock:
            out_usage = await _collect(dummy, _FakeEvent("/habitat gm ask"), "ask", "")
        self.assertIn("用法：/habitat gm ask", out_usage[0])
        chat_mock.assert_not_awaited()

        unavailable = _make_dummy(gm_available=False, gm_warning="未配置 gm_provider_id")
        with patch.object(ih_main.GMAdvisor, "chat", new=AsyncMock()) as chat_mock2:
            out_un = await _collect(unavailable, _FakeEvent("/habitat gm ask 星澜怎么不说话"), "ask", "星澜怎么不说话")
        self.assertIn("GM 模型", out_un[0])
        self.assertIn("不可用", out_un[0])
        self.assertIn("未配置 gm_provider_id", out_un[0])
        chat_mock2.assert_not_awaited()

    async def test_report_branch_unchanged(self):
        dummy = _make_dummy()
        brief = "简报开头\n" + "详" * 2500
        with patch.object(ih_main, "export_issue_developer_brief", return_value=brief) as exp_mock:
            out = await _collect(dummy, _FakeEvent("/habitat gm report iss_42"), "report", "iss_42")
        self.assertEqual(len(out), 1)
        self.assertEqual(len(out[0]), 1800)
        self.assertTrue(out[0].startswith("简报开头"))
        self.assertEqual(exp_mock.call_count, 1)
        self.assertEqual(exp_mock.call_args.args[:2], (dummy._store, "iss_42"))

    async def test_astrbot_command_filter_parses_greedy_rest_without_rejecting_extra_words(self):
        cf = CommandFilter("gm", None, None, parent_command_names=["habitat"])
        cf.init_handler_md(SimpleNamespace(handler=CMD_GM))
        ls = ["ask", "星澜", "今天", "怎么不说话"]
        params = cf.validate_and_convert_params(ls, cf.handler_params)
        self.assertEqual(params["sub"], "ask")
        self.assertEqual(params["arg"], "星澜")
        self.assertEqual(params["rest"], "今天 怎么不说话")

        params_default = cf.validate_and_convert_params([], cf.handler_params)
        self.assertEqual(params_default, {"sub": "issues", "arg": "", "rest": ""})

        # Full CommandFilter.filter path sets parsed_params on event
        ev = _FakeEvent("habitat gm ask 星澜 今天 怎么不说话")
        ev.is_at_or_wake_command = True
        ev.set_extra = lambda k, v: setattr(ev, k, v)
        cfg = SimpleNamespace()
        with patch("astrbot.core.star.filter.command.get_config_locale", return_value="zh-CN"):
            ok = cf.filter(ev, cfg)
        self.assertTrue(ok)
        self.assertEqual(ev.parsed_params["rest"], "今天 怎么不说话")

        # And combining arg + parsed rest keeps every word when raw msg unavailable
        dummy = _make_dummy()
        chat_ret = {"ok": True, "reply": "已知", "tool_traces": [], "provider_id": "test/gm"}
        with patch.object(ih_main.GMAdvisor, "chat", new=AsyncMock(return_value=chat_ret)) as chat_mock:
            await _collect(dummy, _FakeEvent(""), params["sub"], params["arg"], params["rest"])
        self.assertEqual(chat_mock.await_args.kwargs["user_message"], "星澜 今天 怎么不说话")


if __name__ == "__main__":
    unittest.main()
