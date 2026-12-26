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
    world: null,
    worldShopDetails: {},
    worldBagItems: [],
    worldShopId: "",
    worldView: "home",
    worldViewUserPinned: false,
    worldFocusLoc: "",
    worldTravel: null,
    worldJournals: {},
    worldJournalList: [],
    portalCandidates: [],
    portalQuery: "",
    portalDraft: "",
    portalSearchMsg: "",
    portalSearching: false,
    worldFocusTripId: "",
    activeObj: "",
    kitchenSub: "pantry", // pantry | craft | supply | catalog
    mossSub: "telemetry", // telemetry | sandbox | cot | issues
    cotSub: "digests", // digests | peers | audits
    journalSub: "diaries", // diaries | dreams | scars | timeline
    gameSub: "tables", // tables | history | rules
    storageSub: "desk", // desk | fridge | dimension_vault | corners | mailbox | trash | codex
    todOverride: "auto",
    seasonOverride: "auto",
    weatherOverride: "auto",
    activeBgSlot: "a",
    activeBgKey: "",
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

  function updateSceneBackdrop(season, tod) {
    const key = `${season}_${tod}`;
    if (key === state.activeBgKey) return;
    state.activeBgKey = key;
    const url = `./assets/bg_${key}.webp`;
    const nextSlot = state.activeBgSlot === "a" ? "b" : "a";
    const nextImg = $(`bg-layer-${nextSlot}`);
    const prevImg = $(`bg-layer-${state.activeBgSlot}`);
    if (!nextImg || !prevImg) return;
    nextImg.onload = () => {
      nextImg.classList.add("active");
      prevImg.classList.remove("active");
      state.activeBgSlot = nextSlot;
    };
    nextImg.src = url;
    if (nextImg.complete) {
      nextImg.classList.add("active");
      prevImg.classList.remove("active");
      state.activeBgSlot = nextSlot;
    }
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
    updateSceneBackdrop(season, tod);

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

    if ($("version-badge")) $("version-badge").textContent = `v${ov.version || "0.21.5-alpha"}`;
    const ext = ov.extractor || {};
    const presProto = ((ov.presence || {}).protocol) || {};
    const protoStatus = String(presProto.status || "online");
    const protoOnline = protoStatus !== "offline";
    const healthDot = $("health-dot");
    if (healthDot) {
      healthDot.className = protoOnline ? "dot ok" : "dot err";
      healthDot.title = `${protoOnline ? "QQ协议端在线" : "QQ协议端离线"} (${presProto.detail || protoStatus}) · ${ext.available ? `CoT评估正常(${ext.provider_id})` : `CoT评估未就绪(${ext.warning || ext.source})`}`;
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
        $("hud-fav-pill").textContent = "💛 星海伙伴";
      }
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
    const seasonLabelMap = { spring: "春", summer: "夏", autumn: "秋", winter: "冬" };
    const weatherIconMap = { clear: "☀️ 晴", partly_cloudy: "⛅ 多云", cloudy: "☁️ 阴", rain: "🌧️ 雨", thunder: "⛈️ 雷雨", snow: "❄️ 雪" };
    const { tod, season, weather } = resolveEffectiveAtmo();
    if ($("top-subtitle")) {
      const wTag = w.weather_label || weatherIconMap[weather] || "";
      const inT = h.indoor_temp_c != null ? ` · 屋内 ${h.indoor_temp_c}°C` : "";
      const fullSub = `${todMap[tod] || "🌙"} · ${w.city_label || "星海湾"} · ${seasonLabelMap[season] || w.season_zh || "冬"}季 ${w.temp_c ?? "—"}°C ${wTag}${inT} · 穿「${wd.name || "居家服"}」· 在${pos.name}`;
      $("top-subtitle").textContent = fullSub;
      $("top-subtitle").title = fullSub;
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
  // P2 External World: HUD Pills, Town SVG Layer & 5 World Drawer Panels
  // =========================================================================
  const TOWN_POS = {
    "vil:plaza": [490, 330],
    "vil:park": [240, 180],
    "vil:beach": [250, 480],
    "vil:farm": [760, 160],
    "vil:market": [650, 340],
    "vil:teahouse": [430, 225],
    "vil:woods": [745, 95],
    "vil:pier": [790, 505],
  };
  const TOWN_FALLBACK_META = {
    "vil:plaza": { name: "海湾小广场", short: "小广场", desc: "铺着浅色鹅卵石的海湾小广场，中央立着微微发光的月汐传送门。", adj: ["vil:market", "vil:park", "vil:beach", "vil:teahouse"] },
    "vil:park": { name: "海风公园", short: "公园", desc: "种满绿植和长椅的海风公园，树影摇晃，常有猫咪晒太阳。", adj: ["vil:plaza", "vil:beach", "vil:farm", "vil:woods"] },
    "vil:beach": { name: "月汐海滩", short: "海滩", desc: "细软白沙铺开的月汐海滩，海浪一层层推上岸。", adj: ["vil:plaza", "vil:park", "vil:pier"] },
    "vil:farm": { name: "半山花田农场", short: "农场", desc: "半山腰整整齐齐的菜畦与花田，泥土松软，空气里都是青草香。", adj: ["vil:park", "vil:market", "vil:woods"] },
    "vil:market": { name: "集市商店街", short: "集市", desc: "热闹的小商店街，杂货、种子、茶点与寄卖行一家挨着一家。", adj: ["vil:plaza", "vil:farm", "vil:teahouse"] },
    "vil:teahouse": { name: "街角茶馆咖啡屋", short: "茶馆", desc: "街角暖灯常亮的小茶咖馆，玻璃窗上总浮着薄薄的热气。", adj: ["vil:plaza", "vil:market"] },
    "vil:woods": { name: "后山树林与溪边", short: "后山", desc: "郁郁葱葱的后山树林，一条小溪顺着石头流过，夜里记得带手电。", adj: ["vil:park", "vil:farm", "vil:pier"] },
    "vil:pier": { name: "旧渔港栈桥", short: "渔港", desc: "木桩搭成的旧渔港栈桥伸进海湾深处，渔船随水波轻轻晃。", adj: ["vil:beach", "vil:woods"] },
  };
  const TOWN_ICON = {
    "vil:plaza": "⛲",
    "vil:park": "🌳",
    "vil:beach": "🏖",
    "vil:farm": "🌾",
    "vil:market": "🛒",
    "vil:teahouse": "☕",
    "vil:woods": "🌲",
    "vil:pier": "⚓",
  };
  const WORLD_DRAWER_KEYS = ["world_overview", "world_wallet", "world_farm", "world_shop", "world_bag", "world_portal", "world_trips", "world_loc_detail"];
  const WORLD_TAB_DEFS = [
    ["world_overview", "🏘 小镇总览"],
    ["world_wallet", "🪙 小钱包账本"],
    ["world_farm", "🌱 种植菜畦"],
    ["world_shop", "🛒 商店寄卖"],
    ["world_bag", "🎒 背包实用"],
    ["world_portal", "🌐 传送门与旅程"],
    ["world_trips", "📔 旅行手账"],
  ];
  const PORTAL_HOT_PLACES = [
    "天津五大道", "天津海河", "杭州西湖", "成都宽窄巷子", "大理洱海",
    "哈尔滨中央大街", "厦门鼓浪屿", "北京故宫", "西安大雁塔", "东京浅草寺",
  ];
  const POI_KIND_ZH = {
    park: "🌳 公园", garden: "🌷 花园", attraction: "🎡 景点", viewpoint: "🔭 观景台",
    museum: "🏛 博物馆", monument: "🗿 地标", historic: "🏯 古迹", tourism: "🎡 景点",
    cafe: "☕ 咖啡", restaurant: "🍜 美食", fast_food: "🍔 简餐", food: "🍜 美食",
    bakery: "🥐 烘焙", bar: "🍹 小馆", beach: "🏖 海滩", water: "🌊 水岸",
    shop: "🛍 特色小店", mall: "🛍 商场", market: "🏮 市集", hotel: "🏨 旅宿",
    transit: "🚉 车站", station: "🚉 车站", landmark: "✨ 地标", other: "📍 周边地点",
  };
  const TRAVEL_NOTE_KIND_ZH = {
    sight: "👀 风景见闻",
    poi: "📍 足迹打卡",
    food: "🍜 当地风味",
    souvenir: "🎁 带回纪念品",
    photo: "📸 旅行照片",
    journal: "✒️ 手账记录",
    npc: "💬 旅途邂逅",
  };
  const PLOT_STAGE_META = {
    empty: { icon: "🟫", label: "空地" },
    seed: { icon: "🌱", label: "种子期" },
    sprout: { icon: "🌿", label: "发芽期" },
    grow: { icon: "🌾", label: "生长期" },
    ripe: { icon: "🍓", label: "成熟可收" },
  };
  const UTILITY_TAG_ZH = {
    rain: "雨天", snow: "下雪", heat: "炎热", cold: "寒冷", dark: "夜路照明",
    garden: "园艺种菜", fishing: "垂钓", leisure: "休闲", clutter: "清洁整理",
    sun_exposure: "防晒", tired: "解乏", outdoor: "户外", home: "居家",
  };

  function ensureWorldChrome() {
    const vitals = $("hud-vitals");
    if (vitals && !$("hud-world-loc")) {
      const locPill = document.createElement("span");
      locPill.className = "glass-pill world-hud-pill";
      locPill.id = "hud-world-loc";
      locPill.setAttribute("role", "button");
      locPill.tabIndex = 0;
      locPill.title = "查看星湾小镇总览";
      locPill.textContent = "📍 —";
      locPill.addEventListener("click", () => openDrawer(state.world && state.world.state && state.world.state.layer === "portal_real" ? "world_portal" : "world_overview"));
      locPill.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openDrawer("world_overview"); } });
      vitals.appendChild(locPill);
    }
    if (vitals && !$("hud-world-money")) {
      const moneyPill = document.createElement("span");
      moneyPill.className = "glass-pill world-hud-pill";
      moneyPill.id = "hud-world-money";
      moneyPill.setAttribute("role", "button");
      moneyPill.tabIndex = 0;
      moneyPill.title = "查看小钱包与账本";
      moneyPill.textContent = "🪙 —";
      moneyPill.addEventListener("click", () => openDrawer("world_wallet"));
      moneyPill.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openDrawer("world_wallet"); } });
      vitals.appendChild(moneyPill);
    }

    const switcherMount = document.querySelector(".hud-bottom-line") || document.querySelector(".hud-float-top") || document.body;
    if ($("world-view-switcher") && $("world-view-switcher").parentElement !== switcherMount) {
      switcherMount.appendChild($("world-view-switcher"));
    }
    if (!$("world-view-switcher")) {
      const sw = document.createElement("div");
      sw.id = "world-view-switcher";
      sw.className = "world-view-switcher";
      sw.innerHTML = `
        <button class="glass-btn small" data-wview="home" type="button">🏠 阁楼室内</button>
        <button class="glass-btn small" data-wview="town" type="button">🏘 星湾小镇</button>
        <button class="glass-btn small" data-wview="portal" type="button">🌐 次元传送门</button>
        <button class="glass-btn small world-auto-btn" data-wview-auto="1" type="button" title="恢复跟随星澜所在层自动切换视图">🔄 自动</button>
        <button class="glass-btn small" id="btn-open-town-panel" type="button" title="打开小镇总览面板，查看简报与小镇纪事">🗺 小镇面板</button>
      `;
      const townPanelBtn = sw.querySelector("#btn-open-town-panel");
      if (townPanelBtn) {
        townPanelBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          openDrawer("world_overview");
        });
      }
      sw.addEventListener("click", (e) => {
        const btn = e.target && e.target.closest ? e.target.closest("button") : null;
        if (!btn || !sw.contains(btn)) return;
        if (btn.hasAttribute("data-wview-auto")) {
          state.worldViewUserPinned = false;
        } else {
          const v = btn.getAttribute("data-wview");
          if (v === "home" || v === "town" || v === "portal") {
            state.worldView = v;
            state.worldViewUserPinned = true;
          }
        }
        syncWorldView();
      });
      switcherMount.appendChild(sw);
    }

    if (!$("town-map-layer")) {
      const stage = $("island-stage");
      if (stage) {
        const layer = document.createElement("div");
        layer.id = "town-map-layer";
        layer.className = "town-map-layer";
        layer.style.cssText = "display:none; position:absolute; inset:0; z-index:24; pointer-events:auto;";
        layer.innerHTML = `<svg id="town-map-svg" viewBox="0 0 1000 620" preserveAspectRatio="xMidYMid meet" style="width:100%;height:100%;display:block;" role="img" aria-label="星湾小镇矢量地图"></svg>`;
        stage.appendChild(layer);
        layer.addEventListener("click", (e) => {
          if (movedDist > 6) return;
          const node = e.target && e.target.closest ? e.target.closest("[data-town-loc]") : null;
          if (!node || !layer.contains(node)) return;
          const lid = node.getAttribute("data-town-loc");
          if (!lid) return;
          e.stopPropagation();
          state.worldFocusLoc = lid;
          openDrawer("world_loc_detail");
        });
      }
    }

    if (!$("portal-map-layer")) {
      const stage = $("island-stage");
      if (stage) {
        const layer = document.createElement("div");
        layer.id = "portal-map-layer";
        layer.className = "portal-map-layer";
        layer.style.cssText = "display:none; position:absolute; inset:0; z-index:24; pointer-events:auto;";
        layer.innerHTML = `
          <div class="portal-map-shell">
            <div class="portal-map-side liquid-glass">
              <div class="portal-side-kicker">MOONLIT PORTAL · OSM REAL WORLD</div>
              <div class="portal-side-title">🌐 次元传送门</div>
              <div class="portal-side-desc">推开月汐门环，去真实世界的街巷、湖泊与海边看看。</div>
              <input id="portal-canvas-input" type="text" maxlength="80" placeholder="如 天津五大道、杭州西湖" autocomplete="off" />
              <div class="form-row" style="margin-top:8px;">
                <button class="glass-btn small cta" id="btn-portal-canvas-search" type="button">🔍 查找地点</button>
                <button class="glass-btn small" data-portal-open="1" type="button">打开传送门面板</button>
              </div>
              <div class="portal-side-label">热门灵感 · 点击填入并查找</div>
              <div class="portal-chip-list">
                ${PORTAL_HOT_PLACES.slice(0, 8).map((p) => `<button class="chip-act" data-portal-canvas-chip="${esc(p)}" type="button">${esc(p)}</button>`).join("")}
              </div>
              <div class="muted-txt" style="font-size:11px;line-height:1.55;margin-top:8px;">只查询免费 OSM 地理编码与缓存，不会直接让她移动；在抽屉里挑选候选地点后再出发。</div>
            </div>
            <div class="portal-hero-panel liquid-glass">
              <div class="portal-ring-wrap" aria-hidden="true">
                <svg class="portal-ring-svg" viewBox="0 0 240 240">
                  <defs>
                    <linearGradient id="portal-ring-grad" x1="0" y1="0" x2="1" y2="1">
                      <stop offset="0%" stop-color="#38bdf8"></stop>
                      <stop offset="50%" stop-color="#a855f7"></stop>
                      <stop offset="100%" stop-color="#f472b6"></stop>
                    </linearGradient>
                    <radialGradient id="portal-core-grad">
                      <stop offset="0%" stop-color="#fdf4ff" stop-opacity="0.95"></stop>
                      <stop offset="55%" stop-color="#c084fc" stop-opacity="0.5"></stop>
                      <stop offset="100%" stop-color="#4f46e5" stop-opacity="0.1"></stop>
                    </radialGradient>
                  </defs>
                  <circle class="portal-ring-glow" cx="120" cy="120" r="106" fill="url(#portal-core-grad)"></circle>
                  <circle class="portal-ring-outer" cx="120" cy="120" r="96" fill="none" stroke="url(#portal-ring-grad)" stroke-width="6" stroke-linecap="round" stroke-dasharray="24 12"></circle>
                  <circle class="portal-ring-mid" cx="120" cy="120" r="82" fill="none" stroke="url(#portal-ring-grad)" stroke-width="3.5" stroke-dasharray="10 8"></circle>
                  <circle class="portal-ring-inner" cx="120" cy="120" r="67" fill="none" stroke="#e0e7ff" stroke-opacity="0.85" stroke-width="2" stroke-dasharray="4 9"></circle>
                  <circle cx="120" cy="120" r="61" fill="url(#portal-core-grad)"></circle>
                </svg>
                <div class="portal-ring-emoji">🌐</div>
              </div>
              <div id="portal-map-dynamic" class="portal-map-dynamic"></div>
            </div>
          </div>
        `;
        stage.appendChild(layer);
        layer.addEventListener("click", (e) => {
          if (movedDist > 6) return;
          const target = e.target;
          if (!target || !target.closest) return;
          const openBtn = target.closest("[data-portal-open]");
          if (openBtn && layer.contains(openBtn)) {
            e.stopPropagation();
            openDrawer("world_portal");
            return;
          }
          const homeBtn = target.closest("[data-portal-canvas-home]");
          if (homeBtn && layer.contains(homeBtn)) {
            e.stopPropagation();
            runAction({ action: "world_return_home" });
            return;
          }
          const chipBtn = target.closest("[data-portal-canvas-chip]");
          if (chipBtn && layer.contains(chipBtn)) {
            e.stopPropagation();
            const place = chipBtn.getAttribute("data-portal-canvas-chip") || "";
            const inp = $("portal-canvas-input");
            if (inp) inp.value = place;
            state.portalDraft = place;
            openDrawer("world_portal");
            searchPortalPlaces(place);
            return;
          }
          const searchBtn = target.closest("#btn-portal-canvas-search");
          if (searchBtn && layer.contains(searchBtn)) {
            e.stopPropagation();
            const inp = $("portal-canvas-input");
            const q = inp ? String(inp.value || "").trim() : "";
            state.portalDraft = q;
            openDrawer("world_portal");
            searchPortalPlaces(q);
          }
        });
        layer.addEventListener("keydown", (e) => {
          if (e.key === "Enter" && e.target && e.target.id === "portal-canvas-input") {
            e.preventDefault();
            const q = String(e.target.value || "").trim();
            state.portalDraft = q;
            openDrawer("world_portal");
            searchPortalPlaces(q);
          }
        });
      }
    }
  }

  function worldLocations() {
    const w = state.world || {};
    const raw = Array.isArray(w.locations) ? w.locations : [];
    const byId = {};
    raw.forEach((l) => { if (l && l.location_id) byId[l.location_id] = l; });
    return Object.keys(TOWN_POS).map((lid) => {
      const b = byId[lid] || {};
      const fb = TOWN_FALLBACK_META[lid] || { name: lid, short: lid, desc: "", adj: [] };
      return {
        location_id: lid,
        name: b.name || fb.name,
        short: b.short || fb.short || b.name || fb.name,
        desc: b.desc || fb.desc,
        adj: Array.isArray(b.adj) && b.adj.length ? b.adj : fb.adj,
        npc_ids: Array.isArray(b.npc_ids) ? b.npc_ids : [],
        shop_ids: Array.isArray(b.shop_ids) ? b.shop_ids : [],
        active_events: Array.isArray(b.active_events) ? b.active_events : [],
        ripe_plots: Number(b.ripe_plots || 0),
        is_current: Boolean(b.is_current),
      };
    });
  }

  function syncHudOffsetVar() {
    const header = document.querySelector(".hud-float-top");
    if (!header || !header.getBoundingClientRect) return;
    const bottom = header.getBoundingClientRect().bottom;
    if (bottom > 0 && Number.isFinite(bottom)) {
      const px = Math.ceil(bottom + 10) + "px";
      document.documentElement.style.setProperty("--hud-bottom-y", px);
    }
  }

  function syncWorldHud() {
    ensureWorldChrome();
    const w = state.world || {};
    const ws = w.state || {};
    const wallet = w.wallet || {};
    const locPill = $("hud-world-loc");
    if (locPill) {
      let txt = "📍 —";
      if (ws.in_transit) {
        const tt = (ws.transit_target && (ws.transit_target.location_name || ws.transit_target.location_id)) || "";
        txt = `🚶 路上${tt ? " · " + String(tt).slice(0, 10) : ""}`;
      } else if (ws.layer === "village") {
        const loc = worldLocations().find((l) => l.location_id === ws.location_id);
        const short = (loc && (loc.short || loc.name)) || ws.location_name || "星湾小镇";
        txt = `🏖 ${short}`;
      } else if (ws.layer === "portal_real") {
        txt = `🌍 ${ws.location_name || "远方旅途"}`;
      } else if (ws.layer || ws.location_name) {
        txt = "🏠 海畔阁楼";
      }
      locPill.textContent = txt;
      locPill.title = `当前位置：${ws.location_name || "海畔阁楼"}${ws.in_transit ? `（从${ws.transit_from_name || "出发地"}出发，旅途中）` : ""} · 点击查看小镇总览`;
      locPill.classList.toggle("on-transit", Boolean(ws.in_transit));
    }
    const moneyPill = $("hud-world-money");
    if (moneyPill) {
      moneyPill.textContent = wallet.balance !== undefined && wallet.balance !== null ? `🪙 ${Number(wallet.balance) || 0} 星贝` : "🪙 —";
      if (wallet.balance !== undefined && wallet.balance !== null) {
        moneyPill.title = `每日零花钱 ${Number(wallet.allowance_daily || 0)} 星贝 · 累计收入 ${Number(wallet.total_earned || 0)} · 点击查看小钱包账本`;
      }
    }
    syncHudOffsetVar();
  }

  function syncWorldView() {
    ensureWorldChrome();
    if (!state.worldViewUserPinned && state.world && state.world.state) {
      const layerName = state.world.state.layer;
      state.worldView = layerName === "portal_real" ? "portal" : (layerName === "village" ? "town" : "home");
    }
    const isTown = state.worldView === "town";
    const isPortal = state.worldView === "portal";
    const layer = $("town-map-layer");
    if (layer) layer.style.display = isTown ? "block" : "none";
    const portalLayer = $("portal-map-layer");
    if (portalLayer) portalLayer.style.display = isPortal ? "block" : "none";
    const stage = $("island-stage");
    if (stage) {
      stage.classList.toggle("town-view-active", isTown);
      stage.classList.toggle("portal-view-active", isPortal);
    }
    document.querySelectorAll("#world-view-switcher [data-wview]").forEach((b) => {
      b.classList.toggle("active-atmo", b.getAttribute("data-wview") === state.worldView);
    });
    const autoBtn = document.querySelector("#world-view-switcher [data-wview-auto]");
    if (autoBtn) autoBtn.classList.toggle("active-atmo", !state.worldViewUserPinned);
    if (isTown) renderTownMap();
    if (isPortal) renderPortalMapLayer();
  }

  function _parseJsonField(val, fallback) {
    if (typeof val === "string") {
      try { return JSON.parse(val); } catch (_e) { return fallback; }
    }
    return val === undefined || val === null ? fallback : val;
  }

  function _normTripClient(t) {
    if (!t || typeof t !== "object") return null;
    const out = Object.assign({}, t);
    out.weather_json = _parseJsonField(t.weather_json, {});
    out.cultural_json = _parseJsonField(t.cultural_json, {});
    out.pois_json = _parseJsonField(t.pois_json, []);
    out.highlights_json = _parseJsonField(t.highlights_json, []);
    if (!Array.isArray(out.pois_json)) out.pois_json = [];
    if (!Array.isArray(out.highlights_json)) out.highlights_json = [];
    if (!out.weather_json || typeof out.weather_json !== "object") out.weather_json = {};
    if (!out.cultural_json || typeof out.cultural_json !== "object") out.cultural_json = {};
    return out;
  }

  function worldTravelSnapshot() {
    const w = state.world || {};
    const t = state.worldTravel && typeof state.worldTravel === "object" ? state.worldTravel : {};
    const activeTrip = _normTripClient(t.active_trip || w.active_trip || null);
    const recentRaw = Array.isArray(t.recent_trips) ? t.recent_trips : (Array.isArray(w.recent_trips) ? w.recent_trips : []);
    const notesRaw = Array.isArray(t.travel_notes) ? t.travel_notes : (Array.isArray(w.travel_notes) ? w.travel_notes : []);
    return {
      active_trip: activeTrip,
      recent_trips: recentRaw.map(_normTripClient).filter(Boolean),
      travel_notes: notesRaw.filter((n) => n && typeof n === "object"),
      journal_dir: t.journal_dir || w.journal_dir || "",
    };
  }

  function renderPortalMapLayer() {
    const dyn = $("portal-map-dynamic");
    if (!dyn) return;
    const w = state.world || {};
    const ws = w.state || {};
    const travel = worldTravelSnapshot();
    const trip = travel.active_trip;
    const weather = trip ? (trip.weather_json || {}) : {};
    let html = "";
    if (ws.layer === "portal_real" && trip) {
      const tempTxt = weather.temp_c !== undefined && weather.temp_c !== null ? `${Number(weather.temp_c).toFixed(1).replace(/\.0$/, "")}°C` : "温度同步中";
      const weatherTxt = weather.weather_label || "当地天气";
      html = `
        <div class="portal-status-pill">${ws.in_transit ? "🚪 门环跃迁中" : "✨ 次元旅程进行中"}</div>
        <h2 class="portal-hero-title">正在 ${esc(trip.destination_name || "远方")} 旅行中</h2>
        <div class="portal-hero-address">${esc(trip.address_label || trip.destination_input || "")}</div>
        <div class="portal-mini-grid">
          <div class="portal-mini-card"><span>🌤 当地天气</span><strong>${esc(weatherTxt)} · ${esc(tempTxt)}</strong></div>
          <div class="portal-mini-card"><span>📍 当前位置</span><strong>${esc(ws.location_name || trip.destination_name || "旅途中")}</strong></div>
        </div>
        <div class="form-row" style="justify-content:center;margin-top:14px;">
          <button class="glass-btn cta" data-portal-open="1" type="button">打开传送门与当前旅程</button>
          <button class="glass-btn" data-portal-canvas-home="1" type="button">🏠 让她回家</button>
        </div>
      `;
    } else {
      html = `
        <div class="portal-status-pill">🌙 MOONLIT GATEWAY · 待命</div>
        <h2 class="portal-hero-title">月汐传送门 · 静候开启</h2>
        <div class="portal-hero-address">可前往真实城市或景点</div>
        ${ws.in_transit ? `<div class="muted-txt" style="margin-top:8px;">🚶 星澜正在路上：前往 ${esc(ws.transit_target && (ws.transit_target.location_name || ws.transit_target.name) || ws.location_name || "目的地")}</div>` : ""}
        <div class="form-row" style="justify-content:center;margin-top:14px;">
          <button class="glass-btn cta" data-portal-open="1" type="button">打开传送门面板</button>
        </div>
      `;
    }
    if (dyn.__lastHtml !== html) {
      dyn.innerHTML = html;
      dyn.__lastHtml = html;
    }
  }

  function renderTownMap() {
    const svg = $("town-map-svg");
    if (!svg) return;
    const w = state.world || {};
    const ws = w.state || {};
    const locs = worldLocations();
    const locMap = {};
    locs.forEach((l) => { locMap[l.location_id] = l; });
    const npcs = Array.isArray(w.npcs) ? w.npcs : [];

    const seenRoads = {};
    const roads = [];
    locs.forEach((loc) => {
      const p1 = TOWN_POS[loc.location_id];
      (Array.isArray(loc.adj) ? loc.adj : []).forEach((aid) => {
        if (typeof aid !== "string" || !TOWN_POS[aid]) return;
        const key = [loc.location_id, aid].sort().join("|");
        if (seenRoads[key]) return;
        seenRoads[key] = true;
        const p2 = TOWN_POS[aid];
        const mx = (p1[0] + p2[0]) / 2;
        const my = (p1[1] + p2[1]) / 2;
        const dx = p2[0] - p1[0];
        const dy = p2[1] - p1[1];
        const len = Math.max(1, Math.hypot(dx, dy));
        const bend = 16;
        const cx = (mx - (dy / len) * bend).toFixed(1);
        const cy = (my + (dx / len) * bend).toFixed(1);
        const d = `M ${p1[0]} ${p1[1]} Q ${cx} ${cy} ${p2[0]} ${p2[1]}`;
        roads.push(`<path d="${d}" class="town-road-edge"/><path d="${d}" class="town-road"/>`);
      });
    });

    const nodesHtml = locs.map((loc) => {
      const lid = loc.location_id;
      const [x, y] = TOWN_POS[lid];
      const cur = loc.is_current || (ws.layer === "village" && !ws.in_transit && ws.location_id === lid);
      const names = [];
      npcs.forEach((n) => {
        if (!n || n.location_id !== lid) return;
        const nm = String(n.name || "").trim();
        if (nm && !names.includes(nm)) names.push(nm);
      });
      const npcLine = names.slice(0, 2).join(" · ");
      const icon = TOWN_ICON[lid] || "📍";
      const subLine = cur ? "✦ 当前所在" : (loc.active_events.length ? `⚡ ${loc.active_events.length} 件事发生中` : "点击查看详情");
      return `
        <g class="town-node vil-node${cur ? " is-current" : ""}" data-loc="${esc(lid)}" data-town-loc="${esc(lid)}" tabindex="0" role="button" aria-label="${esc(loc.name)}">
          <title>${esc(loc.name)} — 点击打开场所详情</title>
          <rect class="town-node-card" x="${x - 68}" y="${y - 26}" width="136" height="52" rx="17"></rect>
          <text x="${x - 48}" y="${y + 8}" font-size="23" text-anchor="middle">${icon}</text>
          <text x="${x - 29}" y="${y - 3}" font-size="12.5" font-weight="700" fill="#1e293b">${esc(loc.short)}</text>
          <text x="${x - 29}" y="${y + 14}" font-size="9.5" fill="${cur ? "#2563eb" : "#64748b"}">${esc(subLine)}</text>
          ${loc.ripe_plots > 0 ? `<g class="town-badge-ripe"><circle cx="${x + 62}" cy="${y - 24}" r="14" fill="#f59e0b" stroke="#fff" stroke-width="2"></circle><text x="${x + 62}" y="${y - 20}" font-size="12" text-anchor="middle">🍓</text></g>` : ""}
          ${loc.active_events && loc.active_events.length ? `<g class="town-badge-event"><circle cx="${x - 62}" cy="${y - 24}" r="12" fill="#f59e0b" stroke="#fff" stroke-width="2"></circle><text x="${x - 62}" y="${y - 19.5}" font-size="13" font-weight="800" fill="#fff" text-anchor="middle">!</text></g>` : ""}
          ${npcLine ? `<text x="${x}" y="${y + 49}" text-anchor="middle" font-size="11" font-weight="600" fill="#334155" style="paint-order:stroke;stroke:rgba(255,255,255,0.88);stroke-width:4px;stroke-linejoin:round;">${esc(npcLine)}</text>` : ""}
        </g>
      `;
    }).join("");

    let actorX = 292;
    let actorY = 416;
    let actorLabel = "她在家";
    let transitLine = "";
    if (ws.in_transit) {
      const targetLid = ws.transit_target && ws.transit_target.location_id;
      const tPos = TOWN_POS[targetLid] || TOWN_POS["vil:plaza"];
      const fromLoc = locs.find((l) => l.name === ws.transit_from_name || l.short === ws.transit_from_name);
      const fPos = (fromLoc && TOWN_POS[fromLoc.location_id]) || (TOWN_POS[ws.location_id]) || TOWN_POS["vil:plaza"];
      actorX = Math.round((fPos[0] + tPos[0]) / 2);
      actorY = Math.round((fPos[1] + tPos[1]) / 2) + 24;
      actorLabel = "🚶 在路上";
      transitLine = `<path d="M ${fPos[0]} ${fPos[1]} L ${tPos[0]} ${tPos[1]}" stroke="#2563eb" stroke-width="3" stroke-dasharray="7 7" fill="none" opacity="0.72"/>`;
    } else if (ws.layer === "village" && TOWN_POS[ws.location_id]) {
      const [lx, ly] = TOWN_POS[ws.location_id];
      actorX = lx + 86;
      actorY = ly + 48;
      actorLabel = "✨ 星澜";
    }

    svg.innerHTML = `
      <defs>
        <linearGradient id="town-sea-grad" x1="0" y1="0" x2="0.7" y2="1">
          <stop offset="0%" stop-color="#9adcf5"></stop>
          <stop offset="100%" stop-color="#c8eef7"></stop>
        </linearGradient>
        <linearGradient id="town-land-grad" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stop-color="#e1f1d8"></stop>
          <stop offset="100%" stop-color="#cfe9c8"></stop>
        </linearGradient>
        <radialGradient id="town-portal-grad">
          <stop offset="0%" stop-color="#f5d0fe" stop-opacity="0.95"></stop>
          <stop offset="55%" stop-color="#c4b5fd" stop-opacity="0.55"></stop>
          <stop offset="100%" stop-color="#c4b5fd" stop-opacity="0"></stop>
        </radialGradient>
        <filter id="town-soft-shadow" x="-20%" y="-20%" width="140%" height="150%">
          <feDropShadow dx="0" dy="5" stdDeviation="6" flood-color="#1e3a5f" flood-opacity="0.18"></feDropShadow>
        </filter>
      </defs>
      <rect x="0" y="0" width="1000" height="620" rx="26" fill="url(#town-sea-grad)"></rect>
      <g stroke="rgba(255,255,255,0.52)" stroke-width="2.5" fill="none" stroke-linecap="round">
        <path d="M 30 330 Q 52 322 74 330 T 118 330"></path>
        <path d="M 36 380 Q 58 372 80 380 T 124 380"></path>
        <path d="M 470 578 Q 495 568 520 578 T 570 578"></path>
        <path d="M 610 592 Q 635 582 660 592 T 710 592"></path>
        <path d="M 882 595 Q 904 587 926 595 T 970 595"></path>
      </g>
      <path d="M 1000 455 C 930 445 905 470 885 520 C 865 565 760 570 680 545 C 595 518 500 515 420 532 C 330 552 230 555 165 515 C 100 475 90 405 75 330 C 60 250 35 210 0 195" fill="none" stroke="#f3dfb4" stroke-width="54" stroke-linecap="round"></path>
      <path d="M 0 0 H 1000 V 455 C 930 445 905 470 885 520 C 865 565 760 570 680 545 C 595 518 500 515 420 532 C 330 552 230 555 165 515 C 100 475 90 405 75 330 C 60 250 35 210 0 195 Z" fill="url(#town-land-grad)"></path>
      <ellipse cx="250" cy="492" rx="92" ry="38" fill="#f5e3ba" opacity="0.95"></ellipse>
      <ellipse cx="755" cy="98" rx="138" ry="86" fill="#b7d8a4" opacity="0.62"></ellipse>
      <ellipse cx="235" cy="176" rx="108" ry="76" fill="#c2e4b6" opacity="0.72"></ellipse>
      <ellipse cx="246" cy="194" rx="24" ry="12" fill="#a5dff0" opacity="0.8"></ellipse>
      <g fill="#c7b28e" opacity="0.22" stroke="#b79f78" stroke-opacity="0.25">
        <rect x="680" y="122" width="150" height="18" rx="6"></rect>
        <rect x="688" y="144" width="142" height="18" rx="6"></rect>
        <rect x="694" y="166" width="134" height="18" rx="6"></rect>
        <rect x="702" y="188" width="120" height="18" rx="6"></rect>
      </g>
      <g opacity="0.88">
        <circle cx="156" cy="130" r="17" fill="#8bc78a"></circle><circle cx="176" cy="118" r="14" fill="#7fbd84"></circle><circle cx="132" cy="166" r="14" fill="#95cd8f"></circle>
        <circle cx="690" cy="56" r="17" fill="#86c184"></circle><circle cx="822" cy="66" r="16" fill="#8bc78a"></circle><circle cx="838" cy="116" r="15" fill="#7fbd84"></circle>
        <circle cx="835" cy="240" r="16" fill="#93ca8d"></circle><circle cx="116" cy="270" r="14" fill="#9ad092"></circle>
      </g>
      <circle cx="490" cy="330" r="62" fill="#ebe5d8" opacity="0.72"></circle>
      <g stroke="#b98f5f" stroke-width="10" stroke-linecap="round">
        <path d="M 790 492 L 892 580"></path>
      </g>
      <g stroke="#e2c391" stroke-width="6" stroke-linecap="round" stroke-dasharray="3 6">
        <path d="M 790 492 L 892 580"></path>
      </g>
      <g class="town-roads">${roads.join("")}</g>
      <path d="M 340 394 Q 406 378 452 350" stroke="#c8b797" stroke-width="3" stroke-dasharray="4 6" fill="none" opacity="0.75"></path>
      ${transitLine}
      <g class="town-portal-point" transform="translate(395,330)">
        <circle r="34" fill="url(#town-portal-grad)"></circle>
        <circle r="14" fill="#ede9fe" stroke="#a78bfa" stroke-width="2"></circle>
        <text y="6" text-anchor="middle" font-size="16">✨</text>
        <text y="34" text-anchor="middle" font-size="10" font-weight="700" fill="#6d28d9" style="paint-order:stroke;stroke:rgba(255,255,255,0.9);stroke-width:3px;">月汐传送门</text>
      </g>
      <g class="town-home-marker" transform="translate(344,394)">
        <path d="M -24 2 L 0 -20 L 24 2 Z" fill="#e07a6f" stroke="#fff" stroke-width="1.5"></path>
        <rect x="-18" y="2" width="36" height="24" rx="4" fill="#fff7e8" stroke="#d6c5a8" stroke-width="1.2"></rect>
        <rect x="-5" y="11" width="10" height="15" rx="2" fill="#b08968"></rect>
        <text x="0" y="43" text-anchor="middle" font-size="11" font-weight="700" fill="#475569" style="paint-order:stroke;stroke:rgba(255,255,255,0.9);stroke-width:4px;">🏠 家 · 海畔阁楼</text>
      </g>
      <g class="town-nodes">${nodesHtml}</g>
      <g class="town-actor-on-map" style="pointer-events:none;">
        <ellipse cx="${actorX}" cy="${actorY}" rx="22" ry="6.5" fill="rgba(15,23,42,0.24)"></ellipse>
        <image id="town-actor-sprite" href="./assets/xinglan_chibi_idle.png" x="${actorX - 38}" y="${actorY - 78}" width="76" height="76" preserveAspectRatio="xMidYMid meet"></image>
        <rect x="${actorX - 38}" y="${actorY - 9}" width="76" height="20" rx="10" fill="rgba(15,23,42,0.78)" stroke="rgba(255,255,255,0.7)" stroke-width="1"></rect>
        <text x="${actorX}" y="${actorY + 5}" text-anchor="middle" font-size="10.5" font-weight="700" fill="#fff">${esc(actorLabel)}</text>
      </g>
      <g class="town-map-legend" transform="translate(22,18)" style="pointer-events:none;">
        <rect width="330" height="60" rx="18" fill="rgba(255,255,255,0.84)" stroke="rgba(255,255,255,0.96)" stroke-width="1.5" filter="url(#town-soft-shadow)"></rect>
        <text x="16" y="25" font-size="15.5" font-weight="800" fill="#1e3a5f">🏘 ${esc(w.village_name || "星湾小镇")}</text>
        <text x="16" y="46" font-size="11" fill="#475569">🍓 成熟菜畦　! 小镇事件　✨ 月汐传送门</text>
      </g>
    `;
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

    if (WORLD_DRAWER_KEYS.indexOf(key) !== -1) {
      renderWorldDrawerContent(key, titleEl, bodyEl);
      bindWorldDrawerEvents(bodyEl);
      bindDrawerEvents();
      return;
    }

    if (key === "kitchen") {
      titleEl.textContent = "🍳 厨房灶台 · 原料与合成工坊 & 品尝辞典";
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
              <span>🧠 MOSS 顾问对谈 (12 工具 · 上限 ${curSteps} 步)</span>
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
                        return `<div class="gm-msg ${m.role === "user" ? "user" : "assistant"}"><strong>${m.role === "user" ? "维C" : "550W MOSS"}</strong> · ${esc(m.time_str || "")}\n${esc(m.content)}${traceTxt ? `<div class="gm-trace-badge">${esc(traceTxt)}</div>` : ""}</div>`;
                      }).join("")}
                    </div>
                  `).join("") || '<div class="muted-txt">向 MOSS 提问：排查注入截断、CoT 评估或发起运维提案。</div>'}
                </div>
                ${turns.length ? `<button class="gm-float-bottom hidden" id="btn-gm-float-bottom" type="button">↓ 回到底端</button>` : ""}
              </div>
              ${turns.length ? `
                <nav class="gm-turn-rail" id="gm-turn-rail" aria-label="对话轮次定位条">
                  ${turns.map((t) => `<button class="gm-rail-dot ${t.idx === activeIdx ? "active" : ""}" data-rail-turn="${t.idx}" title="第 ${t.idx} 轮 (${esc(t.timeStr)}): ${esc(t.preview)}" type="button">${t.idx}</button>`).join("")}
                </nav>` : ""}
            </div>
            <div class="form-row" style="margin-top:8px;">
              <input type="text" id="gm-chat-input" placeholder="问 MOSS 任何运行状况或参数建议…" style="flex:1;" ${state.gmBusy ? "disabled" : ""} />
              <button class="glass-btn small cta" id="btn-gm-send" type="button" ${state.gmBusy ? "disabled" : ""}>${state.gmBusy ? "算力推演中…" : "发送"}</button>
            </div>
          </div>

          ${proposals.length ? `
          <div class="sub-glass">
            <h4><span>Phase 3 · 550W 受控提案确认卡</span></h4>
            ${proposals.slice(0, 6).map((pr) => `
              <div class="item-row" style="flex-direction:column;align-items:stretch;">
                <div><strong>${esc(pr.title)}</strong> <span class="muted-txt">[${esc(pr.status)}]</span></div>
                <div class="muted-txt">${esc(pr.summary)}</div>
                ${pr.status === "pending" ? `<div class="form-row"><button class="glass-btn small cta" data-gm-prop-ok="${esc(pr.proposal_id)}" type="button">确认应用</button><button class="glass-btn small" data-gm-prop-no="${esc(pr.proposal_id)}" type="button">忽略</button></div>` : pr.status === "applied" ? `<div class="form-row"><button class="glass-btn small" data-gm-prop-rb="${esc(pr.proposal_id)}" type="button">↩ 回滚</button></div><div class="muted-txt">${esc(pr.result_msg || "")}</div>` : `<div class="muted-txt">${esc(pr.result_msg || "")}</div>`}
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
      titleEl.textContent = "🪟 海天落地窗 · 内外气候与空调窗控";
      const winCorner = (hm.corners || []).find((c) => c.id === "windowsill") || {};
      const placedWin = winCorner.placed_items || [];
      const cs = hm.climate_summary || {};
      const curHvac = h.hvac_mode || "auto";
      const curWin = h.window_state || "closed";
      const curTgt = h.hvac_target_c ?? 22.5;
      bodyEl.innerHTML = `
        <div class="sub-glass">
          <h4>
            <span>🌤️ 室外实况：${esc(w.city_label || "星海湾四季模拟")}</span>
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
                      <option value="windowsill">摆上:海天窗台</option>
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
        ${skills.length ? `<div class="sub-glass"><h4><span>🧩 星澜自写技能 (${skills.length})</span></h4><div class="muted-txt">${skills.map((sk) => esc(sk)).join(" · ")}</div></div>` : ""}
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
          `).join("") || '<div class="sub-glass"><div class="muted-txt">桌面暂无活跃对局。群内/私聊可用 <code>%五子棋 星澜</code> / <code>%黑白棋 星澜</code> / <code>%21点 单挑</code> 开局。</div></div>'}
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
            <div class="item-row"><strong>21 点牌桌</strong><span class="muted-txt"><code>%21点 单挑</code> | <code>%21点 多人</code> | <code>%21点 抽庄</code> → <code>%21点 上桌</code> → <code>%21点 发牌</code> → <code>要牌|停牌|开牌</code></span></div>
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
        ["game_use_light_model", "棋牌独立轻量模型路由"],
        ["presence_monitor_enabled", "掉线与整机休眠连续性监测"],
        ["napcat_offline_block_outbound", "断线拦截自主外发"],
        ["gm_patrol_enabled", "550W MOSS 每日体检总结"],
      ];
      bodyEl.innerHTML = `
        <div class="sub-glass">
          <h4><span>核心开关总闸 (12项)</span><button class="glass-btn small" id="btn-rebuild" type="button">重建投影</button></h4>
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
        </div>
        <div class="sub-glass">
          <h4><span>🔇 会话黑名单 (${bl.length}) & quiet_hours 门控</span></h4>
          <div class="form-row" style="margin-bottom:6px;">
            <input type="text" id="bl-add-val" placeholder="输入 UMO 或纯群号/QQ号" style="flex:1;" />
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
            <span>📡 NapCat 与休眠连续性</span>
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

    bodyEl.insertAdjacentHTML("afterbegin", renderWorldTabsNav());
    bindWorldDrawerEvents(bodyEl);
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

    // MOSS Sub-tabs & Actions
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

    // Agent-style MOSS chat scroll-to-latest + turn locator rail + jump-to-bottom button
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
    bodyEl.querySelectorAll("[data-gm-prop-rb]").forEach((b) => {
      b.addEventListener("click", () => runAction({ action: "gm_proposal_rollback", proposal_id: b.getAttribute("data-gm-prop-rb") }));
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

  function renderWorldTabsNav() {
    const cur = state.activeObj;
    return `
      <div class="sub-tabs world-drawer-tabs" role="tablist" aria-label="外部世界功能页签">
        ${WORLD_TAB_DEFS.map(([k, label]) => `<button class="chip-act ${cur === k ? "on" : ""}" data-world-tab="${k}" type="button">${label}</button>`).join("")}
        <button class="chip-act world-home-chip" data-world-home="1" type="button" title="让她返回海畔阁楼">🏠 让她回家</button>
      </div>
    `;
  }

  function renderWorldNotice() {
    if (state.world) return "";
    return `<div class="sub-glass world-notice"><span>🏘 外部世界数据暂未同步（世界引擎可能尚未就绪）。原有箱庭功能不受影响。</span><button class="glass-btn small" id="btn-world-retry" type="button">重试同步</button></div>`;
  }

  function fmtWorldClock(ts) {
    const n = Number(ts || 0);
    if (!Number.isFinite(n) || n <= 0) return "—";
    const d = new Date(n * 1000);
    if (Number.isNaN(d.getTime())) return "—";
    return [d.getHours(), d.getMinutes(), d.getSeconds()].map((v) => String(v).padStart(2, "0")).join(":");
  }

  function worldLocName(lid) {
    if (!lid) return "小镇";
    const found = worldLocations().find((l) => l.location_id === lid);
    return found ? found.name : String(lid);
  }

  function renderWorldDrawerContent(key, titleEl, bodyEl) {
    const titles = {
      world_overview: "🏘 星湾小镇 · 总览与今日简报",
      world_wallet: "🪙 小钱包 · 余额、津贴与收支账本",
      world_farm: "🌱 半山花田农场 · 六格种植菜畦",
      world_shop: "🛒 小镇商店街 · 货架、折扣与寄卖估价",
      world_bag: "🎒 随身背包 · 实用物品与耐用小物",
      world_portal: "🌐 传送门与当前旅程 · 通往真实世界",
      world_trips: "📔 旅行手账与相册 · 星澜的远方记忆",
      world_loc_detail: `📍 ${worldLocName(state.worldFocusLoc)} · 场所详情`,
    };
    titleEl.textContent = titles[key] || "🏘 外部世界";
    let html = "";
    if (key === "world_overview") html = renderWorldOverview();
    else if (key === "world_wallet") html = renderWorldWallet();
    else if (key === "world_farm") html = renderWorldFarm();
    else if (key === "world_shop") html = renderWorldShop();
    else if (key === "world_bag") html = renderWorldBag();
    else if (key === "world_portal") html = renderWorldPortal();
    else if (key === "world_trips") html = renderWorldTrips();
    else if (key === "world_loc_detail") html = renderWorldLocDetail();
    bodyEl.innerHTML = `${renderWorldTabsNav()}${renderWorldNotice()}${html}`;
  }

  function renderWorldOverview() {
    const w = state.world || {};
    const ws = w.state || {};
    const brief = w.daily_brief || {};
    const summary = brief.summary || {};
    const bi = summary.buy_interest || {};
    const locFlavors = summary.location_flavors || {};
    const deals = Array.isArray(summary.deals) ? summary.deals : [];
    const locs = worldLocations();
    const npcs = Array.isArray(w.npcs) ? w.npcs : [];
    const events = Array.isArray(w.active_events) ? w.active_events : [];
    const openEvents = events.filter((e) => e && (!e.status || e.status === "open"));
    const nowSec = Date.now() / 1000;
    const fmtDeal = (d) => {
      if (typeof d === "string") return `<span class="world-deal-chip">${esc(d)}</span>`;
      if (!d || typeof d !== "object") return "";
      let nm = d.display_name || d.name || d.item_name || "";
      let pr = d.effective_price != null ? Number(d.effective_price) : (d.price != null ? Number(d.price) : null);
      let shopName = d.shop_name || "";
      if (d.shop_id) {
        const shopMeta = (Array.isArray(w.shops) ? w.shops : []).find((sh) => sh && sh.shop_id === d.shop_id);
        if (!shopName && shopMeta && shopMeta.name) shopName = shopMeta.name;
        const sd = (state.worldShopDetails && state.worldShopDetails[d.shop_id]) || null;
        const items = sd && Array.isArray(sd.items) ? sd.items : [];
        const it = items.find((x) => x && x.sku === d.sku);
        if (it) {
          if (!nm) nm = it.display_name || it.sku;
          if (pr == null && it.unit_price != null) pr = Math.max(1, Math.round(Number(it.unit_price) * Number(d.discount || it.discount || 1)));
          if (pr != null && it.discount != null && Number(d.discount || 1) !== Number(it.discount)) {
            pr = Math.max(1, Math.round(Number(it.unit_price) * Number(d.discount)));
          }
        }
      }
      if (!nm) nm = d.sku || "今日特价";
      const prTxt = pr != null && Number.isFinite(pr) ? ` 🪙${pr} 星贝` : "";
      const shopTxt = shopName ? ` · ${shopName}` : "";
      return `<span class="world-deal-chip">🏷 ${esc(nm)}${esc(prTxt)}${esc(shopTxt)}</span>`;
    };

    return `
      <div class="world-panel-body" data-world-panel="world_overview">
        <div class="sub-glass">
          <h4><span>📰 今日小镇简报 ${brief.brief_date ? `· ${esc(brief.brief_date)}` : ""}</span><span class="glass-pill mini">${esc(ws.location_name || "海畔阁楼")}</span></h4>
          <div style="font-size:13px;font-weight:700;line-height:1.55;">${esc(brief.theme_text || "海风吹进小镇街巷，今天也是适合出门散步的一天。")}</div>
          <div class="muted-txt" style="margin-top:6px;line-height:1.55;">
            🔥 收购热潮：<strong>${esc(bi.label || "暂无特别热潮")}</strong>${bi.mult != null ? `（相关寄卖约 ×${esc(bi.mult)}）` : ""}
          </div>
          ${deals.length ? `<div class="form-row" style="margin-top:7px;">${deals.map(fmtDeal).join("")}</div>` : '<div class="muted-txt" style="margin-top:5px;">今日货架价格平稳，进店可查看实时折扣。</div>'}
          <div class="form-row" style="margin-top:8px;">
            <button class="glass-btn small" data-world-tab="world_farm" type="button">🌱 看看菜畦</button>
            <button class="glass-btn small" data-world-tab="world_shop" type="button">🛒 逛商店</button>
            <button class="glass-btn small" data-world-tab="world_wallet" type="button">🪙 查小钱包</button>
          </div>
        </div>

        <div class="sub-glass">
          <h4><span>🗺 星湾小镇 8 处场所</span><span class="muted-txt">点击「让她去这里」出发</span></h4>
          <div class="world-grid-locs">
            ${locs.map((loc) => {
              const lid = loc.location_id;
              const here = loc.is_current || (ws.layer === "village" && !ws.in_transit && ws.location_id === lid);
              const present = [];
              npcs.forEach((n) => {
                if (!n) return;
                if (n.location_id === lid || loc.npc_ids.includes(n.npc_id)) {
                  const nm = String(n.name || "").trim();
                  if (nm && !present.includes(nm)) present.push(nm);
                }
              });
              const flavor = locFlavors[lid] || "";
              return `
                <div class="sub-glass world-loc-card${here ? " is-current" : ""}">
                  <h4><span>${TOWN_ICON[lid] || "📍"} ${esc(loc.name)}</span>${here ? '<span class="glass-pill mini">📍 当前</span>' : ""}</h4>
                  <div class="muted-txt" style="line-height:1.5;">${esc(loc.desc)}</div>
                  ${flavor ? `<div class="world-flavor">🌤 ${esc(flavor)}</div>` : ""}
                  <div class="muted-txt" style="margin:5px 0;">
                    👥 ${esc(present.slice(0, 4).join("、") || "街上安安静静的")}
                    ${loc.ripe_plots > 0 ? ` · 🍓 熟菜畦 ${loc.ripe_plots}` : ""}
                    ${loc.active_events.length ? ` · ⚡ 事件 ${loc.active_events.length}` : ""}
                  </div>
                  <div class="form-row">
                    <button class="glass-btn small cta" data-world-go="${esc(lid)}" type="button">让她去这里</button>
                    <button class="glass-btn small" data-world-loc-detail="${esc(lid)}" type="button">详情</button>
                  </div>
                </div>
              `;
            }).join("")}
          </div>
        </div>

        <div class="sub-glass">
          <h4><span>⚡ 进行中的小镇小事件 (${openEvents.length})</span></h4>
          ${openEvents.map((ev) => {
            const remMin = ev.expires_at ? Math.max(0, Math.ceil((Number(ev.expires_at) - nowSec) / 60)) : null;
            return `
              <div class="item-row" style="align-items:flex-start;">
                <div style="flex:1;min-width:0;">
                  <strong>${esc(ev.title || "小镇新鲜事")}</strong> <span class="glass-pill mini">${esc(ev.status || "open")}</span>
                  <div class="muted-txt" style="margin-top:3px;">📍 ${esc(worldLocName(ev.location_id))}${remMin !== null ? ` · 剩余约 ${remMin} 分钟` : ""}</div>
                  <div class="world-narrative">${esc(ev.narrative_md || "")}</div>
                </div>
              </div>
            `;
          }).join("") || '<div class="muted-txt">此刻小镇风平浪静，暂时没有进行中的小事件。</div>'}
        </div>

        <div class="sub-glass">
          <h4><span>🛠 管理员投放小镇小事件</span><span class="muted-txt">有效期 6 小时</span></h4>
          <div class="form-row" style="margin-bottom:7px;">
            <input type="text" id="world-event-title" maxlength="40" placeholder="小事件标题（≤40字）" style="flex:1;min-width:180px;" />
            <select id="world-event-loc" title="选择发生场所">
              ${locs.map((l) => `<option value="${esc(l.location_id)}" ${l.location_id === "vil:plaza" ? "selected" : ""}>${esc(l.name)}</option>`).join("")}
            </select>
          </div>
          <textarea id="world-event-narrative" maxlength="200" rows="3" placeholder="描述一下小镇街角发生了什么（≤200字）" style="width:100%;resize:vertical;user-select:text;"></textarea>
          <div class="form-row" style="margin-top:7px;justify-content:flex-end;">
            <button class="glass-btn small cta" id="btn-world-event-submit" type="button">投放小事件</button>
          </div>
        </div>

        <div class="sub-glass">
          <h4><span>📖 小镇纪事（最近发生的事）</span><span class="muted-txt">最多展示最近 8 条</span></h4>
          ${(Array.isArray(w.recent_events) ? w.recent_events : []).length ? (Array.isArray(w.recent_events) ? w.recent_events : []).slice(0, 8).map((ev) => {
            if (!ev || typeof ev !== "object") return "";
            const st = String(ev.status || "open");
            const stLabel = st === "completed" ? "已完成" : (st === "expired" ? "已落幕" : "进行中");
            const note = String(ev.resolution_note || "").trim();
            const narr = String(ev.narrative_md || "");
            const bodyTxt = ((st === "completed" || st === "expired") && note) ? note : (narr.slice(0, 60) + (narr.length > 60 ? "…" : ""));
            const locTxt = ev.location_id ? ` · ${worldLocName(ev.location_id)}` : "";
            return `
              <div class="item-row" style="align-items:flex-start;">
                <div style="flex:1;min-width:0;">
                  <strong>${esc(ev.title || "小镇小事")}</strong> <span class="glass-pill mini">${esc(stLabel)}</span>
                  <div class="muted-txt" style="margin-top:3px;">${esc(locTxt)}</div>
                  <div class="world-narrative" style="margin-top:4px;">${esc(bodyTxt || "小镇街角的一段小事。")}</div>
                </div>
              </div>
            `;
          }).join("") : '<div class="muted-txt" style="line-height:1.6;">小镇最近风平浪静，新的故事正在悄悄酝酿。</div>'}
        </div>
      </div>
    `;
  }

  function renderWorldWallet() {
    const w = state.world || {};
    const wallet = w.wallet || {};
    const bal = Number(wallet.balance || 0);
    const allowance = Number(wallet.allowance_daily || 0);
    const ledger = Array.isArray(w.recent_ledger) ? w.recent_ledger.slice(0, 50) : [];
    return `
      <div class="world-panel-body" data-world-panel="world_wallet">
        <div class="sub-glass world-wallet-hero">
          <div class="muted-txt">星澜的小钱包余额</div>
          <div class="world-balance-big">🪙 ${esc(bal)} <span>星贝</span></div>
          <div class="world-grid-3" style="margin-top:10px;">
            <div><div class="muted-txt">每日零花钱</div><strong>🪙 ${esc(allowance)}</strong></div>
            <div><div class="muted-txt">累计收入</div><strong class="world-delta-pos">+${esc(Number(wallet.total_earned || 0))}</strong></div>
            <div><div class="muted-txt">累计支出</div><strong class="world-delta-neg">${esc(Number(wallet.total_spent || 0))}</strong></div>
          </div>
          <div class="muted-txt" style="margin-top:7px;">上次津贴日期：${esc(wallet.last_allowance_date || "尚未发放")} · 币种：${esc(w.currency || "星贝")}</div>
        </div>

        <div class="world-grid-2">
          <div class="sub-glass">
            <h4><span>📅 修改每日津贴</span></h4>
            <div class="form-row">
              <input type="number" id="world-allowance-input" min="0" max="1000000" step="1" value="${esc(allowance)}" style="flex:1;min-width:100px;" />
              <button class="glass-btn small cta" id="btn-world-allowance-save" type="button">保存每日津贴</button>
            </div>
            <div class="muted-txt" style="margin-top:5px;">调整每日自动发放的零花钱额度（单位：星贝）。</div>
          </div>
          <div class="sub-glass">
            <h4><span>⚖️ 手动冲正 / 加减调整</span></h4>
            <div class="form-row" style="margin-bottom:6px;">
              <input type="number" id="world-adjust-delta" step="1" placeholder="正数奖励 / 负数扣除" style="width:135px;" />
              <input type="text" id="world-adjust-reason" maxlength="60" placeholder="调整理由（写入账本）" style="flex:1;min-width:130px;" />
            </div>
            <button class="glass-btn small cta" id="btn-world-adjust-submit" type="button">记账调整</button>
          </div>
        </div>

        <div class="sub-glass">
          <h4><span>🧾 最近账本流水 (${ledger.length})</span><span class="muted-txt">最多显示 50 条</span></h4>
          ${ledger.length ? `
            <div class="world-table-wrap">
              <table class="world-table">
                <thead><tr><th>时间</th><th>事项</th><th>金额</th><th>余额</th></tr></thead>
                <tbody>
                  ${ledger.map((row) => {
                    const delta = Number(row.delta || 0);
                    const label = row.item_name || row.note || row.kind || "收支记录";
                    return `<tr>
                      <td class="muted-txt" style="white-space:nowrap;">${esc(fmtWorldClock(row.ts))}</td>
                      <td><div>${esc(label)}</div>${row.counterparty || (row.note && row.item_name) ? `<div class="muted-txt">${esc(row.counterparty ? `${row.counterparty} · ` : "")}${esc(row.note || row.kind || "")}</div>` : ""}</td>
                      <td class="${delta >= 0 ? "world-delta-pos" : "world-delta-neg"}" style="font-weight:700;white-space:nowrap;">${delta >= 0 ? "+" : ""}${esc(delta)}</td>
                      <td style="white-space:nowrap;">🪙 ${esc(Number(row.balance_after ?? 0))}</td>
                    </tr>`;
                  }).join("")}
                </tbody>
              </table>
            </div>
          ` : '<div class="muted-txt">还没有收支流水记录。</div>'}
        </div>
      </div>
    `;
  }

  function renderWorldFarm() {
    const w = state.world || {};
    const rawPlots = Array.isArray(w.plots) ? w.plots : [];
    const byIdx = {};
    rawPlots.forEach((p) => { if (p) byIdx[Number(p.plot_index)] = p; });
    const plots = Array.from({ length: 6 }, (_v, i) => byIdx[i] || { plot_index: i, stage: "empty", crop_name: "", progress: 0, ready_in_sec: 0 });
    const cropsRaw = w.crops || [];
    const crops = Array.isArray(cropsRaw) ? cropsRaw : (cropsRaw && typeof cropsRaw === "object" ? Object.values(cropsRaw) : []);
    return `
      <div class="world-panel-body" data-world-panel="world_farm">
        <div class="sub-glass">
          <h4><span>🌾 六块菜畦实时长势</span><span class="muted-txt">浇水可加速生长，成熟后及时收获</span></h4>
          <div class="world-grid-plots">
            ${plots.map((p) => {
              const idx = Number(p.plot_index || 0);
              const st = PLOT_STAGE_META[p.stage] || PLOT_STAGE_META.empty;
              const pct = Math.max(0, Math.min(100, Math.round(Number(p.progress || 0) * 100)));
              const readySec = Math.max(0, Number(p.ready_in_sec || 0));
              const timeTxt = p.stage === "ripe"
                ? "🍓 已经成熟，可以收获啦！"
                : (p.stage === "empty" || p.stage === "seed" && !p.crop_name
                  ? "土地松软，等待播种"
                  : `预计还需约 ${Math.max(1, Math.ceil(readySec / 60))} 分钟`);
              return `
                <div class="sub-glass world-plot-card stage-${esc(p.stage || "empty")}">
                  <h4><span>${st.icon} ${idx + 1} 号地</span><span class="glass-pill mini">${st.label}</span></h4>
                  <div style="font-weight:700;margin-bottom:5px;">${esc(p.crop_name || (p.stage === "empty" ? "空闲菜畦" : "作物"))}</div>
                  <div class="world-progress-track"><div class="world-progress-fill" style="width:${pct}%;"></div></div>
                  <div class="muted-txt" style="margin:5px 0;">${pct}% · ${esc(timeTxt)}${p.quality && p.stage !== "empty" ? ` · 品质 ${Number(p.quality).toFixed(2)}` : ""}</div>
                  <div class="form-row">
                    <button class="glass-btn small" data-world-water="${idx}" type="button">💧 浇水</button>
                    <button class="glass-btn small ${p.stage === "ripe" ? "cta" : ""}" data-world-harvest="${idx}" type="button">🧺 收获</button>
                  </div>
                </div>
              `;
            }).join("")}
          </div>
        </div>

        <div class="sub-glass">
          <h4><span>🌱 种子与生长参考表 (${crops.length})</span></h4>
          ${crops.length ? `
            <div class="world-table-wrap">
              <table class="world-table">
                <thead><tr><th>作物 / 种子</th><th>种子价</th><th>生长时长</th><th>收获份数</th></tr></thead>
                <tbody>
                  ${crops.map((c) => {
                    if (!c || typeof c !== "object") return `<tr><td colspan="4">${esc(String(c))}</td></tr>`;
                    const nm = c.crop_name || c.name || c.display_name || c.seed_name || c.crop_item_id || "作物";
                    const price = c.seed_price != null ? c.seed_price : (c.price != null ? c.price : (c.unit_price != null ? c.unit_price : "—"));
                    let hours = c.grow_hours != null ? c.grow_hours : (c.growth_hours != null ? c.growth_hours : null);
                    if (hours == null && c.grow_sec != null) hours = Math.round((Number(c.grow_sec) / 3600) * 10) / 10;
                    if (hours == null && c.grow_minutes != null) hours = Math.round((Number(c.grow_minutes) / 60) * 10) / 10;
                    const yld = c.harvest_portions != null ? c.harvest_portions : (c.harvest_count != null ? c.harvest_count : (c.yield != null ? c.yield : (c.portions != null ? c.portions : "—")));
                    return `<tr><td><strong>${esc(nm)}</strong></td><td>${price !== "—" ? `🪙 ${esc(price)}` : "—"}</td><td>${hours !== null ? `${esc(hours)} 小时` : "—"}</td><td>${esc(yld)} 份</td></tr>`;
                  }).join("")}
                </tbody>
              </table>
            </div>
          ` : '<div class="muted-txt">种子图鉴数据暂未同步，可去种子铺查看货架。</div>'}
        </div>
      </div>
    `;
  }

  function renderWorldShop() {
    const w = state.world || {};
    const shops = Array.isArray(w.shops) ? w.shops : [];
    const fallbackShops = shops.length ? shops : Object.values(state.worldShopDetails || {});
    const validIds = fallbackShops.map((s) => s && s.shop_id).filter(Boolean);
    let activeId = state.worldShopId;
    if (!activeId || validIds.indexOf(activeId) === -1) activeId = validIds[0] || "";
    state.worldShopId = activeId;
    const activeShop = fallbackShops.find((s) => s && s.shop_id === activeId) || {};
    const detail = (activeId && state.worldShopDetails[activeId]) || { shop_id: activeId, name: activeShop.name || activeId, items: [] };
    const items = Array.isArray(detail.items) ? detail.items : [];
    const shopLocId = detail.location_id || activeShop.location_id || "";
    const bi = detail.buy_interest;
    const biText = typeof bi === "string" ? bi : (bi && bi.label ? bi.label : "");

    const renderSellRow = (it) => {
      const ref = it.event_id || it.item_id || "";
      return `
        <div class="item-row">
          <div style="flex:1;min-width:0;">
            <strong>${esc(it.display_name || "未命名物品")}</strong> <span class="muted-txt">余 ${esc(it.servings_remaining ?? 1)} 份</span>
            ${it.is_gift_item ? '<span class="world-gift-tag">💝 朋友送的心意</span>' : ""}
            <div class="muted-txt" style="margin-top:3px;">参考单价 🪙${esc(it.unit_price ?? 0)}/份${it.location ? ` · ${esc(it.location)}` : ""}${it.reason ? ` · ${esc(it.reason)}` : ""}</div>
          </div>
          <button class="glass-btn small ${it.is_gift_item ? "" : "cta"}" data-world-sell-eid="${esc(ref)}" type="button" ${ref ? "" : "disabled"}>${it.is_gift_item ? "仍要卖 1 份" : "卖 1 份"}</button>
        </div>
      `;
    };
    const sellAll = Array.isArray(w.sell_preview) ? w.sell_preview : [];
    const normalSell = sellAll.filter((s) => s && !s.is_gift_item);
    const giftSell = sellAll.filter((s) => s && s.is_gift_item);

    return `
      <div class="world-panel-body" data-world-panel="world_shop">
        <div class="sub-glass">
          <h4><span>🏪 选择店铺 (${fallbackShops.length})</span><span class="muted-txt">余额 🪙 ${Number((w.wallet || {}).balance || 0)} 星贝</span></h4>
          <div class="sub-tabs" style="flex-wrap:wrap;">
            ${fallbackShops.map((s) => {
              if (!s || !s.shop_id) return "";
              return `<button class="chip-act ${s.shop_id === activeId ? "on" : ""}" data-world-shop="${esc(s.shop_id)}" type="button">${esc(s.name || s.shop_id)}</button>`;
            }).join("")}
          </div>
          ${activeId ? `
            <div style="margin-top:6px;">
              <strong>${esc(detail.name || activeShop.name || activeId)}</strong>
              <span class="muted-txt"> · 📍 ${esc(worldLocName(shopLocId))}${biText ? ` · 🔥 ${biText}` : ""}</span>
              ${shopLocId ? `<button class="glass-btn small" data-world-go="${esc(shopLocId)}" type="button" style="margin-left:8px;">让她去这家店逛逛</button>` : ""}
            </div>
          ` : '<div class="muted-txt">店铺列表尚未同步。</div>'}
        </div>

        ${activeId ? `
          <div class="sub-glass">
            <h4><span>🧺 当前店货架 (${items.length})</span><span class="muted-txt">帮她代购 1 份（会自动寻路到对应店）</span></h4>
            ${items.map((it) => {
              const unit = Number(it.unit_price ?? 0);
              const eff = Number(it.effective_price != null ? it.effective_price : unit);
              const disc = Number(it.discount ?? 1);
              const discounted = (Number.isFinite(disc) && disc > 0 && disc < 0.999) || eff < unit;
              const stock = Number(it.stock ?? -1);
              return `
                <div class="item-row">
                  <div style="flex:1;min-width:0;">
                    <strong>${esc(it.display_name || it.sku || "商品")}</strong> <span class="glass-pill mini">${esc(it.category || "商品")}</span>
                    <div class="muted-txt" style="margin-top:4px;">
                      ${discounted ? `<del>原价 🪙${esc(unit)}</del> ` : ""}
                      <span style="color:var(--drawer-title);font-weight:800;font-size:13px;">现价 🪙${esc(eff)}</span>
                      ${discounted ? `<span class="world-sale-tag">${Math.round((disc || eff / Math.max(1, unit)) * 100) / 10} 折</span>` : ""}
                      · 库存：${stock < 0 ? "常备" : stock}
                    </div>
                  </div>
                  <button class="glass-btn small cta" data-world-buy-sku="${esc(it.sku || "")}" data-world-buy-shop="${esc(detail.shop_id || activeId)}" type="button" ${it.sku ? "" : "disabled"}>帮她买 1 份</button>
                </div>
              `;
            }).join("") || '<div class="muted-txt">这家店货架暂时没有可展示的商品，或店铺货架正在同步中。</div>'}
          </div>
        ` : ""}

        <div class="sub-glass">
          <h4><span>💰 寄卖与出售估价 (${normalSell.length})</span><span class="muted-txt">今日热潮价格实时浮动</span></h4>
          ${normalSell.map(renderSellRow).join("") || '<div class="muted-txt">背包里暂时没有适合寄卖的物品。</div>'}
          ${giftSell.length ? `
            <div class="world-gift-divider">💝 朋友送的心意（默认单独放在下方，出售前请三思）</div>
            ${giftSell.map(renderSellRow).join("")}
          ` : ""}
        </div>
      </div>
    `;
  }

  function renderWorldBag() {
    const items = Array.isArray(state.worldBagItems) ? state.worldBagItems : [];
    const utilCount = items.filter((it) => it.utility_profile || (it.affordances || []).includes("use")).length;
    return `
      <div class="world-panel-body" data-world-panel="world_bag">
        <div class="sub-glass">
          <h4><span>🎒 随身包与桌面实用小物 (${items.length})</span><span class="muted-txt">实用工具 ${utilCount} 件</span></h4>
          <div class="muted-txt" style="margin-bottom:8px;">随身物品出门时带在她的小包里；实用物品在合适场景使用效果更好。</div>
          ${items.map((it) => {
            const up = it.utility_profile && typeof it.utility_profile === "object" ? it.utility_profile : null;
            const canUse = Boolean(up || (it.affordances || []).includes("use"));
            const ctype = up ? String(up.consumable_type || "durability") : "";
            const ctypeLabel = { durability: "耐久工具", count: "次数消耗", none: "耐用常伴" }[ctype] || ctype;
            const tags = up && Array.isArray(up.scene_tags) ? up.scene_tags : [];
            const totalUses = Math.max(1, Number(it.uses_total || (up && up.uses_total) || 1));
            const hasUses = it.uses_remaining !== undefined && it.uses_remaining !== null;
            const usesLeft = hasUses ? Number(it.uses_remaining) : totalUses;
            const pct = Math.max(0, Math.min(100, Math.round((usesLeft / totalUses) * 100)));
            const locLabel = it.location === "bag" ? "随身包" : (it.location === "desk" ? "桌面" : String(it.location || ""));
            return `
              <div class="item-row world-bag-item" style="align-items:flex-start;">
                <div style="flex:1;min-width:0;">
                  <strong>${up ? "🧰" : "📦"} ${esc(it.display_name || "物品")}</strong>
                  <span class="glass-pill mini">${esc(locLabel)}</span>
                  <span class="muted-txt">余 ${esc(it.servings_remaining ?? 1)} 份</span>
                  <div class="muted-txt" style="margin-top:3px;font-size:10.8px;">${esc(it.namespace_id || "")}</div>
                  ${up ? `
                    <div style="margin-top:6px;">
                      <span class="world-utility-type">${esc(ctypeLabel)}</span>
                      ${hasUses && ctype !== "none" ? `<span class="muted-txt" style="margin-left:6px;">剩余可用约 ${esc(usesLeft)} / ${esc(totalUses)} 次</span>` : ""}
                      ${hasUses && ctype !== "none" ? `<div class="world-progress-track" style="margin-top:4px;max-width:260px;"><div class="world-progress-fill" style="width:${pct}%;"></div></div>` : ""}
                      ${tags.length ? `<div style="margin-top:4px;">${tags.map((t) => `<span class="world-tag-pill">${esc(UTILITY_TAG_ZH[t] || t)}</span>`).join("")}</div>` : ""}
                    </div>
                  ` : '<div class="muted-txt" style="margin-top:4px;">随身物件 / 食材作物（吃喝或展示可在对应小屋面板操作）</div>'}
                </div>
                ${canUse ? `<button class="glass-btn small cta" data-world-use-id="${esc(it.event_id || it.item_id || "")}" type="button" ${(it.event_id || it.item_id) ? "" : "disabled"}>让她使用</button>` : ""}
              </div>
            `;
          }).join("") || '<div class="muted-txt">随身包和桌面实用区暂时空空如也。去小镇商店给她挑点有用的吧！</div>'}
        </div>
      </div>
    `;
  }

  function renderWorldLocDetail() {
    const w = state.world || {};
    const ws = w.state || {};
    const locs = worldLocations();
    const lid = state.worldFocusLoc || (ws.layer === "village" ? ws.location_id : "") || "vil:plaza";
    const loc = locs.find((l) => l.location_id === lid) || locs[0];
    const cid = loc.location_id;
    const summary = (w.daily_brief && w.daily_brief.summary) || {};
    const flavors = summary.location_flavors || {};
    const npcs = (Array.isArray(w.npcs) ? w.npcs : []).filter((n) => n && n.location_id === cid);
    const events = (Array.isArray(w.active_events) ? w.active_events : []).filter((e) => e && e.location_id === cid);
    const shopsHere = (Array.isArray(w.shops) ? w.shops : []).filter((s) => s && s.location_id === cid);
    const isHere = ws.layer === "village" && !ws.in_transit && ws.location_id === cid;
    return `
      <div class="world-panel-body" data-world-panel="world_loc_detail">
        <div class="sub-glass">
          <h4><span>${TOWN_ICON[cid] || "📍"} ${esc(loc.name)}</span>${isHere ? '<span class="glass-pill mini">📍 星澜在这里</span>' : ""}</h4>
          <div style="line-height:1.6;">${esc(loc.desc)}</div>
          ${flavors[cid] ? `<div class="world-flavor" style="margin-top:7px;">🌤 今日风物：${esc(flavors[cid])}</div>` : ""}
          <div class="form-row" style="margin-top:10px;">
            <button class="glass-btn small cta" data-world-go="${esc(cid)}" type="button">让她来这里逛逛</button>
            ${cid !== "vil:plaza" ? `<button class="glass-btn small" data-world-go="vil:plaza" type="button">去小广场集合</button>` : ""}
          </div>
          <div class="form-row" style="margin-top:7px;">
            ${shopsHere.map((s) => `<button class="glass-btn small" data-world-open-shop="${esc(s.shop_id)}" type="button">🏪 查看「${esc(s.name)}」货架</button>`).join("")}
          </div>
        </div>

        <div class="sub-glass">
          <h4><span>👥 在这里遇到的伙伴 (${npcs.length})</span></h4>
          ${npcs.map((n) => `
            <div class="item-row">
              <div>
                <strong>${esc(n.name)}</strong> <span class="muted-txt">${esc(n.role_title || "")}</span>
                <div class="muted-txt">${esc(n.rel_stage_label || "")}${n.here_now === false ? " · 暂时不在摊位前" : " · 在这里"}</div>
              </div>
              ${n.shop_id ? `<button class="glass-btn small" data-world-open-shop="${esc(n.shop_id)}" type="button">逛 TA 的店</button>` : ""}
            </div>
          `).join("") || '<div class="muted-txt">这个场所附近暂时没有常驻 NPC 标签。</div>'}
        </div>

        <div class="sub-glass">
          <h4><span>⚡ 场所当前事件 (${events.length})</span></h4>
          ${events.map((ev) => `
            <div class="item-row" style="align-items:flex-start;"><div>
              <strong>${esc(ev.title || "小镇事件")}</strong> <span class="glass-pill mini">${esc(ev.status || "open")}</span>
              <div class="world-narrative">${esc(ev.narrative_md || "")}</div>
            </div></div>
          `).join("") || '<div class="muted-txt">当前这里没有正在发生的小事件，适合散步、吹风或采集。</div>'}
        </div>
      </div>
    `;
  }

  function fmtMonthDayTime(ts) {
    let n = Number(ts || 0);
    if (!Number.isFinite(n) || n <= 0) return "—";
    if (n > 1e12) n = n / 1000;
    const d = new Date(n * 1000);
    if (Number.isNaN(d.getTime())) return "—";
    const pad = (v) => String(v).padStart(2, "0");
    return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function fmtFullTripTime(ts) {
    let n = Number(ts || 0);
    if (!Number.isFinite(n) || n <= 0) return "—";
    if (n > 1e12) n = n / 1000;
    const d = new Date(n * 1000);
    if (Number.isNaN(d.getTime())) return "—";
    const pad = (v) => String(v).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function fmtSolarHour(val) {
    if (val === undefined || val === null || val === "") return "";
    if (typeof val === "string") {
      const s = val.trim();
      if (s.includes("T")) return s.split("T").pop().slice(0, 5);
      const m = s.match(/^(\d{1,2}):(\d{2})/);
      if (m) return `${m[1].padStart(2, "0")}:${m[2]}`;
    }
    const n = Number(val);
    if (!Number.isFinite(n)) return String(val);
    const totalMin = Math.round(n * 60);
    const hh = String(Math.floor(totalMin / 60) % 24).padStart(2, "0");
    const mm = String(totalMin % 60).padStart(2, "0");
    return `${hh}:${mm}`;
  }

  function fmtTripLocalClock(trip) {
    const off = Number(trip && trip.utc_offset_sec);
    if (!Number.isFinite(off)) return "";
    const now = new Date();
    const local = new Date(now.getTime() + off * 1000 + now.getTimezoneOffset() * 60000);
    const pad = (v) => String(v).padStart(2, "0");
    return `${pad(local.getHours())}:${pad(local.getMinutes())}`;
  }

  function poiKindLabel(kind) {
    const key = String(kind || "").trim().toLowerCase();
    return POI_KIND_ZH[key] || (kind ? `📍 ${String(kind)}` : "📍 周边地点");
  }

  async function searchPortalPlaces(rawQuery) {
    const query = String(rawQuery || "").trim();
    state.portalDraft = query;
    if (!query) {
      showToast("请输入想查询的城市或景点名字", true);
      return null;
    }
    state.portalSearching = true;
    state.portalQuery = query;
    state.portalSearchMsg = "";
    if (state.activeObj === "world_portal") renderDrawer();
    try {
      const res = await apiPost("action", { action: "world_portal_search", query: query });
      const info = res && res.data && typeof res.data === "object" ? res.data : {};
      state.portalCandidates = Array.isArray(info.candidates) ? info.candidates : [];
      state.portalSearchMsg = (res && res.message) || `找到 ${state.portalCandidates.length} 个相关地点`;
      showToast(state.portalSearchMsg);
    } catch (err) {
      state.portalCandidates = [];
      state.portalSearchMsg = (err && err.message) || String(err);
      showToast(state.portalSearchMsg, true);
    } finally {
      state.portalSearching = false;
      if (state.activeObj === "world_portal") renderDrawer();
    }
    return state.portalCandidates;
  }

  function renderWorldPortal() {
    const w = state.world || {};
    const ws = w.state || {};
    const travel = worldTravelSnapshot();
    const trip = travel.active_trip;
    const inTrip = Boolean(trip && ws.layer === "portal_real");
    const weather = (trip && trip.weather_json) || {};
    const cultural = (trip && trip.cultural_json) || {};
    const pois = trip && Array.isArray(trip.pois_json) ? trip.pois_json.slice(0, 10) : [];
    const cands = Array.isArray(state.portalCandidates) ? state.portalCandidates : [];
    const sunrise = inTrip ? fmtSolarHour(weather.sunrise_hour) : "";
    const sunset = inTrip ? fmtSolarHour(weather.sunset_hour) : "";
    const localClock = inTrip ? fmtTripLocalClock(trip) : "";
    const tempVal = weather.temp_c !== undefined && weather.temp_c !== null && Number.isFinite(Number(weather.temp_c))
      ? `${Number(weather.temp_c).toFixed(1).replace(/\.0$/, "")}°C`
      : "—";

    return `
      <div class="world-panel-body" data-world-panel="world_portal">
        <div class="sub-glass world-portal-open-card">
          <h4><span>🌐 目的地开启卡 · 月汐传送门</span><span class="glass-pill mini">${esc(ws.location_name || "海畔阁楼")}</span></h4>
          <div class="muted-txt" style="margin-bottom:8px;line-height:1.55;">输入真实城市或景点名查找地点（免费 OSM 地理编码，只查坐标不移动她），也可以直接开启传送门出发。</div>
          <div class="form-row portal-search-row">
            <input type="text" id="portal-dest-input" maxlength="80" placeholder="输入真实城市或景点名，如 天津五大道、大理洱海" value="${esc(state.portalDraft)}" autocomplete="off" style="flex:1;min-width:200px;" />
            <button class="glass-btn small" id="btn-portal-search" type="button" ${state.portalSearching ? "disabled" : ""}>${state.portalSearching ? "查找中…" : "查找地点"}</button>
            <button class="glass-btn small cta" id="btn-portal-go" type="button">✨ 直接出发</button>
          </div>
          <div class="portal-hot-label">🔥 热门推荐（点击填入并查找）</div>
          <div class="form-row portal-hot-chips">
            ${PORTAL_HOT_PLACES.map((p) => `<button class="chip-act" data-portal-chip="${esc(p)}" type="button" title="填入并查找 ${esc(p)}">${esc(p)}</button>`).join("")}
          </div>

          ${state.portalQuery || state.portalSearchMsg ? `
            <div class="portal-candidates-head">
              <strong>📍 地点候选</strong>
              ${state.portalQuery ? `<span class="muted-txt">查询：${esc(state.portalQuery)}</span>` : ""}
              ${state.portalSearchMsg ? `<span class="glass-pill mini">${esc(state.portalSearchMsg)}</span>` : ""}
            </div>
          ` : ""}
          <div class="portal-candidate-list" id="portal-candidate-list">
            ${cands.map((cand) => {
              const placeName = String(cand.place_name || cand.name || "").trim();
              const lat = Number(cand.lat);
              const lon = Number(cand.lon);
              const coordTxt = Number.isFinite(lat) && Number.isFinite(lon) ? `${lat.toFixed(4)}, ${lon.toFixed(4)}` : "坐标待定";
              return `
                <div class="item-row world-portal-cand" style="align-items:flex-start;">
                  <div style="flex:1;min-width:0;">
                    <strong>${esc(placeName || cand.address_label || "未命名地点")}</strong>
                    <span class="glass-pill mini">${esc(cand.source || "osm")}</span>
                    <div class="muted-txt" style="margin-top:3px;line-height:1.45;">${esc(cand.address_label || "暂无详细地址")}</div>
                    <div class="muted-txt" style="margin-top:2px;font-size:10.8px;">🌐 ${esc(coordTxt)}</div>
                  </div>
                  <button class="glass-btn small cta" data-portal-cand-go="${esc(placeName)}" type="button" ${placeName ? "" : "disabled"}>让她去这里</button>
                </div>
              `;
            }).join("")}
          </div>
        </div>

        ${inTrip ? `
          <div class="sub-glass world-active-trip-card">
            <h4><span>🧭 当前旅程实况 · ${esc(trip.destination_name || "旅途中")}</span><span class="glass-pill mini">🌍 真实地理场景</span></h4>
            <div class="muted-txt" style="line-height:1.55;">${esc(trip.address_label || trip.destination_input || "")}</div>
            <div class="world-grid-3" style="margin-top:10px;">
              <div class="portal-stat-tile"><div class="muted-txt">当地天气</div><strong>${esc(weather.weather_label || "天气同步中")} · ${esc(tempVal)}</strong>${weather.apparent_temp_c !== undefined && weather.apparent_temp_c !== null ? `<div class="muted-txt" style="font-size:10.5px;">体感 ${esc(Number(weather.apparent_temp_c).toFixed(1))}°C</div>` : ""}</div>
              <div class="portal-stat-tile"><div class="muted-txt">当前位置</div><strong>📍 ${esc(ws.location_name || trip.destination_name || "—")}</strong>${ws.in_transit ? '<div class="muted-txt" style="font-size:10.5px;">🚶 正在前往途中</div>' : ""}</div>
              <div class="portal-stat-tile"><div class="muted-txt">当地时间</div><strong>🕰 ${esc(localClock || "—")}</strong><div class="muted-txt" style="font-size:10.5px;">${esc(trip.timezone || (trip.country_code || ""))}</div></div>
            </div>
            ${sunrise || sunset ? `<div class="world-flavor" style="margin-top:8px;">🌅 日出 ${esc(sunrise || "—")}　🌇 日落 ${esc(sunset || "—")}${weather.kind ? ` · ${esc(weather.kind)}` : ""}</div>` : ""}
            ${cultural.summary || cultural.title ? `
              <details class="world-culture-details">
                <summary>当地风土百科</summary>
                <div class="world-culture-body">${cultural.title ? `<strong>${esc(cultural.title)}</strong>\n` : ""}${esc(cultural.summary || "暂无简介")}</div>
              </details>
            ` : '<div class="muted-txt" style="margin-top:8px;">当地风土百科暂未缓存（不影响旅行探索）。</div>'}
            ${Array.isArray(trip.highlights_json) && trip.highlights_json.length ? `
              <div class="form-row" style="margin-top:8px;flex-wrap:wrap;">
                ${trip.highlights_json.slice(0, 6).map((h) => `<span class="world-tag-pill">✨ ${esc(typeof h === "string" ? h : (h.summary || h.name || JSON.stringify(h)))}</span>`).join("")}
              </div>
            ` : ""}
            <div class="world-poi-section">
              <div class="world-poi-head"><strong>🗺 周边真实 POI（前 ${pois.length} 个）</strong><span class="muted-txt">想去哪里点「去这里」</span></div>
              ${pois.map((poi) => {
                const pid = String(poi.poi_id || "");
                const isCur = Boolean((trip.current_poi_id && pid && pid === String(trip.current_poi_id)) || (poi.name && poi.name === ws.location_name));
                return `
                  <div class="item-row world-poi-row">
                    <div style="flex:1;min-width:0;">
                      <strong>${esc(poi.name || "周边地点")}</strong>
                      ${isCur ? '<span class="glass-pill mini">📍 当前</span>' : ""}
                      <div class="muted-txt" style="margin-top:3px;">${esc(poiKindLabel(poi.kind))}${poi.lat !== undefined && poi.lon !== undefined ? ` · ${Number(poi.lat).toFixed(4)}, ${Number(poi.lon).toFixed(4)}` : ""}</div>
                    </div>
                    <button class="glass-btn small ${isCur ? "" : "cta"}" data-world-poi-go="${esc(poi.name || "")}" type="button" ${poi.name ? "" : "disabled"}>去这里</button>
                  </div>
                `;
              }).join("") || '<div class="muted-txt">周边 POI 尚未返回或正在缓存中，稍后可刷新重试。</div>'}
            </div>
            <div class="form-row" style="justify-content:flex-end;margin-top:10px;">
              <button class="glass-btn small" data-world-home="1" type="button">🏠 让她回家（结束旅程）</button>
            </div>
          </div>
        ` : `
          <div class="sub-glass">
            <h4><span>🚪 当前旅程实况</span></h4>
            <div class="muted-txt" style="line-height:1.6;">此刻星澜不在真实地理旅行中（当前位置：${esc(ws.location_name || "海畔阁楼")}）。在上方输入目的地查找候选地点，或直接点「直接出发」开启她的次元旅行。</div>
          </div>
        `}
      </div>
    `;
  }

  function renderWorldTrips() {
    const travel = worldTravelSnapshot();
    const notesAll = travel.travel_notes.slice().sort((a, b) => Number(b.ts || 0) - Number(a.ts || 0));
    const focusId = state.worldFocusTripId || "";
    const notes = focusId ? notesAll.filter((n) => String(n.trip_id || "") === focusId) : notesAll;
    const recent = travel.recent_trips.slice().sort((a, b) => Number(b.started_at || 0) - Number(a.started_at || 0));
    const trips = recent.slice();
    if (travel.active_trip && !trips.some((t) => String(t.trip_id || "") === String(travel.active_trip.trip_id || ""))) {
      trips.unshift(travel.active_trip);
    }

    const jmap = state.worldJournals && typeof state.worldJournals === "object" ? state.worldJournals : {};
    const jlist = Array.isArray(state.worldJournalList) ? state.worldJournalList : [];
    const journalNames = [];
    jlist.forEach((j) => {
      const fn = j && j.filename ? String(j.filename) : "";
      if (fn && jmap[fn] !== undefined && journalNames.indexOf(fn) === -1) journalNames.push(fn);
    });
    Object.keys(jmap).forEach((fn) => { if (journalNames.indexOf(fn) === -1) journalNames.push(fn); });

    return `
      <div class="world-panel-body" data-world-panel="world_trips">
        <div class="sub-glass world-journal-section">
          <h4><span>✒️ 我自己写的手账（${journalNames.length}）</span><span class="muted-txt">星澜第一人称原文 · 自动转义安全展示</span></h4>
          ${journalNames.map((fn) => {
            const meta = jlist.find((j) => j && j.filename === fn) || {};
            return `
              <div class="sub-glass world-journal-card">
                <div class="world-journal-head">
                  <strong>📄 ${esc(fn)}</strong>
                  <span class="muted-txt">${meta.trip_date_hint ? `${esc(meta.trip_date_hint)} · ` : ""}${meta.size !== undefined ? `${(Number(meta.size || 0) / 1024).toFixed(1)} KB` : ""}</span>
                </div>
                <pre class="world-journal-text">${esc(jmap[fn])}</pre>
              </div>
            `;
          }).join("") || '<div class="muted-txt" style="line-height:1.6;">还没有旅行手账文件。她去真实城市旅行后可以用 write_note 把自己的心情与见闻写进「生活/旅行手账」里。</div>'}
        </div>

        <div class="sub-glass">
          <h4><span>🗓 历史旅行卡片（${trips.length}）</span><span class="muted-txt">点击旅行卡可筛选下方见闻</span></h4>
          <div class="world-trip-grid">
            ${trips.map((t) => {
              const tid = String(t.trip_id || "");
              const isActive = String(t.status || "") === "active";
              const isFocus = Boolean(focusId && tid === focusId);
              const tw = (t.weather_json && typeof t.weather_json === "object") ? t.weather_json : {};
              const tNotes = notesAll.filter((n) => String(n.trip_id || "") === tid);
              const foodCnt = tNotes.filter((n) => n.kind === "food").length;
              const souvenirCnt = tNotes.filter((n) => n.kind === "souvenir").length;
              const poiCnt = tNotes.filter((n) => n.kind === "poi").length;
              return `
                <div class="sub-glass world-trip-card${isFocus ? " is-focused" : ""}" data-world-trip-card="${esc(tid)}" role="button" tabindex="0" title="点击筛选这次旅行的见闻">
                  <h4><span>🧳 ${esc(t.destination_name || t.destination_input || "远方旅行")}</span><span class="glass-pill mini world-trip-badge ${isActive ? "is-active" : ""}">${isActive ? "进行中" : "已完成"}</span></h4>
                  <div class="muted-txt" style="font-size:11px;line-height:1.45;">📅 ${esc(fmtFullTripTime(t.started_at))}${t.ended_at && !isActive ? ` → ${esc(fmtMonthDayTime(t.ended_at))}` : ""}</div>
                  ${t.address_label ? `<div class="muted-txt" style="font-size:11px;margin-top:3px;line-height:1.4;">📍 ${esc(t.address_label)}</div>` : ""}
                  <div class="world-flavor" style="margin-top:6px;">🌤 ${esc(tw.weather_label || "当地天气记录")}${tw.temp_c !== undefined && tw.temp_c !== null ? ` · ${esc(tw.temp_c)}°C` : ""}</div>
                  <div class="world-trip-tags">
                    <span class="world-tag-pill">🍜 美食 ${foodCnt}</span>
                    <span class="world-tag-pill">🎁 纪念品 ${souvenirCnt}</span>
                    <span class="world-tag-pill">📍 足迹 ${poiCnt}</span>
                  </div>
                  <div class="muted-txt" style="margin-top:6px;font-size:10.8px;">${isFocus ? "✦ 已选中筛选（再次点击取消）" : `共 ${tNotes.length} 条旅行记录 · 点击筛选`}</div>
                </div>
              `;
            }).join("") || '<div class="muted-txt">还没有历史旅行记录。从「传送门与旅程」开启第一段真实世界旅行吧！</div>'}
          </div>
        </div>

        <div class="sub-glass">
          <h4>
            <span>📸 旅行见闻与相册时间线（${notes.length}）</span>
            ${focusId ? `<button class="glass-btn small" data-world-clear-trip-filter="1" type="button">✕ 清除筛选，显示全部</button>` : '<span class="muted-txt">按时间倒序</span>'}
          </h4>
          <div class="world-note-timeline">
            ${notes.map((n) => {
              const kind = String(n.kind || "sight");
              const kindLabel = TRAVEL_NOTE_KIND_ZH[kind] || `✨ ${kind}`;
              const thumb = String(n.thumb_data_url || "");
              const showPhoto = kind === "photo" && thumb.startsWith("data:image/");
              return `
                <div class="item-row world-note-item" style="align-items:flex-start;">
                  <div style="flex:1;min-width:0;">
                    <div class="world-note-meta">
                      <span class="world-note-kind">${esc(kindLabel)}</span>
                      <span class="muted-txt">🕰 ${esc(fmtMonthDayTime(n.ts))}</span>
                      ${n.location_name ? `<span class="muted-txt">📍 ${esc(n.location_name)}</span>` : ""}
                    </div>
                    <div class="world-narrative">${esc(n.summary || (kind === "photo" ? "拍下了一张旅行照片" : ""))}</div>
                    ${showPhoto ? `<div style="margin-top:8px;"><img class="world-photo-thumb" src="${esc(thumb)}" style="max-width:200px;border-radius:12px;cursor:pointer" data-world-photo-thumb="1" alt="${esc(n.location_name || "旅行照片")}" title="点击放大 / 还原缩略图" loading="lazy" /></div>` : ""}
                    ${n.journal_file ? `<div class="muted-txt" style="margin-top:4px;font-size:10.8px;">✒️ 关联手账：${esc(String(n.journal_file).split(/[\\\\/]/).pop())}</div>` : ""}
                  </div>
                </div>
              `;
            }).join("") || `<div class="muted-txt">${focusId ? "这次旅行暂时还没有匹配的见闻记录，可点击上方「清除筛选」查看全部。" : "旅行见闻、美食、纪念品与照片会随她的旅途自动记录在这里。"}</div>`}
          </div>
        </div>
      </div>
    `;
  }

  function bindWorldDrawerEvents(bodyEl) {
    if (!bodyEl) return;
    const bind = (sel, fn) => {
      bodyEl.querySelectorAll(sel).forEach((el) => el.addEventListener("click", fn));
    };
    bind("[data-world-tab]", (e) => {
      const k = e.currentTarget.getAttribute("data-world-tab");
      if (k) openDrawer(k);
    });
    bind("[data-world-home]", () => {
      runAction({ action: "world_return_home" });
    });
    bind("[data-world-go]", (e) => {
      const target = e.currentTarget.getAttribute("data-world-go") || "";
      if (target) runAction({ action: "world_go_to", target });
    });
    bind("[data-world-loc-detail]", (e) => {
      const lid = e.currentTarget.getAttribute("data-world-loc-detail") || "";
      state.worldFocusLoc = lid;
      openDrawer("world_loc_detail");
    });
    bind("[data-world-open-shop]", (e) => {
      const sid = e.currentTarget.getAttribute("data-world-open-shop") || "";
      if (sid) state.worldShopId = sid;
      openDrawer("world_shop");
    });
    bind("[data-world-shop]", (e) => {
      state.worldShopId = e.currentTarget.getAttribute("data-world-shop") || state.worldShopId;
      renderDrawer();
    });
    bind("[data-world-water]", (e) => {
      const plotIndex = Number(e.currentTarget.getAttribute("data-world-water") || 0);
      runAction({ action: "world_plot_water", plot_index: plotIndex });
    });
    bind("[data-world-harvest]", (e) => {
      const plotIndex = Number(e.currentTarget.getAttribute("data-world-harvest") || 0);
      runAction({ action: "world_plot_harvest", plot_index: plotIndex });
    });
    bind("[data-world-buy-sku]", (e) => {
      const sku = e.currentTarget.getAttribute("data-world-buy-sku") || "";
      const shopId = e.currentTarget.getAttribute("data-world-buy-shop") || state.worldShopId || "";
      if (sku) runAction({ action: "world_shop_buy", sku: sku, shop_id: shopId, count: 1 });
    });
    bind("[data-world-sell-eid]", (e) => {
      const targetRef = e.currentTarget.getAttribute("data-world-sell-eid") || "";
      if (targetRef) runAction({ action: "world_shop_sell", target_event_id: targetRef, portions: 1 });
    });
    bind("[data-world-use-id]", (e) => {
      const targetId = e.currentTarget.getAttribute("data-world-use-id") || "";
      if (targetId) runAction({ action: "world_utility_use", target_event_id: targetId });
    });

    const retryBtn = bodyEl.querySelector("#btn-world-retry");
    if (retryBtn) retryBtn.addEventListener("click", () => loadAll(true));

    const allowanceBtn = bodyEl.querySelector("#btn-world-allowance-save");
    if (allowanceBtn) {
      allowanceBtn.addEventListener("click", () => {
        const inp = bodyEl.querySelector("#world-allowance-input");
        const raw = inp ? String(inp.value || "").trim() : "";
        const amount = Number(raw);
        if (raw === "" || !Number.isFinite(amount) || amount < 0) {
          showToast("请输入不小于 0 的每日津贴整数", true);
          return;
        }
        runAction({ action: "world_allowance_set", allowance_daily: Math.round(amount) });
      });
    }

    const adjustBtn = bodyEl.querySelector("#btn-world-adjust-submit");
    if (adjustBtn) {
      adjustBtn.addEventListener("click", () => {
        const dInp = bodyEl.querySelector("#world-adjust-delta");
        const rInp = bodyEl.querySelector("#world-adjust-reason");
        const raw = dInp ? String(dInp.value || "").trim() : "";
        const delta = Number(raw);
        if (raw === "" || !Number.isFinite(delta) || delta === 0) {
          showToast("请填写非 0 的整数调整金额（正数增加、负数扣减）", true);
          return;
        }
        const reason = (rInp && String(rInp.value || "").trim()) || "WebUI 调整";
        runAction({ action: "world_wallet_adjust", delta: Math.round(delta), reason: reason });
      });
    }

    const evBtn = bodyEl.querySelector("#btn-world-event-submit");
    if (evBtn) {
      evBtn.addEventListener("click", () => {
        const tInp = bodyEl.querySelector("#world-event-title");
        const lInp = bodyEl.querySelector("#world-event-loc");
        const nInp = bodyEl.querySelector("#world-event-narrative");
        const title = (tInp ? String(tInp.value || "") : "").trim().slice(0, 40);
        const locationId = (lInp && lInp.value) || "vil:plaza";
        const narrative = (nInp ? String(nInp.value || "") : "").trim().slice(0, 200);
        if (!title) {
          showToast("请先填写小事件标题", true);
          return;
        }
        runAction({ action: "world_event_admin", title: title, location_id: locationId, narrative_md: narrative });
      });
    }

    const portalInp = bodyEl.querySelector("#portal-dest-input");
    if (portalInp) {
      portalInp.addEventListener("input", () => { state.portalDraft = String(portalInp.value || ""); });
      portalInp.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          searchPortalPlaces(portalInp.value);
        }
      });
    }
    const portalSearchBtn = bodyEl.querySelector("#btn-portal-search");
    if (portalSearchBtn) {
      portalSearchBtn.addEventListener("click", () => {
        const inp = bodyEl.querySelector("#portal-dest-input");
        searchPortalPlaces(inp ? inp.value : state.portalDraft);
      });
    }
    const portalGoBtn = bodyEl.querySelector("#btn-portal-go");
    if (portalGoBtn) {
      portalGoBtn.addEventListener("click", () => {
        const inp = bodyEl.querySelector("#portal-dest-input");
        const destination = (inp ? String(inp.value || "") : String(state.portalDraft || "")).trim();
        state.portalDraft = destination;
        runAction({ action: "world_portal_go", destination: destination });
      });
    }
    bind("[data-portal-cand-go]", (e) => {
      const destination = e.currentTarget.getAttribute("data-portal-cand-go") || "";
      if (destination) runAction({ action: "world_portal_go", destination: destination });
    });
    bind("[data-portal-chip]", (e) => {
      const place = e.currentTarget.getAttribute("data-portal-chip") || "";
      if (!place) return;
      state.portalDraft = place;
      if (portalInp) portalInp.value = place;
      searchPortalPlaces(place);
    });
    bind("[data-world-poi-go]", (e) => {
      const poiName = e.currentTarget.getAttribute("data-world-poi-go") || "";
      if (poiName) runAction({ action: "world_poi_go", poi_name: poiName });
    });
    bind("[data-world-photo-thumb]", (e) => {
      const img = e.currentTarget;
      const cur = img.style.maxWidth || "200px";
      img.style.maxWidth = cur === "480px" ? "200px" : "480px";
    });
    bind("[data-world-trip-card]", (e) => {
      const tid = e.currentTarget.getAttribute("data-world-trip-card") || "";
      state.worldFocusTripId = state.worldFocusTripId === tid ? "" : tid;
      renderDrawer();
    });
    bodyEl.querySelectorAll("[data-world-trip-card]").forEach((card) => {
      card.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          const tid = card.getAttribute("data-world-trip-card") || "";
          state.worldFocusTripId = state.worldFocusTripId === tid ? "" : tid;
          renderDrawer();
        }
      });
    });
    bind("[data-world-clear-trip-filter]", () => {
      state.worldFocusTripId = "";
      renderDrawer();
    });
  }

  async function loadAll(refreshDrawer = true) {
    try {
      const q = state.query;
      const [ov, hm, sp, ev, rel, gmData, worldData] = await Promise.all([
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
        apiGet("world").catch(() => {
          state.world = null;
          return null;
        }),
      ]);
      state.overview = ov;
      state.home = hm;
      state.space = sp;
      state.evaluations = ev;
      state.relations = rel;
      state.gm = gmData;
      if (worldData && typeof worldData === "object" && worldData.ok !== false && worldData.world) {
        state.world = worldData.world;
        state.worldShopDetails = (worldData.shop_details && typeof worldData.shop_details === "object") ? worldData.shop_details : {};
        state.worldBagItems = Array.isArray(worldData.bag_items) ? worldData.bag_items : [];
        state.worldTravel = (worldData.travel && typeof worldData.travel === "object") ? worldData.travel : null;
        state.worldJournals = (worldData.journals && typeof worldData.journals === "object") ? worldData.journals : {};
        state.worldJournalList = Array.isArray(worldData.journal_list) ? worldData.journal_list : [];
      } else {
        state.world = null;
        state.worldShopDetails = {};
        state.worldBagItems = [];
        state.worldTravel = null;
        state.worldJournals = {};
        state.worldJournalList = [];
      }

      syncAtmosphereUI();
      syncHudAndSticker();
      syncWorldHud();
      syncWorldView();
      if (refreshDrawer && state.activeObj) renderDrawer();
    } catch (err) {
      if ($("health-dot")) $("health-dot").className = "dot err";
      if ($("sync-pill")) $("sync-pill").textContent = "加载失败";
      showToast(err.message || String(err), true);
    }
  }

  async function init() {
    syncHudOffsetVar();
    if (typeof ResizeObserver === "function") {
      const header = document.querySelector(".hud-float-top");
      if (header) new ResizeObserver(() => syncHudOffsetVar()).observe(header);
    }
    window.addEventListener("resize", () => syncHudOffsetVar());
    ensureWorldChrome();
    syncWorldHud();
    syncWorldView();
    $("zoom-in")?.addEventListener("click", () => zoomAt(1.18));
    $("zoom-out")?.addEventListener("click", () => zoomAt(0.85));
    $("zoom-reset")?.addEventListener("click", () => { scale = 1.0; panX = 0; panY = 0; applyTransform(true); });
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
