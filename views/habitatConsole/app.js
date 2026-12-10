(() => {
  function getBridge() {
    return window.AstrBotPluginView || window.AstrBotPluginPage || null;
  }

  const TAB_META = {
    overview: ["总览与内景", "CoT 显著关切张力、异稳态节律、物理空间与实时控制"],
    space: ["桌面与生活空间", "D:\\XingLan_Space 物件、未处理信箱、日记、刻痕与念头池"],
    evaluations: ["双轨评估与 CoT", "ThinkPart / 语境双轨评估摘要、CAS 并发审计与多群分寸隔离"],
    relations: ["人物物证档案", "人.json 客观交互次数与关系阶段（只作物证，不作行为硬阈值）"],
    timeline: ["时间线流水", "生活/时间线/YYYY-MM.jsonl 不可变事件流水"],
  };

  const DIR_ZH = {
    approach: "想亲近搭话",
    care: "挂念在意",
    curious: "好奇探索",
    guard: "微存防备",
    withdraw: "想静一静退开",
    irritated: "微带别扭烦躁",
  };
  const NEG_DIRS = new Set(["guard", "withdraw", "irritated"]);

  const state = {
    activeTab: "overview",
    overview: null,
    space: null,
    evaluations: null,
    relations: null,
  };

  function $(id) {
    return document.getElementById(id);
  }

  function esc(val) {
    return String(val ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  function showToast(msg, isError = false) {
    const el = $("toast");
    if (!el) return;
    el.textContent = msg;
    el.className = isError ? "toast error" : "toast";
    el.hidden = false;
    window.clearTimeout(showToast._timer);
    showToast._timer = window.setTimeout(() => {
      el.hidden = true;
    }, 4500);
  }

  async function apiGet(endpoint) {
    const bridge = getBridge();
    if (!bridge || typeof bridge.apiGet !== "function") {
      throw new Error("AstrBot Plugin Bridge 未就绪");
    }
    const res = await bridge.apiGet(endpoint);
    if (res && res.status === "error") {
      throw new Error(res.message || "请求失败");
    }
    return res && res.data !== undefined ? res.data : res;
  }

  async function apiPost(endpoint, body) {
    const bridge = getBridge();
    if (!bridge || typeof bridge.apiPost !== "function") {
      throw new Error("AstrBot Plugin Bridge 未就绪");
    }
    const res = await bridge.apiPost(endpoint, body);
    if (res && res.status === "error") {
      throw new Error(res.message || "操作失败");
    }
    return res;
  }

  async function runAction(payload) {
    try {
      const res = await apiPost("action", payload);
      showToast(res?.message || "操作已完成");
      await loadAll();
    } catch (err) {
      showToast(err.message || String(err), true);
    }
  }

  function renderOverview() {
    const ov = state.overview;
    const panel = $("tab-overview");
    if (!ov || !panel) return;

    const aff = ov.affect || {};
    const stats = ov.stats || {};
    const sw = ov.switches || {};
    const ext = ov.extractor || {};
    const brk = ext.breaker || {};
    const phys = ov.physiology || {};

    const fastBars = (aff.fast_tensions || [])
      .map((t) => {
        const pct = Math.min(100, Math.round((Number(t.level || 0) / 1.5) * 100));
        const negCls = NEG_DIRS.has(t.direction) ? " neg" : "";
        return `
          <div class="bar-wrap">
            <div class="bar-head">
              <span><strong>${esc(DIR_ZH[t.direction] || t.direction)}</strong> · ${esc(t.concern)}</span>
              <span class="tag">${esc(t.age)}</span>
            </div>
            <div class="bar-track"><div class="bar-fill${negCls}" style="width:${pct}%"></div></div>
            ${t.anchor ? `<div class="stat-sub">依据：${esc(t.anchor)}</div>` : ""}
          </div>
        `;
      })
      .join("");

    const slowTags = (aff.slow_mood || [])
      .map((s) => `<span class="tag">${esc(DIR_ZH[s.direction] || s.direction)}</span>`)
      .join("");

    const loopHtml = (aff.open_loops || [])
      .map((lp) => `<div class="list-item">${esc(lp.summary)}</div>`)
      .join("");

    const debtHtml = (aff.emotional_debt || [])
      .map((d) => `<div class="list-item">${esc(d.summary)}</div>`)
      .join("");

    const physCues = (phys.cues || [])
      .map((c) => `<span class="tag">${esc(c)}</span>`)
      .join("") || '<span class="stat-sub">当前躯体平稳，无特殊生理刺激</span>';

    const circ = ov.circadian || {};
    const quietList = (ov.quiet_sessions || [])
      .map((q) => {
        const badge = q.admin_exempt
          ? '<span class="tag cot">管理员豁免</span>'
          : q.active
            ? `<span class="tag reject">静默中(${esc((q.matched_schemes || []).join(",") || "定时")})</span>`
            : '<span class="tag overt">可正常交流</span>';
        return `<div class="switch-row"><div><code>${esc(q.umo)}</code><div class="stat-sub">${esc(q.reason)}</div></div>${badge}</div>`;
      })
      .join("");

    panel.innerHTML = `
      <div class="grid-4">
        <div class="stat-card">
          <div class="stat-label">内景状态版本</div>
          <div class="stat-value">v${esc(aff.state_version)}</div>
          <div class="stat-sub">turn_seq=${esc(aff.last_committed_turn_seq)} · 生物钟=${esc(circ.phase || "awake_active")}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">双轨证据命中</div>
          <div class="stat-value">${esc(stats.cot_ok)} / ${esc(stats.overt_ok)}</div>
          <div class="stat-sub">CoT明文 / 语境兜底 · CAS拦截=${esc(stats.rejected)}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">生活空间与物件</div>
          <div class="stat-value">${esc(stats.items_active)}</div>
          <div class="stat-sub">未读事件=${esc(stats.events_unseen)} · 总事件=${esc(stats.events_total)}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">异稳态负荷与熔断</div>
          <div class="stat-value">${esc(Number(aff.allostatic_load || 0).toFixed(2))}</div>
          <div class="stat-sub">策略=${esc(aff.allostatic_policy || "未激活")} · 熔断=${brk.open ? "OPEN" : "正常"}</div>
        </div>
      </div>

      <div class="card">
        <h2><span>此刻内景底色</span><span class="tag">${esc(ov.now_str)}</span></h2>
        <div class="mood-banner">${esc(aff.mood_summary_text || "此刻心绪平稳，暂未累积明显波澜。")}</div>
        ${aff.allostatic_drive ? `<div class="list-item"><strong>主动推断调节策略 [${esc(aff.allostatic_policy || "")}]：</strong>${esc(aff.allostatic_drive)}</div>` : ""}
        <div class="stat-sub">慢心境底色：${slowTags || "<span>中性平稳</span>"} ｜ 客观身体体感：${physCues} ｜ 生物钟：${esc(circ.description || "—")}</div>
      </div>

      <div class="grid-2">
        <div class="card">
          <h2><span>快变显著关切张力（不平均消融）</span></h2>
          ${fastBars || '<div class="stat-sub">当前无高于阈值的快变关切。</div>'}
        </div>

        <div class="card">
          <h2><span>未了挂念与情绪余波</span></h2>
          ${loopHtml || '<div class="stat-sub">暂无挂在心上的未了事项。</div>'}
          ${debtHtml ? `<h3 style="margin-top:12px;">预期落差余波</h3>${debtHtml}` : ""}
        </div>
      </div>

      <div class="grid-2">
        <div class="card">
          <h2><span>运行开关与控制台</span></h2>
          <div class="switch-row">
            <div><strong>临时体感注入 (A/B)</strong><div class="stat-sub">经 extra_user_content_parts + mark_as_temp() 注入，不动 system_prompt</div></div>
            <button class="btn small ${sw.inject_enabled ? "primary" : ""}" data-toggle="inject_enabled" data-next="${!sw.inject_enabled}">${sw.inject_enabled ? "已开启" : "已关闭"}</button>
          </div>
          <div class="switch-row">
            <div><strong>自然语言空间动作解析 (M2)</strong><div class="stat-sub">L1 本地过滤 + L2 轻量模型四否决门控</div></div>
            <button class="btn small ${sw.nl_interaction_enabled ? "primary" : ""}" data-toggle="nl_interaction_enabled" data-next="${!sw.nl_interaction_enabled}">${sw.nl_interaction_enabled ? "已开启" : "已关闭"}</button>
          </div>
          <div class="switch-row">
            <div><strong>自由自主生活环 (M3)</strong><div class="stat-sub">独立会话 background_task · CID=${esc(ov.autonomous_cid ? ov.autonomous_cid.slice(0, 10) + "…" : "待首次唤醒创建")}</div></div>
            <button class="btn small ${sw.autonomous_enabled ? "primary" : ""}" data-toggle="autonomous_enabled" data-next="${!sw.autonomous_enabled}">${sw.autonomous_enabled ? "已开启" : "已关闭"}</button>
          </div>
          <div style="margin-top:12px;" class="form-inline">
            <input type="text" id="test-feed-name" value="热腾腾的白米饭" placeholder="输入测试投喂物件名" />
            <select id="test-feed-temp">
              <option value="hot">热着 (hot)</option>
              <option value="warm">温温的 (warm)</option>
              <option value="cold">凉的 (cold)</option>
            </select>
            <button class="btn small primary" id="btn-test-feed" type="button">投喂到空间测试</button>
          </div>
        </div>

        <div class="card">
          <h2><span>GLANCE.md 实时总览</span></h2>
          <pre class="pre-box">${esc(ov.glance_md || "暂无 GLANCE.md")}</pre>
        </div>
      </div>

      <div class="card">
        <h2><span>分群/分用户精准静默门控实时判定 (quiet_hours 耦合)</span><span class="tag">上次做梦：${esc(circ.last_dream_date || "尚未记录")}</span></h2>
        ${quietList || '<div class="stat-sub">暂无会话判定数据</div>'}
      </div>
    `;

    panel.querySelectorAll("[data-toggle]").forEach((btn) => {
      btn.addEventListener("click", () => {
        runAction({
          action: "toggle_switch",
          key: btn.getAttribute("data-toggle"),
          value: btn.getAttribute("data-next") === "true",
        });
      });
    });

    const feedBtn = $("btn-test-feed");
    if (feedBtn) {
      feedBtn.addEventListener("click", () => {
        runAction({
          action: "send_test_feed",
          item_name: ($("test-feed-name")?.value || "热白饭").trim(),
          temp: $("test-feed-temp")?.value || "hot",
        });
      });
    }
  }

  function renderSpace() {
    const sp = state.space;
    const panel = $("tab-space");
    if (!sp || !panel) return;

    const itemsHtml = (sp.items || [])
      .map(
        (it) => `
        <div class="list-item">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
            <strong>${esc(it.display_name)}</strong>
            <div>
              <span class="tag">${esc((it.physical_props || {}).temp || "常温")}</span>
              <span class="tag">${esc(it.status)} · seen=${esc(it.seen_count)}</span>
            </div>
          </div>
          <div class="stat-sub">来自 ${esc(it.sender_name)} (${esc(it.sender_id)}) · ${esc(it.age)} · 可选：${esc((it.affordances || []).join(", "))}</div>
          <div style="margin-top:8px;" class="form-inline">
            <button class="btn small" data-consume="${esc(it.event_id)}" data-act="eat">模拟吃掉</button>
            <button class="btn small" data-consume="${esc(it.event_id)}" data-act="store">收进收藏</button>
            <button class="btn small" data-consume="${esc(it.event_id)}" data-act="discard">清理</button>
          </div>
        </div>
      `
      )
      .join("");

    const thoughtsHtml = (sp.thoughts || [])
      .map((t) => `<div class="list-item"><strong>${esc(t.content)}</strong><div class="stat-sub">${esc(t.urge_reason)} · ${esc(t.age)} · ${esc(t.thought_id)}</div></div>`)
      .join("");

    const scarsHtml = (sp.scars || [])
      .map((s) => `<div class="list-item"><span class="tag">${esc(s.scope || "#全局")}</span><span class="tag">${esc(s.level || "直接")}</span>${esc(s.text)}<div class="stat-sub">出处：${esc(s.src)} · ${esc(s.date || "")}</div></div>`)
      .join("");

    const diariesHtml = (sp.diaries || [])
      .map((d) => `<div class="list-item"><strong>${esc(d.name)}</strong><pre class="pre-box" style="margin-top:6px;">${esc(d.content)}</pre></div>`)
      .join("");

    const dreamsHtml = (sp.dreams || [])
      .map((d) => `<div class="list-item"><strong>${esc(d.name)}</strong><pre class="pre-box" style="margin-top:6px;">${esc(d.content)}</pre></div>`)
      .join("");

    const skillTags = (sp.skills || []).map((s) => `<span class="tag">${esc(s)}</span>`).join("") || '<span class="stat-sub">星澜暂未在 skills/ 自写技能</span>';

    panel.innerHTML = `
      <div class="grid-2">
        <div class="card">
          <h2><span>桌面活跃物件 (${(sp.items || []).length})</span></h2>
          ${itemsHtml || '<div class="stat-sub">桌面上当前空空的，还没有待处置物件。</div>'}
        </div>
        <div class="card">
          <h2><span>隐性念头池 & 自写技能</span></h2>
          <div style="margin-bottom:10px;">自写技能：${skillTags}</div>
          ${thoughtsHtml || '<div class="stat-sub">念头池当前为空。</div>'}
        </div>
      </div>
      <div class="grid-2">
        <div class="card">
          <h2><span>带源刻痕 (内景/刻痕.jsonl)</span></h2>
          ${scarsHtml || '<div class="stat-sub">暂无刻痕记录。</div>'}
        </div>
        <div class="card">
          <h2><span>星澜的生活日记 (生活/日记/)</span></h2>
          ${diariesHtml || '<div class="stat-sub">星澜尚未写下自主日记。</div>'}
        </div>
      </div>
      <div class="card">
        <h2><span>夜间做梦与重评记录 (生活/做梦/)</span></h2>
        ${dreamsHtml || '<div class="stat-sub">暂无做梦整理记录（可在夜间宵禁期自动运行或点击右上角“做梦与记忆整理”触发）。</div>'}
      </div>
    `;

    panel.querySelectorAll("[data-consume]").forEach((btn) => {
      btn.addEventListener("click", () => {
        runAction({
          action: "consume_item",
          event_id: btn.getAttribute("data-consume"),
          consume_action: btn.getAttribute("data-act"),
        });
      });
    });
  }

  function renderEvaluations() {
    const ev = state.evaluations;
    const panel = $("tab-evaluations");
    if (!ev || !panel) return;

    const digestsHtml = (ev.digests || [])
      .map((d) => {
        const modeCls = d.evidence_mode === "cot" ? "cot" : "overt";
        const concerns = (d.salient_concerns || [])
          .map((c) => `<li><strong>[${esc(DIR_ZH[c.direction] || c.direction)}]</strong> ${esc(c.concern)} <span class="stat-sub">(依据: ${esc(c.anchor)})</span></li>`)
          .join("");
        return `
          <div class="list-item">
            <div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:6px;">
              <div>
                <span class="tag ${modeCls}">${esc(d.evidence_mode)}</span>
                ${d.kept_silent ? '<span class="tag">沉默轮</span>' : ""}
                ${d.is_autonomous ? '<span class="tag">自主回合</span>' : ""}
                <strong>${esc((d.actor || {}).name || "未知")}</strong>
                <span class="stat-sub">${esc(d.umo)}</span>
              </div>
              <span class="stat-sub">v${esc(d.state_version)} · seq=${esc(d.turn_seq)} · cot_chars=${esc(d.cot_chars)} · ${esc(d.time_str || "")}</span>
            </div>
            ${concerns ? `<ul style="margin:6px 0 4px 18px;padding:0;">${concerns}</ul>` : '<div class="stat-sub" style="margin-top:4px;">本轮情绪中性无显著张力</div>'}
            ${d.other_intent_tom || d.stance_hint ? `<div class="stat-sub">ToM: ${esc(d.other_intent_tom)} ｜ 分寸: ${esc(d.stance_hint)}</div>` : ""}
          </div>
        `;
      })
      .join("");

    const peerRows = (ev.peer_contexts || [])
      .map(
        (p) => `
        <tr>
          <td>${esc(p.umo)}<div class="stat-sub">${esc(p.actor_id)}</div></td>
          <td>${esc(p.other_intent_tom || "—")}</td>
          <td>${esc(p.stance_hint || "—")}</td>
          <td>${esc(p.last_expectation || "—")}</td>
          <td>${esc(p.time_str)}</td>
        </tr>
      `
      )
      .join("");

    const auditRows = (ev.audits || [])
      .map(
        (a) => `
        <tr>
          <td>${esc(a.time_str)}</td>
          <td>seq=${esc(a.turn_seq)}</td>
          <td><span class="tag ${a.evidence_mode === "cot" ? "cot" : "overt"}">${esc(a.evidence_mode)}</span></td>
          <td>${a.accepted ? '<span class="tag cot">已提交</span>' : `<span class="tag reject">拒绝: ${esc(a.reject_reason)}</span>`}</td>
          <td>${esc(a.umo)}</td>
        </tr>
      `
      )
      .join("");

    panel.innerHTML = `
      <div class="card">
        <h2><span>最近评估摘要 (内景/判断摘要.jsonl · Digest-Only，无裸 CoT 原文)</span></h2>
        ${digestsHtml || '<div class="stat-sub">暂无评估摘要记录。</div>'}
      </div>
      <div class="card">
        <h2><span>多群/多对象分寸隔离快照 (session_peer_context)</span></h2>
        <table>
          <thead><tr><th>会话 / 对象</th><th>ToM 归因</th><th>分寸提示</th><th>预期</th><th>更新时间</th></tr></thead>
          <tbody>${peerRows || '<tr><td colspan="5" class="stat-sub">暂无会话分寸记录</td></tr>'}</tbody>
        </table>
      </div>
      <div class="card">
        <h2><span>异步 CAS 顺序提交审计 (affect_audit)</span></h2>
        <table>
          <thead><tr><th>时间</th><th>Turn Seq</th><th>证据轨</th><th>提交状态</th><th>来源会话</th></tr></thead>
          <tbody>${auditRows || '<tr><td colspan="5" class="stat-sub">暂无审计记录</td></tr>'}</tbody>
        </table>
      </div>
    `;
  }

  function renderRelations() {
    const rel = state.relations;
    const panel = $("tab-relations");
    if (!rel || !panel) return;
    const rows = (rel.relations || [])
      .map(
        (r) => `
        <tr>
          <td><strong>${esc(r.display_name)}</strong><div class="stat-sub">${esc(r.actor_id)}</div></td>
          <td><span class="tag">${esc(r.stage)}</span></td>
          <td>${esc(r.interact_count)}</td>
          <td>${esc(r.feed_count)}</td>
          <td>${esc(r.judged_count)}</td>
          <td>${esc((r.aliases || []).join(" / ") || "—")}</td>
          <td>${esc(r.last_seen_str)}</td>
        </tr>
      `
      )
      .join("");

    panel.innerHTML = `
      <div class="card">
        <h2><span>人物客观物证档案 (内景/人.json · 不作行为硬阈值)</span></h2>
        <table>
          <thead><tr><th>成员</th><th>阶段</th><th>交互次数</th><th>投喂次数</th><th>已评估轮次</th><th>曾用别名</th><th>最近接触</th></tr></thead>
          <tbody>${rows || '<tr><td colspan="7" class="stat-sub">暂无人物交互记录</td></tr>'}</tbody>
        </table>
      </div>
    `;
  }

  function renderTimeline() {
    const sp = state.space;
    const panel = $("tab-timeline");
    if (!sp || !panel) return;
    const rows = (sp.timeline || [])
      .map(
        (e) => `
        <tr>
          <td>${esc(e.time_str || "")}</td>
          <td><span class="tag">${esc(e.kind)}</span></td>
          <td>${esc(e.actor_name)} (${esc(e.actor_id)})</td>
          <td><strong>${esc(e.display_name)}</strong></td>
          <td>${esc((e.payload || {}).raw_text || "")}</td>
        </tr>
      `
      )
      .join("");
    panel.innerHTML = `
      <div class="card">
        <h2><span>空间物理时间线 (生活/时间线/YYYY-MM.jsonl · Append-Only)</span></h2>
        <table>
          <thead><tr><th>时间</th><th>类型</th><th>来源者</th><th>物件/动作</th><th>摘录</th></tr></thead>
          <tbody>${rows || '<tr><td colspan="5" class="stat-sub">本月时间线暂无事件</td></tr>'}</tbody>
        </table>
      </div>
    `;
  }

  function renderActiveTab() {
    renderOverview();
    renderSpace();
    renderEvaluations();
    renderRelations();
    renderTimeline();
  }

  function switchTab(tab) {
    state.activeTab = tab;
    document.querySelectorAll(".nav-item").forEach((el) => {
      el.classList.toggle("active", el.getAttribute("data-tab") === tab);
    });
    document.querySelectorAll(".tab-panel").forEach((el) => {
      el.classList.toggle("active", el.id === `tab-${tab}`);
    });
    const [title, sub] = TAB_META[tab] || ["控制台", ""];
    $("page-title").textContent = title;
    $("page-subtitle").textContent = sub;
  }

  async function loadAll() {
    try {
      const [ov, sp, ev, rel] = await Promise.all([
        apiGet("overview"),
        apiGet("space"),
        apiGet("evaluations"),
        apiGet("relations"),
      ]);
      state.overview = ov;
      state.space = sp;
      state.evaluations = ev;
      state.relations = rel;

      $("version-badge").textContent = `v${ov.version || "—"}`;
      $("space-root-label").textContent = ov.space_root || "—";
      const ext = ov.extractor || {};
      $("extractor-label").textContent = ext.available
        ? `评估器: ${ext.provider_id}`
        : `评估器降级: ${ext.warning || "不可用"}`;
      $("health-dot").className = ext.available ? "dot ok" : "dot err";
      $("sync-pill").textContent = `已同步 ${ov.now_str || ""}`;
      $("sync-pill").className = "pill ok";
      renderActiveTab();
    } catch (err) {
      $("health-dot").className = "dot err";
      $("sync-pill").textContent = "加载失败";
      $("sync-pill").className = "pill warn";
      showToast(err.message || String(err), true);
    }
  }

  async function init() {
    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.getAttribute("data-tab")));
    });
    $("btn-refresh").addEventListener("click", loadAll);
    $("btn-rebuild").addEventListener("click", () => runAction({ action: "rebuild_projections" }));
    $("btn-dream").addEventListener("click", () => runAction({ action: "run_dream" }));
    $("btn-wake").addEventListener("click", () => runAction({ action: "wake_once" }));

    const bridge = getBridge();
    if (bridge) {
      if (typeof bridge.onContext === "function") {
        bridge.onContext((ctx) => {
          if (ctx && typeof ctx.isDark === "boolean") {
            document.documentElement.setAttribute("data-theme", ctx.isDark ? "dark" : "light");
          }
        });
      }
      if (typeof bridge.ready === "function") {
        await bridge.ready();
      }
    }
    await loadAll();
  }

  init();
})();
