(() => {
  const CORNER_POS = {
    windowsill: { left: "18%", top: "51%", name: "海天窗台" },
    tea_corner: { left: "35%", top: "48%", name: "厨房茶水角" },
    shelf: { left: "52%", top: "45%", name: "靠墙书架旁" },
    desk: { left: "47%", top: "67%", name: "靠窗画案桌" },
    bed_nook: { left: "69%", top: "68%", name: "软垫小窝" },
  };
  const CORNER_ORDER = ["bed_nook", "tea_corner", "windowsill", "shelf", "desk"];
  const PLACEABLE_SURFACES = [
    ["windowsill", "窗台"],
    ["tea_corner", "茶水角"],
    ["shelf", "书架"],
    ["desk", "画案桌"],
    ["bed_nook", "小窝"],
  ];

  const DIR_ZH = {
    approach: "想亲近",
    guard: "防备",
    withdraw: "退避",
    curious: "好奇",
    care: "关心在意",
    irritated: "有点烦躁",
  };
  const BIO_ZH = {
    deep_sleep: "夜间深睡",
    dark_phase_rest: "深夜歇息",
    wake_inertia: "晨起迷糊",
    morning_clear: "清晨清醒",
    daytime_steady: "白日平稳",
    afternoon_dip: "午后微倦",
    evening_bright: "傍晚活跃",
    wind_down: "睡前放松",
  };
  const ARC_ZH = {
    steady: "自然稳定",
    strained: "略显疏离紧绷",
    repairing: "正在破冰修复",
    estranged: "久未联系偏淡",
  };

  const state = {
    overview: null,
    home: null,
    space: null,
    evaluations: null,
    relations: null,
    gm: null,
    theme: null,
    themeAppliedId: "",
    themeMediaCache: {},
    activeObj: "",
    kitchenSub: "pantry", // pantry | craft | supply | catalog
    storageSub: "desk", // desk | fridge | dimension_vault | corners | mailbox | trash | codex
    mossSub: "telemetry", // telemetry | sandbox | cot | issues
    cotSub: "digests", // digests | peers | audits
    journalSub: "diaries", // diaries | dreams | scars | timeline
    gameSub: "tables", // tables | history | rules
    todOverride: "auto",
    seasonOverride: "auto",
    weatherOverride: "auto",
    craftSlots: [],
    editingCatalogKey: "",
    sandboxResult: null,
    gmBusy: false,
    gmChatPinBottom: true,
    gmActiveTurnIdx: 0,
    gmExportBrief: "",
    gmExportIssueId: "",
    gmActiveObsId: "",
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
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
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
    const hasEnvelope = res && typeof res === "object" && res.data !== undefined && res.status !== undefined;
    return {
      status: (res && res.status) || "ok",
      message: (res && res.message) || "",
      data: hasEnvelope ? res.data : (res && typeof res === "object" ? res : {}),
    };
  }

  async function copyText(txt) {
    const text = String(txt || "");
    if (!text) return false;
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch (_e) {}
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      document.body.removeChild(ta);
      return Boolean(ok);
    } catch (_e) {
      return false;
    }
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
    }, 3400);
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
        if (res && res.data_url && !lb.hidden) img.src = res.data_url;
      } catch (_e) {}
    }
  }

  function groupGmTurns(dialog) {
    const turns = [];
    let cur = null;
    for (const m of dialog || []) {
      const role = String(m.role || "user");
      if (role === "user" || !cur) {
        cur = {
          idx: turns.length + 1,
          timeStr: m.time_str || "",
          preview: String(m.content || "").replace(/\s+/g, " ").trim().slice(0, 22) || "对话轮次",
          messages: [m],
        };
        turns.push(cur);
      } else {
        cur.messages.push(m);
        if (!cur.timeStr && m.time_str) cur.timeStr = m.time_str;
      }
    }
    return turns;
  }

  function formatTraceSummary(traces) {
    if (!Array.isArray(traces) || !traces.length) return "";
    const names = [];
    for (const tr of traces) {
      const n = String((tr && (tr.tool || tr.name)) || "").trim();
      if (n && !names.includes(n)) names.push(n);
    }
    const detail = names.length ? `：${names.slice(0, 4).join(" / ")}${names.length > 4 ? " 等" : ""}` : "";
    return `🔧 本轮调取工具 ${traces.length} 步${detail}`;
  }

  function pagerHtml(key, pg, label = "条") {
    const page = Number(pg?.page || 1);
    const pages = Math.max(1, Number(pg?.pages || 1));
    const total = Number(pg?.total || 0);
    return `
      <div class="form-row" style="justify-content:space-between;margin-top:8px;">
        <span class="muted-txt">共 ${esc(total)} ${esc(label)} · 第 ${esc(page)}/${esc(pages)} 页</span>
        <div class="form-row">
          <button class="glass-btn small" data-pager="${esc(key)}" data-go="1" ${page <= 1 ? "disabled" : ""} type="button">首页</button>
          <button class="glass-btn small" data-pager="${esc(key)}" data-go="${page - 1}" ${page <= 1 ? "disabled" : ""} type="button">上一页</button>
          <button class="glass-btn small" data-pager="${esc(key)}" data-go="${page + 1}" ${page >= pages ? "disabled" : ""} type="button">下一页</button>
          <button class="glass-btn small" data-pager="${esc(key)}" data-go="${pages}" ${page >= pages ? "disabled" : ""} type="button">末页</button>
        </div>
      </div>
    `;
  }

  // =========================================================================
  // 1. Dynamic 16-Backdrop (4 Seasons x 4 Time Nodes) + 5 Weather FX Engine
  // =========================================================================
  const canvas = $("weather-canvas");
  const ctx = canvas ? canvas.getContext("2d") : null;
  let particles = [];
  let splashes = [];
  let lightningBolts = [];
  let nextLightningAt = 0;
  let activeWeatherVisual = "";

  function resizeCanvas() {
    if (!canvas) return;
    canvas.width = window.innerWidth;
    canvas.height = window.innerHeight;
  }
  window.addEventListener("resize", resizeCanvas);
  resizeCanvas();

  function inferWeatherKindFromText(lbl, isRainSnow) {
    const t = String(lbl || "");
    if (/[雷电雹]/.test(t)) return "thunder";
    if (/[雪霰霜]/.test(t)) return "snow";
    if (/雨/.test(t)) return "rain";
    if (/[阴雾]/.test(t)) return "cloudy";
    if (/[云蒸]/.test(t)) return "partly_cloudy";
    if (isRainSnow) return "rain";
    return "clear";
  }

  function resolveEffectiveAtmo() {
    const ov = state.overview || {};
    const w = ov.weather || {};
    const tod = state.todOverride !== "auto" ? state.todOverride : (ov.tod_node || "night");

    let season = state.seasonOverride;
    if (season === "auto") {
      const sZh = String(w.season_zh || "");
      if (sZh === "春") season = "spring";
      else if (sZh === "夏") season = "summer";
      else if (sZh === "秋") season = "autumn";
      else season = "winter";
    }

    let weather = state.weatherOverride;
    if (weather === "auto") {
      weather = w.weather_kind || inferWeatherKindFromText(w.weather_label, w.is_rain_or_snow);
    }
    return { tod, season, weather };
  }

  function initParticles(weather) {
    particles = [];
    splashes = [];
    lightningBolts = [];
    let count = 34;
    if (weather === "rain") count = 165;
    else if (weather === "thunder") count = 230;
    else if (weather === "snow") count = 95;
    else if (weather === "partly_cloudy") count = 14;
    else if (weather === "cloudy") count = 20;

    for (let i = 0; i < count; i++) {
      if (weather === "rain" || weather === "thunder") {
        const heavy = weather === "thunder";
        particles.push({
          x: Math.random() * (window.innerWidth + 160),
          y: Math.random() * window.innerHeight,
          len: heavy ? 18 + Math.random() * 18 : 13 + Math.random() * 12,
          vx: heavy ? -4.2 - Math.random() * 1.6 : -2.6 - Math.random() * 1.0,
          vy: heavy ? 15 + Math.random() * 7 : 11 + Math.random() * 5,
          alpha: heavy ? 0.35 + Math.random() * 0.45 : 0.28 + Math.random() * 0.42,
        });
      } else if (weather === "snow") {
        particles.push({
          x: Math.random() * window.innerWidth,
          y: Math.random() * window.innerHeight,
          r: 1.6 + Math.random() * 2.8,
          vx: (Math.random() - 0.5) * 0.45,
          vy: 0.75 + Math.random() * 1.25,
          alpha: 0.35 + Math.random() * 0.58,
          phase: Math.random() * Math.PI * 2,
        });
      } else if (weather === "partly_cloudy") {
        particles.push({
          x: Math.random() * window.innerWidth,
          y: Math.random() * window.innerHeight * 0.36,
          r: 70 + Math.random() * 110,
          vx: 0.35 + Math.random() * 0.40,
          vy: 0,
          alpha: 0.08 + Math.random() * 0.07,
          phase: Math.random() * Math.PI * 2,
        });
      } else if (weather === "cloudy") {
        particles.push({
          x: Math.random() * window.innerWidth,
          y: Math.random() * window.innerHeight * 0.55,
          r: 95 + Math.random() * 150,
          vx: 0.22 + Math.random() * 0.30,
          vy: 0,
          alpha: 0.045 + Math.random() * 0.05,
          phase: Math.random() * Math.PI * 2,
        });
      } else {
        // clear: floating sun-motes (day) or twinkling night stars (night)
        particles.push({
          x: Math.random() * window.innerWidth,
          y: Math.random() * window.innerHeight,
          r: 1.1 + Math.random() * 2.0,
          vx: (Math.random() - 0.5) * 0.24,
          vy: -0.18 - Math.random() * 0.25,
          alpha: 0.24 + Math.random() * 0.58,
          phase: Math.random() * Math.PI * 2,
        });
      }
    }
    if (weather === "thunder") {
      nextLightningAt = performance.now() + 900 + Math.random() * 2200;
    }
  }

  function triggerLightningStrike() {
    const W = canvas ? canvas.width : window.innerWidth;
    const H = canvas ? canvas.height : window.innerHeight;
    const startX = W * (0.14 + Math.random() * 0.72);
    const pts = [{ x: startX, y: 0 }];
    let cx = startX;
    let cy = 0;
    const steps = 8 + Math.floor(Math.random() * 5);
    for (let i = 0; i < steps; i++) {
      cx += (Math.random() - 0.5) * 72;
      cy += (H * 0.58) / steps;
      pts.push({ x: cx, y: cy });
    }
    const branch = [];
    if (pts.length > 4) {
      const b0 = pts[Math.floor(pts.length * 0.45)];
      branch.push({ x: b0.x, y: b0.y });
      branch.push({ x: b0.x + (Math.random() > 0.5 ? 55 : -55), y: b0.y + 65 });
      branch.push({ x: b0.x + (Math.random() > 0.5 ? 90 : -90), y: b0.y + 130 });
    }
    lightningBolts.push({ pts, branch, life: 1.0 });

    const flashEl = $("fx-lightning-flash");
    if (scene3d && scene3d.ready) scene3d.triggerLightning();
    if (flashEl) {
      flashEl.classList.add("strike");
      setTimeout(() => flashEl.classList.remove("strike"), 95);
      setTimeout(() => {
        if (activeWeatherVisual === "thunder") {
          flashEl.classList.add("strike");
          setTimeout(() => flashEl.classList.remove("strike"), 75);
        }
      }, 160);
    }
  }

  function animateParticles(nowMs) {
    if (ctx && canvas) {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      const { tod } = resolveEffectiveAtmo();

      // In WebGL 3D mode, sky/sun/moon/clouds/rain/snow/lightning are rendered natively inside scene3d.js
      // (strictly clipped outdoors so zero rain/snow ever leaks over the indoor room!).
      if (state.use3D && scene3d && scene3d.ready) {
        if (activeWeatherVisual === "thunder" && nowMs >= nextLightningAt) {
          triggerLightningStrike();
          nextLightningAt = nowMs + 2800 + Math.random() * 4400;
        }
        requestAnimationFrame(animateParticles);
        return;
      }

      if (activeWeatherVisual === "thunder" && nowMs >= nextLightningAt) {
        triggerLightningStrike();
        nextLightningAt = nowMs + 2600 + Math.random() * 4400;
      }

      for (const pt of particles) {
        if (activeWeatherVisual === "rain" || activeWeatherVisual === "thunder") {
          pt.x += pt.vx;
          pt.y += pt.vy;
          if (pt.y > canvas.height + 10) {
            if (Math.random() < 0.24 && splashes.length < 35) {
              splashes.push({ x: pt.x, y: canvas.height - 6 - Math.random() * 26, r: 1.5, a: 0.55 });
            }
            pt.y = -20;
            pt.x = Math.random() * (canvas.width + 180);
          }
          if (pt.x < -30) pt.x = canvas.width + 140;
          ctx.strokeStyle = activeWeatherVisual === "thunder"
            ? `rgba(203, 213, 225, ${pt.alpha})`
            : `rgba(186, 230, 253, ${pt.alpha})`;
          ctx.lineWidth = activeWeatherVisual === "thunder" ? 1.5 : 1.15;
          ctx.beginPath();
          ctx.moveTo(pt.x, pt.y);
          ctx.lineTo(pt.x + pt.vx * 1.4, pt.y + pt.len);
          ctx.stroke();
        } else if (activeWeatherVisual === "snow") {
          pt.phase += 0.028;
          pt.x += pt.vx + Math.sin(pt.phase) * 0.52;
          pt.y += pt.vy;
          if (pt.y > canvas.height + 16) { pt.y = -12; pt.x = Math.random() * canvas.width; }
          if (pt.x < -16) pt.x = canvas.width + 12;
          if (pt.x > canvas.width + 16) pt.x = -12;
          ctx.fillStyle = `rgba(240, 249, 255, ${pt.alpha})`;
          ctx.beginPath();
          ctx.arc(pt.x, pt.y, pt.r, 0, Math.PI * 2);
          ctx.fill();
        } else if (activeWeatherVisual === "partly_cloudy") {
          pt.x += pt.vx;
          if (pt.x - pt.r > canvas.width) pt.x = -pt.r;
          const grad = ctx.createRadialGradient(pt.x, pt.y, pt.r * 0.12, pt.x, pt.y, pt.r);
          grad.addColorStop(0, `rgba(255, 255, 255, ${pt.alpha})`);
          grad.addColorStop(1, "rgba(255, 255, 255, 0)");
          ctx.fillStyle = grad;
          ctx.beginPath();
          ctx.arc(pt.x, pt.y, pt.r, 0, Math.PI * 2);
          ctx.fill();
        } else if (activeWeatherVisual === "cloudy") {
          pt.x += pt.vx;
          if (pt.x - pt.r > canvas.width) pt.x = -pt.r;
          const grad = ctx.createRadialGradient(pt.x, pt.y, pt.r * 0.1, pt.x, pt.y, pt.r);
          grad.addColorStop(0, `rgba(148, 163, 184, ${pt.alpha})`);
          grad.addColorStop(1, "rgba(148, 163, 184, 0)");
          ctx.fillStyle = grad;
          ctx.beginPath();
          ctx.arc(pt.x, pt.y, pt.r, 0, Math.PI * 2);
          ctx.fill();
        } else {
          // clear: floating sun-motes or moonlight starlight
          pt.phase += 0.035;
          pt.x += pt.vx + Math.sin(pt.phase) * 0.16;
          pt.y += pt.vy;
          if (pt.y < -15) { pt.y = canvas.height + 12; pt.x = Math.random() * canvas.width; }
          const pulse = 0.4 + 0.6 * Math.sin(pt.phase * 1.6);
          ctx.fillStyle = tod === "night"
            ? `rgba(224, 242, 254, ${pt.alpha * pulse})`
            : `rgba(254, 240, 138, ${pt.alpha * pulse})`;
          ctx.beginPath();
          ctx.arc(pt.x, pt.y, pt.r, 0, Math.PI * 2);
          ctx.fill();
        }
      }

      // Rain splash ripples
      for (let i = splashes.length - 1; i >= 0; i--) {
        const sp = splashes[i];
        sp.r += 0.9;
        sp.a -= 0.035;
        if (sp.a <= 0) { splashes.splice(i, 1); continue; }
        ctx.strokeStyle = `rgba(186, 230, 253, ${sp.a})`;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.ellipse(sp.x, sp.y, sp.r * 2.2, sp.r * 0.55, 0, 0, Math.PI * 2);
        ctx.stroke();
      }

      // Forked lightning bolts
      for (let i = lightningBolts.length - 1; i >= 0; i--) {
        const b = lightningBolts[i];
        b.life -= 0.075;
        if (b.life <= 0) { lightningBolts.splice(i, 1); continue; }
        ctx.save();
        ctx.strokeStyle = `rgba(224, 242, 254, ${b.life})`;
        ctx.shadowColor = "#7dd3fc";
        ctx.shadowBlur = 18;
        ctx.lineWidth = 2.6 * b.life;
        ctx.beginPath();
        b.pts.forEach((p, idx) => (idx === 0 ? ctx.moveTo(p.x, p.y) : ctx.lineTo(p.x, p.y)));
        ctx.stroke();
        if (b.branch.length > 1) {
          ctx.lineWidth = 1.4 * b.life;
          ctx.beginPath();
          b.branch.forEach((p, idx) => (idx === 0 ? ctx.moveTo(p.x, p.y) : ctx.lineTo(p.x, p.y)));
          ctx.stroke();
        }
        ctx.restore();
      }
    }
    requestAnimationFrame(animateParticles);
  }
  requestAnimationFrame(animateParticles);

  async function resolveThemeAssetSrc(theme, rel) {
    if (!theme || !rel) return "";
    const entry = (theme.__assets || {})[rel];
    if (!entry) return "";
    if (entry.kind === "url") return entry.url || "";
    if (entry.kind === "bridge_media" && entry.path) {
      if (state.themeMediaCache[entry.path]) return state.themeMediaCache[entry.path];
      try {
        const res = await apiGet("media", { path: entry.path });
        if (res && res.data_url) {
          state.themeMediaCache[entry.path] = res.data_url;
          return res.data_url;
        }
      } catch (_e) {}
    }
    return "";
  }

  async function applyActiveTheme(theme) {
    if (!theme || theme.id === state.themeAppliedId) return;
    state.themeAppliedId = theme.id || "";
    const is3D = theme.renderer === "webgl3d" || theme.id === "neutral";
    state.use3D = is3D && Boolean(scene3d && scene3d.ready);
    const canvas3d = $("scene3d-canvas");
    const wrap2d = $("world-transform");
    if (canvas3d) canvas3d.style.display = state.use3D ? "block" : "none";
    if (wrap2d) wrap2d.classList.toggle("hidden-2d", state.use3D);
    if (state.use3D) {
      if (Array.isArray(theme.hotspots)) {
        theme.hotspots.forEach((h) => {
          const anchor = document.querySelector(`.hotspot-anchor[data-obj="${h.drawer}"]`);
          const lblEl = anchor?.querySelector(".hotspot-label");
          if (lblEl && h.label) lblEl.textContent = h.label;
        });
      }
      sync3DSceneState();
      return;
    }
    const rooms = theme.rooms || {};
    await Promise.all(["dawn", "day", "dusk", "night"].map(async (tod) => {
      const el = $(`room-${tod}`);
      const rel = rooms[tod]?.image;
      if (el && rel) {
        const u = await resolveThemeAssetSrc(theme, rel);
        if (u) el.src = u;
      }
    }));
    const idleRel = theme.character?.states?.idle?.image;
    const patRel = theme.character?.states?.pat?.image;
    if (idleRel && $("xinglan-sprite-idle")) {
      const u = await resolveThemeAssetSrc(theme, idleRel);
      if (u) $("xinglan-sprite-idle").src = u;
    }
    if (patRel && $("xinglan-sprite-pat")) {
      const u = await resolveThemeAssetSrc(theme, patRel);
      if (u) $("xinglan-sprite-pat").src = u;
    }
    const gmRel = theme.extras?.gm_terminal?.image;
    if (gmRel && $("moss-sprite-img")) {
      const u = await resolveThemeAssetSrc(theme, gmRel);
      if (u) $("moss-sprite-img").src = u;
    }
    if (Array.isArray(theme.corners)) {
      theme.corners.forEach((c) => {
        if (c && c.id && CORNER_POS[c.id] && typeof c.x === "number" && typeof c.y === "number") {
          CORNER_POS[c.id].left = `${(c.x * 100).toFixed(1)}%`;
          CORNER_POS[c.id].top = `${(c.y * 100).toFixed(1)}%`;
        }
      });
    }
    if (Array.isArray(theme.hotspots)) {
      theme.hotspots.forEach((h) => {
        const anchor = document.querySelector(`.hotspot-anchor[data-obj="${h.drawer}"]`);
        if (anchor && typeof h.x === "number" && typeof h.y === "number") {
          anchor.style.left = `${(h.x * 100).toFixed(1)}%`;
          anchor.style.top = `${(h.y * 100).toFixed(1)}%`;
          const lblEl = anchor.querySelector(".hotspot-label");
          if (lblEl && h.label) lblEl.textContent = h.label;
        }
      });
    }
  }

  function sync3DSceneState() {
    if (!scene3d || !scene3d.ready) return;
    const { tod, season, weather } = resolveEffectiveAtmo();
    const hm = state.home || {};
    const h = hm.home || {};
    const bio = ((state.overview || {}).circadian || {}).biorhythm || {};
    const placedAll = [];
    (hm.corners || []).forEach((c) => {
      (c.placed_items || []).forEach((p) => placedAll.push({ location: c.id, name: p.display_name }));
    });
    scene3d.syncState({
      tod,
      season,
      weather,
      windowState: h.window_state || "closed",
      hvacMode: h.hvac_mode || "auto",
      isSleeping: Boolean(bio.is_sleeping),
      comfortBand: h.climate_comfort || "comfortable",
      corner: h.current_corner || "bed_nook",
      placedDecor: placedAll,
      deskCount: (hm.desk_items || []).length,
    });
  }

  function syncAtmosphereUI() {
    const { tod, season, weather } = resolveEffectiveAtmo();
    if (weather !== activeWeatherVisual || particles.length === 0) {
      activeWeatherVisual = weather;
      initParticles(weather);
    }
    document.documentElement.setAttribute("data-tod", tod);
    document.documentElement.setAttribute("data-season", season);
    document.documentElement.setAttribute("data-weather", weather);
    document.documentElement.setAttribute("data-renderer", state.use3D ? "webgl3d" : "2d");
    sync3DSceneState();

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
    document.querySelectorAll("[data-set-weather]").forEach((b) => {
      b.classList.toggle("active-atmo", b.getAttribute("data-set-weather") === state.weatherOverride);
    });
  }

  // =========================================================================
  // 2. WebGL 3D Sandbox Engine + Orbit/Zoom Controls (with 2D Theme Fallback)
  // =========================================================================
  const viewport = $("viewport");
  const worldEl = $("world-transform");
  const zoomReadout = $("zoom-readout");
  const scene3dCanvas = $("scene3d-canvas");
  let scene3d = null;
  state.use3D = true;

  function apply3DOverlayProjection(proj) {
    if (!state.use3D || !proj) return;
    if (proj.hotspots) {
      Object.entries(proj.hotspots).forEach(([id, pt]) => {
        const el = document.querySelector(`.hotspot-anchor[data-obj="${id}"]`);
        if (el && pt) {
          el.style.left = `${pt.x.toFixed(1)}px`;
          el.style.top = `${pt.y.toFixed(1)}px`;
        }
      });
    }
    const actorEl = $("xinglan-actor");
    if (actorEl && proj.actor) {
      actorEl.style.left = `${proj.actor.x.toFixed(1)}px`;
      actorEl.style.top = `${proj.actor.y.toFixed(1)}px`;
    }
  }

  if (scene3dCanvas && typeof window.InnerHabitat3D === "function") {
    scene3d = new window.InnerHabitat3D(scene3dCanvas, { onOverlayUpdate: apply3DOverlayProjection });
    if (scene3d.ready) {
      state.use3D = true;
      document.documentElement.setAttribute("data-renderer", "webgl3d");
      window.__innerHabitat3D = scene3d;
    } else {
      state.use3D = false;
      document.documentElement.setAttribute("data-renderer", "2d");
      if ($("webgl-fallback")) $("webgl-fallback").hidden = false;
    }
  } else {
    state.use3D = false;
    document.documentElement.setAttribute("data-renderer", "2d");
    if ($("webgl-fallback")) $("webgl-fallback").hidden = false;
  }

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
    if (state.use3D && scene3d && scene3d.ready) {
      if (zoomReadout) zoomReadout.textContent = `${scene3d.getZoomPercent()}%`;
      return;
    }
    if (!worldEl) return;
    worldEl.style.transition = smooth ? "transform 0.36s cubic-bezier(.22,1,.36,1)" : "none";
    worldEl.style.transform = `translate(${panX}px, ${panY}px) scale(${scale})`;
    if (zoomReadout) zoomReadout.textContent = `${Math.round(scale * 100)}%`;
  }
  applyTransform();

  function zoomAt(factor, clientX, clientY) {
    if (state.use3D && scene3d && scene3d.ready) {
      scene3d.zoomBy(factor);
      if (zoomReadout) zoomReadout.textContent = `${scene3d.getZoomPercent()}%`;
      return;
    }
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

  let lastMoveX = 0;
  let lastMoveY = 0;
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
      lastMoveX = e.clientX;
      lastMoveY = e.clientY;
      dragOriginX = panX;
      dragOriginY = panY;
    });
  }
  window.addEventListener("pointermove", (e) => {
    if (!isDragging) return;
    if ((e.buttons & 1) === 0) { stopDrag(); return; }
    const dx = e.clientX - dragStartX;
    const dy = e.clientY - dragStartY;
    const stepX = e.clientX - lastMoveX;
    const stepY = e.clientY - lastMoveY;
    lastMoveX = e.clientX;
    lastMoveY = e.clientY;
    movedDist = Math.hypot(dx, dy);
    if (movedDist > 4) {
      viewport?.classList.add("dragging");
      if (state.use3D && scene3d && scene3d.ready) {
        scene3d.orbitBy(-stepX * 0.0072, stepY * 0.0055);
      } else {
        panX = dragOriginX + dx;
        panY = dragOriginY + dy;
        applyTransform();
      }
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
    const host = $("overlay-3d") || $("island-stage");
    if (!actor || !host) return;
    const fx = document.createElement("div");
    fx.className = "float-fx";
    fx.textContent = emoji;
    fx.style.left = actor.style.left;
    fx.style.top = `calc(${actor.style.top} - 68px)`;
    host.appendChild(fx);
    setTimeout(() => fx.remove(), 1150);
  }

  function showPatSpriteBriefly() {
    if (scene3d && scene3d.ready) scene3d.triggerPat();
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

    if ($("version-badge")) $("version-badge").textContent = `v${ov.version || "0.21.5-alpha"}`;
    const ext = ov.extractor || {};
    const presProto = ((ov.presence || {}).protocol) || {};
    const protoStatus = String(presProto.status || "online");
    const protoOnline = !["ws_disconnected", "qq_offline", "adapter_error", "offline"].includes(protoStatus);
    const protoLabel = String(presProto.adapter_label || presProto.platform_type || "协议端");
    const healthDot = $("health-dot");
    if (healthDot) {
      healthDot.className = protoOnline ? "dot ok" : "dot err";
      healthDot.title = `${protoLabel}${protoOnline ? "在线" : "离线"} (${presProto.detail || protoStatus}) · ${ext.available ? `CoT评估正常(${ext.provider_id})` : `CoT评估未就绪(${ext.warning || ext.source})`}`;
    }
    if ($("sync-pill")) $("sync-pill").textContent = ov.now_str ? `同步 ${ov.now_str.slice(11, 16)}` : "在线";
    const extLabel = $("extractor-label");
    if (extLabel) {
      extLabel.textContent = ext.available ? `CoT:${ext.provider_id}` : "⚠️ CoT未就绪";
      extLabel.classList.toggle("warn-txt", !ext.available);
      extLabel.title = ext.available ? `评估模型正常 (${ext.source})` : (ext.warning || "辅助评估模型不可用");
    }

    if ($("hud-stomach")) $("hud-stomach").textContent = `${Math.round(Number(phys.stomach_load || 0) * 100)}%`;
    if ($("hud-hydro")) $("hud-hydro").textContent = `${Math.round(Number(phys.hydration || 0) * 100)}%`;
    if ($("hud-energy")) $("hud-energy").textContent = `${Math.round(Number(bio.social_energy || 0) * 100)}%`;

    const fmtShortDur = (sec) => {
      const s = Math.max(0, Math.round(Number(sec || 0)));
      if (s >= 3600) return `${Math.floor(s / 3600)}h${Math.floor((s % 3600) / 60)}m`;
      if (s >= 60) return `${Math.ceil(s / 60)}m`;
      return `${s}s`;
    };
    const effs = (phys.active_effects || []).filter((e) => Number(e.duration_sec || 0) > 0);
    let subTxt = "✨ 身心平稳";
    if (effs.length) {
      const top = effs[0];
      subTxt = `${top.icon || "✨"} ${top.name} ${top.tier_label || "I"} (${fmtShortDur(top.duration_sec)})`;
      if (effs.length > 1) subTxt += ` +${effs.length - 1}`;
    } else if (Number(loads.alcohol || 0) >= 6) subTxt = `🍷 微醺 ${Math.round(loads.alcohol)}ml`;
    else if (Number(loads.caffeine || 0) >= 20) subTxt = `⚡ 咖啡因 ${Math.round(loads.caffeine)}mg`;
    else if (Number(loads.theanine || 0) >= 18) subTxt = `🍵 茶氨酸 ${Math.round(loads.theanine)}mg`;
    if ($("hud-sub-pill")) {
      $("hud-sub-pill").textContent = subTxt;
      $("hud-sub-pill").title = effs.length
        ? effs.map((e) => `${e.icon || ""} ${e.name} ${e.tier_label} (${fmtShortDur(e.duration_sec)})：${e.cue_text || ""}`).join("\n")
        : "当前无活跃饮食状态效果";
    }

    const fav = (rel.relations || []).find((r) => r.stage === "偏爱") || (rel.relations || [])[0];
    if ($("hud-fav-pill")) {
      if (fav) {
        const rawName = String(fav.display_name || "伙伴");
        const shortName = rawName.split(/[-–—，,|｜]/)[0].trim().slice(0, 10) || rawName.slice(0, 10);
        $("hud-fav-pill").textContent = `💛 ${shortName} (${fav.stage})`;
        $("hud-fav-pill").title = `${rawName} · ${fav.stage}`;
      } else {
        $("hud-fav-pill").textContent = "💛 暂无亲密羁绊";
      }
    }

    const personaName = ov.persona_name || "星伴";
    const worldName = ov.world_name || `${personaName}的生活小屋`;
    if ($("brand-title-text")) $("brand-title-text").textContent = worldName;
    if ($("doc-title")) $("doc-title").textContent = `InnerHabitat · ${worldName}`;

    const corner = h.current_corner || "bed_nook";
    const pos = CORNER_POS[corner] || CORNER_POS.bed_nook;
    const actor = $("xinglan-actor");
    if (actor) {
      actor.style.left = pos.left;
      actor.style.top = pos.top;
    }
    if ($("actor-loc-tag")) $("actor-loc-tag").textContent = `★ ${personaName} · ${pos.name}`;

    const todMap = { dawn: "🌅 清晨", day: "☀️ 白日", dusk: "🌇 黄昏", night: "🌙 夜间" };
    const seasonLabelMap = { spring: "春", summer: "夏", autumn: "秋", winter: "冬" };
    const weatherIconMap = { clear: "☀️ 晴", partly_cloudy: "⛅ 多云", cloudy: "☁️ 阴", rain: "🌧️ 雨", thunder: "⛈️ 雷雨", snow: "❄️ 雪" };
    const { tod, season, weather } = resolveEffectiveAtmo();
    if ($("top-subtitle")) {
      const wTag = w.weather_label || weatherIconMap[weather] || "";
      const inT = h.indoor_temp_c != null ? ` · 屋内 ${h.indoor_temp_c}°C` : "";
      $("top-subtitle").textContent = `${todMap[tod] || "🌙"} · ${w.city_label || "晴风湾"} · ${seasonLabelMap[season] || w.season_zh || "冬"}季 ${w.temp_c ?? "—"}°C ${wTag}${inT} · 穿「${wd.name || "居家服"}」· 在${pos.name}`;
    }
    sync3DSceneState();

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
  // 4. All 9 Physical Object Drawers (100% Backend Parity: All 50+ Actions)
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
    const circ = ov.circadian || {};
    const bio = circ.biorhythm || {};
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
      const ings = hm.ingredient_items || [];
      const recipes = hm.recipes || [];
      const gallery = hm.crafted_gallery || [];
      const rules = hm.supply_rules || [];
      const cat = hm.item_catalog || [];

      let kBody = "";
      if (state.kitchenSub === "pantry") {
        kBody = `
          <div class="sub-glass">
            <h4><span>🍽️ 桌面 & 🧊 小冰箱食物 (${desk.length + pantry.length})</span></h4>
            ${[...desk, ...pantry].map((it) => `
              <div class="item-row" style="flex-direction:column;align-items:stretch;">
                <div style="display:flex;justify-content:space-between;gap:8px;">
                  <strong>${esc(it.display_name)}</strong>
                  <span class="muted-txt">${esc(it.location)} · 余 ${esc(it.servings_remaining)}/${esc(it.servings_total)} 份</span>
                </div>
                <div class="muted-txt">${esc(it.provenance || "")}</div>
                <div class="form-row">
                  ${it.affordances?.includes("drink") ? `<button class="glass-btn small cta" data-consume="${esc(it.event_id)}" data-cact="drink" type="button">喝一口</button>` : `<button class="glass-btn small cta" data-consume="${esc(it.event_id)}" data-cact="eat" type="button">吃一口</button>`}
                  ${it.location !== "pantry" ? `<button class="glass-btn small" data-pantry-eid="${esc(it.event_id)}" type="button">存冰箱</button>` : ""}
                  <select data-place-sel="${esc(it.event_id)}" style="padding:3px 6px;font-size:11px;">
                    ${PLACEABLE_SURFACES.map(([sk, sl]) => `<option value="${sk}">摆到:${sl}</option>`).join("")}
                  </select>
                  <button class="glass-btn small" data-place-eid="${esc(it.event_id)}" type="button">摆放</button>
                  <button class="glass-btn small" data-consume="${esc(it.event_id)}" data-cact="discard" type="button">收起</button>
                </div>
              </div>
            `).join("") || '<div class="muted-txt">桌面与茶水角暂无食物</div>'}
          </div>
          <div class="sub-glass">
            <h4><span>🎁 快速投喂进小屋（含违禁拦截 & 物性解析）</span></h4>
            <div class="form-row">
              <input type="text" id="feed-name" value="冰镇青梅酒" placeholder="物品名" style="flex:1;min-width:120px;" />
              <select id="feed-cat">
                <option value="auto">自动归类</option>
                <option value="pantry">存小冰箱</option>
                <option value="ingredient">存原料箱</option>
                <option value="instant">放桌面即时吃</option>
                <option value="decor">摆件/纪念品</option>
              </select>
            </div>
            <div class="form-row" style="margin-top:6px;">
              <select id="feed-temp">
                <option value="auto">温度自动</option>
                <option value="hot">热</option>
                <option value="warm">温</option>
                <option value="cold">冰凉</option>
                <option value="none">常温</option>
              </select>
              <input type="number" id="feed-serv" value="3" min="1" max="30" style="width:62px;" title="份数" />
              <label class="muted-txt"><input type="checkbox" id="feed-storable" /> 可长期储藏</label>
              <button class="glass-btn small cta" id="btn-send-feed" type="button">送进小屋</button>
            </div>
            <div style="margin-top:6px;">
              ${["红茶茶叶", "鲜牛奶", "蜂蜜", "新鲜草莓", "低筋面粉", "黄油", "海盐", "漂流贝壳", "丝带", "星砂瓶"].map((q) => `<button class="chip-act" data-quick-ing="${esc(q)}" type="button">+囤 ${esc(q)}</button>`).join("")}
            </div>
          </div>
        `;
      } else if (state.kitchenSub === "craft") {
        kBody = `
          <div class="sub-glass">
            <h4><span>🍲 2~4 槽位混搭合成台 (仿饥荒/星露谷)</span><span>已选 ${state.craftSlots.length}/4</span></h4>
            <div>
              ${ings.map((it) => {
                const c = state.craftSlots.filter((x) => x === it.event_id).length;
                return `<button class="chip-act ${c > 0 ? "on" : ""}" data-slot-toggle="${esc(it.event_id)}" type="button">${esc(it.display_name)} (${it.servings_remaining})${c > 0 ? ` ×${c}` : ""}</button>`;
              }).join("") || '<span class="muted-txt">先去投喂区囤些原料吧</span>'}
            </div>
            <div class="form-row" style="margin-top:8px;">
              <button class="glass-btn small" id="btn-slot-clear" type="button">清空槽位</button>
              <button class="glass-btn small cta" id="btn-slot-craft" type="button">✨ 槽位开火合成</button>
              <button class="glass-btn small" id="btn-craft-auto" type="button">自动合成</button>
            </div>
          </div>
          <div class="sub-glass">
            <h4><span>📜 配方图鉴 (${recipes.length})</span><label class="muted-txt"><input type="checkbox" id="craft-render-chk" /> 顺便生图</label></h4>
            ${recipes.map((r) => `
              <div class="item-row">
                <div>
                  <strong>${esc(r.name)}</strong> <span class="muted-txt">(${r.craftable ? "材料齐备" : "缺料"})</span>
                  <div class="muted-txt">${esc(r.description_zh)}</div>
                </div>
                <div class="form-row">
                  <button class="glass-btn small ${r.craftable ? "cta" : ""}" data-craft-run="${esc(r.recipe_id)}" type="button">制作</button>
                  ${r.is_custom ? `<button class="glass-btn small" data-rec-del="${esc(r.recipe_id)}" type="button">删</button>` : ""}
                </div>
              </div>
            `).join("")}
            <div class="form-row" style="margin-top:8px;padding-top:8px;border-top:1px dashed var(--subglass-border);">
              <input type="text" id="rec-name" placeholder="新配方名" style="width:96px;" />
              <input type="text" id="rec-tags" placeholder="标签如 tea:1,fruit:1" style="flex:1;" />
              <select id="rec-kind"><option value="food">食物</option><option value="drink">饮品</option><option value="decor">摆件</option><option value="outfit">服饰</option></select>
              <input type="text" id="rec-out" placeholder="成品名" style="width:96px;" />
              <input type="number" id="rec-serv" value="2" min="1" max="20" style="width:54px;" />
              <button class="glass-btn small cta" id="btn-rec-add" type="button">新增配方</button>
            </div>
          </div>
          ${gallery.length ? `
          <div class="sub-glass">
            <h4><span>🖼️ 手作成品图鉴</span></h4>
            ${gallery.slice(0, 4).map((g) => `
              <div style="margin-bottom:8px;">
                <strong>${esc(g.display_name)}</strong> <span class="muted-txt">${esc(g.provenance)}</span>
                ${g.thumb_data_url ? `<img class="media-thumb" src="${g.thumb_data_url}" data-zoom-src="${g.thumb_data_url}" data-zoom-path="${esc(g.image_path)}" data-zoom-title="${esc(g.display_name)}" draggable="false" />` : `<div style="margin-top:4px;"><button class="glass-btn small" data-craft-render="${esc(g.event_id)}" data-craft-name="${esc(g.display_name)}" type="button">渲染效果图</button></div>`}
              </div>
            `).join("")}
          </div>` : ""}
        `;
      } else if (state.kitchenSub === "supply") {
        kBody = `
          <div class="sub-glass">
            <h4>
              <span>⏰ 定时补给排班 (${rules.length})</span>
              <div class="form-row">
                <button class="glass-btn small" id="btn-sup-tick" type="button">巡检触发</button>
                <button class="glass-btn small cta" id="btn-sup-preset" type="button">导入推荐预设</button>
              </div>
            </h4>
            ${rules.map((r) => `
              <div class="item-row">
                <div>
                  <strong>${esc(r.title)}</strong> <span class="muted-txt">${esc(r.trigger_type)}=${esc(r.trigger_value)}</span>
                  <div class="muted-txt">${esc(r.display_name)} ×${r.servings} → ${esc(r.location)}</div>
                </div>
                <div class="form-row">
                  <button class="glass-btn small ${r.enabled ? "cta" : ""}" data-sup-toggle="${esc(r.rule_id)}" type="button">${r.enabled ? "启用" : "暂停"}</button>
                  <button class="glass-btn small" data-sup-run="${esc(r.rule_id)}" type="button">补一份</button>
                  <button class="glass-btn small" data-sup-del="${esc(r.rule_id)}" type="button">删</button>
                </div>
              </div>
            `).join("") || '<div class="muted-txt">暂无补给规则</div>'}
            <div class="form-row" style="margin-top:8px;padding-top:8px;border-top:1px dashed var(--subglass-border);">
              <input type="text" id="sup-title" value="晚安热牛奶" placeholder="规则名" style="width:92px;" />
              <select id="sup-type">
                <option value="daily_time">每日(HH:MM)</option>
                <option value="interval_hours">隔N小时</option>
                <option value="low_vital_fallback">低水分/饱腹兜底</option>
              </select>
              <input type="text" id="sup-val" value="22:00" style="width:86px;" />
              <input type="text" id="sup-item" value="热牛奶" style="width:88px;" />
              <input type="number" id="sup-serv" value="2" min="1" max="30" style="width:52px;" />
              <select id="sup-loc"><option value="pantry">冰箱</option><option value="ingredient_box">原料箱</option><option value="desk">桌面</option></select>
              <button class="glass-btn small cta" id="btn-sup-add" type="button">新增规则</button>
            </div>
          </div>
        `;
      } else {
        const editItem = state.editingCatalogKey ? cat.find((x) => x.item_key === state.editingCatalogKey) : null;
        const peEdit = (editItem && editItem.phys_effects) || {};
        kBody = `
          ${editItem ? `
          <div class="sub-glass">
            <h4><span>✏️ 编辑物性：${esc(editItem.item_key)}</span><button class="glass-btn small" id="btn-cat-cancel" type="button">取消</button></h4>
            <div class="form-row">
              <label class="muted-txt">咖啡因 <input type="number" id="cat-caf" value="${Number(peEdit.caffeine || 0)}" style="width:62px;" /></label>
              <label class="muted-txt">茶氨酸 <input type="number" id="cat-thea" value="${Number(peEdit.theanine || 0)}" style="width:62px;" /></label>
              <label class="muted-txt">酒精ml <input type="number" id="cat-alc" value="${Number(peEdit.alcohol || 0)}" style="width:62px;" /></label>
              <label class="muted-txt">糖g <input type="number" id="cat-sug" value="${Number(peEdit.sugar || 0)}" style="width:62px;" /></label>
            </div>
            <div class="form-row" style="margin-top:6px;">
              <label class="muted-txt"><input type="checkbox" id="cat-ined" ${editItem.inedible ? "checked" : ""} /> 不可食用</label>
              <input type="text" id="cat-reason" value="${esc(editItem.gm_reasoning || "")}" placeholder="物性说明" style="flex:1;" />
              <button class="glass-btn small cta" id="btn-cat-save" type="button">保存词典</button>
            </div>
          </div>` : ""}
          <div class="sub-glass">
            <h4><span>📖 GM 现实物性词典 (${cat.length} 条 · 点击可修订)</span></h4>
            ${cat.slice(0, 20).map((c) => `
              <div class="item-row">
                <div>
                  <strong>${esc((c.display_aliases || [])[0] || c.item_key)}</strong> <span class="muted-txt">[${esc(c.source)}]</span>
                  <div class="muted-txt">${esc(c.gm_reasoning || "")}</div>
                </div>
                <button class="glass-btn small" data-cat-edit="${esc(c.item_key)}" type="button">编辑</button>
              </div>
            `).join("")}
          </div>
        `;
      }

      bodyEl.innerHTML = `
        <div class="sub-tabs">
          <button class="chip-act ${state.kitchenSub === "pantry" ? "on" : ""}" data-k-sub="pantry" type="button">投喂与冰箱</button>
          <button class="chip-act ${state.kitchenSub === "craft" ? "on" : ""}" data-k-sub="craft" type="button">工坊与配方</button>
          <button class="chip-act ${state.kitchenSub === "supply" ? "on" : ""}" data-k-sub="supply" type="button">定时补给</button>
          <button class="chip-act ${state.kitchenSub === "catalog" ? "on" : ""}" data-k-sub="catalog" type="button">物性词典</button>
        </div>
        ${kBody}
      `;
    } else if (key === "moss") {
      titleEl.textContent = "🔴 GM · 空间观测与调度终端";
      const gmSrc = $("moss-sprite-img")?.src || "./themes/neutral/assets/gm_terminal.svg";
      const opTitle = ov.operator_title || "管理员";
      const tele = gm.telemetry || {};
      const inj = tele.inject || {};
      const aff24 = tele.affect_24h || {};
      const logs = tele.logs || {};
      const gmm = gm.gm_model || {};
      const charts = ov.charts || {};
      const proposals = gm.proposals || [];
      const issues = gm.issues || [];
      const obs = gm.observations || [];
      const obsPg = gm.obs_pagination || {};
      const dialog = gm.dialog || [];

      let tabBody = "";
      if (state.mossSub === "telemetry") {
        const turns = groupGmTurns(dialog);
        const curSteps = Number(gmm.max_steps || 16);
        const stepOpts = Array.from(new Set([8, 12, 16, 24, 32, 40, curSteps])).sort((a, b) => a - b);
        const activeIdx = state.gmActiveTurnIdx && state.gmActiveTurnIdx <= turns.length ? state.gmActiveTurnIdx : turns.length;

        tabBody = `
          <div class="sub-glass">
            <h4><span>24h 情感轨迹 & 方向分布</span><span class="glass-pill mini">截断 ${Math.round((inj.trim_rate || 0) * 100)}% · LOG ${logs.error_count || 0}错</span></h4>
            ${C.renderAffectSeriesSVG ? C.renderAffectSeriesSVG(charts.affect_series || []) : ""}
            <div style="margin-top:8px;">${C.renderDirectionDonutSVG ? C.renderDirectionDonutSVG(charts.direction_counts_24h || {}) : ""}</div>
          </div>

          <div class="sub-glass">
            <h4>
              <span>🧠 GM 顾问对谈 (11 工具 · 上限 ${curSteps} 步)</span>
              <div class="form-row">
                <button class="glass-btn small" id="btn-gm-patrol" type="button">立即体检</button>
                <button class="glass-btn small" id="btn-gm-clear" type="button">清空</button>
              </div>
            </h4>
            <div class="form-row" style="margin-bottom:6px;">
              <select id="gm-model-sel" style="flex:1;min-width:130px;">
                <option value="">跟随评估器 (${esc(gmm.active_provider_id || "未设")})</option>
                ${(gmm.available_providers || []).map((p) => `<option value="${esc(p)}" ${p === gmm.configured_provider_id ? "selected" : ""}>${esc(p)}</option>`).join("")}
              </select>
              <select id="gm-steps-sel" title="单轮工具调用最大步数上限 (gm_max_steps)" style="width:94px;">
                ${stepOpts.map((n) => `<option value="${n}" ${n === curSteps ? "selected" : ""}>上限 ${n} 步</option>`).join("")}
              </select>
              <button class="glass-btn small" id="btn-gm-model-save" type="button">保存设置</button>
            </div>
            <div style="margin-bottom:6px;">
              ${["排查近24小时的截断率和正负向情绪比例", "模拟此刻对管理员私聊会注入什么内景块", "查最近日志有没有报错或异常"].map((pr) => `<button class="chip-act" data-gm-preset="${esc(pr)}" type="button">${esc(pr.slice(0, 10))}…</button>`).join("")}
            </div>
            ${turns.length ? `
              <div class="gm-turn-bar">
                <button class="glass-btn small" id="btn-gm-prev-turn" type="button" title="上一轮">↑</button>
                <select id="gm-turn-jump">
                  ${turns.map((t) => `<option value="${t.idx}" ${t.idx === activeIdx ? "selected" : ""}>第 ${t.idx}/${turns.length} 轮 · ${esc(t.timeStr)} · ${esc(t.preview)}</option>`).join("")}
                </select>
                <button class="glass-btn small" id="btn-gm-next-turn" type="button" title="下一轮">↓</button>
                <button class="glass-btn small cta" id="btn-gm-bottom" type="button" title="跳到最新消息">↓ 最新</button>
              </div>` : ""}
            <div class="gm-chat-stage">
              <div class="gm-chat-viewport">
                <div class="gm-chat-box" id="gm-chat-box">
                  ${turns.map((t) => `
                    <div class="gm-turn" id="gm-turn-${t.idx}" data-turn-idx="${t.idx}">
                      <div class="gm-turn-tag">
                        <span>第 ${t.idx} 轮对话</span>
                        <span>${esc(t.timeStr || "")}</span>
                      </div>
                      ${t.messages.map((m) => {
                        const traceTxt = m.role === "user" ? "" : formatTraceSummary(m.tool_traces);
                        return `<div class="gm-msg ${m.role === "user" ? "user" : "assistant"}"><strong>${m.role === "user" ? esc(opTitle) : "GM 观测终端"}</strong> · ${esc(m.time_str || "")}\n${esc(m.content)}${traceTxt ? `<div class="gm-trace-badge">${esc(traceTxt)}</div>` : ""}</div>`;
                      }).join("")}
                    </div>
                  `).join("") || '<div class="muted-txt">向 GM 观测终端提问：排查注入截断、CoT 评估或发起运维提案。</div>'}
                </div>
                ${turns.length ? `<button class="gm-float-bottom hidden" id="btn-gm-float-bottom" type="button">↓ 回到底端</button>` : ""}
              </div>
              ${turns.length ? `
                <nav class="gm-turn-rail" id="gm-turn-rail" aria-label="对话轮次定位条">
                  ${turns.map((t) => `<button class="gm-rail-dot ${t.idx === activeIdx ? "active" : ""}" data-rail-turn="${t.idx}" title="第 ${t.idx} 轮 (${esc(t.timeStr)}): ${esc(t.preview)}" type="button">${t.idx}</button>`).join("")}
                </nav>` : ""}
            </div>
            <div class="form-row" style="margin-top:8px;">
              <input type="text" id="gm-chat-input" placeholder="问 GM 观测终端任何运行状况或参数建议…" style="flex:1;" ${state.gmBusy ? "disabled" : ""} />
              <button class="glass-btn small cta" id="btn-gm-send" type="button" ${state.gmBusy ? "disabled" : ""}>${state.gmBusy ? "算力推演中…" : "发送"}</button>
            </div>
          </div>

          ${proposals.length ? `
          <div class="sub-glass">
            <h4><span>Phase 3 · GM 受控提案确认卡</span></h4>
            ${proposals.slice(0, 6).map((pr) => `
              <div class="item-row" style="flex-direction:column;align-items:stretch;">
                <div><strong>${esc(pr.title)}</strong> <span class="muted-txt">[${esc(pr.status)}]</span></div>
                <div class="muted-txt">${esc(pr.summary)}</div>
                ${pr.status === "pending" ? `<div class="form-row"><button class="glass-btn small cta" data-gm-prop-ok="${esc(pr.proposal_id)}" type="button">确认应用</button><button class="glass-btn small" data-gm-prop-no="${esc(pr.proposal_id)}" type="button">忽略</button></div>` : `<div class="muted-txt">${esc(pr.result_msg || "")}</div>`}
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
              <label class="muted-txt">慢半衰期(h) <input type="number" id="sb-slow" value="36" step="4" style="width:64px;" /></label>
              <label class="muted-txt">滞回阈值 <input type="number" id="sb-hyst" value="0.55" step="0.05" style="width:64px;" /></label>
            </div>
            <button class="glass-btn cta" id="btn-gm-sandbox" type="button" style="width:100%;">🧪 运行纯内存沙盒回放对比</button>
            ${sb && sb.turns_replayed ? `
              <div style="margin-top:10px;line-height:1.6;">
                <div>正面表达：<strong>${Math.round(sb.baseline.positive_express_ratio * 100)}% → ${Math.round(sb.candidate.positive_express_ratio * 100)}%</strong></div>
                <div>仅留分寸：<strong>${Math.round(sb.baseline.tone_only_ratio * 100)}% → ${Math.round(sb.candidate.tone_only_ratio * 100)}%</strong></div>
                <div>峰值负载 / 连续负向：<strong>${sb.baseline.peak_allostatic_load} → ${sb.candidate.peak_allostatic_load} (${sb.candidate.max_neg_streak}轮)</strong></div>
              </div>` : '<div class="muted-txt" style="margin-top:8px;">绝不修改线上数据，可在真实历史记录上预演参数改动。</div>'}
          </div>
        `;
      } else if (state.mossSub === "cot") {
        const pgEv = ev.pagination || {};
        const digestList = Array.isArray(ev.digests) ? ev.digests : [];
        const peerList = Array.isArray(ev.peer_contexts) ? ev.peer_contexts : [];
        const auditList = Array.isArray(ev.audits) ? ev.audits : [];
        const digTotal = pgEv.digests?.total ?? digestList.length;
        const peerTotal = pgEv.peers?.total ?? peerList.length;
        const audTotal = pgEv.audits?.total ?? auditList.length;

        let cList = "";
        if (state.cotSub === "digests") {
          cList = `
            <div class="form-row" style="margin-bottom:6px;">
              <select id="digest-mode-sel">
                <option value="all" ${state.query.digest_mode === "all" ? "selected" : ""}>全部轨 (all)</option>
                <option value="cot" ${state.query.digest_mode === "cot" ? "selected" : ""}>仅 CoT 明文 (cot)</option>
                <option value="overt_appraisal" ${state.query.digest_mode === "overt_appraisal" ? "selected" : ""}>仅语境兜底 (overt)</option>
              </select>
            </div>
            ${digestList.map((d) => {
              const concerns = (d.salient_concerns || [])
                .map((c) => `<li><strong>[${esc(DIR_ZH[c.direction] || c.direction)}]</strong> ${esc(c.concern)} <span class="muted-txt">(${esc(c.anchor)})</span></li>`)
                .join("");
              return `
                <div class="item-row" style="flex-direction:column;align-items:stretch;">
                  <div style="display:flex;justify-content:space-between;gap:6px;flex-wrap:wrap;">
                    <strong>#${esc(d.turn_seq)} · ${esc((d.actor || {}).name || "未知")}</strong>
                    <span class="muted-txt">${esc(d.evidence_mode)} · ${esc(d.time_str || "")}${d.kept_silent ? " · 沉默" : ""}${d.is_autonomous ? " · 自主" : ""}</span>
                  </div>
                  ${concerns ? `<ul style="margin:4px 0 3px 16px;padding:0;font-size:11.8px;">${concerns}</ul>` : '<div class="muted-txt">本轮情绪中性无显著张力</div>'}
                  ${d.other_intent_tom || d.stance_hint ? `<div class="muted-txt">ToM: ${esc(d.other_intent_tom || "—")} ｜ 分寸: ${esc(d.stance_hint || "—")}</div>` : ""}
                </div>
              `;
            }).join("") || '<div class="muted-txt">当前筛选条件下暂无评估摘要</div>'}
            ${pagerHtml("digests", pgEv.digests, "轮评估")}
          `;
        } else if (state.cotSub === "peers") {
          cList = (peerList.map((p) => `
            <div class="item-row" style="flex-direction:column;align-items:stretch;">
              <div style="display:flex;justify-content:space-between;gap:6px;">
                <strong>${esc(p.umo)}</strong>
                <span class="muted-txt">${esc(p.actor_id)} · ${esc(p.time_str || "")}</span>
              </div>
              <div class="muted-txt">ToM：${esc(p.other_intent_tom || "—")}</div>
              <div class="muted-txt">分寸：${esc(p.stance_hint || "—")}${p.last_expectation ? ` ｜ 预期：${esc(p.last_expectation)}` : ""}</div>
            </div>
          `).join("") || '<div class="muted-txt">暂无会话分寸隔离快照</div>') + pagerHtml("peers", pgEv.peers, "条会话");
        } else {
          cList = (auditList.map((a) => `
            <div class="item-row" style="flex-direction:column;align-items:stretch;">
              <div style="display:flex;justify-content:space-between;gap:6px;">
                <strong>seq=${esc(a.turn_seq)} · ${a.accepted ? "✓已提交" : `✕拒绝(${esc(a.reject_reason)})`}</strong>
                <span class="muted-txt">${esc(a.evidence_mode)} · ${esc(a.time_str || "")}</span>
              </div>
              <div class="muted-txt">${esc(a.umo || "")}</div>
            </div>
          `).join("") || '<div class="muted-txt">暂无并发审计记录</div>') + pagerHtml("audits", pgEv.audits, "条审计");
        }
        tabBody = `
          <div class="sub-glass">
            <div class="sub-tabs">
              <button class="chip-act ${state.cotSub === "digests" ? "on" : ""}" data-cot-sub="digests" type="button">评估摘要 (${digTotal})</button>
              <button class="chip-act ${state.cotSub === "peers" ? "on" : ""}" data-cot-sub="peers" type="button">多群隔离 (${peerTotal})</button>
              <button class="chip-act ${state.cotSub === "audits" ? "on" : ""}" data-cot-sub="audits" type="button">CAS 审计 (${audTotal})</button>
            </div>
            ${cList}
          </div>
        `;
      } else {
        const trigZh = { anomaly: "异常触发", daily: "每日巡检", manual: "手动体检" };
        const hlColor = { healthy: "#22c55e", attention: "#f59e0b", degraded: "#ef4444" };
        tabBody = `
          <div class="sub-glass">
            <h4>
              <span>Issue 提案 (${gm.issues_total || 0})</span>
              <select id="gm-iss-filter">
                <option value="all" ${state.query.gm_issue_status === "all" ? "selected" : ""}>全部</option>
                <option value="active" ${state.query.gm_issue_status === "active" ? "selected" : ""}>待处理</option>
                <option value="resolved" ${state.query.gm_issue_status === "resolved" ? "selected" : ""}>已解决</option>
              </select>
            </h4>
            ${issues.map((is) => {
              const showBrief = state.gmExportBrief && state.gmExportIssueId === is.issue_id;
              return `
                <div class="item-row" style="flex-direction:column;align-items:stretch;">
                  <div><strong>${esc(is.title)}</strong> <span class="muted-txt">[${esc(is.severity)} · ${esc(is.status)}] · ${esc(is.last_seen_str || "")}</span></div>
                  <div class="muted-txt">${esc((is.diagnosis || "").slice(0, 180))}</div>
                  <div class="form-row">
                    ${is.status !== "resolved" ? `<button class="glass-btn small" data-gm-iss="${esc(is.issue_id)}:resolved" type="button">标记已解决</button>` : ""}
                    <button class="glass-btn small ${showBrief ? "cta" : ""}" data-gm-export="${esc(is.issue_id)}" type="button">${showBrief ? "刷新简报" : "导出简报"}</button>
                  </div>
                  ${showBrief ? `
                    <div class="sub-glass" style="margin-top:8px;padding:10px;">
                      <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;margin-bottom:6px;">
                        <strong style="font-size:12px;">📋 开发者诊断简报</strong>
                        <div class="form-row">
                          <button class="glass-btn small cta" id="btn-gm-brief-copy" type="button">复制内容</button>
                          <button class="glass-btn small" id="btn-gm-brief-close" type="button">收起</button>
                        </div>
                      </div>
                      <pre class="pre-box" id="gm-brief-pre">${esc(state.gmExportBrief)}</pre>
                    </div>
                  ` : ""}
                </div>
              `;
            }).join("") || '<div class="muted-txt">暂无 Issue 提案</div>'}
          </div>
          <div class="sub-glass">
            <h4><span>GM 运行观察 (${obsPg.total || obs.length})</span><span class="muted-txt">点击条目查看详情</span></h4>
            ${obs.map((o) => {
              const isOpen = state.gmActiveObsId === o.obs_id;
              const trig = trigZh[o.trigger_kind] || o.trigger_kind || "巡检";
              const hl = o.health_level || "healthy";
              const m = o.metrics || {};
              const inj = m.inject || {};
              const affM = m.affect_24h || {};
              const protoM = m.protocol || {};
              const logsM = m.logs || {};
              const anoms = Array.isArray(m.anomalies) ? m.anomalies : [];
              const hls = Array.isArray(o.highlights) ? o.highlights : [];
              return `
                <div class="item-row" style="flex-direction:column;align-items:stretch;">
                  <div data-gm-obs-toggle="${esc(o.obs_id)}" style="display:flex;justify-content:space-between;align-items:center;gap:8px;cursor:pointer;padding:2px 0;">
                    <div>
                      <strong>${esc(o.ts_str || "—")}</strong>
                      <span class="glass-pill mini">${esc(trig)}</span>
                      <span class="glass-pill mini" style="border-color:${hlColor[hl] || "#94a3b8"};color:${hlColor[hl] || "inherit"};">${esc(hl)}</span>
                    </div>
                    <span class="muted-txt">${isOpen ? "收起 ▴" : "查看详情 ▾"}</span>
                  </div>
                  ${isOpen ? `
                    <div class="sub-glass" style="margin-top:6px;padding:10px;line-height:1.55;">
                      <div style="margin-bottom:6px;">
                        <span class="glass-pill mini">${o.llm_analyzed ? "🤖 LLM 深度归纳" : "⚙️ 确定性巡检"}</span>
                        <span class="glass-pill mini">ID: ${esc(o.obs_id)}</span>
                      </div>
                      <div style="margin-bottom:6px;white-space:pre-wrap;">${esc(o.summary_md || "暂无摘要")}</div>
                      ${hls.length ? `<div class="muted-txt" style="margin-bottom:6px;"><strong>要点：</strong>${hls.map((h) => esc(h)).join(" ｜ ")}</div>` : ""}
                      <div class="muted-txt" style="font-size:11px;">
                        • 24h 注入：${inj.inject_total_24h ?? "—"} 轮（截断 ${inj.inject_trimmed_24h ?? 0} / 硬截断 ${inj.inject_hard_cut_24h ?? 0} / 均长 ${inj.avg_inject_chars ?? "—"} 字）<br/>
                        • 24h 评估：${affM.eval_total ?? "—"} 轮（静默 ${affM.kept_silent ?? 0} / CAS 丢弃 ${affM.cas_rejected ?? 0} / 正负比 ${Math.round((affM.pos_ratio || 0) * 100)}%:${Math.round((affM.neg_ratio || 0) * 100)}%）<br/>
                        • 协议与日志：${esc(protoM.status || "—")}（${esc(protoM.detail || "—")}）· Error ${logsM.error_count ?? 0} / Warn ${logsM.warning_count ?? 0}
                      </div>
                      ${anoms.length ? `<div style="margin-top:6px;color:#f59e0b;font-size:11.5px;">${anoms.map((a) => `⚠️ [${esc(a.severity)}] ${esc(a.title)}：${esc(a.diagnosis)}`).join("<br/>")}</div>` : ""}
                    </div>
                  ` : ""}
                </div>
              `;
            }).join("") || '<div class="muted-txt">暂无运行观察记录</div>'}
            ${pagerHtml("gm_obs", obsPg, "条观察")}
            <div class="muted-txt" style="margin-top:4px;">观察文件：${esc(gm.obs_md_path || "—")}</div>
          </div>
          ${state.gmExportBrief && !state.gmExportIssueId ? `<pre class="pre-box">${esc(state.gmExportBrief)}</pre>` : ""}
        `;
      }

      bodyEl.innerHTML = `
        <div class="moss-header">
          <img src="${esc(gmSrc)}" draggable="false" alt="GM 观测终端" />
          <div>
            <strong>GM 观测终端 · 内景与空间调度中心</strong>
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
          <h4>
            <span>当前穿搭：${esc(curO.name || "默认")}</span>
            <div class="form-row">
              <button class="glass-btn small" id="btn-wd-auto" type="button">${wd.auto_switch_by_rhythm ? "昼夜随换 ON" : "昼夜随换 OFF"}</button>
              <button class="glass-btn small" id="btn-wd-sync" type="button">同步至生图</button>
            </div>
          </h4>
          ${outfits.filter((o) => o.unlocked).map((o) => `
            <span style="display:inline-flex;align-items:center;gap:2px;">
              <button class="chip-act ${o.outfit_id === curO.outfit_id ? "on" : ""}" data-wd-wear="${esc(o.outfit_id)}" type="button">${esc(o.name)}</button>
              ${o.provenance === "WebUI 自定义衣柜" ? `<button class="glass-btn small" data-wd-del="${esc(o.outfit_id)}" type="button">×</button>` : ""}
            </span>
          `).join("")}
          <div class="form-row" style="margin-top:8px;padding-top:8px;border-top:1px dashed var(--subglass-border);">
            <input type="text" id="wd-new-name" placeholder="新穿搭名" style="width:92px;" />
            <input type="text" id="wd-new-prompt" placeholder="英文服饰描述" style="flex:1;" />
            <select id="wd-new-preset"><option value="自拍">自拍</option><option value="立绘">立绘</option><option value="户外随手拍">户外随手拍</option></select>
            <input type="text" id="wd-new-ref" placeholder="可选参考图路径" style="width:110px;" />
            <button class="glass-btn small cta" id="btn-wd-add" type="button">存入衣柜</button>
          </div>
        </div>
        <div class="sub-glass">
          <h4><span>📸 站到全身镜前拍居家留影 (${photos.length})</span></h4>
          <div class="form-row">
            <input type="text" id="wd-photo-extra" placeholder="可选神情动作（如：端着暖拿铁微笑）" style="flex:1;" />
            <button class="glass-btn small cta" id="btn-wd-photo" type="button">拍一张留影</button>
          </div>
          ${photos.slice(0, 6).map((ph) => `
            <div style="margin-top:8px;">
              <div style="display:flex;justify-content:space-between;align-items:center;">
                <span class="muted-txt">${esc(ph.outfit_name)} · ${esc(ph.corner)}</span>
                <button class="glass-btn small" data-ph-del="${esc(ph.path)}" type="button">删留影</button>
              </div>
              ${ph.thumb_data_url ? `<img class="media-thumb" src="${ph.thumb_data_url}" data-zoom-src="${ph.thumb_data_url}" data-zoom-path="${esc(ph.path)}" data-zoom-title="${esc(ph.outfit_name)}" draggable="false" />` : ""}
            </div>
          `).join("")}
        </div>
      `;
    } else if (key === "window") {
      titleEl.textContent = "🪟 晴风落地窗 · 内外气候与空调窗控";
      const winCorner = (hm.corners || []).find((c) => c.id === "windowsill") || {};
      const placedWin = winCorner.placed_items || [];
      const cs = hm.climate_summary || {};
      const curHvac = h.hvac_mode || "auto";
      const curWin = h.window_state || "closed";
      const curTgt = h.hvac_target_c ?? 22.5;
      bodyEl.innerHTML = `
        <div class="sub-glass">
          <h4>
            <span>🌤️ 室外实况：${esc(w.city_label || "晴风湾四季模拟")}</span>
            <div class="form-row">
              <span class="glass-pill mini">${esc(w.season_zh || "冬")} · ${esc(w.temp_c ?? "—")}°C · 湿${Math.round(Number(w.humidity_pct ?? 55))}%</span>
              <button class="glass-btn small" id="btn-w-sync" type="button">🔄 立即同步</button>
            </div>
          </h4>
          <div class="muted-txt" style="margin-bottom:8px;">天气类型：${esc(w.weather_kind || "clear")} · ${esc(w.weather_label || "")} · ${esc(w.lighting_label || "")} · 风速 ${esc(w.wind_kmh ?? "—")} km/h</div>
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
          <h4>
            <span>🌡️ 屋内微气候 & HVAC 调控</span>
            <span class="glass-pill mini">${esc(h.indoor_temp_c ?? 22.0)}°C · 湿${Math.round(Number(h.indoor_humidity ?? 50))}% · ${esc(cs.comfort_zh || "舒爽正好")}</span>
          </h4>
          <div class="muted-txt" style="margin-bottom:8px;">
            窗态：${esc(cs.window_zh || curWin)} · 空调：${esc(cs.hvac_zh || curHvac)}(${esc(curTgt)}°C) · 雨露湿气：${Math.round(Number(h.wetness ?? 0))}% · 整洁度：${esc(h.tidiness || "整洁")}
            ${h.draft_alert ? `<div style="color:#f59e0b;margin-top:4px;">⚠️ ${esc(h.draft_alert)}</div>` : ""}
          </div>
          <div class="form-row" style="margin-bottom:6px;">
            <span class="muted-txt">空调模式：</span>
            <select id="cl-hvac-mode">
              <option value="auto" ${curHvac === "auto" ? "selected" : ""}>恒温自动</option>
              <option value="heat" ${curHvac === "heat" ? "selected" : ""}>暖气制热</option>
              <option value="cool" ${curHvac === "cool" ? "selected" : ""}>冷气制冷</option>
              <option value="off" ${curHvac === "off" ? "selected" : ""}>关闭空调</option>
            </select>
            <span class="muted-txt">目标：</span>
            <input type="number" id="cl-hvac-tgt" value="${esc(curTgt)}" min="16" max="30" step="0.5" style="width:68px;" />
            <span class="muted-txt">°C</span>
          </div>
          <div class="form-row">
            <span class="muted-txt">窗扇状态：</span>
            <select id="cl-win-state" style="flex:1;">
              <option value="closed" ${curWin === "closed" ? "selected" : ""}>关窗保暖</option>
              <option value="cracked_vent" ${curWin === "cracked_vent" ? "selected" : ""}>留缝透气</option>
              <option value="open" ${curWin === "open" ? "selected" : ""}>全开窗通风</option>
            </select>
            <button class="glass-btn small cta" id="btn-climate-save" type="button">调控室温</button>
          </div>
        </div>
        <div class="sub-glass">
          <h4><span>🐚 窗台摆件与杂物收拾</span><button class="glass-btn small" id="btn-tidy" type="button">整理屋子</button></h4>
          ${placedWin.map((p) => `<div class="item-row"><div><strong>${esc(p.display_name)}</strong><div class="muted-txt">${esc(p.provenance)}</div></div></div>`).join("") || '<div class="muted-txt">窗台目前摆着清风与日光。</div>'}
        </div>
      `;
    } else if (key === "storage") {
      titleEl.textContent = "📦 次元仓库 · 分容器储物与物品图鉴";
      const st = hm.storage || {};
      const cont = st.containers || {};
      const sum = st.summary || {};
      const codex = st.codex || [];
      const curTab = state.storageSub || "desk";
      const tabDefs = [
        ["desk", `桌面 (${sum.desk_count ?? 0}/8)`],
        ["fridge", `冰箱 (${sum.fridge_count ?? 0}/16)`],
        ["dimension_vault", `次元仓库 (${sum.vault_count ?? 0}/64)`],
        ["corners", `角落 (${sum.corners_count ?? 0}/20)`],
        ["mailbox", `信箱 (${sum.mailbox_count ?? 0}/12)`],
        ["trash", `垃圾桶 (${sum.trash_count ?? 0}/5)`],
        ["codex", `图鉴 (${sum.codex_count ?? 0})`],
      ];

      let sHtml = "";
      if (curTab === "codex") {
        sHtml = `
          <div class="sub-glass">
            <h4><span>📖 永久物品图鉴 (${codex.length})</span><span class="muted-txt">消耗与清理后仍永久保留</span></h4>
            ${codex.map((c) => `
              <div class="item-row" style="flex-direction:column;align-items:stretch;">
                <div style="display:flex;justify-content:space-between;gap:8px;">
                  <strong>${esc(c.display_name)} <code style="font-size:10px;">${esc(c.namespace_id)}</code></strong>
                  <span class="glass-pill mini">收 ${c.total_received} · 用 ${c.total_consumed}</span>
                </div>
                <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;margin-top:4px;">
                  <span class="muted-txt">达人：${esc(c.top_sender_name || "—")} · 标签：${esc((c.tags || []).slice(0, 4).join(" "))}</span>
                  <select data-codex-pref="${esc(c.namespace_id)}" style="padding:2px 6px;font-size:11px;">
                    ${[["favorite", "偏爱"], ["liked", "喜欢"], ["normal", "平常"], ["curio", "奇物"], ["disliked", "嫌弃"]].map(([pk, pl]) => `<option value="${pk}" ${c.preference_tag === pk ? "selected" : ""}>${pl}</option>`).join("")}
                  </select>
                </div>
              </div>
            `).join("") || '<div class="muted-txt">图鉴尚未收录任何物品。</div>'}
          </div>
        `;
      } else if (curTab === "trash") {
        const tItems = (cont.trash || {}).items || [];
        sHtml = `
          <div class="sub-glass">
            <h4>
              <span>🗑️ 垃圾桶防误删缓冲 (${tItems.length}/5)</span>
              <button class="glass-btn small cta" id="btn-trash-purge" type="button">永久清空</button>
            </h4>
            ${tItems.map((t) => `
              <div class="item-row">
                <div>
                  <strong>${esc(t.display_name)}</strong>
                  <div class="muted-txt">${esc(t.reason || "已清理")} · 原在 ${esc(t.prev_location)}</div>
                </div>
                <button class="glass-btn small" data-trash-restore="${esc(t.event_id)}" type="button">撤回恢复</button>
              </div>
            `).join("") || '<div class="muted-txt">垃圾桶目前空空如也。</div>'}
          </div>
        `;
      } else {
        const bucket = cont[curTab] || {};
        const itemsList = bucket.items || [];
        sHtml = `
          <div class="sub-glass">
            <h4><span>${esc(bucket.zh || curTab)} (${itemsList.length}/${bucket.cap || "—"})</span></h4>
            ${itemsList.map((it) => `
              <div class="item-row" style="flex-direction:column;align-items:stretch;">
                <div style="display:flex;justify-content:space-between;gap:8px;">
                  <strong>${esc(it.display_name)} <code style="font-size:10px;">${esc(it.namespace_id || "")}</code></strong>
                  <span class="glass-pill mini">${it.status === "stale" ? "⚠️已过期" : `×${it.servings_remaining ?? 1}`} · ${esc(it.age || "")}</span>
                </div>
                <div class="muted-txt">${esc(it.provenance || "")} ${it.tags?.length ? `· ${esc(it.tags.slice(0, 4).join(" "))}` : ""}</div>
                <div class="form-row" style="margin-top:4px;">
                  ${curTab !== "corners" ? `
                    <select data-mv-sel="${esc(it.event_id)}" style="padding:2px 6px;font-size:11px;">
                      <option value="dimension_vault" ${curTab === "dimension_vault" ? "selected" : ""}>移至:次元仓库</option>
                      <option value="pantry" ${curTab === "fridge" ? "selected" : ""}>移至:小冰箱</option>
                      <option value="desk" ${curTab === "desk" ? "selected" : ""}>移至:桌面</option>
                      <option value="windowsill">摆上:晴风窗台</option>
                      <option value="shelf">摆上:书架</option>
                      <option value="bed_nook">摆上:软垫小窝</option>
                    </select>
                    <button class="glass-btn small" data-st-move="${esc(it.event_id)}" type="button">转移</button>
                  ` : `
                    <button class="glass-btn small" data-st-vault="${esc(it.event_id)}" type="button">收回仓库</button>
                    <button class="glass-btn small" data-salvage-eid="${esc(it.event_id)}" type="button">拆解回收</button>
                  `}
                  <button class="glass-btn small" data-st-trash="${esc(it.event_id)}" type="button">扔垃圾桶</button>
                </div>
              </div>
            `).join("") || `<div class="muted-txt">${esc(bucket.zh || curTab)}目前空空的。</div>`}
          </div>
        `;
      }

      bodyEl.innerHTML = `
        <div class="sub-glass">
          <h4>
            <span>🧹 储物总控（过期 ${sum.stale_count ?? 0} · 奇物 ${sum.curio_count ?? 0}）</span>
            <div class="form-row">
              <button class="glass-btn small" data-st-clean="stale_only" type="button">清过期</button>
              <button class="glass-btn small" data-st-clean="curio_only" type="button">清奇物</button>
              <button class="glass-btn small cta" data-st-clean="stale_and_curio" type="button">一键全清</button>
            </div>
          </h4>
        </div>
        <div class="sub-tabs">
          ${tabDefs.map(([tk, tl]) => `<button class="chip-act ${curTab === tk ? "on" : ""}" data-st-sub="${tk}" type="button">${esc(tl)}</button>`).join("")}
        </div>
        ${sHtml}
      `;
    } else if (key === "relations") {
      titleEl.textContent = "💛 拍立得羁绊相册墙";
      const list = rel.relations || [];
      const pg = rel.pagination || {};
      const calTarget = state.calActorId ? list.find((x) => x.actor_id === state.calActorId) : null;
      bodyEl.innerHTML = `
        <div class="form-row">
          <input type="text" id="rel-q" value="${esc(state.query.rel_query)}" placeholder="搜索人物称呼 / 用户ID / 阶段" style="flex:1;" />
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
              <label class="muted-txt"><input type="checkbox" id="cal-reset-arc" /> 解除疏离/修补中</label>
              <button class="glass-btn small cta" data-cal-save="${esc(calTarget.actor_id)}" type="button">保存校准</button>
            </div>
          </div>` : ""}
        ${list.map((r) => `
          <div class="sub-glass">
            <h4><span>${esc(r.display_name)} (${esc(r.stage)}${r.pinned_min_stage ? ` · 保底:${r.pinned_min_stage}` : ""})</span><button class="glass-btn small" data-rel-cal="${esc(r.actor_id)}" type="button">主观校准</button></h4>
            <div style="display:flex;align-items:center;gap:10px;">
              ${C.renderRelationshipRadarSVG ? C.renderRelationshipRadarSVG(r.axes || {}) : ""}
              <div class="muted-txt" style="line-height:1.5;">
                交互 ${r.interact_count} · 投喂 ${r.feed_count} · 评估 ${r.judged_count} · ${esc(ARC_ZH[r.bond_arc] || r.bond_arc)}<br/>
                ${r.relationship_label ? `标签：${esc(r.relationship_label)} · ` : ""}${esc(r.last_seen_str || "")}<br/>
                ${esc(r.note || "暂无备注")}
              </div>
            </div>
          </div>
        `).join("") || '<div class="muted-txt">暂无匹配联系人</div>'}
        ${pagerHtml("relations", pg, "位联系人")}
      `;
    } else if (key === "journal") {
      titleEl.textContent = "📚 原木书架 · 日记、做梦与时空账本";
      const pg = sp.pagination || {};
      const diaries = sp.diaries || [];
      const dreams = sp.dreams || [];
      const scars = sp.scars || [];
      const tl = sp.timeline || [];
      const skills = sp.skills || [];
      const shelfCorner = (hm.corners || []).find((c) => c.id === "shelf") || {};
      const shelfPlaced = shelfCorner.placed_items || [];

      let jHtml = "";
      if (state.journalSub === "diaries") {
        jHtml = (diaries.map((d) => `<div class="sub-glass"><h4><span>${esc(d.name)}</span></h4><pre class="pre-box">${esc(d.content)}</pre></div>`).join("") || '<div class="muted-txt">暂无自主日记</div>') + pagerHtml("diaries", pg.diaries, "篇日记");
      } else if (state.journalSub === "dreams") {
        jHtml = `<button class="glass-btn small cta" id="btn-run-dream" type="button" style="width:100%;">🌙 手动做梦与记忆整理</button>` +
          (dreams.map((d) => `<div class="sub-glass"><h4><span>${esc(d.name)}</span></h4><pre class="pre-box">${esc(d.content)}</pre></div>`).join("") || '<div class="muted-txt">暂无夜间做梦记录</div>') +
          pagerHtml("dreams", pg.dreams, "篇梦境");
      } else if (state.journalSub === "scars") {
        jHtml = (scars.map((s) => `<div class="sub-glass"><div><strong>${esc(s.scope || s.tag || "刻痕")}</strong> <span class="muted-txt">${esc(s.date || "")}</span></div><div class="muted-txt">${esc(s.text || s.summary || "")}</div></div>`).join("") || '<div class="muted-txt">暂无带源刻痕</div>') + pagerHtml("scars", pg.scars, "条刻痕");
      } else {
        jHtml = `
          <div class="form-row">
            <select id="tl-month">
              <option value="">全部月份</option>
              ${(sp.timeline_months || []).map((m) => `<option value="${esc(m)}" ${state.query.timeline_month === m ? "selected" : ""}>${esc(m)}</option>`).join("")}
            </select>
            <select id="tl-kind">
              ${[["all", "全部类型"], ["feed", "投喂"], ["act", "触感/摸头"], ["mail", "信件"], ["self", "手作/自主"], ["sleep", "休眠/断线"]].map(([k, lb]) => `<option value="${k}" ${state.query.timeline_kind === k ? "selected" : ""}>${lb}</option>`).join("")}
            </select>
          </div>
          ${tl.map((t) => `<div class="item-row"><div><strong>${esc(t.display_name || t.kind)}</strong> <span class="muted-txt">${esc(t.time_str)} · ${esc(t.actor_name)}</span></div></div>`).join("") || '<div class="muted-txt">暂无账本记录</div>'}
          ${pagerHtml("timeline", pg.timeline, "条事件")}
        `;
      }

      bodyEl.innerHTML = `
        <div class="sub-tabs">
          <button class="chip-act ${state.journalSub === "diaries" ? "on" : ""}" data-j-sub="diaries" type="button">日记 (${pg.diaries?.total || diaries.length})</button>
          <button class="chip-act ${state.journalSub === "dreams" ? "on" : ""}" data-j-sub="dreams" type="button">做梦 (${pg.dreams?.total || dreams.length})</button>
          <button class="chip-act ${state.journalSub === "scars" ? "on" : ""}" data-j-sub="scars" type="button">刻痕 (${pg.scars?.total || scars.length})</button>
          <button class="chip-act ${state.journalSub === "timeline" ? "on" : ""}" data-j-sub="timeline" type="button">时空账本 (${pg.timeline?.total || tl.length})</button>
        </div>
        ${shelfPlaced.length ? `<div class="sub-glass"><h4><span>✨ 书架摆件 (${shelfPlaced.length})</span></h4>${shelfPlaced.map((p) => `<div><strong>${esc(p.display_name)}</strong> · <span class="muted-txt">${esc(p.provenance)}</span></div>`).join("")}</div>` : ""}
        ${skills.length ? `<div class="sub-glass"><h4><span>🧩 自主空间技能 (${skills.length})</span></h4><div class="muted-txt">${skills.map((sk) => esc(sk)).join(" · ")}</div></div>` : ""}
        ${jHtml}
      `;
    } else if (key === "game_desk") {
      titleEl.textContent = "🎲 客厅圆桌 · 棋牌状态、战绩与规则";
      const gc = hm.game_corner || {};
      const stats = gc.stats || {};
      const sessions = gc.sessions || [];
      const history = gc.history || [];
      const gmc = gc.game_model || {};
      const defDiff = gc.default_gomoku_difficulty || "hard";
      const pname = ov.persona_name || "角色";
      const gtZhMap = { gomoku: "五子棋", reversi: "黑白棋", blackjack: "21点" };
      const stZhMap = {
        playing: "对弈中",
        waiting_p2: "等待群友应战",
        lobby: "多人大厅募集中",
        player_win: "玩家胜",
        bot_win: "AI胜",
        draw: "平局",
        finished: "已终局",
      };

      let gHtml = "";
      if (state.gameSub === "tables") {
        const played = Number(stats.played || 0);
        const pWin = Number(stats.player_wins || 0);
        const winPct = played > 0 ? Math.round((pWin / played) * 100) : 0;
        gHtml = `
          <div class="sub-glass">
            <h4>
              <span>📊 累计战绩总览</span>
              <span class="glass-pill mini">总计 ${played} 局 · 胜率 ${winPct}%</span>
            </h4>
            <div style="display:flex;flex-wrap:wrap;gap:6px;">
              <span class="glass-pill mini">🏆 玩家胜 ${pWin}</span>
              <span class="glass-pill mini">🤖 角色胜 ${stats.bot_wins || 0}</span>
              <span class="glass-pill mini">🤝 平局 ${stats.draws || 0}</span>
              <span class="glass-pill mini">⚔️ 群友PVP ${stats.pvp_finished || 0}</span>
            </div>
          </div>
          ${sessions.map((gs) => `
            <div class="sub-glass">
              <h4>
                <span>${esc(gtZhMap[gs.game_type] || gs.game_type)} · ${esc(gs.opponent_name)}</span>
                <span class="glass-pill mini">${esc(stZhMap[gs.status] || gs.status)}</span>
              </h4>
              <div class="muted-txt" style="margin-bottom:6px;">会话：<code>${esc(gs.umo)}</code> · 更新：${esc(gs.age || "—")}</div>
              ${gs.board_thumb_data_url ? `<img class="media-thumb" src="${gs.board_thumb_data_url}" data-zoom-src="${gs.board_thumb_data_url}" data-zoom-path="${esc(gs.last_image_path || "")}" data-zoom-title="${esc(gtZhMap[gs.game_type] || gs.game_type)}" draggable="false" />` : ""}
              <div class="muted-txt" style="margin-top:6px;">${esc((gs.state || {}).last_note || "")}</div>
              <div class="form-row" style="margin-top:8px;">
                <button class="glass-btn small" data-gstat-umo="${esc(gs.umo)}" data-gstat-type="${esc(gs.game_type)}" type="button">刷新盘面</button>
                <button class="glass-btn small" data-gdel="${esc(gs.session_key)}" type="button">清理存档</button>
              </div>
            </div>
          `).join("") || `<div class="sub-glass"><div class="muted-txt">桌面暂无活跃对局。群内/私聊可用 <code>%五子棋 ${esc(pname)}</code> / <code>%黑白棋 角色</code> / <code>%21点 单挑</code> 开局。</div></div>`}
          <div class="sub-glass">
            <h4><span>🤖 游戏轻量模型 & 默认难度</span></h4>
            <div class="form-row">
              <label class="muted-txt"><input type="checkbox" id="gm-light-chk" ${gmc.use_light_model ? "checked" : ""} /> 启用独立小模型</label>
              <select id="gm-prov-sel" style="flex:1;">
                <option value="">自动优选 (${esc(gmc.active_provider_id || "未设")})</option>
                ${(gmc.available_providers || []).map((p) => `<option value="${esc(p)}" ${p === gmc.configured_provider_id ? "selected" : ""}>${esc(p)}</option>`).join("")}
              </select>
              <select id="gm-def-diff">
                <option value="normal" ${defDiff === "normal" ? "selected" : ""}>普通</option>
                <option value="hard" ${defDiff === "hard" ? "selected" : ""}>进阶</option>
                <option value="master" ${defDiff === "master" ? "selected" : ""}>大师</option>
              </select>
              <button class="glass-btn small cta" id="btn-gmodel-save" type="button">保存</button>
            </div>
          </div>
        `;
      } else if (state.gameSub === "history") {
        gHtml = (history.map((h) => `
          <div class="sub-glass">
            <h4>
              <span>${esc(gtZhMap[h.game_type] || h.game_type)} · ${esc(h.opponent_name || "朋友")}${h.p2_name ? ` vs ${esc(h.p2_name)}` : ""}</span>
              <span class="glass-pill mini">${esc(stZhMap[h.status] || h.status)} · ${esc(h.time_str || "")}</span>
            </h4>
            <div class="muted-txt">${esc(h.summary || "对局已完结")}</div>
          </div>
        `).join("") || '<div class="sub-glass"><div class="muted-txt">暂无已完结的历史战绩记录。</div></div>');
      } else {
        gHtml = `
          <div class="sub-glass">
            <h4><span>📜 规范指令速查（群聊 / 私聊直接触发）</span></h4>
            <div class="item-row"><strong>五子棋</strong><span class="muted-txt"><code>%五子棋 角色</code> | <code>%五子棋 普通|进阶|大师</code> | <code>%五子棋 摆擂</code> → <code>%五子棋 应战</code> | <code>%下棋 H8</code></span></div>
            <div class="item-row"><strong>黑白棋</strong><span class="muted-txt"><code>%黑白棋 角色</code> | <code>%黑白棋 摆擂</code> → <code>%黑白棋 应战</code> | <code>%黑白棋 D3</code> | <code>%黑白棋 提示</code></span></div>
            <div class="item-row"><strong>21点牌桌</strong><span class="muted-txt"><code>%21点 单挑</code> | <code>%21点 多人</code> | <code>%21点 抽庄</code> → <code>%21点 上桌</code> → <code>%21点 发牌</code> → <code>要牌|停牌|开牌</code></span></div>
            <div class="item-row"><strong>状态与规则</strong><span class="muted-txt"><code>%棋牌状态</code> · <code>%棋牌历史</code> · <code>%游戏规则 [五子棋|黑白棋|21点]</code></span></div>
          </div>
          <div class="sub-glass">
            <h4><span>📖 空间同步规则书（游戏角规则.md）</span></h4>
            <pre class="pre-box">${esc(gc.rules_md || "")}</pre>
          </div>
        `;
      }

      bodyEl.innerHTML = `
        <div class="sub-tabs">
          <button class="chip-act ${state.gameSub === "tables" ? "on" : ""}" data-game-sub="tables" type="button">当前牌桌 (${sessions.length})</button>
          <button class="chip-act ${state.gameSub === "history" ? "on" : ""}" data-game-sub="history" type="button">历史战绩 (${history.length})</button>
          <button class="chip-act ${state.gameSub === "rules" ? "on" : ""}" data-game-sub="rules" type="button">规则与指令</button>
        </div>
        ${gHtml}
      `;
    } else if (key === "switches") {
      titleEl.textContent = "⚡ 墙面电闸 · 全量开关、静默黑名单与连续性";
      const sws = ov.switches || {};
      const bl = ov.session_blacklist || [];
      const quiet = ov.quiet_sessions || [];
      const proto = pres.protocol || {};
      const blkHist = pres.history || [];
      const swItems = [
        ["inject_enabled", "临时体感注入 (AB总闸)"],
        ["nl_interaction_enabled", "自然语言 L1/L2 投喂解析"],
        ["autonomous_enabled", "自由自主生活环 (M3)"],
        ["biorhythm_enabled", "仿生物钟与行为调制"],
        ["home_space_enabled", "居家五角落与衣柜系统"],
        ["visual_interaction_enabled", "图片/表情包空间互动识别"],
        ["supply_scheduler_enabled", "定时空间补给排班"],
        ["wardrobe_image_sync", "衣柜×原生生图联动"],
        ["bridge_companion_plugins", "生态伴随插件兼容桥接"],
        ["game_use_light_model", "棋牌独立轻量模型路由"],
        ["presence_monitor_enabled", "掉线与整机休眠连续性监测"],
        ["napcat_offline_block_outbound", "断线拦截自主外发"],
        ["gm_patrol_enabled", "GM 观测终端每日体检总结"],
      ];
      const packs = state.theme?.available_packs || [];
      const curThemeId = state.theme?.id || ov.theme_id || "neutral";
      const capsDict = ov.capabilities?.capabilities || {};
      const capKeys = Object.keys(capsDict);
      bodyEl.innerHTML = `
        <div class="sub-glass">
          <h4><span>核心开关总闸 (13项)</span><button class="glass-btn small" id="btn-rebuild" type="button">重建投影</button></h4>
          ${swItems.map(([sk, lb]) => `
            <div class="item-row">
              <span>${esc(lb)}</span>
              <button class="chip-act ${sws[sk] ? "on" : ""}" data-toggle="${sk}" data-next="${!sws[sk]}" type="button">${sws[sk] ? "ON" : "OFF"}</button>
            </div>
          `).join("")}
          <div class="item-row">
            <span>夜间睡眠打扰门控模式</span>
            <select id="sleep-mode-sel">
              <option value="adaptive" ${sws.sleep_behavior_mode === "adaptive" ? "selected" : ""}>自然适应 (adaptive)</option>
              <option value="deep_rest_gate" ${sws.sleep_behavior_mode === "deep_rest_gate" ? "selected" : ""}>深睡静默拦截 (deep_rest_gate)</option>
            </select>
          </div>
          <div class="item-row">
            <span>箱庭主题包 (Theme Pack)</span>
            <select id="theme-set-sel">
              ${(packs.length ? packs : [{ id: curThemeId, title: { "zh-CN": curThemeId }, scope: "builtin" }]).map((pk) => `<option value="${esc(pk.id)}" ${pk.id === curThemeId ? "selected" : ""}>${esc(pk.title?.["zh-CN"] || pk.id)} (${esc(pk.scope)})</option>`).join("")}
            </select>
          </div>
        </div>
        ${capKeys.length ? `<div class="sub-glass">
          <h4><span>🧩 宿主能力探测矩阵</span><span class="glass-pill mini">${esc(ov.capabilities?.astrbot_version || "")}</span></h4>
          <div style="display:flex;flex-wrap:wrap;gap:6px;">
            ${capKeys.map((ck) => {
              const c = capsDict[ck];
              return `<span class="glass-pill mini ${c.ok ? "ok" : ""}" title="${esc(c.ok ? c.detail : c.fallback)}">${c.ok ? "✓" : "○"} ${esc(ck)}</span>`;
            }).join("")}
          </div>
        </div>` : ""}
        <div class="sub-glass">
          <h4><span>🔇 会话黑名单 (${bl.length}) & quiet_hours 门控</span></h4>
          <div class="form-row" style="margin-bottom:6px;">
            <input type="text" id="bl-add-val" placeholder="输入 UMO、群/频道号或用户 ID" style="flex:1;" />
            <button class="glass-btn small cta" id="btn-bl-add" type="button">拉黑隔离</button>
          </div>
          ${bl.map((e) => `<div class="item-row"><span>${esc(e)}</span><button class="glass-btn small" data-bl-del="${esc(e)}" type="button">移出</button></div>`).join("")}
          ${quiet.slice(0, 6).map((q) => `
            <div class="item-row">
              <div><code style="font-size:11px;">${esc(q.umo)}</code><div class="muted-txt">${esc(q.reason)}</div></div>
              ${q.blacklisted ? `<button class="glass-btn small" data-bl-del="${esc(q.umo)}" type="button">解黑</button>` : `<button class="glass-btn small" data-bl-add="${esc(q.umo)}" type="button">拉黑</button>`}
            </div>
          `).join("")}
        </div>
        <div class="sub-glass">
          <h4>
            <span>📡 多协议端连通与休眠连续性</span>
            <div class="form-row">
              <button class="glass-btn small" id="btn-pres-probe" type="button">探测</button>
              <button class="glass-btn small" id="btn-pres-sim" type="button">模拟休眠2h</button>
              <button class="glass-btn small" id="btn-pres-ack-all" type="button">全知晓</button>
            </div>
          </h4>
          <div class="muted-txt" style="margin-bottom:6px;">状态：${esc(proto.status || "unknown")} · ${esc(proto.detail || "正常")} · 运行 ${esc(pres.uptime_zh || "—")}</div>
          ${blkHist.slice(0, 4).map((wrow) => `
            <div class="item-row">
              <div><strong>${wrow.kind === "hibernation" ? "休眠" : "断线"}</strong> <span class="muted-txt">${esc(wrow.duration_zh)}</span></div>
              ${wrow.ended_at && !wrow.acknowledged ? `<button class="glass-btn small" data-pres-ack="${esc(wrow.window_id)}" type="button">已知晓</button>` : '<span class="muted-txt">已处理</span>'}
            </div>
          `).join("")}
        </div>
      `;
    } else {
      titleEl.textContent = "🌙 软垫小窝 · 生物节律、PK/PD 代谢与内景";
      const fast = aff.fast_tensions || [];
      const slow = aff.slow_mood || [];
      const loops = aff.open_loops || [];
      const debt = aff.emotional_debt || [];
      const cues = phys.cues || [];
      const thoughts = sp.thoughts || [];
      const unconsumed = sp.unconsumed_events || [];
      bodyEl.innerHTML = `
        <div class="sub-glass">
          <h4><span>Borbély 节律与体征</span><span class="glass-pill mini">${esc(BIO_ZH[circ.bio_phase || bio.phase] || circ.bio_phase || "—")}</span></h4>
          <div class="muted-txt" style="line-height:1.6;">
            睡眠压 S=${Number(bio.sleep_pressure ?? 0).toFixed(2)} · 昼夜 C=${Number(bio.circadian_drive ?? 0).toFixed(2)} · 社交电量=${Math.round(Number(bio.social_energy ?? 0.85) * 100)}% · 回复欲=${Math.round(Number(bio.reply_desire ?? 0.75) * 100)}% · 篇幅=${Number(bio.budget_scale ?? 1).toFixed(2)}x
          </div>
        </div>
        <div class="sub-glass">
          <h4><span>🧪 饮食状态效果 (MC 效果栏 · ${(phys.active_effects || []).length})</span></h4>
          ${C.renderStatusEffectCards ? C.renderStatusEffectCards(phys.active_effects || []) : ""}
        </div>
        <div class="sub-glass">
          <h4><span>🔬 体内活性物质实时动力学 (PK)</span></h4>
          ${C.renderSubstanceMeters ? C.renderSubstanceMeters(phys.substance_load || {}, phys.gut_depot || {}) : ""}
          <div style="margin-top:6px;">${cues.map((c) => `<span class="chip-act">${esc(c)}</span>`).join("") || '<span class="muted-txt">当前躯体平稳</span>'}</div>
        </div>
        <div class="sub-glass">
          <h4><span>✨ 此刻情感、慢心境与未了挂念</span></h4>
          <div style="margin-bottom:6px;">${esc(aff.mood_summary_text || "平稳安静")}</div>
          <div style="margin-bottom:6px;">${slow.map((s) => `<span class="chip-act">${esc(DIR_ZH[s.direction] || s.direction)}</span>`).join("")}</div>
          ${fast.map((t) => `<div class="item-row"><span>${esc(DIR_ZH[t.direction] || t.direction)} · ${esc(t.concern)}</span><strong>${Math.round(Number(t.level || 0) * 100)}%</strong></div>`).join("")}
          ${loops.map((lp) => `<div class="muted-txt">• 挂念：${esc(lp.summary)}</div>`).join("")}
          ${debt.map((d) => `<div class="muted-txt">• 余波：${esc(d.summary)}</div>`).join("")}
        </div>
        <div class="sub-glass">
          <h4><span>💭 念头池 (${thoughts.length}) & 待看消息 (${unconsumed.length})</span></h4>
          ${thoughts.slice(0, 8).map((t) => `
            <div class="item-row" style="align-items:flex-start;gap:8px;">
              <div style="flex:1;">
                <strong>${esc(t.content)}</strong>
                <div class="muted-txt">${esc(t.urge_reason || "")} · ${esc(t.age || "")}${t.ttl_label ? ` · ${esc(t.ttl_label)}` : ""}${t.target_actor_id ? ` · 指向 ${esc(t.target_actor_id)}` : ""}</div>
              </div>
              <button class="glass-btn small" data-th-resolve="${esc(t.thought_id)}" type="button" title="划掉此念头">× 划掉</button>
            </div>
          `).join("") || '<div class="muted-txt">暂无滞留念头</div>'}
          ${unconsumed.slice(0, 6).map((u) => `<div class="muted-txt">• [${esc(u.kind)}] ${esc(u.display_name || u.actor_name)} (${esc(u.age || "")})</div>`).join("")}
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
    if (key === "moss") {
      state.gmChatPinBottom = true;
    }
    document.querySelectorAll(".hotspot-anchor").forEach((n) => {
      n.classList.toggle("selected", n.getAttribute("data-obj") === key);
    });
    renderDrawer();
    $("glass-drawer")?.classList.add("open");
    if (state.use3D && scene3d && scene3d.ready) {
      scene3d.shiftForDrawer(true);
    } else if (panX > -120 && scale <= 1.25) {
      panX = -170;
      applyTransform(true);
    }
  }

  function closeDrawer() {
    state.activeObj = "";
    $("glass-drawer")?.classList.remove("open");
    document.querySelectorAll(".hotspot-anchor").forEach((n) => n.classList.remove("selected"));
    if (state.use3D && scene3d && scene3d.ready) {
      scene3d.shiftForDrawer(false);
    } else if (Math.abs(panX - (-170)) < 4) {
      panX = 0;
      applyTransform(true);
    }
  }

  function bindDrawerEvents() {
    const bodyEl = $("drawer-scroll");
    if (!bodyEl) return;

    // Pagination buttons
    bodyEl.querySelectorAll("[data-pager]").forEach((b) => {
      b.addEventListener("click", () => {
        const key = b.getAttribute("data-pager");
        const go = Math.max(1, Number(b.getAttribute("data-go") || 1));
        if (key === "diaries") state.query.diary_page = go;
        else if (key === "dreams") state.query.dream_page = go;
        else if (key === "scars") state.query.scar_page = go;
        else if (key === "timeline") state.query.timeline_page = go;
        else if (key === "digests") state.query.digest_page = go;
        else if (key === "peers") state.query.peer_page = go;
        else if (key === "audits") state.query.audit_page = go;
        else if (key === "relations") state.query.rel_page = go;
        else if (key === "gm_obs") state.query.gm_obs_page = go;
        loadAll(true);
      });
    });

    // Kitchen sub-tabs & events
    bodyEl.querySelectorAll("[data-k-sub]").forEach((b) => {
      b.addEventListener("click", () => { state.kitchenSub = b.getAttribute("data-k-sub"); renderDrawer(); });
    });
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
    bodyEl.querySelectorAll("[data-pantry-eid]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "store_pantry", event_id: b.getAttribute("data-pantry-eid") }));
    });
    bodyEl.querySelectorAll("[data-place-eid]").forEach((b) => {
      b.addEventListener("click", () => {
        const eid = b.getAttribute("data-place-eid");
        const sel = bodyEl.querySelector(`[data-place-sel="${eid}"]`);
        runAction({ action: "place_item", event_id: eid, surface: sel?.value || "shelf" });
      });
    });

    $("btn-send-feed")?.addEventListener("click", () => {
      runAction({
        action: "send_test_feed",
        item_name: ($("feed-name")?.value || "").trim(),
        category: $("feed-cat")?.value || "auto",
        temp: $("feed-temp")?.value || "auto",
        servings: Number($("feed-serv")?.value || 1),
        storable: Boolean($("feed-storable")?.checked),
      });
    });
    bodyEl.querySelectorAll("[data-quick-ing]").forEach((b) => {
      b.addEventListener("click", () => {
        runAction({ action: "send_test_feed", item_name: b.getAttribute("data-quick-ing"), category: "ingredient", servings: 4, temp: "none" });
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
    $("btn-craft-auto")?.addEventListener("click", () => runAction({ action: "craft_execute", recipe_id: "auto", render_image: Boolean($("craft-render-chk")?.checked) }));
    bodyEl.querySelectorAll("[data-craft-run]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "craft_execute", recipe_id: b.getAttribute("data-craft-run"), render_image: Boolean($("craft-render-chk")?.checked) }));
    });
    bodyEl.querySelectorAll("[data-rec-del]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "craft_recipe_delete", recipe_id: b.getAttribute("data-rec-del") }));
    });
    $("btn-rec-add")?.addEventListener("click", () => {
      runAction({
        action: "craft_recipe_add",
        name: ($("rec-name")?.value || "").trim(),
        required_tags: ($("rec-tags")?.value || "").trim(),
        craft_kind: $("rec-kind")?.value || "food",
        output_item_name: ($("rec-out")?.value || "").trim(),
        output_servings: Number($("rec-serv")?.value || 2),
      });
    });
    bodyEl.querySelectorAll("[data-craft-render]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "craft_render_item", event_id: b.getAttribute("data-craft-render"), item_name: b.getAttribute("data-craft-name") }));
    });

    // Fixed exact backend names: supply_preset, supply_run, supply_add, supply_toggle, supply_delete
    $("btn-sup-preset")?.addEventListener("click", () => runAction({ action: "supply_preset" }));
    $("btn-sup-tick")?.addEventListener("click", () => runAction({ action: "supply_run" }));
    $("btn-sup-add")?.addEventListener("click", () => {
      runAction({
        action: "supply_add",
        title: ($("sup-title")?.value || "").trim(),
        trigger_type: $("sup-type")?.value || "daily_time",
        trigger_value: ($("sup-val")?.value || "").trim(),
        display_name: ($("sup-item")?.value || "").trim(),
        servings: Number($("sup-serv")?.value || 2),
        location: $("sup-loc")?.value || "pantry",
      });
    });
    bodyEl.querySelectorAll("[data-sup-toggle]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "supply_toggle", rule_id: b.getAttribute("data-sup-toggle") }));
    });
    bodyEl.querySelectorAll("[data-sup-run]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "supply_run", rule_id: b.getAttribute("data-sup-run") }));
    });
    bodyEl.querySelectorAll("[data-sup-del]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "supply_delete", rule_id: b.getAttribute("data-sup-del") }));
    });

    // Item Catalog editing (catalog_upsert)
    bodyEl.querySelectorAll("[data-cat-edit]").forEach((b) => {
      b.addEventListener("click", () => { state.editingCatalogKey = b.getAttribute("data-cat-edit"); renderDrawer(); });
    });
    $("btn-cat-cancel")?.addEventListener("click", () => { state.editingCatalogKey = ""; renderDrawer(); });
    $("btn-cat-save")?.addEventListener("click", async () => {
      const cur = (state.home?.item_catalog || []).find((x) => x.item_key === state.editingCatalogKey);
      if (!cur) return;
      const pe = {
        ...(cur.phys_effects || {}),
        caffeine: Number($("cat-caf")?.value || 0),
        theanine: Number($("cat-thea")?.value || 0),
        alcohol: Number($("cat-alc")?.value || 0),
        sugar: Number($("cat-sug")?.value || 0),
      };
      const ok = await runAction({
        action: "catalog_upsert",
        item_key: cur.item_key,
        display_aliases: cur.display_aliases,
        category: cur.category,
        culinary_values: cur.culinary_values,
        phys_effects: pe,
        mood_effects: cur.mood_effects,
        craft_role: cur.craft_role,
        shelf_life_hours: cur.shelf_life_hours,
        inedible: Boolean($("cat-ined")?.checked),
        gm_reasoning: ($("cat-reason")?.value || "").trim(),
      });
      if (ok) state.editingCatalogKey = "";
    });

    // GM Terminal Sub-tabs & Actions
    bodyEl.querySelectorAll("[data-moss-sub]").forEach((b) => {
      b.addEventListener("click", () => {
        state.mossSub = b.getAttribute("data-moss-sub");
        if (state.mossSub === "telemetry") state.gmChatPinBottom = true;
        renderDrawer();
      });
    });
    bodyEl.querySelectorAll("[data-cot-sub]").forEach((b) => {
      b.addEventListener("click", () => { state.cotSub = b.getAttribute("data-cot-sub"); renderDrawer(); });
    });
    $("digest-mode-sel")?.addEventListener("change", (e) => { state.query.digest_mode = e.target.value; state.query.digest_page = 1; loadAll(true); });
    $("gm-iss-filter")?.addEventListener("change", (e) => { state.query.gm_issue_status = e.target.value; loadAll(true); });

    $("btn-gm-patrol")?.addEventListener("click", () => runAction({ action: "gm_patrol_now", force_llm: true }));
    $("btn-gm-clear")?.addEventListener("click", () => runAction({ action: "gm_chat_clear" }));
    $("btn-gm-model-save")?.addEventListener("click", () => runAction({
      action: "gm_model_set",
      provider_id: $("gm-model-sel")?.value || "",
      max_steps: Number($("gm-steps-sel")?.value || 16),
    }));
    bodyEl.querySelectorAll("[data-gm-preset]").forEach((b) => {
      b.addEventListener("click", () => { const i = $("gm-chat-input"); if (i) { i.value = b.getAttribute("data-gm-preset"); i.focus(); } });
    });

    // Agent-style GM Terminal chat scroll-to-latest + turn locator rail + jump-to-bottom button
    const chatBox = $("gm-chat-box");
    const floatBottom = $("btn-gm-float-bottom");
    const turnJump = $("gm-turn-jump");
    const turnRail = $("gm-turn-rail");
    if (chatBox) {
      const turnNodes = Array.from(chatBox.querySelectorAll(".gm-turn"));
      const updateActiveTurnIndicator = (idx) => {
        state.gmActiveTurnIdx = idx;
        if (turnJump && turnJump.value !== String(idx)) turnJump.value = String(idx);
        turnRail?.querySelectorAll("[data-rail-turn]").forEach((btn) => {
          btn.classList.toggle("active", Number(btn.getAttribute("data-rail-turn")) === idx);
        });
      };
      const syncFloatBottom = () => {
        const dist = chatBox.scrollHeight - chatBox.scrollTop - chatBox.clientHeight;
        const atBottom = dist <= 28;
        state.gmChatPinBottom = atBottom;
        if (floatBottom) floatBottom.classList.toggle("hidden", atBottom || chatBox.scrollHeight <= chatBox.clientHeight + 16);
      };
      const scrollToBottom = (smooth = true) => {
        state.gmChatPinBottom = true;
        if (smooth && typeof chatBox.scrollTo === "function") {
          chatBox.scrollTo({ top: chatBox.scrollHeight, behavior: "smooth" });
        } else {
          chatBox.scrollTop = chatBox.scrollHeight;
        }
        if (turnNodes.length) updateActiveTurnIndicator(turnNodes.length);
        if (floatBottom) floatBottom.classList.add("hidden");
      };
      const jumpToTurn = (idx) => {
        const target = chatBox.querySelector(`#gm-turn-${idx}`);
        if (!target) return;
        state.gmChatPinBottom = idx >= turnNodes.length;
        const offset = Math.max(0, target.offsetTop - chatBox.offsetTop - 4);
        if (typeof chatBox.scrollTo === "function") {
          chatBox.scrollTo({ top: offset, behavior: "smooth" });
        } else {
          chatBox.scrollTop = offset;
        }
        target.classList.remove("flash");
        void target.offsetWidth;
        target.classList.add("flash");
        setTimeout(() => target.classList.remove("flash"), 850);
        updateActiveTurnIndicator(idx);
        setTimeout(syncFloatBottom, 260);
      };

      if (state.gmChatPinBottom) {
        chatBox.style.scrollBehavior = "auto";
        chatBox.scrollTop = chatBox.scrollHeight;
        if (turnNodes.length) updateActiveTurnIndicator(turnNodes.length);
        requestAnimationFrame(() => {
          chatBox.scrollTop = chatBox.scrollHeight;
          chatBox.style.scrollBehavior = "smooth";
          syncFloatBottom();
        });
      } else {
        syncFloatBottom();
      }

      chatBox.addEventListener("scroll", () => {
        syncFloatBottom();
        if (!turnNodes.length) return;
        const viewMid = chatBox.scrollTop + chatBox.clientHeight * 0.35;
        let curIdx = 1;
        for (const tn of turnNodes) {
          if ((tn.offsetTop - chatBox.offsetTop) <= viewMid) {
            curIdx = Number(tn.getAttribute("data-turn-idx") || curIdx);
          }
        }
        updateActiveTurnIndicator(curIdx);
      });

      $("btn-gm-bottom")?.addEventListener("click", () => scrollToBottom(true));
      floatBottom?.addEventListener("click", () => scrollToBottom(true));
      turnJump?.addEventListener("change", (e) => jumpToTurn(Number(e.target.value || 1)));
      turnRail?.querySelectorAll("[data-rail-turn]").forEach((btn) => {
        btn.addEventListener("click", () => jumpToTurn(Number(btn.getAttribute("data-rail-turn") || 1)));
      });
      $("btn-gm-prev-turn")?.addEventListener("click", () => {
        const cur = state.gmActiveTurnIdx || turnNodes.length || 1;
        jumpToTurn(Math.max(1, cur - 1));
      });
      $("btn-gm-next-turn")?.addEventListener("click", () => {
        const cur = state.gmActiveTurnIdx || 1;
        jumpToTurn(Math.min(turnNodes.length || 1, cur + 1));
      });
    }

    const sendGm = async () => {
      const inp = $("gm-chat-input");
      const msg = (inp?.value || "").trim();
      if (!msg || state.gmBusy) return;
      state.gmBusy = true;
      state.gmChatPinBottom = true;
      renderDrawer();
      try {
        await apiPost("action", { action: "gm_chat", message: msg });
        state.gmChatPinBottom = true;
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
          slow_half_life_hours: Number($("sb-slow")?.value || 36),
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
        const iid = b.getAttribute("data-gm-export") || "";
        try {
          const res = await apiPost("action", { action: "gm_issue_export", issue_id: iid });
          const brief = res?.data?.brief || res?.brief || "";
          if (!brief) {
            showToast("未能生成简报内容，请重试", true);
            return;
          }
          state.gmExportIssueId = iid;
          state.gmExportBrief = brief;
          showToast(res?.message || "已生成开发者诊断简报");
          renderDrawer();
          $("gm-brief-pre")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
        } catch (err) {
          showToast(err.message || "导出简报失败", true);
        }
      });
    });
    $("btn-gm-brief-copy")?.addEventListener("click", async () => {
      const ok = await copyText(state.gmExportBrief);
      showToast(ok ? "已复制诊断简报到剪贴板" : "复制受限，请直接手动选中文本框复制", !ok);
    });
    $("btn-gm-brief-close")?.addEventListener("click", () => {
      state.gmExportIssueId = "";
      state.gmExportBrief = "";
      renderDrawer();
    });
    bodyEl.querySelectorAll("[data-gm-obs-toggle]").forEach((row) => {
      row.addEventListener("click", () => {
        const oid = row.getAttribute("data-gm-obs-toggle") || "";
        state.gmActiveObsId = state.gmActiveObsId === oid ? "" : oid;
        renderDrawer();
      });
    });

    // Wardrobe (fixed value arg + sync + add + del + photo del)
    $("btn-wd-auto")?.addEventListener("click", () => {
      const cur = Boolean((state.home?.wardrobe || {}).auto_switch_by_rhythm);
      runAction({ action: "wardrobe_auto_toggle", value: !cur });
    });
    $("btn-wd-sync")?.addEventListener("click", () => runAction({ action: "wardrobe_sync" }));
    bodyEl.querySelectorAll("[data-wd-wear]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "wardrobe_change", outfit_id: b.getAttribute("data-wd-wear") }));
    });
    bodyEl.querySelectorAll("[data-wd-del]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "wardrobe_delete", outfit_id: b.getAttribute("data-wd-del") }));
    });
    $("btn-wd-add")?.addEventListener("click", () => {
      runAction({
        action: "wardrobe_add",
        name: ($("wd-new-name")?.value || "").trim(),
        outfit_prompt: ($("wd-new-prompt")?.value || "").trim(),
        image_gen_preset: $("wd-new-preset")?.value || "自拍",
        reference_images: ($("wd-new-ref")?.value || "").trim(),
      });
    });
    $("btn-wd-photo")?.addEventListener("click", () => runAction({ action: "wardrobe_photo", extra_prompt: ($("wd-photo-extra")?.value || "").trim() }));
    bodyEl.querySelectorAll("[data-ph-del]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "wardrobe_photo_delete", path: b.getAttribute("data-ph-del") }));
    });

    // Window Weather, HVAC/Climate & Tidy
    $("btn-w-save")?.addEventListener("click", () => runAction({ action: "weather_set", weather_mode: $("w-mode")?.value || "auto", weather_city: ($("w-city")?.value || "").trim() }));
    $("btn-w-sync")?.addEventListener("click", () => runAction({ action: "weather_sync" }));
    $("btn-climate-save")?.addEventListener("click", () => runAction({
      action: "set_climate",
      hvac_mode: $("cl-hvac-mode")?.value || "auto",
      hvac_target_c: Number($("cl-hvac-tgt")?.value || 22.5),
      window_state: $("cl-win-state")?.value || "closed",
    }));
    $("btn-tidy")?.addEventListener("click", () => runAction({ action: "tidy_home" }));

    // Storage Management Console (storage_move, storage_trash, storage_restore, storage_purge_trash, storage_cleanup, codex_set_pref, salvage_decor)
    bodyEl.querySelectorAll("[data-st-sub]").forEach((b) => {
      b.addEventListener("click", () => { state.storageSub = b.getAttribute("data-st-sub"); renderDrawer(); });
    });
    bodyEl.querySelectorAll("[data-st-clean]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "storage_cleanup", mode: b.getAttribute("data-st-clean") }));
    });
    bodyEl.querySelectorAll("[data-st-move]").forEach((b) => {
      b.addEventListener("click", () => {
        const eid = b.getAttribute("data-st-move");
        const sel = bodyEl.querySelector(`[data-mv-sel="${eid}"]`);
        runAction({ action: "storage_move", event_id: eid, to_container: sel?.value || "dimension_vault" });
      });
    });
    bodyEl.querySelectorAll("[data-st-vault]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "storage_move", event_id: b.getAttribute("data-st-vault"), to_container: "dimension_vault" }));
    });
    bodyEl.querySelectorAll("[data-st-trash]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "storage_trash", event_id: b.getAttribute("data-st-trash") }));
    });
    bodyEl.querySelectorAll("[data-trash-restore]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "storage_restore", event_id: b.getAttribute("data-trash-restore") }));
    });
    $("btn-trash-purge")?.addEventListener("click", () => runAction({ action: "storage_purge_trash" }));
    bodyEl.querySelectorAll("[data-salvage-eid]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "salvage_decor", event_id: b.getAttribute("data-salvage-eid") }));
    });
    bodyEl.querySelectorAll("[data-codex-pref]").forEach((sel) => {
      sel.addEventListener("change", () => runAction({
        action: "codex_set_pref",
        namespace_id: sel.getAttribute("data-codex-pref"),
        preference_tag: sel.value,
      }));
    });

    // Relations & Calibration
    $("btn-rel-search")?.addEventListener("click", () => {
      state.query.rel_query = ($("rel-q")?.value || "").trim();
      state.query.rel_page = 1;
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
          reset_arc: Boolean($("cal-reset-arc")?.checked),
        });
        if (ok) state.calActorId = "";
      });
    });

    // Journal & Timeline filters
    bodyEl.querySelectorAll("[data-j-sub]").forEach((b) => {
      b.addEventListener("click", () => { state.journalSub = b.getAttribute("data-j-sub"); renderDrawer(); });
    });
    $("btn-run-dream")?.addEventListener("click", () => runAction({ action: "run_dream" }));
    $("tl-month")?.addEventListener("change", (e) => { state.query.timeline_month = e.target.value; state.query.timeline_page = 1; loadAll(true); });
    $("tl-kind")?.addEventListener("change", (e) => { state.query.timeline_kind = e.target.value; state.query.timeline_page = 1; loadAll(true); });

    // Game Desk Observatory (status, history, rules, session cleanup & model routing)
    bodyEl.querySelectorAll("[data-game-sub]").forEach((b) => {
      b.addEventListener("click", () => { state.gameSub = b.getAttribute("data-game-sub"); renderDrawer(); });
    });
    bodyEl.querySelectorAll("[data-gstat-umo]").forEach((b) => {
      b.addEventListener("click", () => runAction({
        action: "game_play",
        game_action: "status",
        umo: b.getAttribute("data-gstat-umo"),
        game_type: b.getAttribute("data-gstat-type"),
      }));
    });
    bodyEl.querySelectorAll("[data-gdel]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "game_delete", session_key: b.getAttribute("data-gdel") }));
    });
    $("btn-gmodel-save")?.addEventListener("click", () => runAction({
      action: "set_game_model",
      game_use_light_model: Boolean($("gm-light-chk")?.checked),
      game_provider_id: $("gm-prov-sel")?.value || "",
      game_default_gomoku_difficulty: $("gm-def-diff")?.value || "hard",
    }));

    // Switches, Blacklist, Sleep Mode & Presence Continuity
    $("btn-rebuild")?.addEventListener("click", () => runAction({ action: "rebuild_projections" }));
    bodyEl.querySelectorAll("[data-toggle]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "toggle_switch", key: b.getAttribute("data-toggle"), value: b.getAttribute("data-next") === "true" }));
    });
    $("sleep-mode-sel")?.addEventListener("change", (e) => runAction({ action: "set_sleep_mode", mode: e.target.value }));
    $("theme-set-sel")?.addEventListener("change", async (e) => {
      state.themeAppliedId = "";
      await runAction({ action: "theme_set", theme_id: e.target.value });
    });
    $("btn-bl-add")?.addEventListener("click", () => {
      const val = ($("bl-add-val")?.value || "").trim();
      if (val) runAction({ action: "blacklist_add", entry: val });
    });
    bodyEl.querySelectorAll("[data-bl-add]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "blacklist_add", entry: b.getAttribute("data-bl-add") }));
    });
    bodyEl.querySelectorAll("[data-bl-del]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "blacklist_remove", entry: b.getAttribute("data-bl-del") }));
    });
    $("btn-pres-probe")?.addEventListener("click", () => runAction({ action: "presence_probe" }));
    $("btn-pres-sim")?.addEventListener("click", () => runAction({ action: "presence_sim_sleep", minutes: 120 }));
    $("btn-pres-ack-all")?.addEventListener("click", () => runAction({ action: "presence_ack", window_id: "" }));
    bodyEl.querySelectorAll("[data-pres-ack]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "presence_ack", window_id: b.getAttribute("data-pres-ack") }));
    });
    bodyEl.querySelectorAll("[data-th-resolve]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "thought_resolve", thought_id: b.getAttribute("data-th-resolve") }));
    });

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
      const [ov, hm, sp, ev, rel, gmData, themeData] = await Promise.all([
        apiGet("overview"),
        apiGet("home"),
        apiGet("space", {
          item_page: q.item_page,
          item_size: 8,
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
          peer_size: 8,
          audit_page: q.audit_page,
          audit_size: 10,
        }),
        apiGet("relations", { q: q.rel_query, page: q.rel_page, page_size: 10 }),
        apiGet("gm", { issue_status: q.gm_issue_status, obs_page: q.gm_obs_page, obs_size: 6 }),
        apiGet("theme").catch(() => null),
      ]);
      state.overview = ov;
      state.home = hm;
      state.space = sp;
      state.evaluations = ev;
      state.relations = rel;
      state.gm = gmData;
      if (themeData) {
        state.theme = themeData;
        await applyActiveTheme(themeData);
      }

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
    $("zoom-reset")?.addEventListener("click", () => {
      if (state.use3D && scene3d && scene3d.ready) {
        scene3d.resetCamera();
        if (zoomReadout) zoomReadout.textContent = "100%";
      } else {
        scale = 1.0; panX = 0; panY = 0; applyTransform(true);
      }
    });
    $("btn-refresh")?.addEventListener("click", async () => {
      try { await apiPost("action", { action: "weather_sync" }); } catch (_e) {}
      await loadAll(true);
    });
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
      b.addEventListener("click", () => { state.seasonOverride = b.getAttribute("data-set-season"); syncAtmosphereUI(); syncHudAndSticker(); });
    });
    document.querySelectorAll("[data-set-weather]").forEach((b) => {
      b.addEventListener("click", () => { state.weatherOverride = b.getAttribute("data-set-weather"); syncAtmosphereUI(); syncHudAndSticker(); });
    });

    $("lb-close")?.addEventListener("click", closeLightbox);
    $("media-lightbox")?.addEventListener("click", (e) => { if (e.target && e.target.id === "media-lightbox") closeLightbox(); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeLightbox(); });

    const bridge = getBridge();
    if (bridge) {
      if (typeof bridge.ready === "function") await bridge.ready();
    }
    await loadAll(true);
  }

  init();
})();
