(() => {
  function getBridge() {
    return window.AstrBotPluginView || window.AstrBotPluginPage || null;
  }

  const TAB_META = {
    overview: ["总览与内景", "CoT 显著关切张力、异稳态节律、物理空间与实时控制"],
    space: ["生活空间与小屋", "五大居家角落、茶水角多份储物、桌面物件、定时补给与日记梦境刻痕"],
    evaluations: ["双轨评估与 CoT", "分页查看评估摘要、多群分寸隔离与 CAS 并发审计"],
    relations: ["人物物证档案", "人.json 客观交互次数与关系阶段（支持检索与分页）"],
    timeline: ["时间线流水", "按月与事件类型分页检索生活时间线账本"],
    gm: ["GM 顾问与自检", "独立运维子智能体对话框、24h 系统遥测体检、Issue 提案箱与运行观察日志"],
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
    spaceSubTab: "room", // room | supply | journal | scars
    evalSubTab: "digests", // digests | peers | audits
    overview: null,
    home: null,
    space: null,
    evaluations: null,
    relations: null,
    gm: null,
    gmBusy: false,
    gmExportBrief: "",
    craftSlots: [],
    sandboxResult: null,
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
      gm_issue_status: "all",
      gm_obs_page: 1,
    },
  };

  function $(id) {
    return document.getElementById(id);
  }

  async function openLightbox(title, caption, filePath, fallbackSrc) {
    const lb = $("media-lightbox");
    const imgEl = $("lb-img");
    if (!lb || !imgEl) return;
    $("lb-title").textContent = title || "图片预览";
    $("lb-caption").textContent = caption || "";
    imgEl.src = fallbackSrc || "";
    lb.hidden = false;
    if (filePath) {
      try {
        const res = await apiGet("media", { path: filePath });
        if (res && res.data_url && !lb.hidden) {
          imgEl.src = res.data_url;
        }
      } catch (_err) {
        // Fallback already shown
      }
    }
  }

  function closeLightbox() {
    const lb = $("media-lightbox");
    if (lb) lb.hidden = true;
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

    const pres = ov.presence || {};
    const proto = pres.protocol || {};
    const protoTagCls = proto.status === "online" ? "cot" : (proto.status === "unknown" ? "" : "reject");
    const protoZh = {
      online: "NapCat 在线 (WS+QQ正常)",
      ws_disconnected: "NapCat WS 已断开",
      qq_offline: "QQ 账号离线/掉线",
      unknown: "未探测/未配置 NapCat",
    }[proto.status || "unknown"] || proto.status;
    const blkRowsHtml = (pres.history || [])
      .map((w) => {
        const lbl = w.kind === "hibernation" ? "整机休眠" : "协议端掉线";
        const cls = w.ended_at ? (w.acknowledged ? "" : "cot") : "reject";
        const ackBtn = w.ended_at && !w.acknowledged
          ? `<button class="btn small" data-pres-ack="${esc(w.window_id)}" type="button">消除盲区提示</button>`
          : "";
        return `
          <div class="switch-row">
            <div>
              <span class="tag ${cls}">${lbl}</span>
              <strong>${esc(w.started_str)} → ${esc(w.ended_str)}</strong>（持续 ${esc(w.duration_zh)}）
              <div class="stat-sub">${esc(w.sub_reason)} · 已强化提醒=${esc(w.turns_surfaced)}轮 ${w.note ? "· " + esc(w.note) : ""}</div>
            </div>
            ${ackBtn}
          </div>
        `;
      })
      .join("");

    const blacklist = ov.session_blacklist || [];
    const weather = ov.weather || {};
    const charts = ov.charts || {};
    const C = window.InnerHabitatCharts || {};
    const affectSeriesHtml = C.renderAffectSeriesSVG ? C.renderAffectSeriesSVG(charts.affect_series || []) : "";
    const dirDonutHtml = C.renderDirectionDonutSVG ? C.renderDirectionDonutSVG(charts.direction_counts_24h || {}) : "";
    const substMetersHtml = C.renderSubstanceMeters ? C.renderSubstanceMeters(phys.substance_load || {}) : "";
    const blRowsHtml = blacklist
      .map(
        (b) => `
          <div class="switch-row">
            <code>${esc(b)}</code>
            <button class="btn small" data-bl-del="${esc(b)}" type="button">移出黑名单</button>
          </div>
        `
      )
      .join("");

    const quietList = (ov.quiet_sessions || [])
      .map((q) => {
        const blBadge = q.blacklisted ? '<span class="tag reject">已拉黑屏蔽</span>' : "";
        const badge = q.admin_exempt
          ? '<span class="tag cot">管理员豁免</span>'
          : q.active
            ? `<span class="tag reject">静默中(${esc((q.matched_schemes || []).join(",") || "定时")})</span>`
            : '<span class="tag overt">可正常交流</span>';
        const blBtn = q.blacklisted
          ? `<button class="btn small" data-bl-del="${esc(q.umo)}" type="button">解除拉黑</button>`
          : `<button class="btn small" data-bl-add="${esc(q.umo)}" type="button">拉黑此会话</button>`;
        return `<div class="switch-row"><div><code>${esc(q.umo)}</code><div class="stat-sub">${esc(q.reason)}</div></div><div class="form-inline">${blBadge}${badge}${blBtn}</div></div>`;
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
              <div><strong>图片/表情包空间互动</strong><div class="stat-sub">私聊与群@发送食物图/摸头贴纸可真实入账</div></div>
              <button class="btn small ${sw.visual_interaction_enabled !== false ? "primary" : ""}" data-toggle="visual_interaction_enabled" data-next="${!(sw.visual_interaction_enabled !== false)}">${sw.visual_interaction_enabled !== false ? "已开启" : "已关闭"}</button>
            </div>
            <div class="switch-row">
              <div><strong>定时补给与茶水角</strong><div class="stat-sub">按时补充饮水与干粮，防止长期遗忘饿极</div></div>
              <button class="btn small ${sw.supply_scheduler_enabled !== false ? "primary" : ""}" data-toggle="supply_scheduler_enabled" data-next="${!(sw.supply_scheduler_enabled !== false)}">${sw.supply_scheduler_enabled !== false ? "已开启" : "已关闭"}</button>
            </div>
            <div class="switch-row">
              <div><strong>衣柜穿搭 × 生图联动</strong><div class="stat-sub">生图插件自动加载星澜换装底模、当前服饰与所在角落场景</div></div>
              <button class="btn small ${sw.wardrobe_image_sync !== false ? "primary" : ""}" data-toggle="wardrobe_image_sync" data-next="${!(sw.wardrobe_image_sync !== false)}">${sw.wardrobe_image_sync !== false ? "已开启" : "已关闭"}</button>
            </div>
            <div class="switch-row">
              <div><strong>掉线与休眠连续性监测</strong><div class="stat-sub">监测 NapCat 离线 & 整机休眠间隙，自动启用防幻觉盲区边界</div></div>
              <button class="btn small ${sw.presence_monitor_enabled !== false ? "primary" : ""}" data-toggle="presence_monitor_enabled" data-next="${!(sw.presence_monitor_enabled !== false)}">${sw.presence_monitor_enabled !== false ? "已开启" : "已关闭"}</button>
            </div>
            <div class="switch-row">
              <div><strong>断线拦截自主外发</strong><div class="stat-sub">NapCat 掉线时拦下发往 QQ 的消息并改为记入念头池</div></div>
              <button class="btn small ${sw.napcat_offline_block_outbound !== false ? "primary" : ""}" data-toggle="napcat_offline_block_outbound" data-next="${!(sw.napcat_offline_block_outbound !== false)}">${sw.napcat_offline_block_outbound !== false ? "已开启" : "已关闭"}</button>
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
              <input type="text" id="test-feed-name" value="热腾腾的白米饭" placeholder="物件名（如：一提矿泉水 / 贝壳风铃）" style="min-width:155px;" />
              <select id="test-feed-cat" title="品类">
                <option value="auto">智能识别</option>
                <option value="instant">即时餐食</option>
                <option value="pantry">茶水角囤货</option>
                <option value="ingredient">合成原料</option>
                <option value="keepsake">纪念摆件</option>
              </select>
              <input type="number" id="test-feed-servings" value="0" min="0" max="30" style="width:62px;" title="份数（0=按名称自动推断）" />
              <select id="test-feed-temp" title="温度">
                <option value="auto">温度自动</option>
                <option value="hot">热着 (hot)</option>
                <option value="warm">微温 (warm)</option>
                <option value="cold">冰凉 (cold)</option>
                <option value="none">常温 (none)</option>
              </select>
              <button class="btn small primary" id="btn-test-feed" type="button">投放到空间</button>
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

      <div class="grid-2">
        <div class="card">
          <h2><span>24h 情感轨迹与方向分布</span><span class="tag">${esc(weather.season_zh || "冬")}季 · ${esc(weather.temp_c ?? "—")}°C ${esc(weather.weather_label || "")}</span></h2>
          ${affectSeriesHtml}
          <div style="margin-top:12px;">${dirDonutHtml}</div>
        </div>
        <div class="card">
          <h2><span>体内活性物质代谢 (半衰期 PK/PD) & 气候双模</span><span class="tag">${weather.source === "open_meteo" ? "Open-Meteo 实况" : "纯函数模拟"}</span></h2>
          ${substMetersHtml}
          <div style="margin-top:12px;padding-top:10px;border-top:1px solid var(--border);">
            <div class="stat-sub" style="margin-bottom:6px;">当前气候：<strong>${esc(weather.city_label || "星海湾四季模拟")}</strong> · ${esc(weather.season_zh || "")}季 ${esc(weather.temp_c ?? "")}°C (${esc(weather.temp_band_zh || "")}) · ${esc(weather.lighting_label || "")}</div>
            <div class="form-inline">
              <select id="ov-w-mode">
                <option value="auto" ${weather.source === "open_meteo" ? "selected" : ""}>自动（填城市走Open-Meteo，留空纯模拟）</option>
                <option value="pure_sim">强制四季昼夜纯函数模拟</option>
              </select>
              <input type="text" id="ov-w-city" value="${weather.source === "open_meteo" ? esc(weather.city_label) : ""}" placeholder="城市名（留空=纯模拟，如 Beijing）" style="min-width:170px;" />
              <button class="btn small primary" id="btn-weather-save" type="button">应用气候设置</button>
            </div>
          </div>
        </div>
      </div>

      <div class="card">
        <h2>
          <span>掉线与休眠连续性监测 (防幻觉认知盲区围栏)</span>
          <div class="form-inline">
            <span class="tag ${protoTagCls}">${esc(protoZh)}</span>
            <span class="tag">本次已运行 ${esc(pres.uptime_zh || "—")}</span>
            <button class="btn small" id="btn-pres-probe" type="button">立即探测 NapCat</button>
            <button class="btn small" id="btn-pres-sim" type="button">模拟休眠 2h 测试</button>
            <button class="btn small" id="btn-pres-ack-all" type="button">全部标记已知晓</button>
          </div>
        </h2>
        <div class="stat-sub" style="margin-bottom:8px;">协议端详情：${esc(proto.detail || "等待周期探测")} ｜ 激活中苏醒强提醒=${esc((pres.active_resumes || []).length)} 条</div>
        <div class="scroll-pane">
          ${blkRowsHtml || '<div class="stat-sub">暂无掉线或整机休眠记录。当整机停摆超过 3 分钟重启或 NapCat 断开时会自动记录并启用认知盲区边界。</div>'}
        </div>
      </div>

      <div class="card">
        <h2>
          <span>会话黑名单 (彻底静默隔离：不注入、不评估、不外发)</span>
          <span class="tag">${blacklist.length} 项</span>
        </h2>
        <div class="form-inline" style="margin-bottom:10px;">
          <input type="text" id="bl-new-entry" placeholder="输入完整 UMO（如 napcat:GroupMessage:123456）或纯群号/QQ号" style="flex:1;min-width:260px;" />
          <button class="btn small primary" id="btn-bl-add" type="button">加入黑名单</button>
        </div>
        <div class="stat-sub" style="margin-bottom:8px;">支持格式：完整 UMO、<code>group:群号</code>、<code>user:QQ号</code> 或纯数字群号；命中后插件对该会话完全透明。</div>
        <div class="scroll-pane">
          ${blRowsHtml || '<div class="stat-sub">当前会话黑名单为空。可在上方输入或在下方活跃会话列表中一键拉黑。</div>'}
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
          category: $("test-feed-cat")?.value || "auto",
          servings: Number($("test-feed-servings")?.value || 0),
          temp: $("test-feed-temp")?.value || "auto",
        });
      });
    }

    const sleepSel = $("sleep-mode-select");
    if (sleepSel) {
      sleepSel.addEventListener("change", () => {
        runAction({ action: "set_sleep_mode", mode: sleepSel.value });
      });
    }
    $("btn-pres-probe")?.addEventListener("click", () => runAction({ action: "presence_probe" }));
    $("btn-pres-sim")?.addEventListener("click", () => runAction({ action: "presence_sim_sleep", minutes: 120 }));
    $("btn-pres-ack-all")?.addEventListener("click", () => runAction({ action: "presence_ack", window_id: "" }));
    panel.querySelectorAll("[data-pres-ack]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "presence_ack", window_id: b.getAttribute("data-pres-ack") }));
    });
    $("btn-bl-add")?.addEventListener("click", () =>
      runAction({ action: "blacklist_add", entry: ($("bl-new-entry")?.value || "").trim() })
    );
    panel.querySelectorAll("[data-bl-add]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "blacklist_add", entry: b.getAttribute("data-bl-add") }));
    });
    panel.querySelectorAll("[data-bl-del]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "blacklist_remove", entry: b.getAttribute("data-bl-del") }));
    });
    $("btn-weather-save")?.addEventListener("click", () =>
      runAction({
        action: "weather_set",
        weather_mode: $("ov-w-mode")?.value || "auto",
        weather_city: ($("ov-w-city")?.value || "").trim(),
      })
    );
  }

  function renderSpace() {
    const sp = state.space;
    const hm = state.home;
    const panel = $("tab-space");
    if (!sp || !hm || !panel) return;
    const pg = sp.pagination || {};
    const sub = state.spaceSubTab || "room";

    const h = hm.home || {};
    const wd = hm.wardrobe || {};
    const curOutfit = wd.current_outfit || {};
    const outfits = wd.outfits || [];
    const photos = wd.recent_photos || [];
    const phys = hm.physiology || {};
    const corners = hm.corners || [];
    const pantry = hm.pantry_items || [];
    const ingredients = hm.ingredient_items || [];
    const ingredientCatalog = hm.ingredient_catalog || [];
    const recipes = hm.recipes || [];
    const craftedGallery = hm.crafted_gallery || [];
    const gc = hm.game_corner || {};
    const gameStats = gc.stats || {};
    const gameSessions = gc.sessions || [];
    const rules = hm.supply_rules || [];
    const clutter = h.clutter_items || [];

    const TEMP_ZH = { hot: "热着", warm: "微温", cold: "冰凉", none: "常温" };

    let bodyHtml = "";
    if (sub === "room") {
      const cornerCards = corners
        .map((c) => {
          const placedHtml = (c.placed_items || [])
            .map(
              (it) => `
              <div class="provenance-chip">
                <strong>${esc(it.display_name)}</strong>
                <div>${esc(it.provenance || "")}</div>
              </div>`
            )
            .join("");
          return `
            <div class="corner-card ${c.is_current ? "current" : ""}">
              <div class="corner-head">
                <strong>${esc(c.name)}</strong>
                ${
                  c.is_current
                    ? '<span class="tag cot">当前所在</span>'
                    : `<button class="btn small" data-move-corner="${esc(c.id)}" type="button">走去这里</button>`
                }
              </div>
              <div class="stat-sub">${esc(c.desc)}</div>
              <div>${placedHtml || '<span class="stat-sub">（暂未摆放纪念摆件）</span>'}</div>
            </div>
          `;
        })
        .join("");

      const pantryHtml = pantry
        .map((it) => {
          const tot = Math.max(1, Number(it.servings_total || 1));
          const rem = Math.max(0, Number(it.servings_remaining ?? tot));
          const pct = Math.min(100, Math.round((rem / tot) * 100));
          const actType = it.is_liquid ? "drink" : "eat";
          const actLabel = it.is_liquid ? "喝一口 (-1份)" : "吃一份 (-1份)";
          return `
            <div class="bar-wrap" style="border-bottom:1px solid var(--border); padding-bottom:8px;">
              <div class="bar-head">
                <span><strong>${esc(it.display_name)}</strong> · ${esc(it.provenance)}</span>
                <span class="tag">${rem} / ${tot} 份</span>
              </div>
              <div class="bar-track"><div class="bar-fill" style="width:${pct}%"></div></div>
              <div class="form-inline" style="margin-top:6px;">
                <button class="btn small" data-portion-eid="${esc(it.event_id)}" data-portion-act="${actType}" type="button">${actLabel}</button>
                <button class="btn small" data-consume="${esc(it.event_id)}" data-act="discard" type="button">收走</button>
              </div>
            </div>
          `;
        })
        .join("");

      const deskItemsHtml = (sp.items || [])
        .map((it) => {
          const tot = Math.max(1, Number(it.servings_total || 1));
          const rem = Math.max(0, Number(it.servings_remaining ?? tot));
          const rawTemp = (it.physical_props || {}).temp || "none";
          const tempLabel = TEMP_ZH[rawTemp] || rawTemp;
          const actType = it.is_liquid ? "drink" : "eat";
          const actLabel = it.is_liquid ? (tot > 1 ? "喝一口 (-1份)" : "喝掉") : (tot > 1 ? "吃一份 (-1份)" : "吃掉");
          return `
            <div class="list-item">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
                <strong>${esc(it.display_name)}</strong>
                <div>
                  ${tot > 1 ? `<span class="tag cot">余 ${rem}/${tot} 份</span>` : ""}
                  <span class="tag">${esc(tempLabel)}</span>
                  <span class="tag">${esc(it.status)} · seen=${esc(it.seen_count)}</span>
                </div>
              </div>
              <div class="stat-sub">来自 ${esc(it.sender_name)} (${esc(it.sender_id)}) · ${esc(it.age)} · 可选：${esc((it.affordances || []).join(", "))}</div>
              <div style="margin-top:8px;" class="form-inline">
                <button class="btn small" data-portion-eid="${esc(it.event_id)}" data-portion-act="${actType}" type="button">${actLabel}</button>
                <button class="btn small" data-pantry-eid="${esc(it.event_id)}" type="button">存茶水角</button>
                <button class="btn small" data-place-eid="${esc(it.event_id)}" data-place-surf="windowsill" type="button">摆窗台</button>
                <button class="btn small" data-place-eid="${esc(it.event_id)}" data-place-surf="shelf" type="button">摆书架</button>
                <button class="btn small" data-consume="${esc(it.event_id)}" data-act="discard" type="button">清理</button>
              </div>
            </div>
          `;
        })
        .join("");

      const thoughtsHtml = (sp.thoughts || [])
        .map((t) => `<div class="list-item"><strong>${esc(t.content)}</strong><div class="stat-sub">${esc(t.urge_reason)} · ${esc(t.age)} · ${esc(t.thought_id)}</div></div>`)
        .join("");
      const skillTags = (sp.skills || []).map((s) => `<span class="tag">${esc(s)}</span>`).join("") || '<span class="stat-sub">暂未在 skills/ 自写技能</span>';

      bodyHtml = `
        <div class="home-atmosphere-banner">
          <div>
            <h2 style="margin:0 0 4px 0;">星澜此刻在家 · ${esc(h.weather || "微风晴朗")} · ${esc(h.lighting || "柔和日光")}</h2>
            <div class="stat-sub">当前正在：<strong>${esc(h.activity || "发呆")}</strong> ｜ 穿搭：<strong>${esc(curOutfit.name || "星海常服")}</strong> ｜ 整洁度：<strong>${esc(h.tidiness || "整洁清爽")}</strong>${clutter.length ? `（待收：${esc(clutter.join("、"))}）` : ""}</div>
            <div class="stat-sub" style="margin-top:4px;">饱腹=${Math.round((phys.stomach_load || 0) * 100)}% ｜ 水分=${Math.round((phys.hydration || 0) * 100)}%</div>
          </div>
          <div class="form-inline">
            <button class="btn small" id="btn-home-tidy" type="button">顺手收拾屋子</button>
            <button class="btn small primary" id="btn-supply-tick" type="button">执行补给巡检</button>
          </div>
        </div>

        <div class="card">
          <h2><span>五大居家角落与纪念品溯源</span><span class="tag">点击可切换当前位置</span></h2>
          <div class="home-corners-grid">${cornerCards}</div>
        </div>

        <div class="grid-2">
          <div class="card">
            <h2><span>桌面待处置物件 (手边)</span><span class="tag">${esc((pg.items || {}).total ?? (sp.items || []).length)} 件</span></h2>
            <div class="scroll-pane-lg">
              ${deskItemsHtml || '<div class="stat-sub">当前桌面上很干净，没有待处置的新物件。</div>'}
            </div>
            ${pagerHtml("items", pg.items, "件物件")}
          </div>

          <div class="card">
            <h2><span>茶水角小冰箱长期储备 (Pantry)</span><span class="tag">${pantry.length} 种</span></h2>
            <div class="scroll-pane">
              ${pantryHtml || '<div class="stat-sub">小冰箱里空空的，可在下方或 QQ 用「%囤 6 矿泉水」补充，或到「定时补给排班」导入预设。</div>'}
            </div>
            <div class="form-inline" style="margin-top:10px;">
              <input type="text" id="pantry-add-name" value="一提矿泉水" placeholder="物品名" />
              <input type="number" id="pantry-add-servings" value="6" min="1" max="30" style="width:72px;" />
              <button class="btn small primary" id="btn-pantry-add" type="button">直接囤进茶水角</button>
            </div>
          </div>
        </div>

        <div class="card">
          <h2><span>隐性念头池 & 自写技能</span><span class="tag">${(sp.thoughts || []).length} 条</span></h2>
          <div style="margin-bottom:10px;">自写技能：${skillTags}</div>
          <div class="scroll-pane">
            ${thoughtsHtml || '<div class="stat-sub">念头池当前为空。</div>'}
          </div>
        </div>
      `;
    } else if (sub === "supply") {
      const rulesHtml = rules
        .map((r) => `
          <div class="switch-row">
            <div>
              <strong>${esc(r.title)}</strong>
              <span class="tag">${esc(r.trigger_type)}=${esc(r.trigger_value)}</span>
              <div class="stat-sub">${esc(r.display_name)} × ${esc(r.servings)}份 → ${esc(r.location)} (上限 ${esc(r.max_stock)}份) · 上次:${esc(r.last_fired_date || "未触发")}</div>
            </div>
            <div class="form-inline">
              <button class="btn small ${r.enabled ? "primary" : ""}" data-sup-toggle="${esc(r.rule_id)}" type="button">${r.enabled ? "启用中" : "已暂停"}</button>
              <button class="btn small" data-sup-run="${esc(r.rule_id)}" type="button">立即补一份</button>
              <button class="btn small" data-sup-del="${esc(r.rule_id)}" type="button">删除</button>
            </div>
          </div>
        `)
        .join("");

      bodyHtml = `
        <div class="card">
          <h2>
            <span>定时补给与缺水缺食兜底排班</span>
            <div class="form-inline">
              <button class="btn small" id="btn-supply-tick" type="button">立即巡检一次</button>
              <button class="btn small primary" id="btn-supply-preset" type="button">一键导入推荐预设</button>
            </div>
          </h2>
          <div class="scroll-pane-lg">
            ${rulesHtml || '<div class="stat-sub">暂无补给规则。点击右上角「一键导入推荐预设」或下方表单新增。</div>'}
          </div>
          <div class="form-inline" style="margin-top:12px;">
            <input type="text" id="sup-title" value="晚间补水茶" placeholder="规则名" />
            <select id="sup-type">
              <option value="daily_time">每日定时 (HH:MM)</option>
              <option value="interval_hours">隔 N 小时</option>
              <option value="low_vital_fallback">低水分/饱腹兜底</option>
            </select>
            <input type="text" id="sup-val" value="20:00" placeholder="08:00 或 12 或 hydration<=0.22" style="width:155px;" />
            <input type="text" id="sup-item" value="一壶温乌龙茶" placeholder="投放物品名" />
            <input type="number" id="sup-servings" value="4" min="1" max="30" style="width:68px;" title="份数" />
            <select id="sup-loc">
              <option value="pantry">存入茶水角 (长期饮水/零食)</option>
              <option value="ingredient_box">放入原料箱 (供工坊合成)</option>
              <option value="desk">放桌面 (即时餐食)</option>
            </select>
            <button class="btn small primary" id="btn-sup-add" type="button">新增规则</button>
          </div>
          <div class="stat-sub" style="margin-top:6px;">提示：选「放入原料箱」时可定时补进「一罐红茶」「鲜牛奶」「低筋面粉」「漂流贝壳」等合成原料。</div>
        </div>
      `;
    } else if (sub === "wardrobe") {
      const outfitCards = outfits
        .map((o) => {
          const isCur = o.outfit_id === wd.current_outfit_id;
          return `
            <div class="corner-card ${isCur ? "current" : ""}">
              <div class="corner-head">
                <strong>${esc(o.name)}</strong>
                ${
                  isCur
                    ? '<span class="tag cot">正在穿着</span>'
                    : `<button class="btn small primary" data-wd-wear="${esc(o.outfit_id)}" type="button">换上这件</button>`
                }
              </div>
              <div class="stat-sub">${esc(o.description_zh || "")}</div>
              <div class="provenance-chip" style="font-size:11px;">Preset: ${esc(o.image_gen_preset || "自拍")} · ${esc(o.provenance || "")}</div>
              ${
                o.outfit_id !== "default_star_sea"
                  ? `<div><button class="btn small" data-wd-del="${esc(o.outfit_id)}" type="button">移出衣柜</button></div>`
                  : ""
              }
            </div>
          `;
        })
        .join("");

      const photoCards = photos
        .map(
          (ph, idx) => `
          <div class="corner-card">
            ${
              ph.thumb_data_url
                ? `<div class="media-thumb-box" data-zoom-src="${ph.thumb_data_url}" data-zoom-path="${esc(ph.path || "")}" data-zoom-title="${esc(ph.outfit_name || "居家留影")}" data-zoom-cap="${esc((ph.weather || "") + " · " + (ph.prompt_summary || ""))}"><img src="${ph.thumb_data_url}" alt="${esc(ph.outfit_name)}" /></div>`
                : `<div class="provenance-chip">本地文件: ${esc(ph.path || "")}</div>`
            }
            <div class="corner-head">
              <div><strong>${esc(ph.outfit_name || "")}</strong> · <span class="tag">${esc(ph.corner || "")}</span></div>
              <button class="btn small" data-ph-del="${esc(ph.path || String(idx))}" type="button">移出</button>
            </div>
            <div class="stat-sub">${esc(ph.weather || "")} · ${esc(ph.prompt_summary || "")}</div>
          </div>
        `
        )
        .join("");

      bodyHtml = `
        <div class="home-atmosphere-banner">
          <div>
            <h2 style="margin:0 0 4px 0;">衣柜与生图插件联动 · 当前穿搭：${esc(curOutfit.name || "星海常服")}</h2>
            <div class="stat-sub">生图插件状态：<strong>${hm.image_plugin_ready ? "astrbot_plugin_image_generation 已就绪" : "未检测到生图插件"}</strong> ｜ 随生物钟自动换睡衣/常服：<strong>${wd.auto_switch_by_rhythm !== false ? "开启" : "关闭"}</strong></div>
          </div>
          <div class="form-inline">
            <button class="btn small" id="btn-wd-auto" type="button">切换随节律换装</button>
            <button class="btn small" id="btn-wd-sync" type="button">同步底模与穿搭到生图插件</button>
          </div>
        </div>

        <div class="card">
          <h2><span>衣柜穿搭陈列 (${outfits.length} 套)</span><span class="tag">换装后原生 generate_image 也将自动同步服装与屋景</span></h2>
          <div class="home-corners-grid">${outfitCards}</div>
          <div class="form-inline" style="margin-top:12px;">
            <input type="text" id="wd-new-name" placeholder="新穿搭中文名（如：海蓝围裙）" />
            <input type="text" id="wd-new-prompt" placeholder="英文服饰描述 (如: cute pastel blue baking apron over white blouse)" style="min-width:280px;" />
            <select id="wd-new-preset">
              <option value="自拍">自拍</option>
              <option value="立绘">立绘</option>
              <option value="户外随手拍">户外随手拍</option>
            </select>
            <input type="text" id="wd-new-ref" placeholder="可选参考图URL/路径" />
            <button class="btn small primary" id="btn-wd-add" type="button">存入衣柜</button>
          </div>
        </div>

        <div class="card">
          <h2><span>居家留影相册 (${photos.length} 张)</span><span class="tag">点击任意图片可弹出查看完整高清原图</span></h2>
          <div class="form-inline" style="margin-bottom:10px;">
            <input type="text" id="wd-photo-extra" placeholder="可选补充神情或动作（例如：端着热茶微笑看镜头）" style="flex:1;min-width:260px;" />
            <button class="btn small primary" id="btn-wd-photo" type="button">拍一张此刻居家留影</button>
          </div>
          <div class="home-corners-grid">
            ${photoCards || '<div class="stat-sub">暂无居家留影，点击上方「拍一张此刻居家留影」或让星澜在对话中自拍一张。</div>'}
          </div>
        </div>
      `;
    } else if (sub === "journal") {
      const diariesHtml = (sp.diaries || [])
        .map((d) => `<div class="list-item"><strong>${esc(d.name)}</strong><pre class="pre-box" style="margin-top:6px;">${esc(d.content)}</pre></div>`)
        .join("");
      const dreamsHtml = (sp.dreams || [])
        .map((d) => `<div class="list-item"><strong>${esc(d.name)}</strong><pre class="pre-box" style="margin-top:6px;">${esc(d.content)}</pre></div>`)
        .join("");
      bodyHtml = `
        <div class="grid-2">
          <div class="card">
            <h2><span>生活日记 (生活/日记/)</span><span class="tag">第 ${esc((pg.diaries || {}).page || 1)} / ${esc((pg.diaries || {}).pages || 1)} 页</span></h2>
            <div class="scroll-pane-lg">${diariesHtml || '<div class="stat-sub">尚未写下自主日记。</div>'}</div>
            ${pagerHtml("diaries", pg.diaries, "篇日记")}
          </div>
          <div class="card">
            <h2><span>夜间做梦与重评记录 (生活/做梦/)</span><span class="tag">第 ${esc((pg.dreams || {}).page || 1)} / ${esc((pg.dreams || {}).pages || 1)} 页</span></h2>
            <div class="scroll-pane-lg">${dreamsHtml || '<div class="stat-sub">暂无做梦整理记录。</div>'}</div>
            ${pagerHtml("dreams", pg.dreams, "篇梦境")}
          </div>
        </div>
      `;
    } else if (sub === "craft") {
      const ingHtml = ingredients
        .map((it) => {
          const tags = (it.tags || []).map((t) => `<span class="tag">${esc(t)}</span>`).join("");
          return `
            <div class="switch-row">
              <div>
                <strong>${esc(it.display_name)}</strong> ${tags}
                <div class="stat-sub">${esc(it.provenance)} · 余 <strong>${esc(it.servings_remaining)}/${esc(it.servings_total)} 份</strong></div>
              </div>
              <button class="btn small" data-consume="${esc(it.event_id)}" data-act="discard" type="button">清理</button>
            </div>
          `;
        })
        .join("");

      const recHtml = recipes
        .map((r) => {
          const reqTxt = Object.entries(r.required_tags || {}).map(([k, v]) => `${k}×${v}`).join(" + ");
          return `
            <div class="corner-card ${r.craftable ? "current" : ""}">
              <div class="corner-head">
                <strong>${esc(r.name)}</strong>
                <span class="tag ${r.craftable ? "cot" : ""}">${r.craftable ? "材料齐备" : "缺材料"}</span>
              </div>
              <div class="stat-sub">${esc(r.description_zh)}</div>
              <div class="provenance-chip">原料：${esc(reqTxt)} → ${esc(r.output_item_name)} (×${esc(r.output_servings)} → ${esc(r.output_location)})</div>
              <div class="form-inline">
                <button class="btn small primary" data-craft-run="${esc(r.recipe_id)}" data-craft-render="false" type="button">立刻合成</button>
                <button class="btn small" data-craft-run="${esc(r.recipe_id)}" data-craft-render="true" type="button">合成并渲染图</button>
                ${r.is_custom ? `<button class="btn small" data-rec-del="${esc(r.recipe_id)}" type="button">删除</button>` : ""}
              </div>
            </div>
          `;
        })
        .join("");

      const craftGalleryHtml = craftedGallery
        .map(
          (g) => `
          <div class="corner-card">
            ${
              g.craft_thumb_data_url
                ? `<div class="media-thumb-box" data-zoom-src="${g.craft_thumb_data_url}" data-zoom-path="${esc((g.physical_props || {}).craft_image_path || "")}" data-zoom-title="${esc(g.display_name)}" data-zoom-cap="${esc(g.provenance || "")}"><img src="${g.craft_thumb_data_url}" alt="${esc(g.display_name)}" /></div>`
                : `<div class="provenance-chip">暂未渲染实物效果图</div>`
            }
            <div><strong>${esc(g.display_name)}</strong> · <span class="tag">${esc(g.location)}</span></div>
            <div class="stat-sub">${esc(g.provenance || "")}</div>
            ${
              !g.craft_thumb_data_url
                ? `<button class="btn small" data-craft-render-eid="${esc(g.event_id)}" data-craft-render-name="${esc(g.display_name)}" type="button">渲染成品效果图</button>`
                : ""
            }
          </div>
        `
        )
        .join("");

      const catPillsHtml = ingredientCatalog
        .map(
          (c) =>
            `<button class="quick-pill" data-ing-quick="${esc(c.quick_item)}" title="${esc(c.examples)}" type="button">+ ${esc(c.quick_item)} (${esc(c.tag)})</button>`
        )
        .join("");
      const catRowsHtml = ingredientCatalog
        .map(
          (c) => `
          <tr>
            <td><span class="tag">${esc(c.tag)}</span></td>
            <td><strong>${esc(c.zh)}</strong></td>
            <td>${esc(c.examples)}</td>
            <td><button class="btn small" data-ing-quick="${esc(c.quick_item)}" type="button">填入投放</button></td>
          </tr>
        `
        )
        .join("");

      const itemCatalog = hm.item_catalog || [];
      const slotChipsHtml = ingredients
        .map((it) => {
          const cnt = state.craftSlots.filter((x) => x === it.event_id).length;
          return `<button class="slot-chip ${cnt > 0 ? "selected" : ""}" data-slot-toggle="${esc(it.event_id)}" type="button">${esc(it.display_name)}${cnt > 0 ? ` <strong>×${cnt}</strong>` : ""}</button>`;
        })
        .join("");
      const catDictHtml = itemCatalog
        .slice(0, 18)
        .map((ic) => {
          const pe = ic.phys_effects || {};
          const badges = [
            pe.caffeine ? `咖啡因 ${pe.caffeine}mg` : "",
            pe.theanine ? `茶氨酸 ${pe.theanine}mg` : "",
            pe.alcohol ? `酒精 ${pe.alcohol}ml` : "",
            pe.sugar ? `糖 ${pe.sugar}g` : "",
            pe.spice ? `辣度 ${pe.spice}` : "",
            ic.inedible ? "不可食用" : "",
          ]
            .filter(Boolean)
            .map((b) => `<span class="tag">${esc(b)}</span>`)
            .join("");
          return `
            <div class="catalog-card">
              <div style="display:flex;justify-content:space-between;gap:4px;"><strong>${esc((ic.display_aliases || [])[0] || ic.item_key)}</strong><span class="tag">${esc(ic.source)}</span></div>
              <div style="margin:4px 0;">${badges || '<span class="tag">常规温润</span>'}</div>
              <div class="stat-sub">${esc(ic.gm_reasoning || "")}</div>
            </div>
          `;
        })
        .join("");

      bodyHtml = `
        <div class="card" style="margin-bottom:14px;">
          <h2>
            <span>沙盒 2~4 槽位自由混搭台 (仿星露谷/饥荒 · 物理属性继承)</span>
            <div class="form-inline">
              <span class="tag">已选 ${state.craftSlots.length} / 4 槽</span>
              <button class="btn small" id="btn-slot-clear" type="button">清空槽位</button>
              <button class="btn small primary" id="btn-slot-craft" type="button" ${state.craftSlots.length < 2 ? "disabled" : ""}>投入槽位合成</button>
            </div>
          </h2>
          <div class="stat-sub">点击下方材料投入槽位（可重复点同一材料投入多份，非食材料混进食材会触发趣味实验翻车产物）：</div>
          <div class="slot-picker-grid">${slotChipsHtml || '<span class="stat-sub">原料箱暂无材料</span>'}</div>
        </div>

        <div class="grid-2">
          <div class="card">
            <h2><span>原料储物箱 (Ingredients)</span><span class="tag">${ingredients.length} 种</span></h2>
            <div class="scroll-pane">
              ${ingHtml || '<div class="stat-sub">原料箱空空的，可用 QQ「%囤原料 5 茶叶」或下方快捷投入材料。</div>'}
            </div>
            <div class="form-inline" style="margin-top:10px;">
              <input type="text" id="ing-add-name" value="一罐红茶" placeholder="原料名（见右侧对照表）" />
              <input type="number" id="ing-add-servings" value="4" min="1" max="30" style="width:68px;" />
              <button class="btn small primary" id="btn-ing-add" type="button">放入原料箱</button>
            </div>
            <div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:8px;">${catPillsHtml}</div>
          </div>

          <div class="card">
            <h2><span>最近手作/合成成品与效果图 (${craftedGallery.length})</span><button class="btn small" id="btn-craft-auto" type="button">自由标签试合成 (auto)</button></h2>
            <div class="home-corners-grid">
              ${craftGalleryHtml || '<div class="stat-sub">尚未亲手合成成品，配齐原料即可制作并渲染效果图分享。</div>'}
            </div>
          </div>
        </div>

        <div class="card">
          <h2><span>可选原料清单与语义标签对照表 (${ingredientCatalog.length} 类)</span><span class="tag">输入对应中文名称即自动识别标签</span></h2>
          <div class="table-scroll" style="max-height:240px;">
            <table>
              <thead>
                <tr><th>标签 Tag</th><th>分类</th><th>可识别物品名称示例（支持任意包含关键词的名字）</th><th>快捷操作</th></tr>
              </thead>
              <tbody>${catRowsHtml}</tbody>
            </table>
          </div>
        </div>

        <div class="card">
          <h2><span>合成工坊配方图鉴 (${recipes.length} 个)</span><span class="tag">支持具名配方与自由标签混搭</span></h2>
          <div class="home-corners-grid">${recHtml}</div>
          <div class="form-inline" style="margin-top:12px;">
            <input type="text" id="rec-name" placeholder="配方名称（如：草莓奶昔）" />
            <input type="text" id="rec-tags" placeholder="所需标签（如：fruit:1, dairy:1）" />
            <select id="rec-kind">
              <option value="food">食物 (food)</option>
              <option value="drink">饮品 (drink)</option>
              <option value="decor">空间摆件 (decor)</option>
              <option value="outfit">衣柜服装 (outfit)</option>
            </select>
            <input type="text" id="rec-out" placeholder="成品名称" />
            <input type="number" id="rec-serv" value="2" min="1" max="20" style="width:64px;" />
            <button class="btn small primary" id="btn-rec-add" type="button">新增配方</button>
          </div>
        </div>

        <div class="card">
          <h2><span>GM 现实世界物性字典容器 (共 ${itemCatalog.length} 条 · 已知0消耗，新物由GM推定)</span><span class="tag">禁毒品/槟榔/香烟 · 允酒品微醺</span></h2>
          <div class="catalog-grid">${catDictHtml}</div>
        </div>
      `;
    } else if (sub === "game") {
      const sessCards = gameSessions
        .map(
          (gs) => `
          <div class="corner-card ${gs.status === "playing" ? "current" : ""}">
            <div class="corner-head">
              <strong>${esc(gs.game_type)} · ${esc(gs.opponent_name)}</strong>
              <span class="tag ${gs.status === "playing" ? "cot" : ""}">${esc(gs.status)}</span>
            </div>
            ${
              gs.board_thumb_data_url
                ? `<div class="media-thumb-box" data-zoom-src="${gs.board_thumb_data_url}" data-zoom-path="${esc(gs.last_image_path || "")}" data-zoom-title="${esc(gs.game_type + " · " + gs.opponent_name)}" data-zoom-cap="${esc((gs.state || {}).last_note || "")}"><img src="${gs.board_thumb_data_url}" alt="${esc(gs.game_type)}" /></div>`
                : `<div class="provenance-chip">暂无渲染图片</div>`
            }
            <div class="stat-sub">${esc((gs.state || {}).last_note || "")} · ${esc(gs.age || "")}</div>
            <div class="form-inline">
              <button class="btn small" data-game-reset-umo="${esc(gs.umo)}" data-game-reset-type="${esc(gs.game_type)}" type="button">重开此局</button>
              <button class="btn small" data-game-del="${esc(gs.session_key)}" type="button">清理记录</button>
            </div>
          </div>
        `
        )
        .join("");

      const gmCfg = gc.game_model || {};
      const gmProvs = gmCfg.available_providers || [];
      const gmOptsHtml = [
        `<option value="">自动优选轻量小模型 (${esc(gmCfg.active_provider_id || "未检测到")})</option>`,
        ...gmProvs.map(
          (pid) =>
            `<option value="${esc(pid)}" ${pid === gmCfg.configured_provider_id ? "selected" : ""}>${esc(pid)}</option>`
        ),
      ].join("");
      const defDiff = gc.default_gomoku_difficulty || "hard";

      bodyHtml = `
        <div class="home-atmosphere-banner">
          <div>
            <h2 style="margin:0 0 4px 0;">互动游戏角 (五子棋3模式 / 黑白棋2模式 / 21点3模式)</h2>
            <div class="stat-sub">累计对局=${esc(gameStats.played || 0)} ｜ 星澜胜=${esc(gameStats.bot_wins || 0)} ｜ 挑战者胜=${esc(gameStats.player_wins || 0)} ｜ 平局=${esc(gameStats.draws || 0)}</div>
          </div>
          <div class="form-inline">
            <select id="gm-type">
              <option value="gomoku">五子棋 (15×15)</option>
              <option value="reversi">黑白棋 (8×8)</option>
              <option value="blackjack">21点牌桌</option>
            </select>
            <select id="gm-mode-diff" title="对战模式与难度">
              <option value="vs_xinglan:hard">和星澜对战</option>
              <option value="vs_bot:normal">和脚本对战 · 普通档</option>
              <option value="vs_bot:hard" ${defDiff === "hard" ? "selected" : ""}>和脚本对战 · 进阶档</option>
              <option value="vs_bot:master" ${defDiff === "master" ? "selected" : ""}>和脚本对战 · 大师档</option>
              <option value="pvp:hard">和群友对战 · PVP擂台</option>
            </select>
            <input type="text" id="gm-move" placeholder="坐标/操作 (H8 / D3 / 摆擂 / 应战 / 上桌 / 发牌 / 要牌 / 停牌)" style="min-width:210px;" />
            <button class="btn small primary" id="btn-gm-play" type="button">开局 / 落子</button>
            <button class="btn small" id="btn-gm-hint" type="button">提示一步</button>
            <button class="btn small" id="btn-gm-reset" type="button">重开</button>
          </div>
        </div>

        <div class="card">
          <h2>
            <span>游戏专用轻量模型设置（独立于辅助评估模型）</span>
            <span class="tag ${gmCfg.use_light_model !== false ? "cot" : ""}">${gmCfg.use_light_model !== false ? `已启用轻量路由: ${esc(gmCfg.active_provider_id || "自动")}` : "使用主聊天模型"}</span>
          </h2>
          <div class="form-inline">
            <label style="display:flex;align-items:center;gap:6px;font-size:13px;">
              <input type="checkbox" id="gm-light-chk" ${gmCfg.use_light_model !== false ? "checked" : ""} />
              玩游戏回合优先使用轻量小模型降低开销
            </label>
            <select id="gm-provider-sel" style="min-width:260px;">${gmOptsHtml}</select>
            <select id="gm-def-diff" title="五子棋默认难度">
              <option value="normal" ${defDiff === "normal" ? "selected" : ""}>五子棋默认: 普通档</option>
              <option value="hard" ${defDiff === "hard" ? "selected" : ""}>五子棋默认: 进阶档</option>
              <option value="master" ${defDiff === "master" ? "selected" : ""}>五子棋默认: 大师档</option>
            </select>
            <button class="btn small primary" id="btn-gm-model-save" type="button">保存独立游戏模型</button>
          </div>
          <div class="stat-sub" style="margin-top:6px;">当前解析来源：${esc(gmCfg.source || "unknown")}${gmCfg.warning ? " · " + esc(gmCfg.warning) : ""}。修改此处仅作用于游戏对话回合，绝不改动主聊或 M1 评估模型。</div>
        </div>

        <div class="card">
          <h2><span>实时对局观战与控制台试玩 (${gameSessions.length} 桌)</span><span class="tag">支持 QQ 快捷指令「%五子棋」「%黑白棋」「%21点」「%游戏规则」</span></h2>
          <div class="home-corners-grid">
            ${sessCards || '<div class="stat-sub">目前还没开桌呢，选一款游戏点击「开局 / 落子」或者在群里发「%五子棋」试试看吧~</div>'}
          </div>
        </div>

        <div class="card">
          <h2><span>游戏角明文规则存档 (生活/游戏角规则.md)</span><span class="tag">群友与星澜可随时查询</span></h2>
          <div class="scroll-pane">
            <pre class="pre-box">${esc(gc.rules_md || "")}</pre>
          </div>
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
          <button class="sub-tab-btn ${sub === "room" ? "active" : ""}" data-space-sub="room" type="button">小屋与桌面 (${esc((pg.items || {}).total ?? (sp.items || []).length)}+${pantry.length})</button>
          <button class="sub-tab-btn ${sub === "wardrobe" ? "active" : ""}" data-space-sub="wardrobe" type="button">衣柜与影像 (${outfits.length})</button>
          <button class="sub-tab-btn ${sub === "craft" ? "active" : ""}" data-space-sub="craft" type="button">原料与合成工坊 (${ingredients.length}/${recipes.length})</button>
          <button class="sub-tab-btn ${sub === "game" ? "active" : ""}" data-space-sub="game" type="button">游戏角与规则 (${gameSessions.length})</button>
          <button class="sub-tab-btn ${sub === "supply" ? "active" : ""}" data-space-sub="supply" type="button">定时补给排班 (${rules.length})</button>
          <button class="sub-tab-btn ${sub === "journal" ? "active" : ""}" data-space-sub="journal" type="button">日记与梦境 (${esc((pg.diaries || {}).total ?? 0)}+${esc((pg.dreams || {}).total ?? 0)})</button>
          <button class="sub-tab-btn ${sub === "scars" ? "active" : ""}" data-space-sub="scars" type="button">带源刻痕 (${esc((pg.scars || {}).total ?? 0)})</button>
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
    panel.querySelectorAll("[data-move-corner]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "move_corner", corner: b.getAttribute("data-move-corner") }));
    });
    panel.querySelectorAll("[data-portion-eid]").forEach((b) => {
      b.addEventListener("click", () =>
        runAction({
          action: "consume_portion",
          event_id: b.getAttribute("data-portion-eid"),
          consume_action: b.getAttribute("data-portion-act") || "drink",
          portions: 1,
        })
      );
    });
    panel.querySelectorAll("[data-pantry-eid]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "store_pantry", event_id: b.getAttribute("data-pantry-eid") }));
    });
    panel.querySelectorAll("[data-place-eid]").forEach((b) => {
      b.addEventListener("click", () =>
        runAction({
          action: "place_item",
          event_id: b.getAttribute("data-place-eid"),
          surface: b.getAttribute("data-place-surf") || "shelf",
        })
      );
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
    panel.querySelectorAll("[data-sup-toggle]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "supply_toggle", rule_id: b.getAttribute("data-sup-toggle") }));
    });
    panel.querySelectorAll("[data-sup-run]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "supply_run", rule_id: b.getAttribute("data-sup-run") }));
    });
    panel.querySelectorAll("[data-sup-del]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "supply_delete", rule_id: b.getAttribute("data-sup-del") }));
    });

    $("btn-home-tidy")?.addEventListener("click", () => runAction({ action: "tidy_home" }));
    $("btn-supply-tick")?.addEventListener("click", () => runAction({ action: "supply_run" }));
    $("btn-supply-preset")?.addEventListener("click", () => runAction({ action: "supply_preset" }));
    panel.querySelectorAll("[data-wd-wear]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "wardrobe_change", outfit_id: b.getAttribute("data-wd-wear") }));
    });
    panel.querySelectorAll("[data-wd-del]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "wardrobe_delete", outfit_id: b.getAttribute("data-wd-del") }));
    });
    $("btn-wd-auto")?.addEventListener("click", () => runAction({ action: "wardrobe_auto_toggle" }));
    $("btn-wd-sync")?.addEventListener("click", () => runAction({ action: "wardrobe_sync" }));
    $("btn-wd-add")?.addEventListener("click", () =>
      runAction({
        action: "wardrobe_add",
        name: ($("wd-new-name")?.value || "").trim(),
        outfit_prompt: ($("wd-new-prompt")?.value || "").trim(),
        image_gen_preset: $("wd-new-preset")?.value || "自拍",
        reference_images: ($("wd-new-ref")?.value || "").trim(),
      })
    );
    $("btn-wd-photo")?.addEventListener("click", () =>
      runAction({
        action: "wardrobe_photo",
        extra_prompt: ($("wd-photo-extra")?.value || "").trim(),
      })
    );
    panel.querySelectorAll("[data-ph-del]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "wardrobe_photo_delete", path: b.getAttribute("data-ph-del") }));
    });
    panel.querySelectorAll("[data-zoom-src]").forEach((box) => {
      box.addEventListener("click", () =>
        openLightbox(
          box.getAttribute("data-zoom-title"),
          box.getAttribute("data-zoom-cap"),
          box.getAttribute("data-zoom-path"),
          box.getAttribute("data-zoom-src")
        )
      );
    });
    panel.querySelectorAll("[data-ing-quick]").forEach((b) => {
      b.addEventListener("click", () => {
        const inp = $("ing-add-name");
        if (inp) {
          inp.value = b.getAttribute("data-ing-quick") || "";
          inp.focus();
        }
      });
    });
    $("sup-type")?.addEventListener("change", (ev) => {
      const val = ev.target.value;
      const inp = $("sup-val");
      if (!inp) return;
      if (val === "daily_time") {
        inp.value = "20:00";
        inp.placeholder = "如 08:30 或 20:00";
      } else if (val === "interval_hours") {
        inp.value = "12";
        inp.placeholder = "间隔小时数，如 12";
      } else {
        inp.value = "hydration<=0.25";
        inp.placeholder = "如 hydration<=0.25 或 stomach<=0.20";
      }
    });
    $("btn-ing-add")?.addEventListener("click", () =>
      runAction({
        action: "send_test_feed",
        item_name: ($("ing-add-name")?.value || "茶叶").trim(),
        category: "ingredient",
        servings: Number($("ing-add-servings")?.value || 4),
        temp: "none",
      })
    );
    panel.querySelectorAll("[data-slot-toggle]").forEach((b) => {
      b.addEventListener("click", () => {
        const eid = b.getAttribute("data-slot-toggle");
        if (!eid) return;
        if (state.craftSlots.length >= 4) {
          state.craftSlots.shift();
        }
        state.craftSlots.push(eid);
        renderSpace();
      });
    });
    $("btn-slot-clear")?.addEventListener("click", () => {
      state.craftSlots = [];
      renderSpace();
    });
    $("btn-slot-craft")?.addEventListener("click", async () => {
      if (state.craftSlots.length < 2) return;
      const slots = [...state.craftSlots];
      state.craftSlots = [];
      await runAction({ action: "craft_slots", slot_event_ids: slots });
    });

    $("btn-craft-auto")?.addEventListener("click", () =>
      runAction({ action: "craft_execute", recipe_id: "auto", render_image: false })
    );
    panel.querySelectorAll("[data-craft-run]").forEach((b) => {
      b.addEventListener("click", () =>
        runAction({
          action: "craft_execute",
          recipe_id: b.getAttribute("data-craft-run"),
          render_image: b.getAttribute("data-craft-render") === "true",
        })
      );
    });
    panel.querySelectorAll("[data-craft-render-eid]").forEach((b) => {
      b.addEventListener("click", () =>
        runAction({
          action: "craft_render_item",
          event_id: b.getAttribute("data-craft-render-eid"),
          item_name: b.getAttribute("data-craft-render-name") || "手作品",
        })
      );
    });
    panel.querySelectorAll("[data-rec-del]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "craft_recipe_delete", recipe_id: b.getAttribute("data-rec-del") }));
    });
    $("btn-rec-add")?.addEventListener("click", () =>
      runAction({
        action: "craft_recipe_add",
        name: ($("rec-name")?.value || "").trim(),
        required_tags: ($("rec-tags")?.value || "").trim(),
        craft_kind: $("rec-kind")?.value || "food",
        output_item_name: ($("rec-out")?.value || "").trim(),
        output_servings: Number($("rec-serv")?.value || 2),
      })
    );
    const _syncGameModeOpts = () => {
      const gtSel = $("gm-type");
      const mdSel = $("gm-mode-diff");
      if (!gtSel || !mdSel) return;
      const gt = gtSel.value;
      if (gt === "gomoku") {
        mdSel.innerHTML = [
          '<option value="vs_xinglan:hard">和星澜对战</option>',
          '<option value="vs_bot:normal">和脚本对战 · 普通档</option>',
          `<option value="vs_bot:hard" ${defDiff === "hard" ? "selected" : ""}>和脚本对战 · 进阶档</option>`,
          `<option value="vs_bot:master" ${defDiff === "master" ? "selected" : ""}>和脚本对战 · 大师档</option>`,
          '<option value="pvp:hard">和群友对战 · PVP擂台</option>',
        ].join("");
      } else if (gt === "reversi") {
        mdSel.innerHTML = [
          '<option value="vs_xinglan:hard">与星澜对战</option>',
          '<option value="pvp:hard">与群友对战 · PVP擂台</option>',
        ].join("");
      } else {
        mdSel.innerHTML = [
          '<option value="bj:solo_1v1">和星澜 1v1 对战</option>',
          '<option value="bj:multi_xinglan_dealer">星澜坐庄的多人对战</option>',
          '<option value="bj:multi_gm_player_dealer">星澜发牌抽庄的多人对战</option>',
        ].join("");
      }
    };
    $("gm-type")?.addEventListener("change", _syncGameModeOpts);

    const _gmParams = () => {
      const md = ($("gm-mode-diff")?.value || "vs_xinglan:hard").split(":");
      return {
        mode: md[0] === "bj" ? "multi" : md[0],
        difficulty: md[0] === "vs_bot" ? md[1] : "hard",
        bj_mode: md[0] === "bj" ? md[1] : "solo_1v1",
      };
    };
    $("btn-gm-play")?.addEventListener("click", () =>
      runAction({
        action: "game_play",
        game_action: "start_or_move",
        game_type: $("gm-type")?.value || "gomoku",
        move: ($("gm-move")?.value || "").trim(),
        ..._gmParams(),
      })
    );
    $("btn-gm-hint")?.addEventListener("click", () =>
      runAction({
        action: "game_play",
        game_action: "hint",
        game_type: $("gm-type")?.value || "gomoku",
      })
    );
    $("btn-gm-reset")?.addEventListener("click", () =>
      runAction({
        action: "game_play",
        game_action: "restart",
        game_type: $("gm-type")?.value || "gomoku",
        ..._gmParams(),
      })
    );
    $("btn-gm-model-save")?.addEventListener("click", () =>
      runAction({
        action: "set_game_model",
        game_use_light_model: Boolean($("gm-light-chk")?.checked),
        game_provider_id: $("gm-provider-sel")?.value || "",
        game_default_gomoku_difficulty: $("gm-def-diff")?.value || "hard",
      })
    );
    panel.querySelectorAll("[data-game-reset-umo]").forEach((b) => {
      b.addEventListener("click", () =>
        runAction({
          action: "game_play",
          game_action: "restart",
          umo: b.getAttribute("data-game-reset-umo"),
          game_type: b.getAttribute("data-game-reset-type") || "gomoku",
        })
      );
    });
    panel.querySelectorAll("[data-game-del]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "game_delete", session_key: b.getAttribute("data-game-del") }));
    });
    $("btn-pantry-add")?.addEventListener("click", () =>
      runAction({
        action: "send_test_feed",
        item_name: ($("pantry-add-name")?.value || "矿泉水").trim(),
        category: "pantry",
        servings: Number($("pantry-add-servings")?.value || 6),
        temp: "auto",
      })
    );
    $("btn-sup-add")?.addEventListener("click", () =>
      runAction({
        action: "supply_add",
        title: ($("sup-title")?.value || "定时补给").trim(),
        trigger_type: $("sup-type")?.value || "daily_time",
        trigger_value: ($("sup-val")?.value || "09:00").trim(),
        display_name: ($("sup-item")?.value || "温水").trim(),
        servings: Number($("sup-servings")?.value || 4),
        storable: ($("sup-loc")?.value || "pantry") === "pantry",
        location: $("sup-loc")?.value || "pantry",
      })
    );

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
    const calTarget = state.relCalibrateTarget || null;

    const STAGE_CLS = { "偏爱": "cot", "挚友": "cot", "熟人": "overt", "相识": "", "初见": "" };
    const ARC_ZH = { steady: "平稳", strained: "别扭中", repairing: "修复中", estranged: "久未联系" };

    const calBoxHtml = calTarget
      ? `
        <div class="card" style="border-color:var(--primary);margin-bottom:14px;">
          <h2>
            <span>主观关系校准 · ${esc(calTarget.display_name)} (${esc(calTarget.actor_id)})</span>
            <button class="btn small" id="btn-rel-cal-close" type="button">收起</button>
          </h2>
          <div class="form-inline" style="margin-bottom:8px;">
            <label style="font-size:12.5px;">保底阶段：
              <select id="rel-cal-pin">
                <option value="" ${!calTarget.pinned_min_stage ? "selected" : ""}>不设保底（随自然衰减）</option>
                <option value="相识" ${calTarget.pinned_min_stage === "相识" ? "selected" : ""}>相识</option>
                <option value="熟人" ${calTarget.pinned_min_stage === "熟人" ? "selected" : ""}>熟人</option>
                <option value="挚友" ${calTarget.pinned_min_stage === "挚友" ? "selected" : ""}>挚友</option>
                <option value="偏爱" ${calTarget.pinned_min_stage === "偏爱" ? "selected" : ""}>偏爱</option>
              </select>
            </label>
            <input type="text" id="rel-cal-label" value="${esc(calTarget.relationship_label || "")}" placeholder="主观标签（如：最偏爱的主人 / 爱斗嘴损友）" style="min-width:220px;" />
            <input type="text" id="rel-cal-note" value="${esc(calTarget.note || "")}" placeholder="印象评语（注入感知与 Stage2 ToM）" style="flex:1;min-width:240px;" />
          </div>
          <div class="form-inline">
            <label style="font-size:12.5px;">暖意 % <input type="number" id="rel-cal-warm" value="${Math.round(((calTarget.axes || {}).warmth || 0) * 100)}" min="0" max="100" style="width:62px;" /></label>
            <label style="font-size:12.5px;">信赖 % <input type="number" id="rel-cal-trust" value="${Math.round(((calTarget.axes || {}).trust || 0) * 100)}" min="0" max="100" style="width:62px;" /></label>
            <label style="font-size:12.5px;">默契 % <input type="number" id="rel-cal-play" value="${Math.round(((calTarget.axes || {}).playfulness || 0) * 100)}" min="0" max="100" style="width:62px;" /></label>
            <button class="btn small primary" id="btn-rel-cal-save" type="button">保存校准</button>
            <button class="btn small" id="btn-rel-cal-calm" type="button">抚平别扭裂痕</button>
          </div>
        </div>
      `
      : "";

    const rows = (rel.relations || [])
      .map((r) => {
        const ax = r.axes || {};
        const arc = r.bond_arc || "steady";
        const arcTag = arc !== "steady" ? `<span class="tag ${arc === "strained" ? "reject" : "overt"}">${esc(ARC_ZH[arc] || arc)}</span>` : "";
        const pinTag = r.pinned_min_stage ? `<span class="tag">保底:${esc(r.pinned_min_stage)}</span>` : "";
        const lblTag = r.relationship_label ? `<span class="tag cot">${esc(r.relationship_label)}</span>` : "";
        const radarSvg = window.InnerHabitatCharts?.renderRelationshipRadarSVG
          ? window.InnerHabitatCharts.renderRelationshipRadarSVG(ax)
          : "";
        return `
        <tr>
          <td><strong>${esc(r.display_name)}</strong><div class="stat-sub">${esc(r.actor_id)}</div>${r.note ? `<div class="stat-sub" style="color:var(--primary);">${esc(r.note)}</div>` : ""}</td>
          <td>
            <div style="display:flex;align-items:center;gap:10px;">
              ${radarSvg}
              <div>
                <span class="tag ${STAGE_CLS[r.stage] || ""}">${esc(r.stage)}</span>
                ${lblTag}${pinTag}${arcTag}
                <div class="stat-sub" style="margin-top:3px;">熟稔 ${Math.round((ax.familiarity || 0) * 100)}% · 暖 ${Math.round((ax.warmth || 0) * 100)}% · 信 ${Math.round((ax.trust || 0) * 100)}% · 梗 ${Math.round((ax.playfulness || 0) * 100)}%</div>
              </div>
            </div>
          </td>
          <td>${esc(r.interact_count)}</td>
          <td>${esc(r.feed_count)}</td>
          <td>${esc(r.judged_count)}</td>
          <td>${esc((r.aliases || []).join(" / ") || "—")}</td>
          <td>
            <div>${esc(r.last_seen_str)}</div>
            <button class="btn small" data-rel-cal="${esc(r.actor_id)}" type="button" style="margin-top:4px;">主观校准</button>
          </td>
        </tr>
      `;
      })
      .join("");

    panel.innerHTML = `
      ${calBoxHtml}
      <div class="card">
        <h2>
          <span>多维人物关系档案与主观校准 (内景/人.json · 驱动语气、容错与私聊亲密权限)</span>
          <div class="form-inline">
            <input type="text" id="rel-search-input" value="${esc(state.query.rel_query)}" placeholder="搜索称呼 / QQ / 阶段 / 标签" />
            <button class="btn small" id="btn-rel-search" type="button">搜索</button>
          </div>
        </h2>
        <div class="table-scroll">
          <table>
            <thead><tr><th>成员</th><th>阶段与四维关系轴</th><th>交互次数</th><th>投喂次数</th><th>评估轮次</th><th>曾用别名</th><th>最近接触与操作</th></tr></thead>
            <tbody>${rows || '<tr><td colspan="7" class="stat-sub">暂无匹配的人物交互记录</td></tr>'}</tbody>
          </table>
        </div>
        ${pagerHtml("relations", pg, "位联系人")}
      </div>
    `;

    panel.querySelectorAll("[data-rel-cal]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const aid = btn.getAttribute("data-rel-cal");
        state.relCalibrateTarget = (rel.relations || []).find((x) => x.actor_id === aid) || null;
        renderRelations();
      });
    });
    $("btn-rel-cal-close")?.addEventListener("click", () => {
      state.relCalibrateTarget = null;
      renderRelations();
    });
    $("btn-rel-cal-save")?.addEventListener("click", async () => {
      if (!state.relCalibrateTarget) return;
      const aid = state.relCalibrateTarget.actor_id;
      await runAction({
        action: "relation_calibrate",
        actor_id: aid,
        pinned_min_stage: $("rel-cal-pin")?.value ?? "",
        relationship_label: ($("rel-cal-label")?.value || "").trim(),
        note: ($("rel-cal-note")?.value || "").trim(),
        axes: {
          warmth: Math.max(0, Math.min(1, Number($("rel-cal-warm")?.value || 0) / 100)),
          trust: Math.max(0, Math.min(1, Number($("rel-cal-trust")?.value || 0) / 100)),
          playfulness: Math.max(0, Math.min(1, Number($("rel-cal-play")?.value || 0) / 100)),
        },
      });
      state.relCalibrateTarget = null;
    });
    $("btn-rel-cal-calm")?.addEventListener("click", async () => {
      if (!state.relCalibrateTarget) return;
      await runAction({
        action: "relation_calibrate",
        actor_id: state.relCalibrateTarget.actor_id,
        reset_arc: true,
      });
      state.relCalibrateTarget = null;
    });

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

  async function fetchGM() {
    try {
      state.gm = await apiGet("gm", {
        issue_status: state.query.gm_issue_status,
        obs_page: state.query.gm_obs_page,
        obs_size: 6,
      });
      renderGM();
    } catch (err) {
      showToast(err.message || String(err), true);
    }
  }

  function renderGM() {
    const gm = state.gm;
    const panel = $("tab-gm");
    if (!gm || !panel) return;

    const tele = gm.telemetry || {};
    const inj = tele.inject || {};
    const aff = tele.affect_24h || {};
    const logs = tele.logs || {};
    const gmm = gm.gm_model || {};
    const obsList = gm.observations || [];
    const obsPg = gm.obs_pagination || { page: 1, pages: 1, total: obsList.length };
    const issues = gm.issues || [];
    const dialog = gm.dialog || [];

    const hlMap = { healthy: ["健康运行", "cot"], attention: ["需留意", "overt"], degraded: ["异常告警", "reject"] };
    const [hlLabel, hlCls] = hlMap[tele.health_level] || ["运行中", ""];
    const availList = gmm.available_providers || [];
    const modelOpts = [
      `<option value="" ${!gmm.configured_provider_id ? "selected" : ""}>复用评估模型（${esc(gmm.active_provider_id || "自动")}）</option>`,
      ...availList.map(
        (pid) => `<option value="${esc(pid)}" ${gmm.configured_provider_id === pid ? "selected" : ""}>${esc(pid)}</option>`
      ),
    ].join("");

    const issueHtml = issues
      .map((iss) => {
        const sevCls = iss.severity === "bug" ? "reject" : iss.severity === "warn" ? "overt" : "cot";
        const sa = iss.suggested_action || {};
        return `
          <div class="switch-row" style="flex-direction:column;align-items:stretch;gap:6px;">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
              <div>
                <span class="tag ${sevCls}">${esc(iss.severity.toUpperCase())}</span>
                <span class="tag">${esc(iss.category)}</span>
                <span class="tag">${esc(iss.status)}</span>
                <strong style="margin-left:4px;">${esc(iss.title)}</strong>
              </div>
              <div class="stat-sub">命中 ${esc(iss.occurrences)} 次 · ${esc(iss.last_seen_str || "")}</div>
            </div>
            <div style="font-size:12.5px;">${esc(iss.diagnosis)}</div>
            ${sa.key ? `<div class="stat-sub">建议：<code>${esc(sa.key)}</code> → ${esc(sa.recommended_value || "")}（${esc(sa.reason || "")}）</div>` : ""}
            <div class="form-inline">
              <button class="btn small" data-gm-ask-iss="${esc(iss.issue_id)}" type="button">让 GM 深查</button>
              <button class="btn small" data-gm-export="${esc(iss.issue_id)}" type="button">导出诊断简报</button>
              ${iss.status !== "acknowledged" ? `<button class="btn small" data-gm-st="${esc(iss.issue_id)}:acknowledged" type="button">已知晓</button>` : ""}
              ${iss.status !== "resolved" ? `<button class="btn small" data-gm-st="${esc(iss.issue_id)}:resolved" type="button">标为已解决</button>` : ""}
              ${iss.status !== "ignored" ? `<button class="btn small" data-gm-st="${esc(iss.issue_id)}:ignored" type="button">忽略</button>` : ""}
            </div>
          </div>
        `;
      })
      .join("");

    const obsHtml = obsList
      .map(
        (ob) => `
          <div class="switch-row" style="flex-direction:column;align-items:stretch;gap:4px;">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
              <strong>${esc(ob.ts_str || "")} · ${esc(ob.trigger_kind)}</strong>
              <div>
                <span class="tag">${ob.llm_analyzed ? "GM归纳" : "零Token探针"}</span>
                <span class="tag">${esc(ob.health_level)}</span>
              </div>
            </div>
            <div style="font-size:12.5px;white-space:pre-wrap;">${esc(ob.summary_md)}</div>
          </div>
        `
      )
      .join("");

    const dialogHtml = dialog
      .map((m) => {
        const tr = m.tool_traces || [];
        const trHtml =
          tr.length > 0
            ? `<details class="gm-trace"><summary>本轮调用了 ${tr.length} 次诊断工具 (${esc(tr.map((t) => t.tool).join(", "))})</summary><pre class="pre-box" style="margin-top:6px;">${esc(JSON.stringify(tr, null, 2))}</pre></details>`
            : "";
        return `
          <div class="gm-msg ${m.role === "user" ? "user" : "assistant"}">
            <div class="stat-sub" style="margin-bottom:3px;">${m.role === "user" ? "管理员" : `GM 顾问 (${esc(m.provider_id || gmm.active_provider_id || "")})`} · ${esc(m.time_str || "")}</div>
            <div>${esc(m.content)}</div>
            ${trHtml}
          </div>
        `;
      })
      .join("");

    const proposals = gm.proposals || [];
    const propHtml = proposals
      .map((pr) => {
        const stCls = pr.status === "applied" ? "cot" : pr.status === "dismissed" ? "" : "overt";
        return `
          <div class="switch-row" style="flex-direction:column;align-items:stretch;gap:6px;">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
              <strong>${esc(pr.title)}</strong>
              <div><span class="tag">${esc(pr.action_type)}</span> <span class="tag ${stCls}">${esc(pr.status)}</span></div>
            </div>
            <div style="font-size:12.5px;">${esc(pr.summary)}</div>
            <div class="stat-sub">参数：<code>${esc(JSON.stringify(pr.params || {}))}</code></div>
            ${
              pr.status === "pending"
                ? `<div class="form-inline"><button class="btn small primary" data-gm-prop-ok="${esc(pr.proposal_id)}" type="button">确认应用</button><button class="btn small" data-gm-prop-no="${esc(pr.proposal_id)}" type="button">暂不执行</button></div>`
                : `<div class="stat-sub">${esc(pr.result_msg || "")}</div>`
            }
          </div>
        `;
      })
      .join("");

    panel.innerHTML = `
      <div class="card">
        <h2>
          <span>24h 系统遥测探针与 GM 巡检</span>
          <div class="form-inline">
            <span class="tag ${hlCls}">${esc(hlLabel)}</span>
            <select id="gm-model-sel" title="GM 专用模型">${modelOpts}</select>
            <button class="btn small" id="btn-gm-model-save" type="button">应用 GM 模型</button>
            <button class="btn small primary" id="btn-gm-patrol" type="button">立即让 GM 体检</button>
          </div>
        </h2>
        <div class="grid-4">
          <div class="stat"><div class="stat-label">24h 注入截断率</div><div class="stat-val">${Math.round((inj.trim_rate || 0) * 100)}%</div><div class="stat-sub">共 ${esc(inj.inject_total_24h || 0)} 轮 · 均长 ${esc(inj.avg_inject_chars || 0)} 字</div></div>
          <div class="stat"><div class="stat-label">24h 评估与 CAS 丢弃</div><div class="stat-val">${esc(aff.eval_total || 0)} / ${esc(aff.cas_rejected || 0)}</div><div class="stat-sub">负向比 ${Math.round((aff.neg_ratio || 0) * 100)}% · 正向比 ${Math.round((aff.pos_ratio || 0) * 100)}%</div></div>
          <div class="stat"><div class="stat-label">日志 ERROR / WARN</div><div class="stat-val">${esc(logs.error_count || 0)} / ${esc(logs.warning_count || 0)}</div><div class="stat-sub">黑名单 ${esc(tele.blacklist_count || 0)} 项</div></div>
          <div class="stat"><div class="stat-label">观察文件 (plugin_data隔离)</div><div class="stat-val" style="font-size:13px;">GM运行观察.md</div><div class="stat-sub">${esc(gm.obs_md_path || "—")}</div></div>
        </div>
      </div>

      ${
        state.gmExportBrief
          ? `<div class="card" style="border-color:var(--primary);">
              <h2><span>开发者诊断简报（可直接复制提交排查）</span><button class="btn small" id="btn-gm-brief-close" type="button">关闭</button></h2>
              <pre class="pre-box">${esc(state.gmExportBrief)}</pre>
            </div>`
          : ""
      }

      <div class="card">
        <h2>
          <span>GM 顾问与调试对话框（独立子智能体 · 与星澜完全隔离）</span>
          <div class="form-inline">
            <button class="btn small" data-gm-preset="排查近24小时的内景截断率和负向情绪比例是否健康" type="button">查截断与情绪</button>
            <button class="btn small" data-gm-preset="模拟此刻对管理员私聊会注入什么内景块" type="button">模拟注入块</button>
            <button class="btn small" data-gm-preset="帮我检查最近 logs 里有没有 InnerHabitat 报错或异常" type="button">查运行日志</button>
            <button class="btn small" id="btn-gm-chat-clear" type="button">清空会话</button>
          </div>
        </h2>
        <div class="gm-chat-box" id="gm-chat-box">
          ${dialogHtml || '<div class="stat-sub">你可以随时询问 GM 任何设置用法、排查刚才为什么回复异常、让它实时模拟注入内容或登记 Issue。</div>'}
        </div>
        <div class="form-inline" style="margin-top:10px;">
          <input type="text" id="gm-chat-input" placeholder="向 GM 顾问提问（例：为什么刚才 910 群里星澜没回话？检查下最近5轮评估）" style="flex:1;min-width:260px;" ${state.gmBusy ? "disabled" : ""} />
          <button class="btn primary" id="btn-gm-chat-send" type="button" ${state.gmBusy ? "disabled" : ""}>${state.gmBusy ? "GM 取证思考中…" : "发送给 GM"}</button>
        </div>
      </div>

      ${
        proposals.length > 0
          ? `<div class="card">
              <h2><span>GM 受控操作提案确认区 (${proposals.filter((p) => p.status === "pending").length} 待确认)</span></h2>
              <div class="scroll-pane">${propHtml}</div>
            </div>`
          : ""
      }

      <div class="grid-2">
        <div class="card">
          <h2>
            <span>GM Issue 提案箱 (${esc(gm.issues_total || 0)})</span>
            <select id="gm-iss-status">
              <option value="all" ${state.query.gm_issue_status === "all" ? "selected" : ""}>全部状态</option>
              <option value="active" ${state.query.gm_issue_status === "active" ? "selected" : ""}>待处理 (open/ack)</option>
              <option value="resolved" ${state.query.gm_issue_status === "resolved" ? "selected" : ""}>已解决</option>
            </select>
          </h2>
          <div class="scroll-pane">${issueHtml || '<div class="stat-sub">当前暂无 Issue 提案。</div>'}</div>
        </div>

        <div class="card">
          <h2><span>GM 运行观察记录 (${esc(obsPg.total || 0)})</span></h2>
          <div class="scroll-pane">${obsHtml || '<div class="stat-sub">暂无体检记录，点击右上角「立即让 GM 体检」即可生成首份观察报告。</div>'}</div>
          ${pagerHtml("gm_obs", obsPg, "条观察")}
        </div>
      </div>

      <div class="card">
        <h2>
          <span>Phase 4 · What-If 动力学反事实沙盒回放 (纯内存重演，不改线上数据)</span>
          <button class="btn small primary" id="btn-gm-sandbox" type="button">运行沙盒回放对比</button>
        </h2>
        <div class="form-inline" style="margin-bottom:8px;">
          <label style="font-size:12.5px;">回放轮数 <input type="number" id="sb-limit" value="50" min="10" max="150" style="width:66px;" /></label>
          <label style="font-size:12.5px;">快变半衰期(h) <input type="number" id="sb-fast" value="1.5" step="0.5" min="0.2" max="12" style="width:68px;" /></label>
          <label style="font-size:12.5px;">慢心境半衰期(h) <input type="number" id="sb-slow" value="36" step="4" min="4" max="120" style="width:68px;" /></label>
          <label style="font-size:12.5px;">滞回阈值 <input type="number" id="sb-hyst" value="0.55" step="0.05" min="0.2" max="0.9" style="width:68px;" /></label>
        </div>
        ${
          state.sandboxResult && state.sandboxResult.turns_replayed
            ? `<div class="grid-3">
                <div class="stat"><div class="stat-label">正面表达占比 (基线 → 候选)</div><div class="stat-val">${Math.round((state.sandboxResult.baseline.positive_express_ratio || 0) * 100)}% → ${Math.round((state.sandboxResult.candidate.positive_express_ratio || 0) * 100)}%</div></div>
                <div class="stat"><div class="stat-label">压抑仅留分寸占比</div><div class="stat-val">${Math.round((state.sandboxResult.baseline.tone_only_ratio || 0) * 100)}% → ${Math.round((state.sandboxResult.candidate.tone_only_ratio || 0) * 100)}%</div></div>
                <div class="stat"><div class="stat-label">异稳态峰值 / 连负上限</div><div class="stat-val">${state.sandboxResult.baseline.peak_allostatic_load} → ${state.sandboxResult.candidate.peak_allostatic_load} (${state.sandboxResult.candidate.max_neg_streak}轮)</div></div>
              </div>`
            : '<div class="stat-sub">调整上方候选参数后点击「运行沙盒回放对比」，即可在真实现有评估日志上定量对比参数影响。</div>'
        }
      </div>
    `;

    const box = $("gm-chat-box");
    if (box) box.scrollTop = box.scrollHeight;

    $("btn-gm-patrol")?.addEventListener("click", () => runAction({ action: "gm_patrol_now", force_llm: true }));
    $("btn-gm-model-save")?.addEventListener("click", () =>
      runAction({ action: "gm_model_set", provider_id: $("gm-model-sel")?.value || "" })
    );
    $("btn-gm-brief-close")?.addEventListener("click", () => {
      state.gmExportBrief = "";
      renderGM();
    });
    $("btn-gm-chat-clear")?.addEventListener("click", () => runAction({ action: "gm_chat_clear" }));

    $("gm-iss-status")?.addEventListener("change", () => {
      state.query.gm_issue_status = $("gm-iss-status")?.value || "all";
      fetchGM();
    });

    panel.querySelectorAll("[data-gm-st]").forEach((b) => {
      b.addEventListener("click", () => {
        const [iid, st] = (b.getAttribute("data-gm-st") || "").split(":");
        runAction({ action: "gm_issue_status", issue_id: iid, status: st });
      });
    });

    panel.querySelectorAll("[data-gm-prop-ok]").forEach((b) => {
      b.addEventListener("click", () =>
        runAction({ action: "gm_proposal_apply", proposal_id: b.getAttribute("data-gm-prop-ok") })
      );
    });
    panel.querySelectorAll("[data-gm-prop-no]").forEach((b) => {
      b.addEventListener("click", () =>
        runAction({ action: "gm_proposal_dismiss", proposal_id: b.getAttribute("data-gm-prop-no") })
      );
    });

    panel.querySelectorAll("[data-gm-export]").forEach((b) => {
      b.addEventListener("click", async () => {
        const iid = b.getAttribute("data-gm-export");
        const res = await apiPost("action", { action: "gm_issue_export", issue_id: iid });
        state.gmExportBrief = res?.data?.brief || "";
        renderGM();
      });
    });

    panel.querySelectorAll("[data-gm-ask-iss]").forEach((b) => {
      b.addEventListener("click", () => {
        const iid = b.getAttribute("data-gm-ask-iss");
        const inp = $("gm-chat-input");
        if (inp) {
          inp.value = `请深查一下 Issue ${iid} 的具体原因和相关上下文，并告诉我建议怎么调整。`;
          inp.focus();
        }
      });
    });

    panel.querySelectorAll("[data-gm-preset]").forEach((b) => {
      b.addEventListener("click", () => {
        const inp = $("gm-chat-input");
        if (inp) {
          inp.value = b.getAttribute("data-gm-preset") || "";
          inp.focus();
        }
      });
    });

    const sendChat = async () => {
      const inp = $("gm-chat-input");
      const msg = (inp?.value || "").trim();
      if (!msg || state.gmBusy) return;
      state.gmBusy = true;
      renderGM();
      try {
        await apiPost("action", { action: "gm_chat", message: msg });
        await fetchGM();
      } catch (err) {
        showToast(err.message || String(err), true);
      } finally {
        state.gmBusy = false;
        renderGM();
      }
    };
    $("btn-gm-chat-send")?.addEventListener("click", sendChat);
    $("gm-chat-input")?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") sendChat();
    });

    wirePagers(panel, async (_key, target) => {
      state.query.gm_obs_page = target;
      await fetchGM();
    });

    $("btn-gm-sandbox")?.addEventListener("click", async () => {
      try {
        const res = await apiPost("action", {
          action: "gm_sandbox_replay",
          limit: Number($("sb-limit")?.value || 50),
          fast_half_life_hours: Number($("sb-fast")?.value || 1.5),
          slow_half_life_hours: Number($("sb-slow")?.value || 36),
          hysteresis_threshold: Number($("sb-hyst")?.value || 0.55),
        });
        state.sandboxResult = res?.data || null;
        showToast(res?.message || "沙盒回放已完成");
        renderGM();
      } catch (err) {
        showToast(err.message || String(err), true);
      }
    });
  }

  function renderActiveTab() {
    renderOverview();
    renderSpace();
    renderEvaluations();
    renderRelations();
    renderTimeline();
    renderGM();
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
      const [ov, hm, sp, ev, rel, gmData] = await Promise.all([
        apiGet("overview"),
        apiGet("home"),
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
        apiGet("gm", {
          issue_status: q.gm_issue_status,
          obs_page: q.gm_obs_page,
          obs_size: 6,
        }),
      ]);
      state.overview = ov;
      state.home = hm;
      state.space = sp;
      state.evaluations = ev;
      state.relations = rel;
      state.gm = gmData;

      $("version-badge").textContent = `v${ov.version || "—"}`;
      $("space-root-label").textContent = ov.space_root || "—";
      const ext = ov.extractor || {};
      $("extractor-label").textContent = ext.available
        ? `评估器: ${ext.provider_id}`
        : `评估器降级: ${ext.warning || "不可用"}`;
      $("health-dot").className = ext.available ? "dot ok" : "dot err";
      $("sync-pill").textContent = `已同步 ${ov.now_str || ""}`;
      $("sync-pill").className = "pill ok";
      const wp = $("world-pulse");
      if (wp) {
        const w = ov.weather || {};
        const h = hm.home || {};
        const wd = hm.wardrobe?.current_outfit || {};
        const bio = (ov.circadian || {}).biorhythm || {};
        const proto = (ov.presence || {}).protocol || {};
        wp.innerHTML = [
          `<span class="pulse-chip">气候 <strong>${esc(w.season_zh || "冬")} · ${esc(w.temp_c ?? "—")}°C ${esc(w.weather_label || "")}</strong></span>`,
          `<span class="pulse-chip">位置 <strong>${esc(h.current_corner || "—")} · ${esc(wd.name || "默认")}</strong></span>`,
          `<span class="pulse-chip">节律 <strong>${esc((ov.circadian || {}).bio_phase || "—")} · 电量 ${Math.round(Number(bio.social_energy || 0) * 100)}%</strong></span>`,
          `<span class="pulse-chip">协议 <strong>${proto.status === "online" ? "NapCat 在线" : esc(proto.status || "未知")}</strong></span>`,
        ].join("");
      }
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
    $("lb-close")?.addEventListener("click", closeLightbox);
    $("media-lightbox")?.addEventListener("click", (ev) => {
      if (ev.target && ev.target.id === "media-lightbox") closeLightbox();
    });
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") closeLightbox();
    });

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
