/* InnerHabitat 3D WebGL Sandbox / Diorama Engine (zero external dependencies)
 * Renders a cozy, detailed isometric-perspective 3D cutaway loft room using pure WebGL1/2:
 * - Warm oak plank floor, cream/plaster cutaway walls with baseboard, ceiling beam & floating terrace
 * - 10 distinct procedural furniture & prop groups tied to drawers (panoramic bay window with
 *   animated sashes, HVAC wall unit with LED + airflow ribbon, pastel retro fridge & kitchen stove,
 *   glowing dimension vault chest, open-cavity bookshelf filled with colorful books, corkboard
 *   polaroid wall, wall switchboard, upper GM telemetry terminal with pulsing crimson lens,
 *   wardrobe + oval standing mirror, round rug + game/tea table + cushions, and cozy bed nook
 *   with headboard, quilt & glowing moon bedside lamp)
 * - Cute articulated 3D companion with face eyes/blush/ears/ahoge & flared skirt that walks smoothly
 *   between 5 corners (first sync snaps directly without sliding through the table) and hops on head-pat
 * - Calibrated 4-TOD x 4-season x 6-weather lighting (zero blown-out highlights), contact shadows,
 *   3D rain/snow/partly-cloudy/overcast sky FX, orbit drag rotation, zoom, and 3D->2D screen projection
 */
