(() => {
  const DIR_COLORS = {
    approach: "#f59e0b",
    care: "#ec4899",
    curious: "#38bdf8",
    guard: "#8b5cf6",
    withdraw: "#64748b",
    irritated: "#ef4444",
  };
  const DIR_LABELS = {
    approach: "想亲近",
    care: "挂念在意",
    curious: "好奇探索",
    guard: "防备",
    withdraw: "退避",
    irritated: "烦躁",
  };

  function esc(v) {
    return String(v ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function renderAffectSeriesSVG(series) {
    const pts = Array.isArray(series) ? series : [];
    if (pts.length < 2) {
      return '<div class="stat-sub">评估序列样本不足，累计 2 轮后自动绘制趋势图。</div>';
    }
    const W = 380;
    const H = 132;
    const padL = 24;
    const padR = 10;
    const padT = 14;
    const padB = 22;
    const cw = W - padL - padR;
    const ch = H - padT - padB;
    const maxV = Math.max(3, ...pts.map((p) => Math.max(Number(p.pos || 0), Number(p.neg || 0))));
    const mapX = (i) => padL + (i / Math.max(1, pts.length - 1)) * cw;
    const mapY = (v) => padT + ch - (Math.min(maxV, Math.max(0, Number(v || 0))) / maxV) * ch;

    const posPts = pts.map((p, i) => `${mapX(i).toFixed(1)},${mapY(p.pos).toFixed(1)}`).join(" ");
    const negPts = pts.map((p, i) => `${mapX(i).toFixed(1)},${mapY(p.neg).toFixed(1)}`).join(" ");
    const posArea = `${padL},${padT + ch} ${posPts} ${mapX(pts.length - 1).toFixed(1)},${padT + ch}`;

    const grid = [0, 0.5, 1]
      .map((f) => {
        const y = padT + ch * (1 - f);
        return `<line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" stroke="currentColor" stroke-opacity="0.12" stroke-dasharray="3,3" />`;
      })
      .join("");

    return `
      <svg viewBox="0 0 ${W} ${H}" class="svg-chart" role="img" aria-label="24小时正负情感轨迹">
        ${grid}
        <polygon points="${posArea}" fill="#f59e0b" fill-opacity="0.13" />
        <polyline fill="none" stroke="#f59e0b" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" points="${posPts}" />
        <polyline fill="none" stroke="#8b5cf6" stroke-width="2.0" stroke-dasharray="4,3" stroke-linecap="round" stroke-linejoin="round" points="${negPts}" />
        ${pts.map((p, i) => `<circle cx="${mapX(i).toFixed(1)}" cy="${mapY(p.pos).toFixed(1)}" r="2.6" fill="#f59e0b"><title>#${p.seq} 正:${p.pos} 负:${p.neg}</title></circle>`).join("")}
        <text x="${padL}" y="${H - 5}" font-size="10" fill="currentColor" fill-opacity="0.6">#${esc(pts[0].seq)}</text>
        <text x="${W - padR}" y="${H - 5}" text-anchor="end" font-size="10" fill="currentColor" fill-opacity="0.6">#${esc(pts[pts.length - 1].seq)}</text>
      </svg>
      <div class="chart-legend">
        <span><i style="background:#f59e0b;"></i>正向关切 (approach/care)</span>
        <span><i style="background:#8b5cf6;"></i>负向防备/别扭</span>
      </div>
    `;
  }

  function renderDirectionDonutSVG(counts) {
    const entries = Object.entries(counts || {}).filter(([, v]) => Number(v) > 0);
    const total = entries.reduce((acc, [, v]) => acc + Number(v), 0);
    if (!total) {
      return '<div class="stat-sub">近 24h 暂无显著情绪样本。</div>';
    }
    const R = 42;
    const C = 2 * Math.PI * R;
    let offset = 0;
    const segs = entries
      .sort((a, b) => Number(b[1]) - Number(a[1]))
      .map(([k, v]) => {
        const frac = Number(v) / total;
        const len = frac * C;
        const col = DIR_COLORS[k] || "#64748b";
        const el = `<circle cx="56" cy="56" r="${R}" fill="none" stroke="${col}" stroke-width="14" stroke-dasharray="${len.toFixed(2)} ${(C - len).toFixed(2)}" stroke-dashoffset="${(-offset).toFixed(2)}" transform="rotate(-90 56 56)"><title>${esc(DIR_LABELS[k] || k)}: ${v}</title></circle>`;
        offset += len;
        return el;
      })
      .join("");

    const legend = entries
      .sort((a, b) => Number(b[1]) - Number(a[1]))
      .map(([k, v]) => `<span><i style="background:${DIR_COLORS[k] || "#64748b"};"></i>${esc(DIR_LABELS[k] || k)} ${Math.round((Number(v) / total) * 100)}%</span>`)
      .join("");

    return `
      <div class="donut-wrap">
        <svg viewBox="0 0 112 112" width="108" height="108" role="img" aria-label="24h情绪方向分布">
          <circle cx="56" cy="56" r="${R}" fill="none" stroke="currentColor" stroke-opacity="0.09" stroke-width="14" />
          ${segs}
          <text x="56" y="53" text-anchor="middle" font-size="16" font-weight="700" fill="currentColor">${esc(total)}</text>
          <text x="56" y="69" text-anchor="middle" font-size="10" fill="currentColor" fill-opacity="0.6">24h切面</text>
        </svg>
        <div class="donut-legend">${legend}</div>
      </div>
    `;
  }

  function renderRelationshipRadarSVG(axes) {
    const ax = axes || {};
    const vals = [
      Math.max(0.06, Math.min(1, Number(ax.familiarity || 0))),
      Math.max(0.06, Math.min(1, Number(ax.warmth || 0))),
      Math.max(0.06, Math.min(1, Number(ax.trust || 0))),
      Math.max(0.06, Math.min(1, Number(ax.playfulness || 0))),
    ];
    const cx = 42;
    const cy = 42;
    const r = 28;
    const dirs = [
      [0, -1, "熟"],
      [1, 0, "暖"],
      [0, 1, "信"],
      [-1, 0, "梗"],
    ];
    const poly = vals
      .map((v, i) => `${(cx + dirs[i][0] * r * v).toFixed(1)},${(cy + dirs[i][1] * r * v).toFixed(1)}`)
      .join(" ");
    const rings = [0.5, 1.0]
      .map((f) => {
        const rp = dirs.map(([dx, dy]) => `${(cx + dx * r * f).toFixed(1)},${(cy + dy * r * f).toFixed(1)}`).join(" ");
        return `<polygon points="${rp}" fill="none" stroke="currentColor" stroke-opacity="0.16" stroke-width="1" />`;
      })
      .join("");
    const labels = dirs
      .map(([dx, dy, lb]) => `<text x="${(cx + dx * (r + 9)).toFixed(1)}" y="${(cy + dy * (r + 9) + 3).toFixed(1)}" text-anchor="middle" font-size="8.5" fill="currentColor" fill-opacity="0.68">${lb}</text>`)
      .join("");
    return `
      <svg viewBox="0 0 84 84" width="70" height="70" class="radar-mini" role="img" aria-label="四维关系雷达图">
        ${rings}
        <line x1="${cx}" y1="${cy - r}" x2="${cx}" y2="${cy + r}" stroke="currentColor" stroke-opacity="0.12" />
        <line x1="${cx - r}" y1="${cy}" x2="${cx + r}" y2="${cy}" stroke="currentColor" stroke-opacity="0.12" />
        <polygon points="${poly}" fill="#38bdf8" fill-opacity="0.28" stroke="#38bdf8" stroke-width="1.6" />
        ${labels}
      </svg>
    `;
  }

  function renderSubstanceMeters(loads) {
    const specs = [
      ["caffeine", "咖啡因 (t½ 4.5h · 阈值12)", 240, 12.0, "mg", "#f59e0b"],
      ["theanine", "茶氨酸 (t½ 2.5h · 阈值6)", 80, 6.0, "mg", "#10b981"],
      ["alcohol", "酒精微醺 (零级 8.5ml/h)", 45, 1.5, "ml", "#ec4899"],
      ["sugar", "糖分 (t½ 0.75h)", 70, 4.0, "g", "#fb7185"],
      ["spice", "辛辣 (t½ 30m)", 3.5, 0.2, "", "#ef4444"],
      ["warm_comfort", "暖胃安抚 (t½ 33m)", 2.5, 0.2, "", "#f97316"],
      ["cold_shock", "冰凉刺激 (t½ 27m)", 2.5, 0.2, "", "#38bdf8"],
    ];
    const active = specs.filter(([k, _l, _cap, mec]) => Number((loads || {})[k] || 0) >= mec);
    if (!active.length) {
      return '<div class="stat-sub">当前体内无高于感知阈值的活性成分残留（咖啡因/茶氨酸/酒精等已干净代谢归零）。</div>';
    }
    return active
      .map(([k, label, cap, _mec, unit, col]) => {
        const val = Number((loads || {})[k] || 0);
        const pct = Math.min(100, Math.round((val / cap) * 100));
        return `
          <div class="meter-row">
            <div class="meter-head"><span>${esc(label)}</span><strong>${val.toFixed(1)}${unit}</strong></div>
            <div class="meter-track"><div class="meter-fill" style="width:${pct}%;background:${col};"></div></div>
          </div>
        `;
      })
      .join("");
  }

  window.InnerHabitatCharts = {
    renderAffectSeriesSVG,
    renderDirectionDonutSVG,
    renderRelationshipRadarSVG,
    renderSubstanceMeters,
  };
})();
