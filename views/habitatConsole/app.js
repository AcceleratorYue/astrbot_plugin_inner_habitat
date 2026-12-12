(() => {
  const PLUGIN_NAME = "astrbot_plugin_inner_habitat";
  const API_PREFIX = `/api/v1/plugins/extensions/${PLUGIN_NAME}`;

  const CORNER_POS = {
    windowsill: { left: "18%", top: "51%", name: "海天窗台" },
    tea_corner: { left: "35%", top: "48%", name: "厨房茶水角" },
    shelf: { left: "52%", top: "45%", name: "靠墙书架旁" },
    desk: { left: "47%", top: "67%", name: "靠窗画案桌" },
    bed_nook: { left: "69%", top: "68%", name: "软垫小窝" },
  };
  const CORNER_ORDER = ["bed_nook", "tea_corner", "windowsill", "shelf", "desk"];

  const DIR_ZH = {
    approach: "想亲近",
    guard: "防备",
    withdraw: "退避",
    curious: "好奇",
    care: "关心在意",
    irritated: "有点烦躁",
  };

  const state = {
    overview: null,
    home: null,
    space: null,
    evaluations: null,
    relations: null,
    gm: null,
    activeObj: "",
    mossSub: "telemetry", // telemetry | sandbox | cot | issues
    journalSub: "diaries", // diaries | dreams | scars | timeline
    todOverride: "auto", // auto | dawn | day | dusk | night
    seasonOverride: "auto", // auto | spring | summer | autumn | winter
    craftSlots: [],
    sandboxResult: null,
    gmBusy: false,
    gmExportBrief: "",
    calActorId: "",
    patUntilMs: 0,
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

  const $ = (id) => document.getElementById(id);

  function esc(v) {
    return String(v ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function getBridge() {
    return window.AstrBotPluginView || window.AstrBotPluginPage || null;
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

  async function apiPost(endpoint, body = {}) {
    const bridge = getBridge();
    if (!bridge || typeof bridge.apiPost !== "function") {
      throw new Error("AstrBot Plugin Bridge 未就绪");
    }
    const res = await bridge.apiPost(endpoint, body);
    if (res && res.status === "error") {
      const err = new Error(res.message || "操作失败");
      err.payload = res;
      throw err;
    }
    return res;
  }

  let toastTimer = null;
  function showToast(msg, isError = false) {
    const el = $("toast");
    if (!el) return;
    el.textContent = msg;
    el.className = `toast ${isError ? "err" : ""}`;
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      el.hidden = true;
    }, 3200);
  }

  function closeLightbox() {
    const lb = $("media-lightbox");
    if (lb) lb.hidden = true;
    if ($("lb-img")) $("lb-img").src = "";
  }

  async function openLightbox({ src = "", rawPath = "", title = "图片预览", caption = "" }) {
    const lb = $("media-lightbox");
    const img = $("lb-img");
    if (!lb || !img) return;
    $("lb-title").textContent = title || "图片预览";
    $("lb-caption").textContent = caption || "";
    img.src = src || "";
    lb.hidden = false;
    if (rawPath) {
      try {
        const res = await apiGet("media", { path: rawPath });
        if (res && res.data_url) img.src = res.data_url;
      } catch (_e) {}
    }
  }

  // =========================================================================
  // 1. Dynamic Atmosphere Engine (4 Time Nodes + 4 Seasonal Particles)
  // =========================================================================
  const canvas = $("weather-canvas");
  const ctx = canvas ? canvas.getContext("2d") : null;
  let particles = [];
  let activeSeasonVisual = "winter";
  let activeTodVisual = "night";

  function resizeCanvas() {
    if (!canvas) return;
    canvas.width = window.innerWidth;
    canvas.height = window.innerHeight;
  }
  window.addEventListener("resize", resizeCanvas);
  resizeCanvas();

  function resolveEffectiveAtmo() {
    const ov = state.overview || {};
    const w = ov.weather || {};
    const tod = state.todOverride !== "auto" ? state.todOverride : (ov.tod_node || "night");
    let season = state.seasonOverride;
    if (season === "auto") {
      const sZh = String(w.season_zh || "");
      if (w.is_rain_or_snow) {
        season = String(w.weather_label || "").includes("雪") ? "winter" : "autumn";
      } else if (sZh === "春") season = "spring";
      else if (sZh === "夏") season = "summer";
      else if (sZh === "秋") season = "autumn";
      else season = "winter";
    }
    return { tod, season };
  }

  function initParticles(season) {
    particles = [];
    const count = season === "autumn" ? 110 : season === "winter" ? 70 : 42;
    for (let i = 0; i < count; i++) {
      particles.push({
        x: Math.random() * window.innerWidth,
        y: Math.random() * window.innerHeight,
        r: season === "winter" ? 1.5 + Math.random() * 2.6 : 2.1 + Math.random() * 3.0,
        vx: season === "autumn" ? -2.3 : (Math.random() - 0.5) * 0.65,
        vy: season === "autumn" ? 9 + Math.random() * 5 : season === "summer" ? -0.35 - Math.random() * 0.45 : 0.7 + Math.random() * 1.1,
        alpha: 0.28 + Math.random() * 0.62,
        phase: Math.random() * Math.PI * 2,
      });
    }
  }

  function animateParticles() {
    if (ctx && canvas) {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      for (const pt of particles) {
        pt.phase += 0.03;
        pt.x += pt.vx + (activeSeasonVisual === "winter" || activeSeasonVisual === "spring" ? Math.sin(pt.phase) * 0.45 : 0);
        pt.y += pt.vy;
        if (pt.y > canvas.height + 20) { pt.y = -15; pt.x = Math.random() * canvas.width; }
        if (pt.y < -20) { pt.y = canvas.height + 15; pt.x = Math.random() * canvas.width; }
        if (pt.x < -20) pt.x = canvas.width + 15;
        if (pt.x > canvas.width + 20) pt.x = -15;

        if (activeSeasonVisual === "autumn") {
          ctx.strokeStyle = `rgba(186, 230, 253, ${pt.alpha * 0.65})`;
          ctx.lineWidth = 1.2;
          ctx.beginPath();
          ctx.moveTo(pt.x, pt.y);
          ctx.lineTo(pt.x - 4, pt.y + 14);
          ctx.stroke();
        } else if (activeSeasonVisual === "spring") {
          ctx.save();
          ctx.translate(pt.x, pt.y);
          ctx.rotate(pt.phase);
          ctx.fillStyle = `rgba(244, 143, 177, ${pt.alpha * 0.85})`;
          ctx.beginPath();
          ctx.ellipse(0, 0, pt.r * 1.4, pt.r * 0.8, 0, 0, Math.PI * 2);
          ctx.fill();
          ctx.restore();
        } else if (activeSeasonVisual === "summer") {
          const pulse = 0.45 + 0.55 * Math.sin(pt.phase * 1.8);
          ctx.fillStyle = `rgba(253, 224, 71, ${pt.alpha * pulse})`;
          ctx.beginPath();
          ctx.arc(pt.x, pt.y, pt.r * 0.9, 0, Math.PI * 2);
          ctx.fill();
        } else {
          ctx.fillStyle = `rgba(240, 249, 255, ${pt.alpha})`;
          ctx.beginPath();
          ctx.arc(pt.x, pt.y, pt.r, 0, Math.PI * 2);
          ctx.fill();
        }
      }
    }
    requestAnimationFrame(animateParticles);
  }
  requestAnimationFrame(animateParticles);

  function syncAtmosphereUI() {
    const { tod, season } = resolveEffectiveAtmo();
    activeTodVisual = tod;
    if (season !== activeSeasonVisual || particles.length === 0) {
      activeSeasonVisual = season;
      initParticles(season);
    }
    document.documentElement.setAttribute("data-tod", tod);
    document.documentElement.setAttribute("data-season", season);
    ["dawn", "day", "dusk", "night"].forEach((k) => {
      const el = $(`room-${k}`);
      if (el) el.classList.toggle("active", k === tod);
    });
    document.querySelectorAll("[data-set-tod]").forEach((b) => {
      b.classList.toggle("active-atmo", b.getAttribute("data-set-tod") === state.todOverride);
    });
    document.querySelectorAll("[data-set-season]").forEach((b) => {
      b.classList.toggle("active-atmo", b.getAttribute("data-set-season") === state.seasonOverride);
    });
  }

  // =========================================================================
  // 2. Pointer-Centered Zoom & Pan (with Drag-Lock Prevention)
  // =========================================================================
  const viewport = $("viewport");
  const worldEl = $("world-transform");
  const zoomReadout = $("zoom-readout");
  let scale = 1.0;
  let panX = 0;
  let panY = 0;
  let isDragging = false;
  let dragStartX = 0;
  let dragStartY = 0;
  let dragOriginX = 0;
  let dragOriginY = 0;
  let movedDist = 0;

  function applyTransform(smooth = false) {
    if (!worldEl) return;
    worldEl.style.transition = smooth ? "transform 0.36s cubic-bezier(.22,1,.36,1)" : "none";
    worldEl.style.transform = `translate(${panX}px, ${panY}px) scale(${scale})`;
    if (zoomReadout) zoomReadout.textContent = `${Math.round(scale * 100)}%`;
  }
  applyTransform();

  function zoomAt(factor, clientX, clientY) {
    if (!viewport) return;
    const nextScale = Math.min(2.5, Math.max(0.62, scale * factor));
    const ratio = nextScale / scale;
    const rect = viewport.getBoundingClientRect();
    const ox = (clientX ?? rect.width / 2) - rect.width / 2;
    const oy = (clientY ?? rect.height * 0.52) - rect.height * 0.52;
    panX = ox - (ox - panX) * ratio;
    panY = oy - (oy - panY) * ratio;
    scale = nextScale;
    applyTransform();
  }

  function stopDrag() {
    isDragging = false;
    viewport?.classList.remove("dragging");
  }

  if (viewport) {
    viewport.addEventListener("wheel", (e) => {
      e.preventDefault();
      zoomAt(Math.exp(-e.deltaY * (e.ctrlKey ? 0.012 : 0.0014)), e.clientX, e.clientY);
    }, { passive: false });
    viewport.addEventListener("dragstart", (e) => e.preventDefault());
    viewport.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      if (e.target && e.target.tagName === "IMG") e.preventDefault();
      isDragging = true;
      movedDist = 0;
      dragStartX = e.clientX;
      dragStartY = e.clientY;
      dragOriginX = panX;
      dragOriginY = panY;
    });
  }
  window.addEventListener("pointermove", (e) => {
    if (!isDragging) return;
    if ((e.buttons & 1) === 0) { stopDrag(); return; }
    const dx = e.clientX - dragStartX;
    const dy = e.clientY - dragStartY;
    movedDist = Math.hypot(dx, dy);
    if (movedDist > 4) {
      viewport?.classList.add("dragging");
      panX = dragOriginX + dx;
      panY = dragOriginY + dy;
      applyTransform();
    }
  });
  window.addEventListener("pointerup", stopDrag);
  window.addEventListener("pointercancel", stopDrag);
  window.addEventListener("blur", stopDrag);

  // =========================================================================
  // 3. XingLan Chibi Sticker Sync & Real Backend Head-Pat with Cooldown
  // =========================================================================
  function spawnFx(emoji) {
    const actor = $("xinglan-actor");
    const stage = $("island-stage");
    if (!actor || !stage) return;
    const fx = document.createElement("div");
    fx.className = "float-fx";
    fx.textContent = emoji;
    fx.style.left = actor.style.left;
    fx.style.top = `calc(${actor.style.top} - 125px)`;
    stage.appendChild(fx);
    setTimeout(() => fx.remove(), 1150);
  }

  function showPatSpriteBriefly() {
    const idleImg = $("xinglan-sprite-idle");
    const patImg = $("xinglan-sprite-pat");
    const actor = $("xinglan-actor");
    if (idleImg && patImg) {
      idleImg.classList.add("hidden");
      patImg.classList.remove("hidden");
      actor?.classList.add("patting");
      setTimeout(() => actor?.classList.remove("patting"), 260);
      setTimeout(() => {
        patImg.classList.add("hidden");
        idleImg.classList.remove("hidden");
      }, 2400);
    }
  }

  setInterval(() => {
    const pill = $("pat-cd-pill");
    if (!pill) return;
    const now = Date.now();
    if (now < state.patUntilMs) {
      const rem = Math.ceil((state.patUntilMs - now) / 1000);
      pill.style.display = "block";
      pill.textContent = `摸头冷却中 ${rem}s`;
    } else {
      pill.style.display = "none";
    }
  }, 300);

  async function handleHeadPat() {
    const now = Date.now();
    if (now < state.patUntilMs) {
      const rem = Math.ceil((state.patUntilMs - now) / 1000);
      if ($("actor-bubble")) $("actor-bubble").textContent = `刚揉过脑袋还没散呢，等 ${rem} 秒再摸嘛～`;
      spawnFx("🫧");
      return;
    }
    try {
      const res = await apiPost("action", { action: "webui_head_pat" });
      const data = res.data || {};
      if (data.cooldown_until) state.patUntilMs = Number(data.cooldown_until) * 1000;
      if ($("actor-bubble")) $("actor-bubble").textContent = data.reply_line || res.message || "唔喵……突然被摸头啦！";
      showPatSpriteBriefly();
      spawnFx("💛");
      setTimeout(() => spawnFx("✨"), 160);
      await loadAll(false);
    } catch (err) {
      const p = err.payload || {};
      const rem = Number((p.data || {}).cooldown_remaining_sec || 0);
      if (rem > 0) state.patUntilMs = Date.now() + rem * 1000;
      if ($("actor-bubble")) $("actor-bubble").textContent = err.message;
      spawnFx("🫧");
    }
  }

  function syncHudAndSticker() {
    const ov = state.overview || {};
    const hm = state.home || {};
    const rel = state.relations || {};
    const phys = ov.physiology || {};
    const bio = (ov.circadian || {}).biorhythm || {};
    const w = ov.weather || {};
    const h = hm.home || {};
    const wd = (hm.wardrobe || {}).current_outfit || {};
    const loads = phys.substance_load || {};
    const cues = phys.cues || [];

    if ($("version-badge")) $("version-badge").textContent = `v${ov.version || "0.21.0"}`;
    const ext = ov.extractor || {};
    if ($("health-dot")) $("health-dot").className = ext.available ? "dot ok" : "dot err";
    if ($("sync-pill")) $("sync-pill").textContent = ov.now_str ? `同步 ${ov.now_str.slice(11, 16)}` : "在线";
    if ($("extractor-label")) $("extractor-label").textContent = ext.available ? `CoT:${ext.provider_id}` : "CoT降级";

    if ($("hud-stomach")) $("hud-stomach").textContent = `${Math.round(Number(phys.stomach_load || 0) * 100)}%`;
    if ($("hud-hydro")) $("hud-hydro").textContent = `${Math.round(Number(phys.hydration || 0) * 100)}%`;
    if ($("hud-energy")) $("hud-energy").textContent = `${Math.round(Number(bio.social_energy || 0) * 100)}%`;

    let subTxt = "☕ 平稳清醒";
    if (Number(loads.alcohol || 0) >= 6) subTxt = `🍷 微醺 ${Math.round(loads.alcohol)}ml`;
    else if (Number(loads.caffeine || 0) >= 15) subTxt = `☕ 咖啡因 ${Math.round(loads.caffeine)}mg`;
    else if (Number(loads.theanine || 0) >= 15) subTxt = `🍵 茶氨酸 ${Math.round(loads.theanine)}mg`;
    if ($("hud-sub-pill")) $("hud-sub-pill").textContent = subTxt;

    const fav = (rel.relations || []).find((r) => r.stage === "偏爱") || (rel.relations || [])[0];
    if ($("hud-fav-pill")) {
      $("hud-fav-pill").textContent = fav ? `💛 ${fav.display_name} (${fav.stage})` : "💛 星海伙伴";
    }

    const corner = h.current_corner || "bed_nook";
    const pos = CORNER_POS[corner] || CORNER_POS.bed_nook;
    const actor = $("xinglan-actor");
    if (actor) {
      actor.style.left = pos.left;
      actor.style.top = pos.top;
    }
    if ($("actor-loc-tag")) $("actor-loc-tag").textContent = `★ 星澜 · ${pos.name}`;

    const todMap = { dawn: "🌅 清晨", day: "☀️ 白日", dusk: "🌇 黄昏", night: "🌙 夜间" };
    const { tod } = resolveEffectiveAtmo();
    if ($("top-subtitle")) {
      $("top-subtitle").textContent = `${todMap[tod] || "🌙"} · ${w.season_zh || "冬"}季 ${w.temp_c ?? "—"}°C ${w.weather_label || ""} · 穿「${wd.name || "居家服"}」· 在${pos.name}`;
    }

    const hp = ov.head_pat || {};
    if (hp.cooldown_until && Number(hp.cooldown_until) * 1000 > Date.now()) {
      state.patUntilMs = Number(hp.cooldown_until) * 1000;
    }

    const bubble = $("actor-bubble");
    if (bubble && Date.now() >= state.patUntilMs) {
      const affSum = (ov.affect || {}).mood_summary_text || "";
      bubble.textContent = cues[0] || affSum || h.activity || `正待在${pos.name}，点房间家具可以直接操作哦～`;
    }
  }

  async function runAction(body, refreshDrawer = true) {
    try {
      const res = await apiPost("action", body);
      showToast(res.message || "操作成功");
      await loadAll(refreshDrawer);
      return res;
    } catch (err) {
      showToast(err.message || String(err), true);
      return null;
    }
  }

  // =========================================================================
  // 4. All 9 Physical Furniture Object Drawers (100% Live Backend Wired)
  // =========================================================================
  function renderDrawer() {
    const key = state.activeObj;
    if (!key) return;
    const ov = state.overview || {};
    const hm = state.home || {};
    const sp = state.space || {};
    const ev = state.evaluations || {};
    const rel = state.relations || {};
    const gm = state.gm || {};

    const phys = ov.physiology || {};
    const aff = ov.affect || {};
    const bio = (ov.circadian || {}).biorhythm || {};
    const pres = ov.presence || {};
    const w = ov.weather || {};
    const h = hm.home || {};
    const wd = hm.wardrobe || {};
    const C = window.InnerHabitatCharts || {};

    const titleEl = $("drawer-title");
    const bodyEl = $("drawer-scroll");
    if (!titleEl || !bodyEl) return;

    if (key === "kitchen") {
      titleEl.textContent = "🍳 厨房灶台 · 原料与合成工坊 & 小冰箱";
      const desk = hm.desk_items || [];
      const pantry = hm.pantry_items || [];
      const ings = hm.ingredients || [];
      const recipes = hm.recipes || [];
      const gallery = hm.crafted_gallery || [];
      const rules = hm.supply_rules || [];
      const cat = hm.item_catalog || [];

      bodyEl.innerHTML = `
        <div class="sub-glass">
          <h4><span>🍽️ 桌面 & 🧊 小冰箱食物 (${desk.length + pantry.length})</span></h4>
          ${[...desk, ...pantry].slice(0, 8).map((it) => `
            <div class="item-row">
              <div>
                <strong>${esc(it.display_name)}</strong>
                <div class="muted-txt">${esc(it.location)} · 余 ${esc(it.servings_remaining)}/${esc(it.servings_total)} 份 · ${esc(it.provenance || "")}</div>
              </div>
              <div class="form-row">
                ${it.affordances?.includes("drink") ? `<button class="glass-btn small cta" data-consume="${esc(it.event_id)}" data-cact="drink" type="button">喝一口</button>` : `<button class="glass-btn small cta" data-consume="${esc(it.event_id)}" data-cact="eat" type="button">吃一口</button>`}
                <button class="glass-btn small" data-consume="${esc(it.event_id)}" data-cact="discard" type="button">收起</button>
              </div>
            </div>
          `).join("") || '<div class="muted-txt">桌面和冰箱空空的，去下方投喂一份吧！</div>'}
        </div>

        <div class="sub-glass">
          <h4><span>🎁 快速投喂进小屋（带违禁拦截 & 物性解析）</span></h4>
          <div class="form-row">
            <input type="text" id="feed-name" value="冰镇青梅酒" placeholder="输入食物/饮品/原料" style="flex:1;min-width:130px;" />
            <select id="feed-cat">
              <option value="auto">自动归类</option>
              <option value="pantry">存进小冰箱</option>
              <option value="ingredient">存进原料箱</option>
              <option value="instant">放桌面即时吃</option>
            </select>
            <input type="number" id="feed-serv" value="3" min="1" max="20" style="width:58px;" />
            <button class="glass-btn small cta" id="btn-send-feed" type="button">送进小屋</button>
          </div>
          <div style="margin-top:6px;">
            ${["红茶茶叶", "鲜牛奶", "蜂蜜", "新鲜草莓", "漂流贝壳", "丝带"].map((q) => `<button class="chip-act" data-quick-ing="${esc(q)}" type="button">+囤 ${esc(q)}</button>`).join("")}
          </div>
        </div>

        <div class="sub-glass">
          <h4><span>🍲 2~4 槽位混搭合成台 (仿饥荒/星露谷)</span><span>已选 ${state.craftSlots.length}/4</span></h4>
          <div>
            ${ings.map((it) => {
              const c = state.craftSlots.filter((x) => x === it.event_id).length;
              return `<button class="chip-act ${c > 0 ? "on" : ""}" data-slot-toggle="${esc(it.event_id)}" type="button">${esc(it.display_name)} (${it.servings_remaining})${c > 0 ? ` ×${c}` : ""}</button>`;
            }).join("") || '<span class="muted-txt">先囤几种原料吧</span>'}
          </div>
          <div class="form-row" style="margin-top:8px;">
            <button class="glass-btn small" id="btn-slot-clear" type="button">清空槽位</button>
            <button class="glass-btn small cta" id="btn-slot-craft" type="button">✨ 槽位开火合成</button>
            <button class="glass-btn small" id="btn-craft-auto" type="button">按配方自动合成</button>
          </div>
          <div style="margin-top:8px;">
            ${recipes.filter((r) => r.craftable).map((r) => `<button class="chip-act on" data-craft-run="${esc(r.recipe_id)}" type="button">做「${esc(r.name)}」</button>`).join("")}
          </div>
        </div>

        ${gallery.length ? `
        <div class="sub-glass">
          <h4><span>🖼️ 近期手作成品图鉴</span></h4>
          ${gallery.slice(0, 3).map((g) => `
            <div style="margin-bottom:8px;">
              <strong>${esc(g.display_name)}</strong> <span class="muted-txt">${esc(g.provenance)}</span>
              ${g.thumb_data_url ? `<img class="media-thumb" src="${g.thumb_data_url}" data-zoom-src="${g.thumb_data_url}" data-zoom-path="${esc(g.image_path)}" data-zoom-title="${esc(g.display_name)}" draggable="false" />` : `<button class="glass-btn small" data-craft-render="${esc(g.event_id)}" data-craft-name="${esc(g.display_name)}" type="button">渲染效果图</button>`}
            </div>
          `).join("")}
        </div>` : ""}

        <div class="sub-glass">
          <h4><span>⏰ 定时补给排班 (${rules.length})</span><button class="glass-btn small" id="btn-sup-preset" type="button">一键预设</button></h4>
          ${rules.slice(0, 4).map((r) => `
            <div class="item-row">
              <div><strong>${esc(r.title)}</strong> <span class="muted-txt">${esc(r.display_name)} ×${r.servings}</span></div>
              <button class="glass-btn small" data-sup-run="${esc(r.rule_id)}" type="button">补一份</button>
            </div>
          `).join("") || '<div class="muted-txt">暂无定时补给规则</div>'}
        </div>

        <div class="sub-glass">
          <h4><span>📖 GM 现实物性词典 (${cat.length} 项)</span></h4>
          <div class="muted-txt">${cat.slice(0, 12).map((c) => `${esc((c.display_aliases || [])[0] || c.item_key)}`).join(" · ")} 等</div>
        </div>
      `;
    } else if (key === "moss") {
      titleEl.textContent = "🔴 550W / MOSS · 空间观测与调度终端";
      const mossSrc = $("moss-sprite-img")?.src || "./assets/moss_550w_official.png";
      const tele = gm.telemetry || {};
      const inj = tele.inject || {};
      const aff24 = tele.affect_24h || {};
      const logs = tele.logs || {};
      const gmm = gm.gm_model || {};
      const charts = ov.charts || {};
      const proposals = gm.proposals || [];
      const issues = gm.issues || [];
      const obs = gm.observations || [];
      const dialog = gm.dialog || [];

      let tabBody = "";
      if (state.mossSub === "telemetry") {
        tabBody = `
          <div class="sub-glass">
            <h4><span>24h 情感轨迹 & 方向分布</span><span class="glass-pill mini">截断 ${Math.round((inj.trim_rate || 0) * 100)}% · LOG ${logs.error_count || 0}错</span></h4>
            ${C.renderAffectSeriesSVG ? C.renderAffectSeriesSVG(charts.affect_series || []) : ""}
            <div style="margin-top:8px;">${C.renderDirectionDonutSVG ? C.renderDirectionDonutSVG(charts.direction_counts_24h || {}) : ""}</div>
          </div>

          <div class="sub-glass">
            <h4>
              <span>🧠 MOSS 顾问对谈 (11 工具)</span>
              <div class="form-row">
                <button class="glass-btn small" id="btn-gm-patrol" type="button">立即体检</button>
                <button class="glass-btn small" id="btn-gm-clear" type="button">清空</button>
              </div>
            </h4>
            <div class="form-row" style="margin-bottom:8px;">
              <select id="gm-model-sel" style="flex:1;">
                <option value="">跟随评估器 (${esc(gmm.active_provider_id || "未设")})</option>
                ${(gmm.available_providers || []).map((p) => `<option value="${esc(p)}" ${p === gmm.configured_provider_id ? "selected" : ""}>${esc(p)}</option>`).join("")}
              </select>
              <button class="glass-btn small" id="btn-gm-model-save" type="button">设模型</button>
            </div>
            <div class="gm-chat-box" id="gm-chat-box">
              ${dialog.map((m) => `<div class="gm-msg"><strong>${m.role === "user" ? "维C" : "550W MOSS"}</strong> · ${esc(m.time_str || "")}\n${esc(m.content)}</div>`).join("") || '<div class="muted-txt">向 MOSS 提问：排查注入截断、CoT 评估或发起运维提案。</div>'}
            </div>
            <div class="form-row" style="margin-top:8px;">
              <input type="text" id="gm-chat-input" placeholder="问 MOSS 任何运行状况或参数建议…" style="flex:1;" ${state.gmBusy ? "disabled" : ""} />
              <button class="glass-btn small cta" id="btn-gm-send" type="button" ${state.gmBusy ? "disabled" : ""}>${state.gmBusy ? "算力推演中…" : "发送"}</button>
            </div>
          </div>

          ${proposals.length ? `
          <div class="sub-glass">
            <h4><span>Phase 3 · 550W 受控提案确认卡</span></h4>
            ${proposals.slice(0, 4).map((pr) => `
              <div class="item-row" style="flex-direction:column;align-items:stretch;">
                <div><strong>${esc(pr.title)}</strong> <span class="muted-txt">[${esc(pr.status)}]</span></div>
                <div class="muted-txt">${esc(pr.summary)}</div>
                ${pr.status === "pending" ? `<div class="form-row"><button class="glass-btn small cta" data-gm-prop-ok="${esc(pr.proposal_id)}" type="button">确认应用</button><button class="glass-btn small" data-gm-prop-no="${esc(pr.proposal_id)}" type="button">忽略</button></div>` : ""}
              </div>
            `).join("")}
          </div>` : ""}
        `;
      } else if (state.mossSub === "sandbox") {
        const sb = state.sandboxResult;
        tabBody = `
          <div class="sub-glass">
            <h4><span>Phase 4 · What-If 动力学反事实沙盒</span></h4>
            <div class="form-row" style="margin-bottom:8px;">
              <label class="muted-txt">轮数 <input type="number" id="sb-limit" value="50" min="10" max="150" style="width:62px;" /></label>
              <label class="muted-txt">快半衰期(h) <input type="number" id="sb-fast" value="1.5" step="0.5" style="width:64px;" /></label>
              <label class="muted-txt">滞回阈值 <input type="number" id="sb-hyst" value="0.55" step="0.05" style="width:64px;" /></label>
            </div>
            <button class="glass-btn cta" id="btn-gm-sandbox" type="button" style="width:100%;">🧪 运行纯内存沙盒回放对比</button>
            ${sb && sb.turns_replayed ? `
              <div style="margin-top:10px;line-height:1.6;">
                <div>正面表达：<strong>${Math.round(sb.baseline.positive_express_ratio * 100)}% → ${Math.round(sb.candidate.positive_express_ratio * 100)}%</strong></div>
                <div>仅留分寸：<strong>${Math.round(sb.baseline.tone_only_ratio * 100)}% → ${Math.round(sb.candidate.tone_only_ratio * 100)}%</strong></div>
                <div>峰值负载：<strong>${sb.baseline.peak_allostatic_load} → ${sb.candidate.peak_allostatic_load}</strong></div>
              </div>` : '<div class="muted-txt" style="margin-top:8px;">绝不修改线上数据，可在真实历史记录上预演参数改动。</div>'}
          </div>
        `;
      } else if (state.mossSub === "cot") {
        const digests = (ev.digests || {}).items || [];
        tabBody = `
          <div class="sub-glass">
            <h4><span>双轨评估摘要 (${(ev.digests || {}).total || 0})</span></h4>
            ${digests.slice(0, 6).map((d) => `
              <div class="item-row" style="flex-direction:column;align-items:stretch;">
                <div><strong>#${esc(d.turn_seq)} · ${esc(d.actor_name)}</strong> <span class="muted-txt">${esc(d.evidence_mode)} · ${esc(d.time_str)}</span></div>
                <div class="muted-txt">${esc((d.stage1_observation || "").slice(0, 120))}</div>
              </div>
            `).join("") || '<div class="muted-txt">暂无评估摘要</div>'}
          </div>
        `;
      } else {
        tabBody = `
          <div class="sub-glass">
            <h4><span>Issue 提案 (${gm.issues_total || 0})</span></h4>
            ${issues.slice(0, 5).map((is) => `
              <div class="item-row" style="flex-direction:column;align-items:stretch;">
                <div><strong>${esc(is.title)}</strong> <span class="muted-txt">[${esc(is.status)}]</span></div>
                <div class="muted-txt">${esc((is.diagnosis || "").slice(0, 120))}</div>
                <div class="form-row"><button class="glass-btn small" data-gm-iss="${esc(is.issue_id)}:resolved" type="button">标记已解决</button><button class="glass-btn small" data-gm-export="${esc(is.issue_id)}" type="button">导出简报</button></div>
              </div>
            `).join("") || '<div class="muted-txt">暂无待处理 Issue</div>'}
          </div>
          <div class="sub-glass">
            <h4><span>GM 运行观察 (${obs.length})</span></h4>
            ${obs.slice(0, 4).map((o) => `<div class="item-row"><div><strong>${esc(o.date_str)} · ${esc(o.mode)}</strong><div class="muted-txt">${esc((o.summary || "").slice(0, 140))}</div></div></div>`).join("")}
          </div>
          ${state.gmExportBrief ? `<pre class="pre-box">${esc(state.gmExportBrief)}</pre>` : ""}
        `;
      }

      bodyEl.innerHTML = `
        <div class="moss-header">
          <img src="${mossSrc}" draggable="false" alt="550W MOSS" />
          <div>
            <strong>550W / MOSS · 量子内景观测终端</strong>
            <p>正负比 ${Math.round((aff24.pos_ratio || 0) * 100)}% / ${Math.round((aff24.neg_ratio || 0) * 100)}% · 24h 评估 ${aff24.eval_total || 0} 轮 · 0 阻断异常</p>
          </div>
        </div>
        <div class="sub-tabs">
          <button class="chip-act ${state.mossSub === "telemetry" ? "on" : ""}" data-moss-sub="telemetry" type="button">观测与对话</button>
          <button class="chip-act ${state.mossSub === "sandbox" ? "on" : ""}" data-moss-sub="sandbox" type="button">What-If 沙盒</button>
          <button class="chip-act ${state.mossSub === "cot" ? "on" : ""}" data-moss-sub="cot" type="button">双轨 CoT</button>
          <button class="chip-act ${state.mossSub === "issues" ? "on" : ""}" data-moss-sub="issues" type="button">Issue 与观察</button>
        </div>
        ${tabBody}
      `;
    } else if (key === "wardrobe") {
      titleEl.textContent = "👗 试衣衣柜 & 椭圆形全身镜";
      const outfits = wd.outfits || [];
      const photos = wd.recent_photos || [];
      const curO = wd.current_outfit || {};
      bodyEl.innerHTML = `
        <div class="sub-glass">
          <h4><span>当前穿搭：${esc(curO.name || "默认")}</span><button class="glass-btn small" id="btn-wd-auto" type="button">${wd.auto_switch_by_rhythm ? "昼夜随换 ON" : "昼夜随换 OFF"}</button></h4>
          <div>
            ${outfits.filter((o) => o.unlocked).map((o) => `<button class="chip-act ${o.outfit_id === curO.outfit_id ? "on" : ""}" data-wd-wear="${esc(o.outfit_id)}" type="button">${esc(o.name)}</button>`).join("")}
          </div>
        </div>
        <div class="sub-glass">
          <h4><span>📸 站到全身镜前拍居家留影</span></h4>
          <div class="form-row">
            <input type="text" id="wd-photo-extra" placeholder="可选神情动作（如：端着暖拿铁微笑）" style="flex:1;" />
            <button class="glass-btn small cta" id="btn-wd-photo" type="button">拍一张留影</button>
          </div>
          ${photos.slice(0, 4).map((ph) => `
            <div style="margin-top:8px;">
              <div class="muted-txt">${esc(ph.outfit_name)} · ${esc(ph.corner)}</div>
              ${ph.thumb_data_url ? `<img class="media-thumb" src="${ph.thumb_data_url}" data-zoom-src="${ph.thumb_data_url}" data-zoom-path="${esc(ph.path)}" data-zoom-title="${esc(ph.outfit_name)}" draggable="false" />` : ""}
            </div>
          `).join("")}
        </div>
      `;
    } else if (key === "window") {
      titleEl.textContent = "🪟 海天落地窗 · 双模气候与风铃";
      const placedWin = (hm.placed_items || []).filter((p) => p.location === "windowsill");
      bodyEl.innerHTML = `
        <div class="sub-glass">
          <h4><span>实时气候：${esc(w.city_label || "星海湾四季模拟")}</span><span class="glass-pill mini">${esc(w.season_zh || "冬")} · ${esc(w.temp_c ?? "—")}°C</span></h4>
          <div class="muted-txt" style="margin-bottom:8px;">${esc(w.weather_label || "")} · ${esc(w.lighting_label || "")} · 整洁度：${esc(h.tidiness || "整洁")}</div>
          <div class="form-row">
            <select id="w-mode">
              <option value="auto" ${w.source === "open_meteo" ? "selected" : ""}>自动（填城市连 Open-Meteo）</option>
              <option value="pure_sim" ${w.source === "pure_seasonal_sim" ? "selected" : ""}>强制四季昼夜纯模拟</option>
            </select>
            <input type="text" id="w-city" value="${w.source === "open_meteo" ? esc(w.city_label) : ""}" placeholder="城市名（留空=纯模拟）" style="flex:1;" />
            <button class="glass-btn small cta" id="btn-w-save" type="button">应用气候</button>
          </div>
        </div>
        <div class="sub-glass">
          <h4><span>🐚 窗台摆件与杂物收拾</span><button class="glass-btn small" id="btn-tidy" type="button">整理屋子</button></h4>
          ${placedWin.map((p) => `<div class="item-row"><div><strong>${esc(p.display_name)}</strong><div class="muted-txt">${esc(p.provenance)}</div></div></div>`).join("") || '<div class="muted-txt">窗台目前摆着清风与日光。</div>'}
        </div>
      `;
    } else if (key === "relations") {
      titleEl.textContent = "💛 拍立得羁绊相册墙";
      const list = rel.relations || [];
      const calTarget = state.calActorId ? list.find((x) => x.actor_id === state.calActorId) : null;
      bodyEl.innerHTML = `
        <div class="form-row">
          <input type="text" id="rel-q" value="${esc(state.query.rel_query)}" placeholder="搜索人物称呼 / QQ / 阶段" style="flex:1;" />
          <button class="glass-btn small" id="btn-rel-search" type="button">搜索</button>
        </div>
        ${calTarget ? `
          <div class="sub-glass">
            <h4><span>校准：${esc(calTarget.display_name)}</span><button class="glass-btn small" id="btn-cal-cancel" type="button">取消</button></h4>
            <div class="form-row">
              <select id="cal-pin">
                <option value="">不保底</option>
                ${["初见", "相识", "熟人", "挚友", "偏爱"].map((s) => `<option value="${s}" ${calTarget.pinned_min_stage === s ? "selected" : ""}>保底:${s}</option>`).join("")}
              </select>
              <input type="text" id="cal-lbl" value="${esc(calTarget.relationship_label || "")}" placeholder="主观标签" style="flex:1;" />
            </div>
            <div class="form-row" style="margin-top:6px;">
              <input type="text" id="cal-note" value="${esc(calTarget.note || "")}" placeholder="印象笔记" style="flex:1;" />
              <button class="glass-btn small cta" data-cal-save="${esc(calTarget.actor_id)}" type="button">保存校准</button>
            </div>
          </div>` : ""}
        ${list.slice(0, 8).map((r) => `
          <div class="sub-glass">
            <h4><span>${esc(r.display_name)} (${esc(r.stage)})</span><button class="glass-btn small" data-rel-cal="${esc(r.actor_id)}" type="button">主观校准</button></h4>
            <div style="display:flex;align-items:center;gap:10px;">
              ${C.renderRelationshipRadarSVG ? C.renderRelationshipRadarSVG(r.axes || {}) : ""}
              <div class="muted-txt" style="line-height:1.55;">
                交互 ${r.interact_count} · 投喂 ${r.feed_count} · ${esc(r.relationship_label || "自然演进")}<br/>
                ${esc(r.note || "暂无备注")}
              </div>
            </div>
          </div>
        `).join("") || '<div class="muted-txt">暂无匹配联系人</div>'}
      `;
    } else if (key === "journal") {
      titleEl.textContent = "📚 原木书架 · 日记、做梦与时间线";
      const diaries = sp.diaries || [];
      const dreams = sp.dreams || [];
      const scars = sp.scars || [];
      const tl = (sp.timeline || {}).items || [];
      const shelfPlaced = (hm.placed_items || []).filter((p) => p.location === "shelf");

      let jHtml = "";
      if (state.journalSub === "diaries") {
        jHtml = diaries.map((d) => `<div class="sub-glass"><h4><span>${esc(d.name)}</span></h4><pre class="pre-box">${esc(d.content)}</pre></div>`).join("") || '<div class="muted-txt">暂无自主日记</div>';
      } else if (state.journalSub === "dreams") {
        jHtml = `<button class="glass-btn small cta" id="btn-run-dream" type="button" style="width:100%;">🌙 手动做梦与记忆整理</button>` +
          (dreams.map((d) => `<div class="sub-glass"><h4><span>${esc(d.name)}</span></h4><pre class="pre-box">${esc(d.content)}</pre></div>`).join("") || '<div class="muted-txt">暂无夜间做梦记录</div>');
      } else if (state.journalSub === "scars") {
        jHtml = scars.slice(0, 10).map((s) => `<div class="sub-glass"><div><strong>${esc(s.tag || s.title || "刻痕")}</strong></div><div class="muted-txt">${esc(s.summary || s.content || "")}</div></div>`).join("") || '<div class="muted-txt">暂无带源刻痕</div>';
      } else {
        jHtml = tl.slice(0, 15).map((t) => `<div class="item-row"><div><strong>${esc(t.display_name || t.kind)}</strong> <span class="muted-txt">${esc(t.time_str)} · ${esc(t.actor_name)}</span></div></div>`).join("") || '<div class="muted-txt">暂无账本记录</div>';
      }

      bodyEl.innerHTML = `
        <div class="sub-tabs">
          <button class="chip-act ${state.journalSub === "diaries" ? "on" : ""}" data-j-sub="diaries" type="button">日记 (${diaries.length})</button>
          <button class="chip-act ${state.journalSub === "dreams" ? "on" : ""}" data-j-sub="dreams" type="button">做梦 (${dreams.length})</button>
          <button class="chip-act ${state.journalSub === "scars" ? "on" : ""}" data-j-sub="scars" type="button">刻痕</button>
          <button class="chip-act ${state.journalSub === "timeline" ? "on" : ""}" data-j-sub="timeline" type="button">时空账本</button>
        </div>
        ${shelfPlaced.length ? `<div class="sub-glass"><h4><span>✨ 书架摆件</span></h4>${shelfPlaced.map((p) => `<div><strong>${esc(p.display_name)}</strong> · <span class="muted-txt">${esc(p.provenance)}</span></div>`).join("")}</div>` : ""}
        ${jHtml}
      `;
    } else if (key === "game_desk") {
      titleEl.textContent = "🎲 客厅圆桌 · 棋牌对战";
      const gc = hm.game_corner || {};
      const sessions = gc.sessions || [];
      bodyEl.innerHTML = `
        <div class="sub-glass">
          <h4><span>⚫⚪ 开启新对局</span></h4>
          <div class="form-row">
            <select id="gm-gtype">
              <option value="gomoku">五子棋 (Gomoku)</option>
              <option value="reversi">黑白棋 (Reversi)</option>
              <option value="blackjack">21点 (Blackjack)</option>
            </select>
            <input type="text" id="gm-first-mv" value="H8" placeholder="首步坐标 (如 H8)" style="width:96px;" />
            <button class="glass-btn small cta" id="btn-game-start" type="button">开局/落子</button>
          </div>
        </div>
        ${sessions.slice(0, 3).map((gs) => `
          <div class="sub-glass">
            <h4><span>${esc(gs.game_type)} · ${esc(gs.opponent_name)}</span><span class="glass-pill mini">${esc(gs.status)}</span></h4>
            ${gs.board_thumb_data_url ? `<img class="media-thumb" src="${gs.board_thumb_data_url}" data-zoom-src="${gs.board_thumb_data_url}" data-zoom-path="${esc(gs.last_image_path || "")}" data-zoom-title="${esc(gs.game_type)}" draggable="false" />` : ""}
            <div class="form-row" style="margin-top:8px;">
              <input type="text" id="mv-${esc(gs.session_key)}" placeholder="落子坐标 / hit / stand" style="flex:1;" />
              <button class="glass-btn small cta" data-gmove-umo="${esc(gs.umo)}" data-gmove-type="${esc(gs.game_type)}" data-gmove-key="${esc(gs.session_key)}" type="button">执行</button>
              <button class="glass-btn small" data-greset-umo="${esc(gs.umo)}" data-greset-type="${esc(gs.game_type)}" type="button">重开</button>
            </div>
          </div>
        `).join("") || '<div class="muted-txt">桌面还没铺开棋盘，在上方输入坐标立刻和星澜来一局！</div>'}
      `;
    } else if (key === "switches") {
      titleEl.textContent = "⚡ 墙面电闸 · 开关、黑名单与连续性";
      const sws = ov.switches || {};
      const bl = ov.session_blacklist || [];
      const proto = pres.protocol || {};
      const swItems = [
        ["inject_enabled", "临时体感注入 (AB开关)"],
        ["nl_interaction_enabled", "自然语言 L1/L2 投喂解析"],
        ["autonomous_enabled", "自由自主生活环 (M3)"],
        ["biorhythm_enabled", "仿生物钟与行为调制"],
        ["home_space_enabled", "居家五角落与衣柜系统"],
        ["gm_patrol_enabled", "550W MOSS 每日体检"],
      ];
      bodyEl.innerHTML = `
        <div class="sub-glass">
          <h4><span>核心开关总闸</span><button class="glass-btn small" id="btn-rebuild" type="button">重建投影</button></h4>
          ${swItems.map(([sk, lb]) => `
            <div class="item-row">
              <span>${esc(lb)}</span>
              <button class="chip-act ${sws[sk] ? "on" : ""}" data-toggle="${sk}" data-next="${!sws[sk]}" type="button">${sws[sk] ? "ON" : "OFF"}</button>
            </div>
          `).join("")}
        </div>
        <div class="sub-glass">
          <h4><span>🔇 会话黑名单 (${bl.length})</span></h4>
          <div class="form-row" style="margin-bottom:6px;">
            <input type="text" id="bl-add-val" placeholder="输入 UMO 或纯群号/QQ号" style="flex:1;" />
            <button class="glass-btn small cta" id="btn-bl-add" type="button">拉黑隔离</button>
          </div>
          ${bl.map((e) => `<div class="item-row"><span>${esc(e)}</span><button class="glass-btn small" data-bl-del="${esc(e)}" type="button">移除</button></div>`).join("") || '<div class="muted-txt">当前无隔离会话</div>'}
        </div>
        <div class="sub-glass">
          <h4><span>📡 NapCat 协议与休眠连续性</span><button class="glass-btn small" id="btn-pres-probe" type="button">立即探测</button></h4>
          <div class="muted-txt">状态：${esc(proto.status || "unknown")} · ${esc(proto.detail || "正常")} · 本次运行 ${esc(pres.uptime_zh || "—")}</div>
        </div>
      `;
    } else {
      titleEl.textContent = "🌙 软垫小窝 · 生物节律、PK/PD 代谢与内景";
      const fast = aff.fast_tensions || [];
      const cues = phys.cues || [];
      bodyEl.innerHTML = `
        <div class="sub-glass">
          <h4><span>体内活性物质半衰期代谢 (PK/PD)</span><span class="glass-pill mini">${esc((ov.circadian || {}).bio_phase || "—")}</span></h4>
          ${C.renderSubstanceMeters ? C.renderSubstanceMeters(phys.substance_load || {}) : ""}
          <div style="margin-top:6px;">${cues.map((c) => `<span class="chip-act">${esc(c)}</span>`).join("") || '<span class="muted-txt">当前躯体平稳</span>'}</div>
        </div>
        <div class="sub-glass">
          <h4><span>✨ 此刻核心情感与心理余波</span></h4>
          <div style="margin-bottom:6px;">${esc(aff.mood_summary_text || "平稳安静")}</div>
          ${fast.map((t) => `<div class="item-row"><span>${esc(DIR_ZH[t.direction] || t.direction)} · ${esc(t.concern)}</span><strong>${Math.round(Number(t.level || 0) * 100)}%</strong></div>`).join("") || '<div class="muted-txt">当前无剧烈快变情感波动</div>'}
        </div>
        <div class="sub-glass">
          <h4><span>📄 GLANCE.md 衍生投影预览</span></h4>
          <pre class="pre-box">${esc(ov.glance_md || "暂无")}</pre>
        </div>
      `;
    }

    bindDrawerEvents();
  }

  function openDrawer(key) {
    state.activeObj = key;
    document.querySelectorAll(".hotspot-anchor").forEach((n) => {
      n.classList.toggle("selected", n.getAttribute("data-obj") === key);
    });
    renderDrawer();
    $("glass-drawer")?.classList.add("open");
    if (panX > -120 && scale <= 1.25) {
      panX = -170;
      applyTransform(true);
    }
  }

  function closeDrawer() {
    state.activeObj = "";
    $("glass-drawer")?.classList.remove("open");
    document.querySelectorAll(".hotspot-anchor").forEach((n) => n.classList.remove("selected"));
    if (Math.abs(panX - (-170)) < 4) {
      panX = 0;
      applyTransform(true);
    }
  }

  function bindDrawerEvents() {
    const bodyEl = $("drawer-scroll");
    if (!bodyEl) return;

    bodyEl.querySelectorAll("[data-consume]").forEach((b) => {
      b.addEventListener("click", () => {
        const eid = b.getAttribute("data-consume");
        const act = b.getAttribute("data-cact");
        if (act === "eat" || act === "drink") {
          runAction({ action: "consume_portion", event_id: eid, consume_action: act, portions: 1 });
        } else {
          runAction({ action: "consume_item", event_id: eid, consume_action: act });
        }
      });
    });

    $("btn-send-feed")?.addEventListener("click", () => {
      runAction({
        action: "send_test_feed",
        item_name: ($("feed-name")?.value || "").trim(),
        category: $("feed-cat")?.value || "auto",
        servings: Number($("feed-serv")?.value || 1),
      });
    });
    bodyEl.querySelectorAll("[data-quick-ing]").forEach((b) => {
      b.addEventListener("click", () => {
        runAction({ action: "send_test_feed", item_name: b.getAttribute("data-quick-ing"), category: "ingredient", servings: 4 });
      });
    });

    bodyEl.querySelectorAll("[data-slot-toggle]").forEach((b) => {
      b.addEventListener("click", () => {
        const eid = b.getAttribute("data-slot-toggle");
        if (state.craftSlots.length >= 4) state.craftSlots.shift();
        state.craftSlots.push(eid);
        renderDrawer();
      });
    });
    $("btn-slot-clear")?.addEventListener("click", () => { state.craftSlots = []; renderDrawer(); });
    $("btn-slot-craft")?.addEventListener("click", async () => {
      if (state.craftSlots.length < 2) { showToast("请至少选 2 种材料", true); return; }
      const slots = [...state.craftSlots];
      state.craftSlots = [];
      await runAction({ action: "craft_slots", slot_event_ids: slots });
    });
    $("btn-craft-auto")?.addEventListener("click", () => runAction({ action: "craft_execute", recipe_id: "auto", render_image: false }));
    bodyEl.querySelectorAll("[data-craft-run]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "craft_execute", recipe_id: b.getAttribute("data-craft-run"), render_image: false }));
    });
    bodyEl.querySelectorAll("[data-craft-render]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "craft_render_item", event_id: b.getAttribute("data-craft-render"), item_name: b.getAttribute("data-craft-name") }));
    });
    $("btn-sup-preset")?.addEventListener("click", () => runAction({ action: "supply_presets" }));
    bodyEl.querySelectorAll("[data-sup-run]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "supply_run_now", rule_id: b.getAttribute("data-sup-run") }));
    });

    // MOSS Sub-tabs & Actions
    bodyEl.querySelectorAll("[data-moss-sub]").forEach((b) => {
      b.addEventListener("click", () => { state.mossSub = b.getAttribute("data-moss-sub"); renderDrawer(); });
    });
    $("btn-gm-patrol")?.addEventListener("click", () => runAction({ action: "gm_patrol_now", force_llm: true }));
    $("btn-gm-clear")?.addEventListener("click", () => runAction({ action: "gm_chat_clear" }));
    $("btn-gm-model-save")?.addEventListener("click", () => runAction({ action: "gm_model_set", provider_id: $("gm-model-sel")?.value || "" }));
    const sendGm = async () => {
      const inp = $("gm-chat-input");
      const msg = (inp?.value || "").trim();
      if (!msg || state.gmBusy) return;
      state.gmBusy = true;
      renderDrawer();
      try {
        await apiPost("action", { action: "gm_chat", message: msg });
        await loadAll(true);
      } catch (err) {
        showToast(err.message || String(err), true);
      } finally {
        state.gmBusy = false;
        renderDrawer();
      }
    };
    $("btn-gm-send")?.addEventListener("click", sendGm);
    $("gm-chat-input")?.addEventListener("keydown", (e) => { if (e.key === "Enter") sendGm(); });

    bodyEl.querySelectorAll("[data-gm-prop-ok]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "gm_proposal_apply", proposal_id: b.getAttribute("data-gm-prop-ok") }));
    });
    bodyEl.querySelectorAll("[data-gm-prop-no]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "gm_proposal_dismiss", proposal_id: b.getAttribute("data-gm-prop-no") }));
    });
    $("btn-gm-sandbox")?.addEventListener("click", async () => {
      try {
        const res = await apiPost("action", {
          action: "gm_sandbox_replay",
          limit: Number($("sb-limit")?.value || 50),
          fast_half_life_hours: Number($("sb-fast")?.value || 1.5),
          hysteresis_threshold: Number($("sb-hyst")?.value || 0.55),
        });
        state.sandboxResult = res.data || null;
        showToast(res.message || "沙盒回放已完成");
        renderDrawer();
      } catch (err) {
        showToast(err.message || String(err), true);
      }
    });
    bodyEl.querySelectorAll("[data-gm-iss]").forEach((b) => {
      b.addEventListener("click", () => {
        const [iid, st] = (b.getAttribute("data-gm-iss") || "").split(":");
        runAction({ action: "gm_issue_status", issue_id: iid, status: st });
      });
    });
    bodyEl.querySelectorAll("[data-gm-export]").forEach((b) => {
      b.addEventListener("click", async () => {
        const res = await apiPost("action", { action: "gm_issue_export", issue_id: b.getAttribute("data-gm-export") });
        state.gmExportBrief = res?.data?.brief || "";
        renderDrawer();
      });
    });

    // Wardrobe
    $("btn-wd-auto")?.addEventListener("click", () => {
      const cur = Boolean((state.home?.wardrobe || {}).auto_switch_by_rhythm);
      runAction({ action: "wardrobe_auto_toggle", enabled: !cur });
    });
    bodyEl.querySelectorAll("[data-wd-wear]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "wardrobe_change", outfit_id: b.getAttribute("data-wd-wear"), pin_hours: 6 }));
    });
    $("btn-wd-photo")?.addEventListener("click", () => runAction({ action: "wardrobe_photo", extra_prompt: ($("wd-photo-extra")?.value || "").trim() }));

    // Window Weather & Tidy
    $("btn-w-save")?.addEventListener("click", () => runAction({ action: "weather_set", weather_mode: $("w-mode")?.value || "auto", weather_city: ($("w-city")?.value || "").trim() }));
    $("btn-tidy")?.addEventListener("click", () => runAction({ action: "tidy_home" }));

    // Relations & Calibration
    $("btn-rel-search")?.addEventListener("click", () => {
      state.query.rel_query = ($("rel-q")?.value || "").trim();
      loadAll(true);
    });
    bodyEl.querySelectorAll("[data-rel-cal]").forEach((b) => {
      b.addEventListener("click", () => { state.calActorId = b.getAttribute("data-rel-cal"); renderDrawer(); });
    });
    $("btn-cal-cancel")?.addEventListener("click", () => { state.calActorId = ""; renderDrawer(); });
    bodyEl.querySelectorAll("[data-cal-save]").forEach((b) => {
      b.addEventListener("click", async () => {
        const aid = b.getAttribute("data-cal-save");
        const ok = await runAction({
          action: "relation_calibrate",
          actor_id: aid,
          pinned_min_stage: $("cal-pin")?.value || "",
          relationship_label: ($("cal-lbl")?.value || "").trim(),
          note: ($("cal-note")?.value || "").trim(),
        });
        if (ok) state.calActorId = "";
      });
    });

    // Journal
    bodyEl.querySelectorAll("[data-j-sub]").forEach((b) => {
      b.addEventListener("click", () => { state.journalSub = b.getAttribute("data-j-sub"); renderDrawer(); });
    });
    $("btn-run-dream")?.addEventListener("click", () => runAction({ action: "run_dream" }));

    // Game Desk
    $("btn-game-start")?.addEventListener("click", () => runAction({ action: "game_start", game_type: $("gm-gtype")?.value || "gomoku", move: ($("gm-first-mv")?.value || "").trim(), mode: "vs_xinglan" }));
    bodyEl.querySelectorAll("[data-gmove-key]").forEach((b) => {
      b.addEventListener("click", () => {
        const key = b.getAttribute("data-gmove-key");
        const mv = ($(`mv-${key}`)?.value || "").trim();
        runAction({ action: "game_move", umo: b.getAttribute("data-gmove-umo"), game_type: b.getAttribute("data-gmove-type"), move: mv });
      });
    });
    bodyEl.querySelectorAll("[data-greset-umo]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "game_reset", umo: b.getAttribute("data-greset-umo"), game_type: b.getAttribute("data-greset-type") }));
    });

    // Switches & Blacklist
    $("btn-rebuild")?.addEventListener("click", () => runAction({ action: "rebuild_projections" }));
    bodyEl.querySelectorAll("[data-toggle]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "toggle_switch", key: b.getAttribute("data-toggle"), value: b.getAttribute("data-next") === "true" }));
    });
    $("btn-bl-add")?.addEventListener("click", () => {
      const val = ($("bl-add-val")?.value || "").trim();
      if (val) runAction({ action: "blacklist_add", entry: val });
    });
    bodyEl.querySelectorAll("[data-bl-del]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "blacklist_remove", entry: b.getAttribute("data-bl-del") }));
    });
    $("btn-pres-probe")?.addEventListener("click", () => runAction({ action: "presence_probe" }));

    // Lightbox zoom on any media thumbnail
    bodyEl.querySelectorAll("[data-zoom-src]").forEach((im) => {
      im.addEventListener("click", () => {
        openLightbox({
          src: im.getAttribute("data-zoom-src") || "",
          rawPath: im.getAttribute("data-zoom-path") || "",
          title: im.getAttribute("data-zoom-title") || "预览",
        });
      });
    });
  }

  async function loadAll(refreshDrawer = true) {
    try {
      const q = state.query;
      const [ov, hm, sp, ev, rel, gmData] = await Promise.all([
        apiGet("overview"),
        apiGet("home"),
        apiGet("space", { item_page: q.item_page, item_size: 8, diary_page: q.diary_page, diary_size: 3, dream_page: q.dream_page, dream_size: 3, scar_page: q.scar_page, scar_size: 8, timeline_page: q.timeline_page, timeline_size: 15 }),
        apiGet("evaluations", { digest_page: q.digest_page, digest_size: 8, digest_mode: q.digest_mode, peer_page: q.peer_page, peer_size: 8, audit_page: q.audit_page, audit_size: 10 }),
        apiGet("relations", { q: q.rel_query, page: q.rel_page, page_size: 12 }),
        apiGet("gm", { issue_status: q.gm_issue_status, obs_page: q.gm_obs_page, obs_size: 6 }),
      ]);
      state.overview = ov;
      state.home = hm;
      state.space = sp;
      state.evaluations = ev;
      state.relations = rel;
      state.gm = gmData;

      syncAtmosphereUI();
      syncHudAndSticker();
      if (refreshDrawer && state.activeObj) renderDrawer();
    } catch (err) {
      if ($("health-dot")) $("health-dot").className = "dot err";
      if ($("sync-pill")) $("sync-pill").textContent = "加载失败";
      showToast(err.message || String(err), true);
    }
  }

  async function init() {
    $("zoom-in")?.addEventListener("click", () => zoomAt(1.18));
    $("zoom-out")?.addEventListener("click", () => zoomAt(0.85));
    $("zoom-reset")?.addEventListener("click", () => { scale = 1.0; panX = 0; panY = 0; applyTransform(true); });
    $("btn-refresh")?.addEventListener("click", () => loadAll(true));
    $("btn-wake")?.addEventListener("click", () => runAction({ action: "wake_once" }));
    $("btn-open-moss")?.addEventListener("click", () => openDrawer("moss"));
    $("drawer-close")?.addEventListener("click", closeDrawer);

    $("btn-move-xinglan")?.addEventListener("click", async () => {
      const cur = state.home?.home?.current_corner || "bed_nook";
      const next = CORNER_ORDER[(CORNER_ORDER.indexOf(cur) + 1) % CORNER_ORDER.length];
      await runAction({ action: "move_corner", corner: next }, false);
    });

    $("xinglan-actor")?.addEventListener("click", (e) => {
      if (movedDist > 6) return;
      e.stopPropagation();
      handleHeadPat();
    });

    document.querySelectorAll("[data-obj]").forEach((el) => {
      el.addEventListener("click", (e) => {
        if (movedDist > 6) return;
        e.stopPropagation();
        openDrawer(el.getAttribute("data-obj"));
      });
    });

    document.querySelectorAll("[data-set-tod]").forEach((b) => {
      b.addEventListener("click", () => { state.todOverride = b.getAttribute("data-set-tod"); syncAtmosphereUI(); syncHudAndSticker(); });
    });
    document.querySelectorAll("[data-set-season]").forEach((b) => {
      b.addEventListener("click", () => { state.seasonOverride = b.getAttribute("data-set-season"); syncAtmosphereUI(); });
    });

    $("lb-close")?.addEventListener("click", closeLightbox);
    $("media-lightbox")?.addEventListener("click", (e) => { if (e.target && e.target.id === "media-lightbox") closeLightbox(); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeLightbox(); });

    const bridge = getBridge();
    if (bridge) {
      if (typeof bridge.ready === "function") await bridge.ready();
    }
    await loadAll(false);
  }

  init();
})();