(() => {
  const DEFAULT_CORNER_3D = {
    windowsill: [-2.42, 0.0, -0.35],
    tea_corner: [-0.95, 0.0, -1.28],
    desk: [-1.18, 0.0, 1.38],
    shelf: [0.55, 0.0, -1.05],
    bed_nook: [1.55, 0.0, 1.68],
  };

  const HOTSPOT_ANCHORS_3D = [
    { id: "window", pos: [-3.48, 1.88, -0.35] },
    { id: "kitchen", pos: [-1.72, 1.50, -2.18] },
    { id: "storage", pos: [-2.42, 0.78, 1.62] },
    { id: "journal", pos: [0.55, 2.58, -2.20] },
    { id: "relations", pos: [1.92, 2.22, -2.42] },
    { id: "switches", pos: [1.92, 1.24, -2.40] },
    { id: "moss", pos: [2.72, 3.04, -2.18] },
    { id: "wardrobe", pos: [3.16, 2.38, -0.82] },
    { id: "game_desk", pos: [-0.12, 0.96, 0.62] },
    { id: "bed_nook", pos: [2.42, 0.98, 1.35] },
  ];

  // Minimal Mat4 helpers (column-major WebGL matrices)
  const M4 = {
    create() {
      return new Float32Array([1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1]);
    },
    perspective(out, fovy, aspect, near, far) {
      const f = 1.0 / Math.tan(fovy / 2);
      const nf = 1 / (near - far);
      out[0] = f / aspect; out[1] = 0; out[2] = 0; out[3] = 0;
      out[4] = 0; out[5] = f; out[6] = 0; out[7] = 0;
      out[8] = 0; out[9] = 0; out[10] = (far + near) * nf; out[11] = -1;
      out[12] = 0; out[13] = 0; out[14] = (2 * far * near) * nf; out[15] = 0;
      return out;
    },
    lookAt(out, eye, center, up) {
      let zx = eye[0] - center[0], zy = eye[1] - center[1], zz = eye[2] - center[2];
      let len = Math.hypot(zx, zy, zz) || 1;
      zx /= len; zy /= len; zz /= len;
      let xx = up[1] * zz - up[2] * zy;
      let xy = up[2] * zx - up[0] * zz;
      let xz = up[0] * zy - up[1] * zx;
      len = Math.hypot(xx, xy, xz) || 1;
      xx /= len; xy /= len; xz /= len;
      const yx = zy * xz - zz * xy;
      const yy = zz * xx - zx * xz;
      const yz = zx * xy - zy * xx;
      out[0] = xx; out[1] = yx; out[2] = zx; out[3] = 0;
      out[4] = xy; out[5] = yy; out[6] = zy; out[7] = 0;
      out[8] = xz; out[9] = yz; out[10] = zz; out[11] = 0;
      out[12] = -(xx * eye[0] + xy * eye[1] + xz * eye[2]);
      out[13] = -(yx * eye[0] + yy * eye[1] + yz * eye[2]);
      out[14] = -(zx * eye[0] + zy * eye[1] + zz * eye[2]);
      out[15] = 1;
      return out;
    },
    multiply(out, a, b) {
      const a00=a[0],a01=a[1],a02=a[2],a03=a[3], a10=a[4],a11=a[5],a12=a[6],a13=a[7];
      const a20=a[8],a21=a[9],a22=a[10],a23=a[11], a30=a[12],a31=a[13],a32=a[14],a33=a[15];
      for (let i = 0; i < 4; i++) {
        const b0=b[i*4], b1=b[i*4+1], b2=b[i*4+2], b3=b[i*4+3];
        out[i*4]   = b0*a00 + b1*a10 + b2*a20 + b3*a30;
        out[i*4+1] = b0*a01 + b1*a11 + b2*a21 + b3*a31;
        out[i*4+2] = b0*a02 + b1*a12 + b2*a22 + b3*a32;
        out[i*4+3] = b0*a03 + b1*a13 + b2*a23 + b3*a33;
      }
      return out;
    },
    trs(out, tx, ty, tz, rx, ry, rz, sx, sy, sz) {
      const cx=Math.cos(rx), sxr=Math.sin(rx);
      const cy=Math.cos(ry), syr=Math.sin(ry);
      const cz=Math.cos(rz), szr=Math.sin(rz);
      const m00 = cy*cz + syr*sxr*szr, m01 = cz*syr*sxr - cy*szr, m02 = syr*cx;
      const m10 = cx*szr,               m11 = cx*cz,               m12 = -sxr;
      const m20 = -syr*cz + cy*sxr*szr, m21 = syr*szr + cy*sxr*cz, m22 = cy*cx;
      out[0]=m00*sx; out[1]=m10*sx; out[2]=m20*sx; out[3]=0;
      out[4]=m01*sy; out[5]=m11*sy; out[6]=m21*sy; out[7]=0;
      out[8]=m02*sz; out[9]=m12*sz; out[10]=m22*sz; out[11]=0;
      out[12]=tx; out[13]=ty; out[14]=tz; out[15]=1;
      return out;
    },
    project(vp, x, y, z, w, h) {
      const cx = vp[0]*x + vp[4]*y + vp[8]*z + vp[12];
      const cy = vp[1]*x + vp[5]*y + vp[9]*z + vp[13];
      const cw = vp[3]*x + vp[7]*y + vp[11]*z + vp[15];
      if (cw <= 0.05) return null;
      const ndx = cx / cw, ndy = cy / cw;
      return { x: (ndx * 0.5 + 0.5) * w, y: (1.0 - (ndy * 0.5 + 0.5)) * h, w: cw };
    },
  };

  function hexRgb(hex) {
    const s = String(hex || "#ffffff").replace("#", "");
    const n = parseInt(s.length === 3 ? s.split("").map((c) => c + c).join("") : s, 16) || 0;
    return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
  }

  function makeBoxGeom() {
    const p = [], n = [];
    const faces = [
      { n: [0,0,1],  v: [[-0.5,-0.5,0.5],[0.5,-0.5,0.5],[0.5,0.5,0.5],[-0.5,0.5,0.5]] },
      { n: [0,0,-1], v: [[0.5,-0.5,-0.5],[-0.5,-0.5,-0.5],[-0.5,0.5,-0.5],[0.5,0.5,-0.5]] },
      { n: [1,0,0],  v: [[0.5,-0.5,0.5],[0.5,-0.5,-0.5],[0.5,0.5,-0.5],[0.5,0.5,0.5]] },
      { n: [-1,0,0], v: [[-0.5,-0.5,-0.5],[-0.5,-0.5,0.5],[-0.5,0.5,0.5],[-0.5,0.5,-0.5]] },
      { n: [0,1,0],  v: [[-0.5,0.5,0.5],[0.5,0.5,0.5],[0.5,0.5,-0.5],[-0.5,0.5,-0.5]] },
      { n: [0,-1,0], v: [[-0.5,-0.5,-0.5],[0.5,-0.5,-0.5],[0.5,-0.5,0.5],[-0.5,-0.5,0.5]] },
    ];
    const idx = [0,1,2, 0,2,3];
    for (const f of faces) {
      for (const i of idx) { p.push(...f.v[i]); n.push(...f.n); }
    }
    return { pos: new Float32Array(p), norm: new Float32Array(n), count: p.length / 3 };
  }

  function makeCylGeom(segs = 20) {
    const p = [], n = [];
    for (let i = 0; i < segs; i++) {
      const a0 = (i / segs) * Math.PI * 2;
      const a1 = ((i + 1) / segs) * Math.PI * 2;
      const x0 = Math.cos(a0) * 0.5, z0 = Math.sin(a0) * 0.5;
      const x1 = Math.cos(a1) * 0.5, z1 = Math.sin(a1) * 0.5;
      p.push(x0,-0.5,z0, x1,-0.5,z1, x1,0.5,z1, x0,-0.5,z0, x1,0.5,z1, x0,0.5,z0);
      n.push(Math.cos(a0),0,Math.sin(a0), Math.cos(a1),0,Math.sin(a1), Math.cos(a1),0,Math.sin(a1),
             Math.cos(a0),0,Math.sin(a0), Math.cos(a1),0,Math.sin(a1), Math.cos(a0),0,Math.sin(a0));
      p.push(0,0.5,0, x1,0.5,z1, x0,0.5,z0);
      n.push(0,1,0, 0,1,0, 0,1,0);
      p.push(0,-0.5,0, x0,-0.5,z0, x1,-0.5,z1);
      n.push(0,-1,0, 0,-1,0, 0,-1,0);
    }
    return { pos: new Float32Array(p), norm: new Float32Array(n), count: p.length / 3 };
  }

  function makeConeGeom(segs = 18) {
    const p = [], n = [];
    for (let i = 0; i < segs; i++) {
      const a0 = (i / segs) * Math.PI * 2;
      const a1 = ((i + 1) / segs) * Math.PI * 2;
      const x0 = Math.cos(a0) * 0.5, z0 = Math.sin(a0) * 0.5;
      const x1 = Math.cos(a1) * 0.5, z1 = Math.sin(a1) * 0.5;
      const r0 = 0.24, r1 = 0.24;
      const tx0 = Math.cos(a0) * r0, tz0 = Math.sin(a0) * r0;
      const tx1 = Math.cos(a1) * r1, tz1 = Math.sin(a1) * r1;
      p.push(x0,-0.5,z0, x1,-0.5,z1, tx1,0.5,tz1, x0,-0.5,z0, tx1,0.5,tz1, tx0,0.5,tz0);
      n.push(Math.cos(a0),0.26,Math.sin(a0), Math.cos(a1),0.26,Math.sin(a1), Math.cos(a1),0.26,Math.sin(a1),
             Math.cos(a0),0.26,Math.sin(a0), Math.cos(a1),0.26,Math.sin(a1), Math.cos(a0),0.26,Math.sin(a0));
      p.push(0,0.5,0, tx1,0.5,tz1, tx0,0.5,tz0);
      n.push(0,1,0, 0,1,0, 0,1,0);
      p.push(0,-0.5,0, x0,-0.5,z0, x1,-0.5,z1);
      n.push(0,-1,0, 0,-1,0, 0,-1,0);
    }
    return { pos: new Float32Array(p), norm: new Float32Array(n), count: p.length / 3 };
  }

  function makeSphereGeom(lat = 10, lon = 14) {
    const p = [], n = [];
    for (let i = 0; i < lat; i++) {
      const t0 = (i / lat) * Math.PI, t1 = ((i + 1) / lat) * Math.PI;
      for (let j = 0; j < lon; j++) {
        const f0 = (j / lon) * Math.PI * 2, f1 = ((j + 1) / lon) * Math.PI * 2;
        const pt = (th, ph) => [Math.sin(th)*Math.cos(ph), Math.cos(th), Math.sin(th)*Math.sin(ph)];
        const v00 = pt(t0, f0), v10 = pt(t1, f0), v11 = pt(t1, f1), v01 = pt(t0, f1);
        for (const v of [v00, v10, v11, v00, v11, v01]) {
          p.push(v[0]*0.5, v[1]*0.5, v[2]*0.5);
          n.push(v[0], v[1], v[2]);
        }
      }
    }
    return { pos: new Float32Array(p), norm: new Float32Array(n), count: p.length / 3 };
  }

  const VS_SRC = `
    attribute vec3 aPos;
    attribute vec3 aNorm;
    uniform mat4 uVP;
    uniform mat4 uModel;
    varying vec3 vNorm;
    varying vec3 vWorld;
    void main() {
      vec4 wp = uModel * vec4(aPos, 1.0);
      vWorld = wp.xyz;
      vNorm = normalize(mat3(uModel[0].xyz, uModel[1].xyz, uModel[2].xyz) * aNorm);
      gl_Position = uVP * wp;
    }
  `;

  const FS_SRC = `
    precision mediump float;
    uniform vec3 uColor;
    uniform vec3 uEmissive;
    uniform float uAlpha;
    uniform vec3 uSunDir;
    uniform vec3 uSunCol;
    uniform vec3 uAmbCol;
    uniform vec3 uLampPos;
    uniform vec3 uLampCol;
    uniform float uLampPower;
    uniform vec3 uLampPos2;
    uniform vec3 uLampCol2;
    uniform float uLampPower2;
    uniform vec3 uCamPos;
    uniform float uGloss;
    varying vec3 vNorm;
    varying vec3 vWorld;
    void main() {
      vec3 N = normalize(vNorm);
      vec3 L = normalize(uSunDir);
      vec3 V = normalize(uCamPos - vWorld);
      float ndl = max(0.0, dot(N, L));
      float wrap = max(0.0, dot(N, L) * 0.65 + 0.35);
      // Warm cozy hemisphere fill (sky zenith + warm oak bounce)
      float hemi = N.y * 0.5 + 0.5;
      vec3 amb = mix(uAmbCol * 0.56, uAmbCol * 1.08, hemi);
      vec3 lit = uColor * (amb + uSunCol * wrap * 0.62);
      // Soft rim highlight for readable cute diorama silhouettes
      float rim = pow(1.0 - max(0.0, dot(N, V)), 3.0);
      lit += uSunCol * rim * 0.09;
      if (uGloss > 0.01) {
        vec3 H = normalize(L + V);
        lit += uSunCol * pow(max(0.0, dot(N, H)), 28.0) * uGloss * 0.34 * ndl;
      }
      // Bedside warm lamp
      vec3 d1 = uLampPos - vWorld;
      float att1 = uLampPower / (1.0 + 0.25 * dot(d1, d1));
      lit += uColor * uLampCol * att1 * (max(0.0, dot(N, normalize(d1))) * 0.8 + 0.2);
      // Kitchen pendant lamp
      vec3 d2 = uLampPos2 - vWorld;
      float att2 = uLampPower2 / (1.0 + 0.22 * dot(d2, d2));
      lit += uColor * uLampCol2 * att2 * (max(0.0, dot(N, normalize(d2))) * 0.8 + 0.2);
      // Subtle floor/wall corner ambient occlusion for grounded look
      float floorAO = clamp((vWorld.y + 0.3) * 0.52 + 0.68, 0.68, 1.0);
      float wallAO = 1.0 - 0.14 * smoothstep(-1.9, -2.6, vWorld.z) - 0.10 * smoothstep(-2.9, -3.6, vWorld.x);
      lit *= floorAO * wallAO;
      lit += uEmissive;
      // Gentle tone-map rolloff so bright day whites never blow out
      lit = lit / (vec3(1.0) + lit * 0.20) * 1.04;
      gl_FragColor = vec4(clamp(lit, 0.0, 1.0), uAlpha);
    }
  `;

  function compileShader(gl, type, src) {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      console.warn("InnerHabitat3D shader error:", gl.getShaderInfoLog(sh));
      gl.deleteShader(sh);
      return null;
    }
    return sh;
  }

  function createLightingPalette(tod, season, weather) {
    const base = {
      dawn:  { sunDir: [-0.82, 0.44, 0.52], sunCol: [0.96, 0.72, 0.54], ambCol: [0.54, 0.46, 0.54], lamp: 0.46, lamp2: 0.58, ocean: "#4b6b94", winGlow: "#fed7aa" },
      day:   { sunDir: [-0.52, 0.86, 0.60], sunCol: [0.94, 0.88, 0.78], ambCol: [0.54, 0.58, 0.64], lamp: 0.12, lamp2: 0.28, ocean: "#38bdf8", winGlow: "#bae6fd" },
      dusk:  { sunDir: [-0.90, 0.32, 0.48], sunCol: [0.95, 0.56, 0.34], ambCol: [0.46, 0.34, 0.48], lamp: 0.72, lamp2: 0.78, ocean: "#4c4882", winGlow: "#fdba74" },
      night: { sunDir: [0.42, 0.78, 0.48],  sunCol: [0.44, 0.58, 0.88], ambCol: [0.22, 0.26, 0.40], lamp: 1.05, lamp2: 0.88, ocean: "#102242", winGlow: "#1e3a8a" },
    }[tod] || { sunDir: [-0.52, 0.86, 0.60], sunCol: [0.94,0.88,0.78], ambCol: [0.54,0.58,0.64], lamp: 0.20, lamp2: 0.34, ocean: "#38bdf8", winGlow: "#bae6fd" };

    let sunScale = 1.0, ambScale = 1.0, tint = [1.0, 1.0, 1.0];
    if (weather === "partly_cloudy") { sunScale = 0.82; ambScale = 0.96; tint = [0.96, 0.98, 1.02]; }
    else if (weather === "cloudy") { sunScale = 0.46; ambScale = 0.78; tint = [0.82, 0.86, 0.92]; }
    else if (weather === "rain") { sunScale = 0.36; ambScale = 0.70; tint = [0.76, 0.84, 0.95]; }
    else if (weather === "thunder") { sunScale = 0.22; ambScale = 0.54; tint = [0.66, 0.74, 0.92]; }
    else if (weather === "snow") { sunScale = 0.72; ambScale = 0.92; tint = [0.92, 0.96, 1.04]; }

    return {
      sunDir: base.sunDir,
      sunCol: base.sunCol.map((v, i) => v * sunScale * tint[i]),
      ambCol: base.ambCol.map((v, i) => v * ambScale * tint[i]),
      lamp: base.lamp,
      lamp2: base.lamp2,
      ocean: base.ocean,
      winGlow: base.winGlow,
      foliage: { spring: "#f48fb1", summer: "#22c55e", autumn: "#ea580c", winter: "#93c5fd" }[season] || "#22c55e",
      groundAccent: { spring: "#86efac", summer: "#4ade80", autumn: "#ca8a04", winter: "#cbd5e1" }[season] || "#86efac",
    };
  }

  class InnerHabitat3D {
    constructor(canvas, opts = {}) {
      this.canvas = canvas;
      this.onOverlayUpdate = opts.onOverlayUpdate || null;
      this.gl = null;
      this.prog = null;
      this.ready = false;

      // Default isometric orbit framing: keeps ALL 10 furniture anchors visible inside HUD margins!
      this.yaw = -0.52;
      this.targetYaw = -0.52;
      this.pitch = 0.46;
      this.targetPitch = 0.46;
      this.dist = 15.8;
      this.targetDist = 15.8;
      this.panX = 0.0;
      this.panY = 0.0;
      this.targetPanX = 0.0;
      this.targetPanY = 0.0;

      // Dynamic simulation state synced from Habitat WebAPI
      this.tod = "day";
      this.season = "winter";
      this.weather = "clear";
      this.windowState = "closed";
      this.hvacMode = "auto";
      this.isSleeping = false;
      this.comfortBand = "comfortable";
      this.patTimer = 0.0;
      this.lightningFlash = 0.0;
      this.placedDecor = [];
      this.deskCount = 0;

      // Companion avatar smooth position
      this.actorCorner = "";
      this.actorPos = [...DEFAULT_CORNER_3D.bed_nook];
      this.actorTarget = [...DEFAULT_CORNER_3D.bed_nook];
      this.actorFacing = 0.25;
      this._actorInitialized = false;

      this._vp = M4.create();
      this._proj = M4.create();
      this._view = M4.create();
      this._model = M4.create();
      this._rafId = 0;
      this._lastTs = performance.now();

      this._initGL();
    }

    _initGL() {
      const attrs = { antialias: true, alpha: true, premultipliedAlpha: false, preserveDrawingBuffer: false };
      const gl = this.canvas.getContext("webgl2", attrs) || this.canvas.getContext("webgl", attrs) || this.canvas.getContext("experimental-webgl", attrs);
      if (!gl) { this.ready = false; return; }
      this.gl = gl;
      const vs = compileShader(gl, gl.VERTEX_SHADER, VS_SRC);
      const fs = compileShader(gl, gl.FRAGMENT_SHADER, FS_SRC);
      if (!vs || !fs) return;
      const prog = gl.createProgram();
      gl.attachShader(prog, vs);
      gl.attachShader(prog, fs);
      gl.linkProgram(prog);
      if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) return;
      this.prog = prog;
      this.locs = {};
      for (const nm of ["aPos","aNorm"]) this.locs[nm] = gl.getAttribLocation(prog, nm);
      for (const nm of ["uVP","uModel","uColor","uEmissive","uAlpha","uSunDir","uSunCol","uAmbCol","uLampPos","uLampCol","uLampPower","uLampPos2","uLampCol2","uLampPower2","uCamPos","uGloss"]) {
        this.locs[nm] = gl.getUniformLocation(prog, nm);
      }

      const makeMesh = (g) => {
        const pb = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, pb); gl.bufferData(gl.ARRAY_BUFFER, g.pos, gl.STATIC_DRAW);
        const nb = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, nb); gl.bufferData(gl.ARRAY_BUFFER, g.norm, gl.STATIC_DRAW);
        return { pb, nb, count: g.count };
      };
      this.meshes = {
        box: makeMesh(makeBoxGeom()),
        cyl: makeMesh(makeCylGeom(20)),
        cone: makeMesh(makeConeGeom(18)),
        sph: makeMesh(makeSphereGeom(10, 14)),
      };

      gl.enable(gl.DEPTH_TEST);
      gl.depthFunc(gl.LEQUAL);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
      this.ready = true;
      this.resize();
      this._rafId = requestAnimationFrame((t) => this._frame(t));
    }

    resize() {
      if (!this.gl) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = Math.max(1, Math.floor((this.canvas.clientWidth || window.innerWidth) * dpr));
      const h = Math.max(1, Math.floor((this.canvas.clientHeight || window.innerHeight) * dpr));
      if (this.canvas.width !== w || this.canvas.height !== h) {
        this.canvas.width = w;
        this.canvas.height = h;
      }
      this.gl.viewport(0, 0, w, h);
    }

    syncState(s) {
      if (!s) return;
      if (s.tod) this.tod = s.tod;
      if (s.season) this.season = s.season;
      if (s.weather) this.weather = s.weather;
      if (s.windowState) this.windowState = s.windowState;
      if (s.hvacMode) this.hvacMode = s.hvacMode;
      if (typeof s.isSleeping === "boolean") this.isSleeping = s.isSleeping;
      if (s.comfortBand) this.comfortBand = s.comfortBand;
      if (s.corner && DEFAULT_CORNER_3D[s.corner]) {
        this.actorCorner = s.corner;
        this.actorTarget = [...DEFAULT_CORNER_3D[s.corner]];
        if (!this._actorInitialized) {
          this.actorPos = [...DEFAULT_CORNER_3D[s.corner]];
          this._actorInitialized = true;
        }
      }
      if (Array.isArray(s.placedDecor)) this.placedDecor = s.placedDecor;
      if (typeof s.deskCount === "number") this.deskCount = s.deskCount;
    }

    triggerPat() { this.patTimer = 2.6; }
    triggerLightning() { this.lightningFlash = 1.0; }
    orbitBy(dyaw, dpitch) {
      this.targetYaw += dyaw;
      this.targetPitch = Math.max(0.24, Math.min(1.16, this.targetPitch + dpitch));
    }
    zoomBy(factor) { this.targetDist = Math.max(7.8, Math.min(22.0, this.targetDist / factor)); }
    shiftForDrawer(open) { this.targetPanX = open ? 1.50 : 0.0; }
    resetCamera() {
      this.targetYaw = -0.52; this.targetPitch = 0.46;
      this.targetDist = 15.8; this.targetPanY = 0.0;
    }
    getZoomPercent() { return Math.round((15.8 / this.dist) * 100); }
    getStats() {
      return {
        ready: this.ready, yaw: Number(this.yaw.toFixed(3)), pitch: Number(this.pitch.toFixed(3)),
        dist: Number(this.dist.toFixed(2)), corner: this.actorCorner, windowState: this.windowState,
        hvacMode: this.hvacMode, tod: this.tod, season: this.season, weather: this.weather,
      };
    }

    _drawPrim(mesh, tx, ty, tz, sx, sy, sz, colorHex, opts = {}) {
      const gl = this.gl;
      M4.trs(this._model, tx, ty, tz, opts.rx||0, opts.ry||0, opts.rz||0, sx, sy, sz);
      gl.uniformMatrix4fv(this.locs.uModel, false, this._model);
      gl.uniform3fv(this.locs.uColor, hexRgb(colorHex));
      const em = opts.emissive ? hexRgb(opts.emissive) : [0, 0, 0];
      const ep = opts.emissivePower ?? 1.0;
      gl.uniform3f(this.locs.uEmissive, em[0]*ep, em[1]*ep, em[2]*ep);
      gl.uniform1f(this.locs.uAlpha, opts.alpha ?? 1.0);
      gl.uniform1f(this.locs.uGloss, opts.gloss ?? 0.06);

      gl.bindBuffer(gl.ARRAY_BUFFER, mesh.pb);
      gl.enableVertexAttribArray(this.locs.aPos);
      gl.vertexAttribPointer(this.locs.aPos, 3, gl.FLOAT, false, 0, 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, mesh.nb);
      gl.enableVertexAttribArray(this.locs.aNorm);
      gl.vertexAttribPointer(this.locs.aNorm, 3, gl.FLOAT, false, 0, 0);
      gl.drawArrays(gl.TRIANGLES, 0, mesh.count);
    }
    _box(x,y,z,w,h,d,c,o) { this._drawPrim(this.meshes.box, x,y,z, w,h,d, c,o); }
    _cyl(x,y,z,rx,h,rz,c,o) { this._drawPrim(this.meshes.cyl, x,y,z, rx,h,rz, c,o); }
    _cone(x,y,z,rx,h,rz,c,o) { this._drawPrim(this.meshes.cone, x,y,z, rx,h,rz, c,o); }
    _sph(x,y,z,sx,sy,sz,c,o) { this._drawPrim(this.meshes.sph, x,y,z, sx,sy,sz, c,o); }

    _frame(nowMs) {
      const dt = Math.min(0.05, Math.max(0.001, (nowMs - this._lastTs) / 1000));
      this._lastTs = nowMs;
      const t = nowMs / 1000;
      const damp = 1.0 - Math.exp(-dt * 8.5);
      this.yaw += (this.targetYaw - this.yaw) * damp;
      this.pitch += (this.targetPitch - this.pitch) * damp;
      this.dist += (this.targetDist - this.dist) * damp;
      this.panX += (this.targetPanX - this.panX) * damp;
      this.panY += (this.targetPanY - this.panY) * damp;
      if (this.patTimer > 0) this.patTimer = Math.max(0, this.patTimer - dt);
      if (this.lightningFlash > 0) this.lightningFlash = Math.max(0, this.lightningFlash - dt * 3.8);

      const dx = this.actorTarget[0] - this.actorPos[0];
      const dz = this.actorTarget[2] - this.actorPos[2];
      const distWalk = Math.hypot(dx, dz);
      if (distWalk > 0.03) {
        const sp = Math.min(distWalk, dt * 2.1);
        this.actorPos[0] += (dx / distWalk) * sp;
        this.actorPos[2] += (dz / distWalk) * sp;
        this.actorFacing = Math.atan2(dx, dz);
      } else {
        // Gently face outward toward viewer when standing still
        const targetFace = this.isSleeping ? -1.1 : 0.25;
        this.actorFacing += (targetFace - this.actorFacing) * Math.min(1, dt * 3.5);
      }

      this._renderScene(t, distWalk > 0.05);
      this._rafId = requestAnimationFrame((nt) => this._frame(nt));
    }

    _renderScene(t, walking) {
      const gl = this.gl;
      if (!gl || !this.prog) return;
      this.resize();
      const cw = this.canvas.width, ch = this.canvas.height;
      const cssW = this.canvas.clientWidth || window.innerWidth;
      const cssH = this.canvas.clientHeight || window.innerHeight;

      const pal = createLightingPalette(this.tod, this.season, this.weather);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.useProgram(this.prog);

      const camTarget = [this.panX, 0.92 + this.panY, -0.35];
      const eye = [
        camTarget[0] + Math.sin(this.yaw) * Math.cos(this.pitch) * this.dist,
        camTarget[1] + Math.sin(this.pitch) * this.dist,
        camTarget[2] + Math.cos(this.yaw) * Math.cos(this.pitch) * this.dist,
      ];
      M4.perspective(this._proj, 0.50, cw / Math.max(1, ch), 0.5, 65.0);
      M4.lookAt(this._view, eye, camTarget, [0, 1, 0]);
      M4.multiply(this._vp, this._proj, this._view);

      const fb = this.lightningFlash * 1.15;
      gl.uniformMatrix4fv(this.locs.uVP, false, this._vp);
      gl.uniform3fv(this.locs.uSunDir, pal.sunDir);
      gl.uniform3f(this.locs.uSunCol, pal.sunCol[0]+fb, pal.sunCol[1]+fb, pal.sunCol[2]+fb*1.1);
      gl.uniform3f(this.locs.uAmbCol, pal.ambCol[0]+fb*0.35, pal.ambCol[1]+fb*0.4, pal.ambCol[2]+fb*0.45);
      gl.uniform3fv(this.locs.uCamPos, eye);

      const lampFlick = 1.0 + Math.sin(t * 2.2) * 0.04;
      gl.uniform3f(this.locs.uLampPos, 2.88, 1.05, 0.35);
      gl.uniform3f(this.locs.uLampCol, 1.0, 0.76, 0.42);
      gl.uniform1f(this.locs.uLampPower, pal.lamp * lampFlick);
      gl.uniform3f(this.locs.uLampPos2, -1.35, 2.38, -1.55);
      gl.uniform3f(this.locs.uLampCol2, 1.0, 0.88, 0.68);
      gl.uniform1f(this.locs.uLampPower2, pal.lamp2);

      // 1. Floating Island Plinth + Cozy Oak Wood Floor
      this._box(0, -0.46, 0, 8.2, 0.56, 6.4, "#6f5038");
      this._box(0, -0.14, 0, 7.6, 0.14, 5.8, "#b7885a", { gloss: 0.16 });
      for (let z = -2.35; z <= 2.35; z += 0.68) {
        this._box(0, -0.068, z, 7.52, 0.01, 0.025, "#8e643d");
      }
      this._box(0, -0.10, 2.82, 7.72, 0.24, 0.20, "#6b4f3a");
      this._box(0, -0.10, -2.82, 7.72, 0.24, 0.20, "#6b4f3a");
      this._box(-3.82, -0.10, 0, 0.22, 0.22, 5.8, pal.groundAccent);
      this._cyl(0, -0.82, 0, 10.6, 0.18, 8.6, pal.ocean, { alpha: 0.28, gloss: 0.55 });

      // Contact shadow strips on floor under major furniture
      const shadow = (x,z,w,d) => this._box(x, -0.066, z, w, 0.006, d, "#3b2818", { alpha: 0.28 });
      shadow(-2.45, -2.08, 1.05, 1.02); // fridge
      shadow(-1.35, -2.14, 1.40, 0.90); // stove
      shadow(-2.42, 1.62, 1.06, 0.78);  // vault chest
      shadow(0.55, -2.30, 1.84, 0.64);  // bookshelf
      shadow(3.18, -0.82, 0.84, 1.72);  // wardrobe
      shadow(2.42, 1.32, 2.18, 1.78);   // bed

      // 2. Back & Left Cutaway Architectural Walls (warm oat-cream, won't blow out!)
      this._box(0.0, 1.62, -2.72, 7.6, 3.36, 0.24, "#dfd2bf");
      this._box(0.0, 0.14, -2.58, 7.6, 0.28, 0.08, "#8c6544");
      this._box(0.0, 3.30, -2.69, 7.76, 0.20, 0.34, "#6f4e34");
      // Left wall around panoramic bay window cutout
      this._box(-3.68, 0.52, 0.0, 0.24, 1.15, 5.6, "#dad0bf");
      this._box(-3.68, 2.82, 0.0, 0.24, 0.96, 5.6, "#dad0bf");
      this._box(-3.68, 1.65, -2.05, 0.24, 1.62, 1.5, "#dad0bf");
      this._box(-3.68, 1.65, 1.75, 0.24, 1.62, 2.1, "#dad0bf");
      this._box(-3.68, 3.30, 0.0, 0.34, 0.20, 5.75, "#6f4e34");
      // Window frame + subtle sky backdrop + animated sashes
      this._box(-3.66, 1.12, -0.35, 0.36, 0.12, 2.58, "#9b724f");
      this._box(-3.66, 2.38, -0.35, 0.30, 0.10, 2.52, "#7f5b3d");
      this._box(-3.82, 1.75, -0.35, 0.02, 1.18, 2.12, pal.winGlow, { alpha: 0.36, emissive: pal.winGlow, emissivePower: 0.45 });
      const winOpenAngle = this.windowState === "open" ? 0.92 : (this.windowState === "cracked_vent" ? 0.28 : 0.0);
      this._box(-3.55 - Math.sin(winOpenAngle)*0.30, 1.75, -0.98 + (1-Math.cos(winOpenAngle))*0.08, 0.06, 1.16, 1.00, "#dff4ff", { alpha: 0.38, ry: -winOpenAngle, gloss: 0.85 });
      this._box(-3.55 - Math.sin(winOpenAngle)*0.30, 1.75, 0.28 - (1-Math.cos(winOpenAngle))*0.08, 0.06, 1.16, 1.00, "#dff4ff", { alpha: 0.38, ry: winOpenAngle, gloss: 0.85 });
      // Seasonal potted plants on left terrace outside window
      this._cyl(-4.18, 0.26, -0.68, 0.42, 0.44, 0.42, "#b5694e");
      this._sph(-4.18, 0.72, -0.68, 0.72, 0.62, 0.72, pal.foliage);
      this._cyl(-4.18, 0.22, 0.25, 0.36, 0.36, 0.36, "#c2805f");
      this._sph(-4.18, 0.60, 0.25, 0.56, 0.52, 0.56, pal.foliage);

      // 3. HVAC Wall Unit (above stove, colored status LED + louver airflow)
      this._box(-1.55, 2.74, -2.48, 1.32, 0.38, 0.32, "#e5e7eb", { gloss: 0.30 });
      this._box(-1.55, 2.60, -2.32, 1.12, 0.05, 0.04, "#94a3b8"); // louver vent bar
      const hvacLed = this.hvacMode === "heat" ? "#f97316" : (this.hvacMode === "cool" ? "#38bdf8" : (this.hvacMode === "auto" ? "#22c55e" : "#64748b"));
      this._box(-1.02, 2.72, -2.31, 0.14, 0.06, 0.03, hvacLed, { emissive: hvacLed, emissivePower: 1.4 });
      if (this.hvacMode !== "off") {
        const airCol = this.hvacMode === "heat" ? "#fdba74" : (this.hvacMode === "cool" ? "#7dd3fc" : "#86efac");
        this._box(-1.55, 2.40 - (t*0.24)%0.34, -2.18, 0.92, 0.035, 0.22, airCol, { alpha: 0.18 + 0.08*Math.sin(t*3.0) });
      }

      // 4. Kitchen Fridge, Countertop, Stove Burners, Stew Pot & Hanging Pendant Lamp
      this._box(-2.48, 0.88, -2.10, 0.94, 1.88, 0.86, "#60a5fa", { gloss: 0.48 }); // sky-blue retro fridge
      this._box(-2.48, 1.24, -1.66, 0.90, 0.03, 0.03, "#1d4ed8");                 // freezer seam
      this._box(-2.08, 1.48, -1.64, 0.05, 0.28, 0.06, "#e2e8f0", { gloss: 0.85 }); // upper handle
      this._box(-2.08, 0.88, -1.64, 0.05, 0.34, 0.06, "#e2e8f0", { gloss: 0.85 }); // lower handle
      this._box(-1.35, 0.46, -2.15, 1.30, 0.90, 0.78, "#c29b70"); // stove cabinet
      this._box(-1.35, 0.94, -2.15, 1.34, 0.08, 0.84, "#cbd5e1", { gloss: 0.32 }); // stone countertop
      this._box(-1.35, 0.985, -2.15, 0.96, 0.015, 0.56, "#334155");                // stove hob
      this._cyl(-1.52, 1.12, -2.12, 0.36, 0.24, 0.36, "#c2410c", { gloss: 0.45 }); // copper stew pot
      this._cyl(-1.05, 1.07, -2.15, 0.24, 0.16, 0.24, "#94a3b8", { gloss: 0.65 }); // kettle
      this._cyl(-1.35, 2.94, -1.55, 0.02, 0.86, 0.02, "#475569");
      this._cone(-1.35, 2.46, -1.55, 0.42, 0.20, 0.42, "#fde68a", { emissive: "#fbbf24", emissivePower: pal.lamp2 * 0.78 });

      // 5. Dimension Vault Chest (left-foreground storage container)
      this._box(-2.42, 0.28, 1.62, 0.96, 0.56, 0.68, "#4338ca", { gloss: 0.35 });
      this._box(-2.42, 0.58, 1.62, 1.00, 0.14, 0.72, "#eab308", { gloss: 0.62 });
      this._box(-2.42, 0.30, 1.97, 0.22, 0.18, 0.05, "#fbbf24", { gloss: 0.75 });
      this._sph(-2.42, 0.60, 1.97, 0.16, 0.16, 0.10, "#38bdf8", { emissive: "#38bdf8", emissivePower: 1.05 });

      // 6. Open-Cavity Bookshelf filled with Colorful Books (no longer hidden inside a solid box!)
      this._box(0.55, 1.25, -2.52, 1.72, 2.46, 0.08, "#5d3f26"); // back panel
      this._box(-0.28, 1.25, -2.28, 0.10, 2.46, 0.52, "#7c5534"); // left cheek
      this._box(1.38, 1.25, -2.28, 0.10, 2.46, 0.52, "#7c5534");  // right cheek
      for (const sy of [0.06, 0.66, 1.26, 1.86, 2.45]) {
        this._box(0.55, sy, -2.28, 1.74, 0.07, 0.54, "#8c623d");
      }
      const bookCols = ["#dc2626","#2563eb","#059669","#d97706","#7c3aed","#db2777","#0891b2"];
      for (let i = 0; i < 7; i++) {
        this._box(-0.10 + i * 0.20, 0.27, -2.26, 0.12, 0.34 - (i%2)*0.05, 0.30, bookCols[(i+2)%7]);
        this._box(-0.08 + i * 0.20, 0.87, -2.25, 0.12, 0.32 + (i%2)*0.06, 0.30, bookCols[i]);
        this._box(-0.06 + i * 0.19, 1.48, -2.26, 0.12, 0.30 + ((i+1)%2)*0.07, 0.28, bookCols[(i+4)%7]);
      }
      // Little glowing keepsake lantern on top shelf
      this._sph(0.55, 2.08, -2.22, 0.24, 0.28, 0.24, "#93c5fd", { emissive: "#60a5fa", emissivePower: 0.9 });

      // 7. Polaroid Photo Wall + Wall Switchboard
      this._box(1.92, 2.12, -2.56, 1.00, 0.88, 0.06, "#c29b70");
      this._box(1.68, 2.24, -2.51, 0.28, 0.32, 0.03, "#f1f5f9");
      this._box(1.68, 2.26, -2.49, 0.21, 0.21, 0.02, "#38bdf8");
      this._box(2.14, 2.08, -2.51, 0.28, 0.32, 0.03, "#f1f5f9");
      this._box(2.14, 2.10, -2.49, 0.21, 0.21, 0.02, "#fb7185");
      // Wall switchboard
      this._box(1.92, 1.22, -2.55, 0.54, 0.42, 0.10, "#94a3b8", { gloss: 0.30 });
      this._box(1.92, 1.26, -2.49, 0.16, 0.13, 0.03, "#f59e0b", { emissive: "#fbbf24", emissivePower: 0.65 });

      // 8. GM Telemetry Terminal Unit (upper wall mounted)
      this._box(2.72, 2.86, -2.38, 0.82, 0.50, 0.44, "#1e293b", { gloss: 0.68 });
      const gmPulse = 0.55 + 0.45 * Math.sin(t * 2.8);
      this._sph(2.72, 2.86, -2.14, 0.24, 0.24, 0.10, "#ef4444", { emissive: "#ef4444", emissivePower: gmPulse * 1.4 });

      // 9. Wardrobe & Full-Length Mirror (right wall, warm linen tones)
      this._box(3.20, 1.32, -0.82, 0.72, 2.52, 1.62, "#d8cfc2", { gloss: 0.14 });
      this._box(2.83, 1.32, -0.82, 0.03, 2.42, 0.03, "#9c856d");
      this._sph(2.80, 1.28, -0.64, 0.08, 0.08, 0.08, "#eab308", { gloss: 0.82 });
      this._sph(2.80, 1.28, -1.00, 0.08, 0.08, 0.08, "#eab308", { gloss: 0.82 });
      // Standing oval mirror
      this._cyl(3.24, 1.00, 0.48, 0.12, 1.84, 0.68, "#b45309", { gloss: 0.45 });
      this._cyl(3.17, 1.00, 0.48, 0.04, 1.68, 0.56, "#bae6fd", { gloss: 0.94, alpha: 0.82 });

      // 10. Round Rug + Game & Tea Table (center-foreground)
      this._cyl(-0.12, -0.055, 0.62, 3.05, 0.04, 3.05, "#a5b4fc");
      this._cyl(-0.12, -0.048, 0.62, 2.42, 0.04, 2.42, "#fde68a");
      this._cyl(-0.12, 0.24, 0.62, 0.18, 0.52, 0.18, "#6f4e34");
      this._cyl(-0.12, 0.52, 0.62, 1.72, 0.09, 1.72, "#9a6c42", { gloss: 0.26 });
      this._box(0.02, 0.59, 0.64, 0.56, 0.04, 0.56, "#eab308"); // wooden Go board
      this._cyl(-0.48, 0.64, 0.44, 0.16, 0.15, 0.16, "#e2e8f0", { gloss: 0.6 }); // teacup
      if (this.deskCount > 0) this._cyl(0.36, 0.64, 0.36, 0.22, 0.14, 0.22, "#fb7185");
      // Floor cushions
      this._cyl(-1.26, 0.12, 0.96, 0.72, 0.22, 0.72, "#60a5fa");
      this._cyl(0.68, 0.12, 1.56, 0.72, 0.22, 0.72, "#a78bfa");

      // 11. Cozy Bed Nook with Headboard & Glowing Moon Bedside Lamp
      this._box(2.42, 0.16, 1.32, 2.08, 0.32, 1.68, "#6f4e34");
      this._box(3.38, 0.66, 1.32, 0.14, 0.88, 1.68, "#7f5b3d"); // headboard
      this._box(2.42, 0.38, 1.32, 1.92, 0.24, 1.54, "#e2e8f0"); // mattress
      this._box(2.26, 0.50, 1.32, 1.58, 0.14, 1.50, "#818cf8"); // duvet quilt
      this._box(3.04, 0.55, 0.92, 0.42, 0.18, 0.68, "#fef08a"); // pillow 1
      this._box(3.04, 0.55, 1.70, 0.42, 0.18, 0.68, "#fbcfe8"); // pillow 2
      // Nightstand & glowing moon lamp
      this._box(2.88, 0.28, 0.26, 0.58, 0.56, 0.54, "#7c5534");
      this._sph(2.88, 0.74, 0.26, 0.34, 0.34, 0.34, "#fef3c7", { emissive: "#fde047", emissivePower: pal.lamp * 0.95 });

      // 12. Placed keepsake orbs on windowsill/shelf
      this.placedDecor.slice(0, 4).forEach((d, idx) => {
        const loc = d.location === "shelf" ? [0.15 + idx*0.26, 2.02, -2.24] : (d.location === "bed_nook" ? [2.62, 0.64, 0.26] : [-3.56, 1.26, -0.78 + idx*0.42]);
        this._sph(loc[0], loc[1], loc[2], 0.18, 0.18, 0.18, idx % 2 === 0 ? "#38bdf8" : "#f472b6", { emissive: idx % 2 === 0 ? "#38bdf8" : "#f472b6", emissivePower: 0.42 });
      });

      // 13. Cute Articulated 3D Companion Avatar (facing camera, expressive eyes & blush!)
      this._drawCompanion(t, walking);

      // 14. Dynamic 3D Weather FX
      this._drawWeather3D(t);

      // 15. Project 3D anchors -> HTML overlay coordinates
      if (typeof this.onOverlayUpdate === "function") {
        const projectedHotspots = {};
        for (const hs of HOTSPOT_ANCHORS_3D) {
          const pr = M4.project(this._vp, hs.pos[0], hs.pos[1], hs.pos[2], cssW, cssH);
          if (pr) projectedHotspots[hs.id] = pr;
        }
        const bobY = this.isSleeping ? 0.78 : 1.56;
        const actorScreen = M4.project(this._vp, this.actorPos[0], bobY, this.actorPos[2], cssW, cssH);
        this.onOverlayUpdate({ hotspots: projectedHotspots, actor: actorScreen });
      }
    }

    _drawCompanion(t, walking) {
      const [ax, , az] = this.actorPos;
      const isPat = this.patTimer > 0;
      const hop = isPat ? Math.abs(Math.sin(t * 14.0)) * 0.24 : (walking ? Math.abs(Math.sin(t * 11.0)) * 0.08 : Math.sin(t * 2.4) * 0.025);
      const yBase = this.isSleeping ? 0.42 : hop;
      const ry = this.isSleeping ? -1.1 : this.actorFacing;
      const sxF = Math.sin(ry), cxF = Math.cos(ry);
      const tilt = this.isSleeping ? 1.15 : 0.0;

      // Ground contact shadow
      this._cyl(ax, -0.055, az, 0.58, 0.014, 0.58, "#1e293b", { alpha: 0.26 });
      // Flared cute dress skirt (cone) + white collar trim
      this._cone(ax, yBase + 0.34, az, 0.52, 0.50, 0.48, "#6366f1", { rx: tilt, ry });
      this._cyl(ax, yBase + 0.56, az, 0.28, 0.06, 0.26, "#f8fafc", { rx: tilt, ry });
      if (!this.isSleeping) {
        this._sph(ax - 0.11, yBase + 0.07, az + 0.04, 0.14, 0.12, 0.20, "#334155");
        this._sph(ax + 0.11, yBase + 0.07, az + 0.04, 0.14, 0.12, 0.20, "#334155");
      }
      // Head
      const hx = ax, hy = yBase + (this.isSleeping ? 0.56 : 0.84), hz = az;
      this._sph(hx, hy, hz, 0.56, 0.52, 0.52, "#fde6d8");
      // Eyes & soft blush cheeks oriented along actorFacing
      if (!this.isSleeping) {
        const fwX = sxF * 0.24, fwZ = cxF * 0.24;
        const rtX = cxF * 0.12, rtZ = -sxF * 0.12;
        this._sph(hx + fwX - rtX, hy - 0.02, hz + fwZ - rtZ, 0.075, 0.095, 0.06, "#1e1b4b");
        this._sph(hx + fwX + rtX, hy - 0.02, hz + fwZ + rtZ, 0.075, 0.095, 0.06, "#1e1b4b");
        this._sph(hx + fwX*0.95 - rtX*1.55, hy - 0.09, hz + fwZ*0.95 - rtZ*1.55, 0.09, 0.05, 0.04, "#fb7185", { alpha: 0.72 });
        this._sph(hx + fwX*0.95 + rtX*1.55, hy - 0.09, hz + fwZ*0.95 + rtZ*1.55, 0.09, 0.05, 0.04, "#fb7185", { alpha: 0.72 });
      }
      // Hair cap, side locks & cute rounded ears + ahoge
      this._sph(hx - sxF*0.04, hy + 0.09, hz - cxF*0.04, 0.62, 0.50, 0.58, "#4f46e5");
      this._sph(hx - cxF*0.26, hy - 0.06, hz + sxF*0.26, 0.18, 0.36, 0.20, "#6366f1");
      this._sph(hx + cxF*0.26, hy - 0.06, hz - sxF*0.26, 0.18, 0.36, 0.20, "#6366f1");
      this._sph(hx - cxF*0.18, hy + 0.34, hz + sxF*0.18, 0.14, 0.22, 0.12, "#4338ca");
      this._sph(hx + cxF*0.18, hy + 0.34, hz - sxF*0.18, 0.14, 0.22, 0.12, "#4338ca");
      this._sph(hx, hy + 0.40, hz, 0.08, 0.14, 0.08, "#818cf8");
      // Little waving arms
      const armWave = isPat ? 0.75 + Math.sin(t * 16.0) * 0.25 : 0.20;
      this._cyl(ax - cxF*0.28, yBase + 0.46 + (isPat ? 0.12 : 0), az + sxF*0.28, 0.10, 0.28, 0.10, "#fde6d8", { rz: armWave });
      this._cyl(ax + cxF*0.28, yBase + 0.46 + (isPat ? 0.12 : 0), az - sxF*0.28, 0.10, 0.28, 0.10, "#fde6d8", { rz: -armWave });
      if (isPat) {
        this._sph(hx, hy + 0.56 + Math.sin(t * 10.0) * 0.06, hz, 0.22, 0.22, 0.12, "#fb7185", { emissive: "#fb7185", emissivePower: 1.25 });
      }
    }

    _drawWeather3D(t) {
      if (this.weather === "rain" || this.weather === "thunder") {
        const cnt = this.weather === "thunder" ? 36 : 24;
        for (let i = 0; i < cnt; i++) {
          const rx = ((i * 2.17) % 8.4) - 4.2;
          const rz = ((i * 1.73) % 6.8) - 3.4;
          const ry = 4.2 - ((t * 5.2 + i * 0.71) % 4.5);
          this._box(rx, ry, rz, 0.025, 0.34, 0.025, "#bae6fd", { alpha: 0.65 });
        }
      } else if (this.weather === "snow") {
        for (let i = 0; i < 28; i++) {
          const sx = ((i * 2.31) % 8.6) - 4.3 + Math.sin(t * 1.1 + i) * 0.22;
          const sz = ((i * 1.59) % 6.8) - 3.4;
          const sy = 4.4 - ((t * 1.05 + i * 0.63) % 4.6);
          this._sph(sx, sy, sz, 0.10, 0.10, 0.10, "#ffffff", { alpha: 0.85, emissive: "#e0f2fe", emissivePower: 0.35 });
        }
      } else if (this.weather === "partly_cloudy") {
        for (let i = 0; i < 3; i++) {
          const cx = ((t * 0.42 + i * 3.8) % 11.0) - 5.5;
          const cz = -3.4 - i * 0.35;
          this._sph(cx, 3.85 + (i%2)*0.25, cz, 1.45, 0.52, 0.85, "#ffffff", { alpha: 0.55, emissive: "#f8fafc", emissivePower: 0.25 });
          this._sph(cx + 0.65, 3.75, cz, 0.95, 0.42, 0.72, "#ffffff", { alpha: 0.48 });
        }
      } else if (this.weather === "cloudy") {
        for (let i = 0; i < 4; i++) {
          const cx = ((t * 0.28 + i * 2.9) % 10.6) - 5.3;
          this._sph(cx, 3.75, -2.9 - (i%2)*0.6, 2.1, 0.62, 1.35, "#94a3b8", { alpha: 0.60 });
        }
      }
    }
  }

  window.InnerHabitat3D = InnerHabitat3D;
})();
