(() => {
  function getBridge() {
    return window.AstrBotPluginView || window.AstrBotPluginPage || null;
  }

  const TAB_META = {
    overview: ["总览与内景", "CoT 显著关切张力、异稳态节律、物理空间与实时控制"],
    space: ["桌面与生活空间", "分版块浏览空间物件、日记本、夜间做梦重评与带源刻痕"],
    evaluations: ["双轨评估与 CoT", "分页查看评估摘要、多群分寸隔离与 CAS 并发审计"],
    relations: ["人物物证档案", "人.json 客观交互次数与关系阶段（支持检索与分页）"],
    timeline: ["时间线流水", "按月与事件类型分页检索生活时间线账本"],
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
    spaceSubTab: "desk", // desk | diaries | dreams | scars
    evalSubTab: "digests", // digests | peers | audits
    overview: null,
    space: null,
    evaluations: null,
    relations: null,
    query: {
      item_page: 1,
      diary_page: 1,
      dream_page: 1,
      scar_page: 1,
      timeline_month: "",
      timeline_kind: "all",
      timeline_page: 1,
      digest_page: 1,
      digest_mode: "all",
      peer_page: 1,
      audit_page: 1,
      rel_query: "",
      rel_page: 1,
    },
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

  async function apiGet(endpoint, params = {}) {
    const bridge = getBridge();
    if (!bridge || typeof bridge.apiGet !== "function") {
      throw new Error("AstrBot Plugin Bridge 未就绪");
    }
    const res = await bridge.apiGet(endpoint, params);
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

  function pagerHtml(key, pg, label = "条") {
    const page = Number(pg?.page || 1);
    const pages = Math.max(1, Number(pg?.pages || 1));
    const total = Number(pg?.total || 0);
    return `
      <div class="pager">
        <span>共 <strong>${esc(total)}</strong> ${esc(label)} · 第 <strong>${esc(page)}</strong> / ${esc(pages)} 页</span>
        <div class="pager-btns">
          <button class="btn small" data-pager="${esc(key)}" data-go="1" ${page <= 1 ? "disabled" : ""}>首页</button>
          <button class="btn small" data-pager="${esc(key)}" data-go="${page - 1}" ${page <= 1 ? "disabled" : ""}>上一页</button>
          <button class="btn small" data-pager="${esc(key)}" data-go="${page + 1}" ${page >= pages ? "disabled" : ""}>下一页</button>
          <button class="btn small" data-pager="${esc(key)}" data-go="${pages}" ${page >= pages ? "disabled" : ""}>末页</button>
        </div>
      </div>
    `;
  }

  function wirePagers(container, onJump) {
    container.querySelectorAll("[data-pager]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.getAttribute("data-pager");
        const target = Number(btn.getAttribute("data-go") || 1);
        onJump(key, target);
      });
    });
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

  async function fetchSpace() {
    const q = state.query;
    state.space = await apiGet("space", {
      item_page: q.item_page,
      item_size: 6,
      diary_page: q.diary_page,
      diary_size: 3,
      dream_page: q.dream_page,
      dream_size: 3,
      scar_page: q.scar_page,
      scar_size: 8,
      timeline_month: q.timeline_month,
      timeline_kind: q.timeline_kind,
      timeline_page: q.timeline_page,
      timeline_size: 15,
    });
    renderSpace();
    renderTimeline();
  }

  async function fetchEvaluations() {
    const q = state.query;
    state.evaluations = await apiGet("evaluations", {
      digest_page: q.digest_page,
      digest_size: 8,
      digest_mode: q.digest_mode,
      peer_page: q.peer_page,
      peer_size: 10,
      audit_page: q.audit_page,
      audit_size: 12,
    });
    renderEvaluations();
  }

  async function fetchRelations() {
    const q = state.query;
    state.relations = await apiGet("relations", {
      q: q.rel_query,
      page: q.rel_page,
      page_size: 12,
    });
    renderRelations();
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
    const circ = ov.circadian || {};
    const bio = circ.biorhythm || {};
    const BIO_ZH = {
      deep_sleep: "深度睡眠 (deep_sleep)",
      wind_down: "睡前缓降 (wind_down)",
      wake_inertia: "起床惯性 (wake_inertia)",
      morning_clear: "清晨清晰 (morning_clear)",
      afternoon_dip: "午后微倦 (afternoon_dip)",
      daytime_steady: "日间平稳 (daytime_steady)",
      evening_bright: "傍晚亮面 (evening_bright)",
      dark_phase_rest: "暗面休息 (dark_phase_rest)",
    };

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
        ${aff.allostatic_drive ? `<div class="list-item" style="margin-bottom:8px;"><strong>主动推断调节策略 [${esc(aff.allostatic_policy || "")}]：</strong>${esc(aff.allostatic_drive)}</div>` : ""}
        <div class="stat-sub">慢心境底色：${slowTags || "<span>中性平稳</span>"} ｜ 客观身体体感：${physCues}</div>
      </div>

      <div class="card">
        <h2>
          <span>仿生物钟与生理调制 (Borbély S/C/W + 社交电量)</span>
          <span class="tag">${esc(BIO_ZH[circ.bio_phase || bio.phase] || circ.bio_phase || circ.phase || "—")}</span>
        </h2>
        <div class="grid-4" style="margin-bottom:8px;">
          <div class="bar-wrap">
            <div class="bar-head"><span>睡眠压力 S(t)</span><strong>${esc(Number(bio.sleep_pressure ?? circ.sleep_pressure ?? 0).toFixed(2))}</strong></div>
            <div class="bar-track"><div class="bar-fill neg" style="width:${Math.min(100, Math.round(Number(bio.sleep_pressure ?? 0) * 100))}%"></div></div>
          </div>
          <div class="bar-wrap">
            <div class="bar-head"><span>昼夜节律 C(t)</span><strong>${esc((Number(bio.circadian_drive ?? 0) >= 0 ? "+" : "") + Number(bio.circadian_drive ?? 0).toFixed(2))}</strong></div>
            <div class="bar-track"><div class="bar-fill" style="width:${Math.min(100, Math.round(((Number(bio.circadian_drive ?? 0) + 1) / 2) * 100))}%"></div></div>
          </div>
          <div class="bar-wrap">
            <div class="bar-head"><span>社交电量 E_soc</span><strong>${esc(Number(bio.social_energy ?? 0.85).toFixed(2))}</strong></div>
            <div class="bar-track"><div class="bar-fill" style="width:${Math.min(100, Math.round(Number(bio.social_energy ?? 0.85) * 100))}%"></div></div>
          </div>
          <div class="bar-wrap">
            <div class="bar-head"><span>回复欲望 desire</span><strong>${esc(Number(bio.reply_desire ?? 0.75).toFixed(2))}</strong></div>
            <div class="bar-track"><div class="bar-fill" style="width:${Math.min(100, Math.round(Number(bio.reply_desire ?? 0.75) * 100))}%"></div></div>
          </div>
        </div>
        <div class="stat-sub">
          起床惯性 W=${esc(Number(bio.sleep_inertia ?? 0).toFixed(2))} ｜
          篇幅缩放=${esc(Number(bio.budget_scale ?? 1).toFixed(2))}x ｜
          群插话阈值偏移=${esc((Number(bio.attention_threshold_offset ?? 0) >= 0 ? "+" : "") + Number(bio.attention_threshold_offset ?? 0).toFixed(2))} ｜
          沉默倾向=${esc(bio.silence_tendency || "none")} ｜
          睡中惊醒=${esc(bio.woken_turns_during_sleep ?? 0)}次
        </div>
      </div>

      <div class="grid-2">
        <div class="card">
          <h2><span>快变显著关切张力（独立滑动）</span><span class="tag">${(aff.fast_tensions || []).length} 条</span></h2>
          <div class="scroll-pane">
            ${fastBars || '<div class="stat-sub">当前无高于阈值的快变关切。</div>'}
          </div>
        </div>

        <div class="card">
          <h2><span>未了挂念与情绪余波（独立滑动）</span><span class="tag">${(aff.open_loops || []).length} + ${(aff.emotional_debt || []).length}</span></h2>
          <div class="scroll-pane">
            ${loopHtml || '<div class="stat-sub">暂无挂在心上的未了事项。</div>'}
            ${debtHtml ? `<h3 style="margin-top:10px;">预期落差余波</h3>${debtHtml}` : ""}
          </div>
        </div>
      </div>

      <div class="grid-2">
        <div class="card">
          <h2><span>运行开关与控制台</span></h2>
          <div class="scroll-pane">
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
            <div class="switch-row">
              <div><strong>仿生物钟与行为调制</strong><div class="stat-sub">驱动 reply_desire、篇幅与夜间睡眠沉默（含管理员与豁免会话）</div></div>
              <button class="btn small ${sw.biorhythm_enabled !== false ? "primary" : ""}" data-toggle="biorhythm_enabled" data-next="${!(sw.biorhythm_enabled !== false)}">${sw.biorhythm_enabled !== false ? "已开启" : "已关闭"}</button>
            </div>
            <div class="switch-row">
              <div><strong>夜间睡眠响应模式</strong><div class="stat-sub">adaptive=先迷糊短回再静默 | deep_rest_gate=二次闲聊直接挂起</div></div>
              <select id="sleep-mode-select">
                <option value="adaptive" ${sw.sleep_behavior_mode === "adaptive" ? "selected" : ""}>adaptive (自然适应)</option>
                <option value="soft_only" ${sw.sleep_behavior_mode === "soft_only" ? "selected" : ""}>soft_only (仅提示体感)</option>
                <option value="deep_rest_gate" ${sw.sleep_behavior_mode === "deep_rest_gate" ? "selected" : ""}>deep_rest_gate (深睡挂起)</option>
              </select>
            </div>
            <div style="margin-top:10px;" class="form-inline">
              <input type="text" id="test-feed-name" value="热腾腾的白米饭" placeholder="输入测试投喂物件名" />
              <select id="test-feed-temp">
                <option value="hot">热着 (hot)</option>
                <option value="warm">温温的 (warm)</option>
                <option value="cold">凉的 (cold)</option>
              </select>
              <button class="btn small primary" id="btn-test-feed" type="button">投喂到空间测试</button>
            </div>
          </div>
        </div>

        <div class="card">
          <h2><span>GLANCE.md 实时总览</span></h2>
          <div class="scroll-pane">
            <pre class="pre-box">${esc(ov.glance_md || "暂无 GLANCE.md")}</pre>
          </div>
        </div>
      </div>

      <div class="card">
        <h2><span>分群/分用户精准静默门控实时判定 (quiet_hours 耦合)</span><span class="tag">上次做梦：${esc(circ.last_dream_date || "尚未记录")}</span></h2>
        <div class="scroll-pane">
          ${quietList || '<div class="stat-sub">暂无会话判定数据</div>'}
        </div>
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

    const sleepSel = $("sleep-mode-select");
    if (sleepSel) {
      sleepSel.addEventListener("change", () => {
        runAction({ action: "set_sleep_mode", mode: sleepSel.value });
      });
    }
  }

  function renderSpace() {
    const sp = state.space;
    const panel = $("tab-space");
    if (!sp || !panel) return;
    const pg = sp.pagination || {};
    const sub = state.spaceSubTab;

    let bodyHtml = "";
    if (sub === "desk") {
      const itemsHtml = (sp.items || [])
        .map(
          (it) => `
          <div class="list-item">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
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
      const skillTags = (sp.skills || []).map((s) => `<span class="tag">${esc(s)}</span>`).join("") || '<span class="stat-sub">暂未在 skills/ 自写技能</span>';

      bodyHtml = `
        <div class="grid-2">
          <div class="card">
            <h2><span>桌面活跃物件</span><span class="tag">${esc((pg.items || {}).total ?? (sp.items || []).length)} 件</span></h2>
            <div class="scroll-pane-lg">
              ${itemsHtml || '<div class="stat-sub">桌面上当前空空的，还没有待处置物件。</div>'}
            </div>
            ${pagerHtml("items", pg.items, "件物件")}
          </div>
          <div class="card">
            <h2><span>隐性念头池 & 自写技能</span><span class="tag">${(sp.thoughts || []).length} 条</span></h2>
            <div style="margin-bottom:10px;">自写技能：${skillTags}</div>
            <div class="scroll-pane-lg">
              ${thoughtsHtml || '<div class="stat-sub">念头池当前为空。</div>'}
            </div>
          </div>
        </div>
      `;
    } else if (sub === "diaries") {
      const diariesHtml = (sp.diaries || [])
        .map((d) => `<div class="list-item"><strong>${esc(d.name)}</strong><pre class="pre-box" style="margin-top:6px;">${esc(d.content)}</pre></div>`)
        .join("");
      bodyHtml = `
        <div class="card">
          <h2><span>生活日记 (生活/日记/)</span><span class="tag">第 ${esc((pg.diaries || {}).page || 1)} / ${esc((pg.diaries || {}).pages || 1)} 页</span></h2>
          <div class="scroll-pane-lg">${diariesHtml || '<div class="stat-sub">尚未写下自主日记。</div>'}</div>
          ${pagerHtml("diaries", pg.diaries, "篇日记")}
        </div>
      `;
    } else if (sub === "dreams") {
      const dreamsHtml = (sp.dreams || [])
        .map((d) => `<div class="list-item"><strong>${esc(d.name)}</strong><pre class="pre-box" style="margin-top:6px;">${esc(d.content)}</pre></div>`)
        .join("");
      bodyHtml = `
        <div class="card">
          <h2><span>夜间做梦与重评记录 (生活/做梦/)</span><span class="tag">第 ${esc((pg.dreams || {}).page || 1)} / ${esc((pg.dreams || {}).pages || 1)} 页</span></h2>
          <div class="scroll-pane-lg">${dreamsHtml || '<div class="stat-sub">暂无做梦整理记录（可在夜间宵禁期自动运行或点击右上角“做梦与记忆整理”触发）。</div>'}</div>
          ${pagerHtml("dreams", pg.dreams, "篇梦境")}
        </div>
      `;
    } else {
      const scarsHtml = (sp.scars || [])
        .map((s) => `<div class="list-item"><span class="tag">${esc(s.scope || "#全局")}</span><span class="tag">${esc(s.level || "直接")}</span>${esc(s.text)}<div class="stat-sub">出处：${esc(s.src)} · ${esc(s.date || "")}</div></div>`)
        .join("");
      bodyHtml = `
        <div class="card">
          <h2><span>带源刻痕 (内景/刻痕.jsonl)</span><span class="tag">共 ${esc((pg.scars || {}).total || 0)} 条</span></h2>
          <div class="scroll-pane-lg">${scarsHtml || '<div class="stat-sub">暂无刻痕记录。</div>'}</div>
          ${pagerHtml("scars", pg.scars, "条刻痕")}
        </div>
      `;
    }

    panel.innerHTML = `
      <div class="sub-tabs">
        <div class="sub-tab-group">
          <button class="sub-tab-btn ${sub === "desk" ? "active" : ""}" data-space-sub="desk" type="button">桌面物件与念头 (${esc((pg.items || {}).total ?? (sp.items || []).length)})</button>
          <button class="sub-tab-btn ${sub === "diaries" ? "active" : ""}" data-space-sub="diaries" type="button">生活日记 (${esc((pg.diaries || {}).total ?? (sp.diaries || []).length)})</button>
          <button class="sub-tab-btn ${sub === "dreams" ? "active" : ""}" data-space-sub="dreams" type="button">夜间做梦 (${esc((pg.dreams || {}).total ?? (sp.dreams || []).length)})</button>
          <button class="sub-tab-btn ${sub === "scars" ? "active" : ""}" data-space-sub="scars" type="button">带源刻痕 (${esc((pg.scars || {}).total ?? (sp.scars || []).length)})</button>
        </div>
      </div>
      ${bodyHtml}
    `;

    panel.querySelectorAll("[data-space-sub]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.spaceSubTab = btn.getAttribute("data-space-sub");
        renderSpace();
      });
    });

    panel.querySelectorAll("[data-consume]").forEach((btn) => {
      btn.addEventListener("click", () => {
        runAction({
          action: "consume_item",
          event_id: btn.getAttribute("data-consume"),
          consume_action: btn.getAttribute("data-act"),
        });
      });
    });

    wirePagers(panel, async (key, target) => {
      if (key === "items") state.query.item_page = target;
      if (key === "diaries") state.query.diary_page = target;
      if (key === "dreams") state.query.dream_page = target;
      if (key === "scars") state.query.scar_page = target;
      await fetchSpace();
    });
  }

  function renderEvaluations() {
    const ev = state.evaluations;
    const panel = $("tab-evaluations");
    if (!ev || !panel) return;
    const pg = ev.pagination || {};
    const sub = state.evalSubTab;

    let bodyHtml = "";
    if (sub === "digests") {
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

      bodyHtml = `
        <div class="card">
          <h2>
            <span>评估摘要 (内景/判断摘要.jsonl · Digest-Only，无裸 CoT 原文)</span>
            <select id="digest-mode-select">
              <option value="all" ${state.query.digest_mode === "all" ? "selected" : ""}>全部轨 (all)</option>
              <option value="cot" ${state.query.digest_mode === "cot" ? "selected" : ""}>仅 CoT 明文 (cot)</option>
              <option value="overt_appraisal" ${state.query.digest_mode === "overt_appraisal" ? "selected" : ""}>仅语境兜底 (overt)</option>
            </select>
          </h2>
          <div class="scroll-pane-lg">
            ${digestsHtml || '<div class="stat-sub">当前筛选条件下暂无评估摘要。</div>'}
          </div>
          ${pagerHtml("digests", pg.digests, "条评估")}
        </div>
      `;
    } else if (sub === "peers") {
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
      bodyHtml = `
        <div class="card">
          <h2><span>多群/多对象分寸隔离快照 (session_peer_context)</span></h2>
          <div class="table-scroll">
            <table>
              <thead><tr><th>会话 / 对象</th><th>ToM 归因</th><th>分寸提示</th><th>预期</th><th>更新时间</th></tr></thead>
              <tbody>${peerRows || '<tr><td colspan="5" class="stat-sub">暂无会话分寸记录</td></tr>'}</tbody>
            </table>
          </div>
          ${pagerHtml("peers", pg.peers, "条会话快照")}
        </div>
      `;
    } else {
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
      bodyHtml = `
        <div class="card">
          <h2><span>异步 CAS 顺序提交审计 (affect_audit)</span></h2>
          <div class="table-scroll">
            <table>
              <thead><tr><th>时间</th><th>Turn Seq</th><th>证据轨</th><th>提交状态</th><th>来源会话</th></tr></thead>
              <tbody>${auditRows || '<tr><td colspan="5" class="stat-sub">暂无审计记录</td></tr>'}</tbody>
            </table>
          </div>
          ${pagerHtml("audits", pg.audits, "条审计记录")}
        </div>
      `;
    }

    panel.innerHTML = `
      <div class="sub-tabs">
        <div class="sub-tab-group">
          <button class="sub-tab-btn ${sub === "digests" ? "active" : ""}" data-eval-sub="digests" type="button">评估摘要 (${esc((pg.digests || {}).total ?? (ev.digests || []).length)})</button>
          <button class="sub-tab-btn ${sub === "peers" ? "active" : ""}" data-eval-sub="peers" type="button">多群分寸隔离 (${esc((pg.peers || {}).total ?? (ev.peer_contexts || []).length)})</button>
          <button class="sub-tab-btn ${sub === "audits" ? "active" : ""}" data-eval-sub="audits" type="button">CAS 并发审计 (${esc((pg.audits || {}).total ?? (ev.audits || []).length)})</button>
        </div>
      </div>
      ${bodyHtml}
    `;

    panel.querySelectorAll("[data-eval-sub]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.evalSubTab = btn.getAttribute("data-eval-sub");
        renderEvaluations();
      });
    });

    const modeSel = $("digest-mode-select");
    if (modeSel) {
      modeSel.addEventListener("change", async () => {
        state.query.digest_mode = modeSel.value;
        state.query.digest_page = 1;
        await fetchEvaluations();
      });
    }

    wirePagers(panel, async (key, target) => {
      if (key === "digests") state.query.digest_page = target;
      if (key === "peers") state.query.peer_page = target;
      if (key === "audits") state.query.audit_page = target;
      await fetchEvaluations();
    });
  }

  function renderRelations() {
    const rel = state.relations;
    const panel = $("tab-relations");
    if (!rel || !panel) return;
    const pg = rel.pagination || { page: 1, pages: 1, total: (rel.relations || []).length };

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
        <h2>
          <span>人物客观物证档案 (内景/人.json · 不作行为硬阈值)</span>
          <div class="form-inline">
            <input type="text" id="rel-search-input" value="${esc(state.query.rel_query)}" placeholder="搜索称呼 / QQ / 阶段" />
            <button class="btn small" id="btn-rel-search" type="button">搜索</button>
          </div>
        </h2>
        <div class="table-scroll">
          <table>
            <thead><tr><th>成员</th><th>阶段</th><th>交互次数</th><th>投喂次数</th><th>已评估轮次</th><th>曾用别名</th><th>最近接触</th></tr></thead>
            <tbody>${rows || '<tr><td colspan="7" class="stat-sub">暂无匹配的人物交互记录</td></tr>'}</tbody>
          </table>
        </div>
        ${pagerHtml("relations", pg, "位联系人")}
      </div>
    `;

    const searchBtn = $("btn-rel-search");
    const searchInput = $("rel-search-input");
    const doSearch = async () => {
      state.query.rel_query = (searchInput?.value || "").trim();
      state.query.rel_page = 1;
      await fetchRelations();
    };
    if (searchBtn) searchBtn.addEventListener("click", doSearch);
    if (searchInput) {
      searchInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") doSearch();
      });
    }

    wirePagers(panel, async (_key, target) => {
      state.query.rel_page = target;
      await fetchRelations();
    });
  }

  function renderTimeline() {
    const sp = state.space;
    const panel = $("tab-timeline");
    if (!sp || !panel) return;
    const pg = (sp.pagination || {}).timeline || { page: 1, pages: 1, total: (sp.timeline || []).length };
    const months = sp.timeline_months || (sp.timeline_month ? [sp.timeline_month] : []);
    const monthOpts = months
      .map((m) => `<option value="${esc(m)}" ${m === sp.timeline_month ? "selected" : ""}>${esc(m)}</option>`)
      .join("");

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
        <h2>
          <span>空间物理时间线 (生活/时间线/${esc(sp.timeline_month || "当月")}.jsonl · Append-Only)</span>
          <div class="form-inline">
            <select id="tl-month-select">${monthOpts || '<option value="">当月</option>'}</select>
            <select id="tl-kind-select">
              <option value="all" ${state.query.timeline_kind === "all" ? "selected" : ""}>全部类型</option>
              <option value="feed" ${state.query.timeline_kind === "feed" ? "selected" : ""}>投喂 (feed)</option>
              <option value="act" ${state.query.timeline_kind === "act" ? "selected" : ""}>动作 (act)</option>
              <option value="mail" ${state.query.timeline_kind === "mail" ? "selected" : ""}>信件 (mail)</option>
              <option value="self" ${state.query.timeline_kind === "self" ? "selected" : ""}>自主处置 (self)</option>
            </select>
          </div>
        </h2>
        <div class="table-scroll">
          <table>
            <thead><tr><th>时间</th><th>类型</th><th>来源者</th><th>物件/动作</th><th>摘录</th></tr></thead>
            <tbody>${rows || '<tr><td colspan="5" class="stat-sub">当前筛选月份下暂无事件</td></tr>'}</tbody>
          </table>
        </div>
        ${pagerHtml("timeline", pg, "条事件")}
      </div>
    `;

    const mSel = $("tl-month-select");
    const kSel = $("tl-kind-select");
    if (mSel) {
      mSel.addEventListener("change", async () => {
        state.query.timeline_month = mSel.value;
        state.query.timeline_page = 1;
        await fetchSpace();
      });
    }
    if (kSel) {
      kSel.addEventListener("change", async () => {
        state.query.timeline_kind = kSel.value;
        state.query.timeline_page = 1;
        await fetchSpace();
      });
    }

    wirePagers(panel, async (_key, target) => {
      state.query.timeline_page = target;
      await fetchSpace();
    });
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
      const q = state.query;
      const [ov, sp, ev, rel] = await Promise.all([
        apiGet("overview"),
        apiGet("space", {
          item_page: q.item_page,
          item_size: 6,
          diary_page: q.diary_page,
          diary_size: 3,
          dream_page: q.dream_page,
          dream_size: 3,
          scar_page: q.scar_page,
          scar_size: 8,
          timeline_month: q.timeline_month,
          timeline_kind: q.timeline_kind,
          timeline_page: q.timeline_page,
          timeline_size: 15,
        }),
        apiGet("evaluations", {
          digest_page: q.digest_page,
          digest_size: 8,
          digest_mode: q.digest_mode,
          peer_page: q.peer_page,
          peer_size: 10,
          audit_page: q.audit_page,
          audit_size: 12,
        }),
        apiGet("relations", {
          q: q.rel_query,
          page: q.rel_page,
          page_size: 12,
        }),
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
