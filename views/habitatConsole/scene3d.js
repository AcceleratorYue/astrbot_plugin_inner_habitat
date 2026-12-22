/* InnerHabitat 3D WebGL Sandbox / Diorama Engine v3.2 (zero external dependencies)
 * Complete cutaway loft interior + surrounding seasonal coastal streetscape + procedural WebGL sky dome:
 * - Sky dome shader renders 4-TOD gradient, smooth horizon haze, weather overcast veil, twinkling
 *   starfield, glowing 3D-directional Sun (soft corona + rays), and seamless crescent Moon (with
 *   crater shading & zero cutout-sphere artifact!)
 * - Soft-edged volumetric 3D clouds via Fresnel-feathered puff shader (`uSoftMode = 1`), giving
 *   fluffy painterly cumulus / overcast stratocumulus / brooding cumulonimbus scaled across ALL 6
 *   weather states: clear(1/8%) < partly_cloudy(4/35%) < cloudy(8/74%) < snow(9/82%) < rain(10/90%) < thunder(13/98%)
 * - Soft radial glow halos (`uSoftMode = 2`) for streetlamps, lighthouse lantern & storm flashes
 * - Coastal streetscape: sidewalks, asphalt road w/ markings & crosswalk, glowing streetlamps,
 *   3 gable-roofed neighboring cottages/shops w/ awnings, lit windows & chimney smoke, park bench,
 *   mailbox, picket fence, window flowerbox, wide coastal bay sea w/ glints & sailboat, lighthouse
 * - Unmistakable 4 seasons (spring sakura/petals, summer emerald/flowers/boat, autumn maples/pumpkins,
 *   winter pines/snow-capped roofs/cornice/sills/hills/snowbanks)
 * - Strictly outdoor-only weather particles (never enter indoor room OR slice across foreground furniture)
 * - Continuous connected 3D forked lightning bolts in thunderstorm mode
 */
(() => {
  const DEFAULT_CORNER_3D = {
    windowsill: [-2.42, 0.0, -0.35],
    tea_corner: [-0.95, 0.0, -1.28],
    desk: [-1.18, 0.0, 1.38],
    shelf: [0.55, 0.0, -1.05],
    bed_nook: [0.98, 0.0, 1.62],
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
  const ROOM_EXCLUSION_XZ = { minX: -4.45, maxX: 4.55, minZ: -3.45, maxZ: 4.20 };
  const isBlockedZone = (x, z) =>
    x > ROOM_EXCLUSION_XZ.minX && x < ROOM_EXCLUSION_XZ.maxX &&
    z > ROOM_EXCLUSION_XZ.minZ && z < ROOM_EXCLUSION_XZ.maxZ;
  const hash01 = (s) => { const v = Math.sin(s * 127.1 + 311.7) * 43758.5453123; return v - Math.floor(v); };
  const norm3 = (v) => { const l = Math.hypot(v[0], v[1], v[2]) || 1; return [v[0]/l, v[1]/l, v[2]/l]; };
  const cross3 = (a, b) => [a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0]];
  const hexRgb = (h) => {
    const s = String(h || "#fff").replace("#", "");
    const n = parseInt(s.length === 3 ? s.split("").map((c) => c + c).join("") : s, 16) || 0;
    return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
  };
  const mixRgb = (a, b, t) => [a[0]+(b[0]-a[0])*t, a[1]+(b[1]-a[1])*t, a[2]+(b[2]-a[2])*t];

  const M4 = {
    create: () => new Float32Array([1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1]),
    perspective(o, fovy, asp, n, f) {
      const k = 1 / Math.tan(fovy / 2), nf = 1 / (n - f);
      o.fill(0); o[0] = k/asp; o[5] = k; o[10] = (f+n)*nf; o[11] = -1; o[14] = 2*f*n*nf; return o;
    },
    lookAt(o, e, c, u) {
      const z = norm3([e[0]-c[0], e[1]-c[1], e[2]-c[2]]);
      const x = norm3(cross3(u, z)), y = cross3(z, x);
      o[0]=x[0]; o[1]=y[0]; o[2]=z[0]; o[3]=0;
      o[4]=x[1]; o[5]=y[1]; o[6]=z[1]; o[7]=0;
      o[8]=x[2]; o[9]=y[2]; o[10]=z[2]; o[11]=0;
      o[12]=-(x[0]*e[0]+x[1]*e[1]+x[2]*e[2]);
      o[13]=-(y[0]*e[0]+y[1]*e[1]+y[2]*e[2]);
      o[14]=-(z[0]*e[0]+z[1]*e[1]+z[2]*e[2]);
      o[15]=1; return o;
    },
    multiply(o, a, b) {
      for (let i = 0; i < 4; i++) {
        const b0=b[i*4], b1=b[i*4+1], b2=b[i*4+2], b3=b[i*4+3];
        o[i*4]   = b0*a[0] + b1*a[4] + b2*a[8]  + b3*a[12];
        o[i*4+1] = b0*a[1] + b1*a[5] + b2*a[9]  + b3*a[13];
        o[i*4+2] = b0*a[2] + b1*a[6] + b2*a[10] + b3*a[14];
        o[i*4+3] = b0*a[3] + b1*a[7] + b2*a[11] + b3*a[15];
      }
      return o;
    },
    trs(o, tx, ty, tz, rx, ry, rz, sx, sy, sz) {
      const cx=Math.cos(rx), sxr=Math.sin(rx), cy=Math.cos(ry), syr=Math.sin(ry), cz=Math.cos(rz), szr=Math.sin(rz);
      o[0]=(cy*cz+syr*sxr*szr)*sx; o[1]=(cx*szr)*sx;  o[2]=(-syr*cz+cy*sxr*szr)*sx; o[3]=0;
      o[4]=(cz*syr*sxr-cy*szr)*sy; o[5]=(cx*cz)*sy;   o[6]=(syr*szr+cy*sxr*cz)*sy;  o[7]=0;
      o[8]=(syr*cx)*sz;            o[9]=(-sxr)*sz;    o[10]=(cy*cx)*sz;             o[11]=0;
      o[12]=tx; o[13]=ty; o[14]=tz; o[15]=1; return o;
    },
    project(vp, x, y, z, w, h) {
      const cw = vp[3]*x + vp[7]*y + vp[11]*z + vp[15];
      if (cw <= 0.05) return null;
      return {
        x: ((vp[0]*x + vp[4]*y + vp[8]*z + vp[12]) / cw * 0.5 + 0.5) * w,
        y: (1 - ((vp[1]*x + vp[5]*y + vp[9]*z + vp[13]) / cw * 0.5 + 0.5)) * h,
        w: cw,
      };
    },
  };

  function makeBoxGeom() {
    const p = [], n = [], idx = [0,1,2,0,2,3];
    const faces = [
      [[0,0,1],  [[-.5,-.5,.5],[.5,-.5,.5],[.5,.5,.5],[-.5,.5,.5]]],
      [[0,0,-1], [[.5,-.5,-.5],[-.5,-.5,-.5],[-.5,.5,-.5],[.5,.5,-.5]]],
      [[1,0,0],  [[.5,-.5,.5],[.5,-.5,-.5],[.5,.5,-.5],[.5,.5,.5]]],
      [[-1,0,0], [[-.5,-.5,-.5],[-.5,-.5,.5],[-.5,.5,.5],[-.5,.5,-.5]]],
      [[0,1,0],  [[-.5,.5,.5],[.5,.5,.5],[.5,.5,-.5],[-.5,.5,-.5]]],
      [[0,-1,0], [[-.5,-.5,-.5],[.5,-.5,-.5],[.5,-.5,.5],[-.5,-.5,.5]]],
    ];
    for (const [nm, v] of faces) for (const i of idx) { p.push(...v[i]); n.push(...nm); }
    return { pos: new Float32Array(p), norm: new Float32Array(n), count: p.length/3 };
  }
  function makeCylGeom(segs = 18) {
    const p = [], n = [];
    for (let i = 0; i < segs; i++) {
      const a0 = i/segs*Math.PI*2, a1 = (i+1)/segs*Math.PI*2;
      const c0=Math.cos(a0), s0=Math.sin(a0), c1=Math.cos(a1), s1=Math.sin(a1);
      p.push(c0*.5,-.5,s0*.5, c1*.5,-.5,s1*.5, c1*.5,.5,s1*.5, c0*.5,-.5,s0*.5, c1*.5,.5,s1*.5, c0*.5,.5,s0*.5);
      n.push(c0,0,s0, c1,0,s1, c1,0,s1, c0,0,s0, c1,0,s1, c0,0,s0);
      p.push(0,.5,0, c1*.5,.5,s1*.5, c0*.5,.5,s0*.5); n.push(0,1,0, 0,1,0, 0,1,0);
      p.push(0,-.5,0, c0*.5,-.5,s0*.5, c1*.5,-.5,s1*.5); n.push(0,-1,0, 0,-1,0, 0,-1,0);
    }
    return { pos: new Float32Array(p), norm: new Float32Array(n), count: p.length/3 };
  }
  function makeConeGeom(segs = 16, topRatio = 0.24) {
    const p = [], n = [], r = 0.5*topRatio, ny = 0.5-r;
    for (let i = 0; i < segs; i++) {
      const a0 = i/segs*Math.PI*2, a1 = (i+1)/segs*Math.PI*2;
      const c0=Math.cos(a0), s0=Math.sin(a0), c1=Math.cos(a1), s1=Math.sin(a1);
      p.push(c0*.5,-.5,s0*.5, c1*.5,-.5,s1*.5, c1*r,.5,s1*r, c0*.5,-.5,s0*.5, c1*r,.5,s1*r, c0*r,.5,s0*r);
      n.push(c0,ny,s0, c1,ny,s1, c1,ny,s1, c0,ny,s0, c1,ny,s1, c0,ny,s0);
      p.push(0,.5,0, c1*r,.5,s1*r, c0*r,.5,s0*r); n.push(0,1,0, 0,1,0, 0,1,0);
      p.push(0,-.5,0, c0*.5,-.5,s0*.5, c1*.5,-.5,s1*.5); n.push(0,-1,0, 0,-1,0, 0,-1,0);
    }
    return { pos: new Float32Array(p), norm: new Float32Array(n), count: p.length/3 };
  }
  function makePrismRoofGeom() {
    const p = [], n = [];
    const tri = (a,b,c,nm) => { p.push(...a,...b,...c); n.push(...nm,...nm,...nm); };
    tri([-.5,-.5,.5],[.5,-.5,.5],[0,.5,.5],[0,0,1]);
    tri([.5,-.5,-.5],[-.5,-.5,-.5],[0,.5,-.5],[0,0,-1]);
    tri([.5,-.5,.5],[.5,-.5,-.5],[0,.5,-.5],[.8944,.4472,0]);
    tri([.5,-.5,.5],[0,.5,-.5],[0,.5,.5],[.8944,.4472,0]);
    tri([-.5,-.5,-.5],[-.5,-.5,.5],[0,.5,.5],[-.8944,.4472,0]);
    tri([-.5,-.5,-.5],[0,.5,.5],[0,.5,-.5],[-.8944,.4472,0]);
    tri([-.5,-.5,-.5],[.5,-.5,-.5],[.5,-.5,.5],[0,-1,0]);
    tri([-.5,-.5,-.5],[.5,-.5,.5],[-.5,-.5,.5],[0,-1,0]);
    return { pos: new Float32Array(p), norm: new Float32Array(n), count: p.length/3 };
  }
  function makeSphereGeom(lat = 10, lon = 14) {
    const p = [], n = [];
    const pt = (th, ph) => [Math.sin(th)*Math.cos(ph), Math.cos(th), Math.sin(th)*Math.sin(ph)];
    for (let i = 0; i < lat; i++) {
      const t0 = i/lat*Math.PI, t1 = (i+1)/lat*Math.PI;
      for (let j = 0; j < lon; j++) {
        const f0 = j/lon*Math.PI*2, f1 = (j+1)/lon*Math.PI*2;
        for (const v of [pt(t0,f0),pt(t1,f0),pt(t1,f1),pt(t0,f0),pt(t1,f1),pt(t0,f1)]) {
          p.push(v[0]*.5,v[1]*.5,v[2]*.5); n.push(v[0],v[1],v[2]);
        }
      }
    }
    return { pos: new Float32Array(p), norm: new Float32Array(n), count: p.length/3 };
  }

  // Analytical WebGL Sky Dome Shader: renders sky gradient, haze, stars, Sun w/ corona+rays, & seamless Crescent Moon!
  const SKY_VS = `attribute vec2 aQuad; varying vec2 vUV; void main(){ vUV=aQuad; gl_Position=vec4(aQuad,0.9999,1.0); }`;
  const SKY_FS = `precision mediump float;
varying vec2 vUV;
uniform vec3 uCamRight,uCamUp,uCamFwd,uSkyTop,uSkyMid,uSkyBot,uGlowDir,uGlowCol;
uniform float uTanHalfFov,uAspect,uGlowPower,uOvercast,uFlash,uTime,uStarVis,uIsNight;
float hash(vec2 p){ return fract(sin(dot(p,vec2(127.1,311.7)))*43758.5453); }
void main(){
  vec3 d = normalize(uCamFwd + uCamRight*(vUV.x*uAspect*uTanHalfFov) + uCamUp*(vUV.y*uTanHalfFov));
  vec3 col = mix(uSkyBot, uSkyMid, smoothstep(-0.28,0.06,d.y));
  col = mix(col, uSkyTop, smoothstep(-0.04,0.44,d.y));
  vec3 sd = normalize(uGlowDir);
  float ds = max(0.0, dot(d, sd));
  col += uGlowCol * pow(ds, 10.0) * 0.36 * uGlowPower;
  col = mix(col, uSkyBot*1.04, exp(-abs(d.y+0.02)*13.0)*(0.26+uOvercast*0.28));
  col = mix(col, mix(uSkyMid,uSkyTop,0.45)*0.90, uOvercast*smoothstep(-0.02,0.30,d.y)*0.30);

  // Twinkling starfield across upper night sky
  if(uStarVis > 0.02 && d.y > -0.02){
    vec2 suv = vec2(atan(d.z,d.x)*22.0, d.y*40.0);
    vec2 f = fract(suv)-0.5; float r = hash(floor(suv));
    if(r > 0.922){
      float tw = 0.42+0.58*sin(uTime*2.3+r*95.0);
      col += vec3(0.98,0.96,0.90)*smoothstep(0.16,0.02,length(f))*tw*uStarVis*smoothstep(0.0,0.12,d.y)*1.25;
    }
  }

  // Analytical tangent coordinates around celestial body (zero seams, zero floating dark sphere!)
  vec3 rightC = normalize(cross(vec3(0.0,1.0,0.0), sd));
  vec3 upC = cross(sd, rightC);
  float angX = dot(d - sd, rightC);
  float angY = dot(d - sd, upC);
  float rC = length(vec2(angX, angY));
  if(dot(d, sd) > 0.85 && uGlowPower > 0.04){
    if(uIsNight < 0.5){
      // Glowing Sun disc + soft multi-layer corona + delicate rotating sunbeams
      float core = smoothstep(0.056, 0.036, rC);
      float corona = exp(-rC * 14.0) * 0.65;
      float theta = atan(angY, angX) + uTime * 0.14;
      float rays = pow(max(0.0, cos(theta * 8.0)), 6.0) * smoothstep(0.24, 0.045, rC) * 0.30;
      col += uGlowCol * (corona + rays) * uGlowPower;
      col = mix(col, vec3(1.0, 0.98, 0.88), core * min(1.0, uGlowPower + 0.15));
    } else {
      // Seamless Crescent Moon with soft lunar maria + cool silver halo (perfectly blended into sky!)
      float moonR = 0.048;
      float outer = smoothstep(moonR, moonR - 0.004, rC);
      float bite = smoothstep(moonR * 0.92, moonR * 0.80, length(vec2(angX - 0.022, angY - 0.006)));
      float cres = outer * (1.0 - bite);
      float halo = exp(-rC * 16.0) * 0.42;
      float maria = 0.86 + 0.14 * sin(angX * 140.0 + sin(angY * 110.0) * 1.5);
      col += vec3(0.58, 0.76, 1.0) * halo * uGlowPower;
      col = mix(col, vec3(0.96, 0.97, 1.0) * maria, cres * min(1.0, uGlowPower + 0.22));
      // Subtle earthshine glow inside shadow side
      col += vec3(0.18, 0.26, 0.42) * outer * bite * 0.32 * uGlowPower;
    }
  }

  col += vec3(0.76,0.87,1.0)*uFlash*0.42*smoothstep(-0.05,0.35,d.y);
  gl_FragColor = vec4(clamp(col,0.0,1.0),1.0);
}`;

  const VS_SRC = `attribute vec3 aPos,aNorm; uniform mat4 uVP,uModel; varying vec3 vNorm,vWorld;
void main(){ vec4 wp=uModel*vec4(aPos,1.0); vWorld=wp.xyz; vNorm=normalize(mat3(uModel[0].xyz,uModel[1].xyz,uModel[2].xyz)*aNorm); gl_Position=uVP*wp; }`;
  // uSoftMode: 0=solid PBR-lite, 1=soft painterly cloud puff (vertical gradient + Fresnel feather), 2=soft radial halo
  const FS_SRC = `precision mediump float;
uniform vec3 uColor,uBotColor,uEmissive,uSunDir,uSunCol,uAmbCol,uLampPos,uLampCol,uLampPos2,uLampCol2,uStreetLampPos,uStreetLampCol,uFogCol,uCamPos;
uniform float uAlpha,uLampPower,uLampPower2,uStreetLampPower,uFogDensity,uGloss,uUnlit,uSoftMode;
varying vec3 vNorm,vWorld;
void main(){
  vec3 N=normalize(vNorm), V=normalize(uCamPos-vWorld);
  float facing = max(0.0, dot(N, V));
  if(uSoftMode > 1.5){
    // Soft radial volumetric halo (streetlamps, light beams)
    float a = pow(facing, 2.3) * uAlpha;
    gl_FragColor = vec4(clamp(uColor + uEmissive, 0.0, 1.0), a);
    return;
  }
  if(uSoftMode > 0.5){
    // Soft sculpted cloud puff: seamless top-to-belly vertical shading + feathered edges!
    float vGrad = smoothstep(-0.65, 0.72, N.y);
    vec3 cLit = mix(uBotColor, uColor, vGrad);
    float sWrap = max(0.0, dot(N, normalize(uSunDir)) * 0.4 + 0.6);
    cLit = cLit * (0.78 + 0.28 * sWrap) + uEmissive;
    float edgeSoft = pow(facing, 0.78);
    gl_FragColor = vec4(clamp(cLit, 0.0, 1.0), uAlpha * edgeSoft);
    return;
  }
  vec3 lit;
  if(uUnlit > 0.5){ lit = uColor + uEmissive; }
  else {
    vec3 L=normalize(uSunDir);
    float ndl=max(0.0,dot(N,L)), wrap=max(0.0,dot(N,L)*0.65+0.35);
    lit = uColor*(mix(uAmbCol*0.54,uAmbCol*1.08,N.y*0.5+0.5) + uSunCol*wrap*0.64);
    lit += uSunCol*pow(1.0-facing,3.0)*0.08;
    if(uGloss>0.01) lit += uSunCol*pow(max(0.0,dot(N,normalize(L+V))),28.0)*uGloss*0.36*ndl;
    vec3 d1=uLampPos-vWorld; lit += uColor*uLampCol*(uLampPower/(1.0+0.25*dot(d1,d1)))*(max(0.0,dot(N,normalize(d1)))*0.8+0.2);
    vec3 d2=uLampPos2-vWorld; lit += uColor*uLampCol2*(uLampPower2/(1.0+0.22*dot(d2,d2)))*(max(0.0,dot(N,normalize(d2)))*0.8+0.2);
    vec3 d3=uStreetLampPos-vWorld; lit += uColor*uStreetLampCol*(uStreetLampPower/(1.0+0.14*dot(d3,d3)))*(max(0.0,dot(N,normalize(d3)))*0.72+0.28);
    float inR=step(-3.9,vWorld.x)*step(vWorld.x,3.9)*step(-2.9,vWorld.z)*step(vWorld.z,3.0);
    lit *= mix(1.0,clamp((vWorld.y+0.3)*0.52+0.68,0.70,1.0),inR)*(1.0-inR*(0.12*smoothstep(-1.9,-2.6,vWorld.z)+0.09*smoothstep(-2.9,-3.6,vWorld.x)));
    lit += uEmissive;
    lit = mix(lit, uFogCol, clamp((length(uCamPos-vWorld)-28.0)*uFogDensity, 0.0, 0.62));
    lit = lit/(vec3(1.0)+lit*0.18)*1.04;
  }
  gl_FragColor = vec4(clamp(lit,0.0,1.0), uAlpha);
}`;

  function compileShader(gl, type, src) {
    const sh = gl.createShader(type); gl.shaderSource(sh, src); gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) { console.warn("IH3D shader:", gl.getShaderInfoLog(sh)); gl.deleteShader(sh); return null; }
    return sh;
  }
  function linkProgram(gl, vsSrc, fsSrc) {
    const vs = compileShader(gl, gl.VERTEX_SHADER, vsSrc), fs = compileShader(gl, gl.FRAGMENT_SHADER, fsSrc);
    if (!vs || !fs) return null;
    const p = gl.createProgram(); gl.attachShader(p, vs); gl.attachShader(p, fs); gl.linkProgram(p);
    return gl.getProgramParameter(p, gl.LINK_STATUS) ? p : null;
  }

  function createLightingPalette(tod, season, weather) {
    const base = {
      dawn:  { sunDir: [-.68,.28,-.68], sunCol: [1,.72,.54], ambCol: [.58,.50,.58], lamp: .48, lamp2: .58, streetLamp: .85, ocean: "#4b749e", skyTop: "#3a5b9c", skyMid: "#d99ec2", skyBot: "#fde1bd", glowCol: "#ffba86" },
      day:   { sunDir: [.26,.48,-.84],  sunCol: [.96,.90,.80], ambCol: [.60,.66,.74], lamp: .10, lamp2: .22, streetLamp: 0,   ocean: "#1d8fe0", skyTop: "#1967cc", skyMid: "#62b7f4", skyBot: "#def0fe", glowCol: "#fff4b8" },
      dusk:  { sunDir: [-.58,.24,-.78], sunCol: [1,.54,.32], ambCol: [.46,.34,.48], lamp: .80, lamp2: .86, streetLamp: 1.05, ocean: "#3c3b75", skyTop: "#201e4d", skyMid: "#8d3f68", skyBot: "#f6a25d", glowCol: "#ff9b54" },
      night: { sunDir: [.38,.42,-.82],  sunCol: [.48,.62,.92], ambCol: [.24,.29,.44], lamp: 1.12, lamp2: .92, streetLamp: 1.40, ocean: "#0c1f3c", skyTop: "#050b1d", skyMid: "#0e1d44", skyBot: "#1f325e", glowCol: "#9ec5fe" },
    }[tod] || { sunDir: [.26,.48,-.84], sunCol: [.96,.90,.80], ambCol: [.60,.66,.74], lamp: .12, lamp2: .24, streetLamp: 0, ocean: "#1d8fe0", skyTop: "#1967cc", skyMid: "#62b7f4", skyBot: "#def0fe", glowCol: "#fff4b8" };

    const cc = {
      clear:         { count: 1,  coveragePct: 8,  sunMul: 1.00, ambMul: 1.00, overcast: 0.00, fogD: .005, top: "#ffffff", bot: "#dcebf8", alpha: .66, scale: .68 },
      partly_cloudy: { count: 4,  coveragePct: 35, sunMul: 0.86, ambMul: 0.96, overcast: 0.22, fogD: .008, top: "#ffffff", bot: "#c9d9ec", alpha: .92, scale: .92 },
      cloudy:        { count: 8,  coveragePct: 74, sunMul: 0.48, ambMul: 0.82, overcast: 0.72, fogD: .015, top: "#cbd5e1", bot: "#64748b", alpha: .88, scale: 1.18 },
      snow:          { count: 9,  coveragePct: 82, sunMul: 0.68, ambMul: 0.94, overcast: 0.76, fogD: .018, top: "#e5edf6", bot: "#8da2bc", alpha: .86, scale: 1.20 },
      rain:          { count: 10, coveragePct: 90, sunMul: 0.34, ambMul: 0.70, overcast: 0.86, fogD: .022, top: "#6f8096", bot: "#334155", alpha: .88, scale: 1.26 },
      thunder:       { count: 13, coveragePct: 98, sunMul: 0.20, ambMul: 0.52, overcast: 0.98, fogD: .028, top: "#425066", bot: "#111827", alpha: .90, scale: 1.36 },
    }[weather] || { count: 1, coveragePct: 8, sunMul: 1, ambMul: 1, overcast: 0, fogD: .005, top: "#fff", bot: "#dcebf8", alpha: .66, scale: .68 };

    const cloudTop = tod === "dusk" ? ((weather === "partly_cloudy" || weather === "clear") ? "#ffd8b4" : "#9c707e")
      : (tod === "dawn" && (weather === "partly_cloudy" || weather === "clear") ? "#ffe5d9"
      : (tod === "night" ? ((weather === "clear" || weather === "partly_cloudy") ? "#586e96" : "#283754") : cc.top));
    const cloudBot = tod === "night" ? "#111a2e" : (tod === "dusk" && weather !== "thunder" ? "#4e3c5c" : cc.bot);
    const oTint = hexRgb(tod === "night" ? "#0d1526" : (weather === "thunder" ? "#1e293b" : (weather === "rain" ? "#3b4a62" : (weather === "snow" ? "#b8c8dc" : "#7e90a6"))));

    const sp = {
      spring: { grass: "#67cf70", hill1: "#6cb079", hill2: "#55946d", canopyA: "#f472b6", canopyB: "#fbcfe8", canopyC: "#f9a8d4", accent: "#fb7185", flower: true, fallen: "#fbcfe8", roofCap: "" },
      summer: { grass: "#2fa44a", hill1: "#2f8a4b", hill2: "#226c42", canopyA: "#16a34a", canopyB: "#22c55e", canopyC: "#15803d", accent: "#facc15", flower: true, fallen: "", roofCap: "" },
      autumn: { grass: "#b89635", hill1: "#b46d34", hill2: "#8a482b", canopyA: "#ea580c", canopyB: "#f59e0b", canopyC: "#dc2626", accent: "#fb923c", flower: false, fallen: "#d97706", roofCap: "" },
      winter: { grass: "#e2ebf5", hill1: "#c7d9ec", hill2: "#9dbbd8", canopyA: "#265c49", canopyB: "#1f4d3d", canopyC: "#e8f1fa", accent: "#f8fafc", flower: false, fallen: "#f1f5f9", roofCap: "#f4f8fd" },
    }[season] || { grass: "#67cf70", hill1: "#6cb079", hill2: "#55946d", canopyA: "#16a34a", canopyB: "#22c55e", canopyC: "#15803d", accent: "#facc15", flower: false, fallen: "", roofCap: "" };

    const skyTop = mixRgb(hexRgb(base.skyTop), oTint, cc.overcast * 0.78);
    const skyMid = mixRgb(hexRgb(base.skyMid), oTint, cc.overcast * 0.72);
    const skyBot = mixRgb(hexRgb(base.skyBot), oTint, cc.overcast * 0.56);
    const isNight = tod === "night";
    const celestVis = weather === "clear" ? 1.0 : (weather === "partly_cloudy" ? 0.90 : (weather === "cloudy" || weather === "snow" ? 0.34 : 0.14));

    return {
      sunDir: norm3(base.sunDir), sunCol: base.sunCol.map((v) => v*cc.sunMul), ambCol: base.ambCol.map((v) => v*cc.ambMul),
      lamp: base.lamp, lamp2: base.lamp2, streetLamp: base.streetLamp, ocean: base.ocean,
      skyTop, skyMid, skyBot, glowCol: hexRgb(base.glowCol), fogCol: skyBot, fogDensity: cc.fogD,
      cloud: { ...cc, top: cloudTop, bot: cloudBot }, season: sp, isNight, celestVis,
      starVis: isNight ? (weather === "clear" ? 1.0 : (weather === "partly_cloudy" ? 0.65 : 0.04)) : 0.0,
    };
  }

  const CLOUD_LAYOUT = [
    { x: -12.5, y: 5.5, z: -17.5, spd: 0.22, sz: 0.90, puffs: 7 }, // 0: clear
    { x: 0.8,   y: 5.3, z: -16.8, spd: 0.28, sz: 1.08, puffs: 8 }, // 1..3: partly_cloudy
    { x: 10.6,  y: 4.9, z: -16.0, spd: 0.25, sz: 0.98, puffs: 7 },
    { x: -6.2,  y: 5.9, z: -18.2, spd: 0.30, sz: 1.05, puffs: 8 },
    { x: -10.4, y: 5.0, z: -14.8, spd: 0.32, sz: 1.24, puffs: 9 }, // 4..7: cloudy
    { x: -1.6,  y: 5.5, z: -14.2, spd: 0.27, sz: 1.28, puffs: 9 },
    { x: 7.4,   y: 4.9, z: -14.2, spd: 0.30, sz: 1.24, puffs: 9 },
    { x: 14.8,  y: 5.3, z: -15.6, spd: 0.24, sz: 1.18, puffs: 8 },
    { x: -14.2, y: 4.8, z: -13.4, spd: 0.20, sz: 1.28, puffs: 9 }, // 8: snow
    { x: 3.6,   y: 4.7, z: -13.0, spd: 0.36, sz: 1.34, puffs: 10 }, // 9: rain
    { x: -6.4,  y: 4.6, z: -12.6, spd: 0.42, sz: 1.40, puffs: 10 }, // 10..12: thunder
    { x: 11.4,  y: 4.7, z: -13.2, spd: 0.38, sz: 1.38, puffs: 10 },
    { x: -0.5,  y: 6.1, z: -17.8, spd: 0.34, sz: 1.48, puffs: 10 },
  ];

  // Strictly outdoor lanes behind/beside the room (ZERO drops crossing foreground room silhouette!)
  function buildOutdoorDrops(count, seedBase) {
    const arr = [];
    for (let i = 0; i < count; i++) {
      let rx, rz; const lane = i % 3;
      if (lane === 0) { rx = -5.4 - hash01(seedBase+i*3.17)*7.5; rz = -10.5 + hash01(seedBase+i*7.41)*10.5; } // left street outside window (kept z<0)
      else if (lane === 1) { rx = -11.5 + hash01(seedBase+i*5.23)*24.0; rz = -4.2 - hash01(seedBase+i*9.13)*9.5; } // back street behind wall
      else { rx = 5.4 + hash01(seedBase+i*4.71)*6.5; rz = -10.5 + hash01(seedBase+i*6.19)*9.5; } // right garden behind room plane
      if (isBlockedZone(rx, rz)) rx = -6.8 - hash01(seedBase+i*11.7)*5.2;
      arr.push({ x: rx, z: rz, phase: hash01(seedBase+i*13.3), size: .8+hash01(seedBase+i*5.9)*.65, speed: .85+hash01(seedBase+i*9.7)*.45 });
    }
    return arr;
  }

  class InnerHabitat3D {
    constructor(canvas, opts = {}) {
      this.canvas = canvas; this.onOverlayUpdate = opts.onOverlayUpdate || null;
      this.gl = null; this.prog = null; this.skyProg = null; this.ready = false;
      this.yaw = -0.44; this.targetYaw = -0.44;
      this.pitch = 0.21; this.targetPitch = 0.21;
      this.dist = 22.8; this.targetDist = 22.8;
      this.panRight = 0.0; this.targetPanRight = 0.0;
      this.panY = 0.0; this.targetPanY = 0.0;

      this.tod = "day"; this.season = "winter"; this.weather = "partly_cloudy";
      this.windowState = "closed"; this.hvacMode = "auto";
      this.isSleeping = false; this.comfortBand = "comfortable";
      this.patTimer = 0.0; this.lightningFlash = 0.0;
      this.placedDecor = []; this.deskCount = 0;

      this.actorCorner = "";
      this.actorPos = [...DEFAULT_CORNER_3D.bed_nook];
      this.actorTarget = [...DEFAULT_CORNER_3D.bed_nook];
      this.actorFacing = 0.25; this._actorInitialized = false;

      this._rainPool = buildOutdoorDrops(108, 17);
      this._snowPool = buildOutdoorDrops(92, 131);
      this._petalPool = buildOutdoorDrops(36, 311);
      this._lastRenderedDrops = 0; this._lastIndoorLeaks = 0;
      this._vp = M4.create(); this._proj = M4.create(); this._view = M4.create(); this._model = M4.create();
      this._lastTs = performance.now();
      this._initGL();
    }

    _initGL() {
      const gl = this.canvas.getContext("webgl2", { antialias: true, alpha: false }) ||
                 this.canvas.getContext("webgl", { antialias: true, alpha: false }) ||
                 this.canvas.getContext("experimental-webgl", { antialias: true, alpha: false });
      if (!gl) return;
      this.gl = gl;
      this.skyProg = linkProgram(gl, SKY_VS, SKY_FS);
      this.prog = linkProgram(gl, VS_SRC, FS_SRC);
      if (!this.prog || !this.skyProg) return;
      this.skyLocs = { aQuad: gl.getAttribLocation(this.skyProg, "aQuad") };
      for (const k of ["uCamRight","uCamUp","uCamFwd","uTanHalfFov","uAspect","uSkyTop","uSkyMid","uSkyBot","uGlowDir","uGlowCol","uGlowPower","uOvercast","uFlash","uTime","uStarVis","uIsNight"]) {
        this.skyLocs[k] = gl.getUniformLocation(this.skyProg, k);
      }
      this.quadBuf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, this.quadBuf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1,-1,1,-1,-1,1,-1,1,1,-1,1,1]), gl.STATIC_DRAW);

      this.locs = {};
      for (const k of ["aPos","aNorm"]) this.locs[k] = gl.getAttribLocation(this.prog, k);
      for (const k of ["uVP","uModel","uColor","uBotColor","uEmissive","uAlpha","uSunDir","uSunCol","uAmbCol","uLampPos","uLampCol","uLampPower","uLampPos2","uLampCol2","uLampPower2","uStreetLampPos","uStreetLampCol","uStreetLampPower","uFogCol","uFogDensity","uCamPos","uGloss","uUnlit","uSoftMode"]) {
        this.locs[k] = gl.getUniformLocation(this.prog, k);
      }
      const mk = (g) => {
        const pb = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, pb); gl.bufferData(gl.ARRAY_BUFFER, g.pos, gl.STATIC_DRAW);
        const nb = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, nb); gl.bufferData(gl.ARRAY_BUFFER, g.norm, gl.STATIC_DRAW);
        return { pb, nb, count: g.count };
      };
      this.meshes = { box: mk(makeBoxGeom()), cyl: mk(makeCylGeom(18)), cone: mk(makeConeGeom(16,.24)), pine: mk(makeConeGeom(14,.03)), roof: mk(makePrismRoofGeom()), sph: mk(makeSphereGeom(10,14)) };
      gl.enable(gl.DEPTH_TEST); gl.depthFunc(gl.LEQUAL);
      gl.enable(gl.BLEND); gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
      this.ready = true; this.resize();
      requestAnimationFrame((t) => this._frame(t));
    }

    resize() {
      if (!this.gl) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = Math.max(1, Math.floor((this.canvas.clientWidth || window.innerWidth) * dpr));
      const h = Math.max(1, Math.floor((this.canvas.clientHeight || window.innerHeight) * dpr));
      if (this.canvas.width !== w || this.canvas.height !== h) { this.canvas.width = w; this.canvas.height = h; }
      this.gl.viewport(0, 0, w, h);
    }

    syncState(s) {
      if (!s) return;
      for (const k of ["tod","season","weather","windowState","hvacMode","comfortBand"]) if (s[k]) this[k] = s[k];
      if (typeof s.isSleeping === "boolean") this.isSleeping = s.isSleeping;
      if (s.corner && DEFAULT_CORNER_3D[s.corner]) {
        this.actorCorner = s.corner; this.actorTarget = [...DEFAULT_CORNER_3D[s.corner]];
        if (!this._actorInitialized) { this.actorPos = [...DEFAULT_CORNER_3D[s.corner]]; this._actorInitialized = true; }
      }
      if (Array.isArray(s.placedDecor)) this.placedDecor = s.placedDecor;
      if (typeof s.deskCount === "number") this.deskCount = s.deskCount;
    }

    triggerPat() { this.patTimer = 2.6; }
    triggerLightning() { this.lightningFlash = 1.0; }
    orbitBy(dy, dp) { this.targetYaw += dy; this.targetPitch = Math.max(0.12, Math.min(1.06, this.targetPitch + dp)); }
    zoomBy(f) { this.targetDist = Math.max(8.5, Math.min(32.0, this.targetDist / f)); }
    shiftForDrawer(open) { this.targetPanRight = open ? 2.8 : 0.0; }
    resetCamera() { this.targetYaw = -0.44; this.targetPitch = 0.21; this.targetDist = 22.8; this.targetPanY = 0.0; }
    getZoomPercent() { return Math.round((22.8 / this.dist) * 100); }
    _celestPos(pal) {
      if (pal.isNight) return [12.5, 4.9, -19.8];
      if (this.tod === "dawn") return [4.8, 3.8, -20.5];
      if (this.tod === "dusk") return [3.2, 3.6, -20.5];
      return [11.2, 5.4, -19.8];
    }
    getStats() {
      const pal = createLightingPalette(this.tod, this.season, this.weather);
      const cssW = this.canvas.clientWidth || window.innerWidth, cssH = this.canvas.clientHeight || window.innerHeight;
      const cPos = this._celestPos(pal), cProj = M4.project(this._vp, cPos[0], cPos[1], cPos[2], cssW, cssH);
      return {
        ready: this.ready, yaw: +this.yaw.toFixed(3), pitch: +this.pitch.toFixed(3), dist: +this.dist.toFixed(2),
        corner: this.actorCorner, windowState: this.windowState, hvacMode: this.hvacMode,
        tod: this.tod, season: this.season, weather: this.weather,
        cloudCount: pal.cloud.count, cloudCoveragePct: pal.cloud.coveragePct,
        outdoorParticleCount: this._lastRenderedDrops, indoorWeatherLeakCount: this._lastIndoorLeaks,
        hasCelestialBody: pal.celestVis > 0.05, celestialKind: pal.isNight ? "moon" : "sun",
        celestialScreen: cProj ? { x: Math.round(cProj.x), y: Math.round(cProj.y) } : null,
      };
    }

    _drawPrim(mesh, tx, ty, tz, sx, sy, sz, col, o = {}) {
      const gl = this.gl;
      M4.trs(this._model, tx, ty, tz, o.rx||0, o.ry||0, o.rz||0, sx, sy, sz);
      gl.uniformMatrix4fv(this.locs.uModel, false, this._model);
      gl.uniform3fv(this.locs.uColor, hexRgb(col));
      gl.uniform3fv(this.locs.uBotColor, hexRgb(o.botCol || col));
      const em = o.emissive ? hexRgb(o.emissive) : [0,0,0], ep = o.emissivePower ?? 1;
      gl.uniform3f(this.locs.uEmissive, em[0]*ep, em[1]*ep, em[2]*ep);
      gl.uniform1f(this.locs.uAlpha, o.alpha ?? 1);
      gl.uniform1f(this.locs.uGloss, o.gloss ?? .06);
      gl.uniform1f(this.locs.uUnlit, o.unlit ? 1 : 0);
      gl.uniform1f(this.locs.uSoftMode, o.softMode || 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, mesh.pb); gl.enableVertexAttribArray(this.locs.aPos); gl.vertexAttribPointer(this.locs.aPos, 3, gl.FLOAT, false, 0, 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, mesh.nb); gl.enableVertexAttribArray(this.locs.aNorm); gl.vertexAttribPointer(this.locs.aNorm, 3, gl.FLOAT, false, 0, 0);
      gl.drawArrays(gl.TRIANGLES, 0, mesh.count);
    }
    _drawSeg(x0,y0,z0, x1,y1,z1, thick, col, o) {
      const dx = x1-x0, dy = y1-y0, dz = z1-z0, len = Math.hypot(dx, dy, dz) || 0.01;
      this._drawPrim(this.meshes.box, (x0+x1)/2, (y0+y1)/2, (z0+z1)/2, thick, len, thick, col, { ...o, rz: -Math.atan2(dx, dy) });
    }
    _box(x,y,z,w,h,d,c,o) { this._drawPrim(this.meshes.box, x,y,z, w,h,d, c,o); }
    _cyl(x,y,z,rx,h,rz,c,o) { this._drawPrim(this.meshes.cyl, x,y,z, rx,h,rz, c,o); }
    _cone(x,y,z,rx,h,rz,c,o) { this._drawPrim(this.meshes.cone, x,y,z, rx,h,rz, c,o); }
    _pine(x,y,z,rx,h,rz,c,o) { this._drawPrim(this.meshes.pine, x,y,z, rx,h,rz, c,o); }
    _roof(x,y,z,w,h,d,c,o) { this._drawPrim(this.meshes.roof, x,y,z, w,h,d, c,o); }
    _sph(x,y,z,sx,sy,sz,c,o) { this._drawPrim(this.meshes.sph, x,y,z, sx,sy,sz, c,o); }

    _frame(nowMs) {
      const dt = Math.min(0.05, Math.max(0.001, (nowMs - this._lastTs) / 1000));
      this._lastTs = nowMs; const t = nowMs / 1000;
      const damp = 1 - Math.exp(-dt * 8.5);
      this.yaw += (this.targetYaw - this.yaw) * damp;
      this.pitch += (this.targetPitch - this.pitch) * damp;
      this.dist += (this.targetDist - this.dist) * damp;
      this.panRight += (this.targetPanRight - this.panRight) * damp;
      this.panY += (this.targetPanY - this.panY) * damp;
      if (this.patTimer > 0) this.patTimer = Math.max(0, this.patTimer - dt);
      if (this.lightningFlash > 0) this.lightningFlash = Math.max(0, this.lightningFlash - dt * 3.8);

      const dx = this.actorTarget[0] - this.actorPos[0], dz = this.actorTarget[2] - this.actorPos[2];
      const dw = Math.hypot(dx, dz);
      if (dw > 0.03) { const sp = Math.min(dw, dt * 2.1); this.actorPos[0] += dx/dw*sp; this.actorPos[2] += dz/dw*sp; this.actorFacing = Math.atan2(dx, dz); }
      else { this.actorFacing += ((this.isSleeping ? -1.1 : 0.25) - this.actorFacing) * Math.min(1, dt * 3.5); }

      this._renderScene(t, dw > 0.05);
      requestAnimationFrame((nt) => this._frame(nt));
    }

    _renderScene(t, walking) {
      const gl = this.gl; if (!gl || !this.prog || !this.skyProg) return;
      this.resize();
      const cw = this.canvas.width, ch = this.canvas.height, aspect = cw / Math.max(1, ch);
      const cssW = this.canvas.clientWidth || window.innerWidth, cssH = this.canvas.clientHeight || window.innerHeight;
      const fovy = 0.50, pal = createLightingPalette(this.tod, this.season, this.weather);
      const rxB = Math.cos(this.yaw), rzB = -Math.sin(this.yaw);
      const camTarget = [-0.4 + rxB * this.panRight, 1.95 + this.panY, -1.6 + rzB * this.panRight];
      const eye = [
        camTarget[0] + Math.sin(this.yaw) * Math.cos(this.pitch) * this.dist,
        camTarget[1] + Math.sin(this.pitch) * this.dist,
        camTarget[2] + Math.cos(this.yaw) * Math.cos(this.pitch) * this.dist,
      ];
      const camFwd = norm3([camTarget[0]-eye[0], camTarget[1]-eye[1], camTarget[2]-eye[2]]);
      const camRight = norm3(cross3(camFwd, [0,1,0])), camUp = norm3(cross3(camRight, camFwd));
      const cPos = this._celestPos(pal);
      const glowDir = norm3([cPos[0]-eye[0], cPos[1]-eye[1], cPos[2]-eye[2]]);

      // PASS 1: Analytical WebGL Sky Dome (includes Sun/Moon/Crescent/Corona/Rays/Stars!)
      gl.clearColor(pal.skyBot[0], pal.skyBot[1], pal.skyBot[2], 1);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.disable(gl.DEPTH_TEST); gl.depthMask(false);
      gl.useProgram(this.skyProg);
      gl.uniform3fv(this.skyLocs.uCamRight, camRight); gl.uniform3fv(this.skyLocs.uCamUp, camUp); gl.uniform3fv(this.skyLocs.uCamFwd, camFwd);
      gl.uniform1f(this.skyLocs.uTanHalfFov, Math.tan(fovy*0.5)); gl.uniform1f(this.skyLocs.uAspect, aspect);
      gl.uniform3fv(this.skyLocs.uSkyTop, pal.skyTop); gl.uniform3fv(this.skyLocs.uSkyMid, pal.skyMid); gl.uniform3fv(this.skyLocs.uSkyBot, pal.skyBot);
      gl.uniform3fv(this.skyLocs.uGlowDir, glowDir); gl.uniform3fv(this.skyLocs.uGlowCol, pal.glowCol);
      gl.uniform1f(this.skyLocs.uGlowPower, pal.celestVis); gl.uniform1f(this.skyLocs.uOvercast, pal.cloud.overcast);
      gl.uniform1f(this.skyLocs.uFlash, this.lightningFlash); gl.uniform1f(this.skyLocs.uTime, t);
      gl.uniform1f(this.skyLocs.uStarVis, pal.starVis); gl.uniform1f(this.skyLocs.uIsNight, pal.isNight ? 1 : 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.quadBuf); gl.enableVertexAttribArray(this.skyLocs.aQuad);
      gl.vertexAttribPointer(this.skyLocs.aQuad, 2, gl.FLOAT, false, 0, 0); gl.drawArrays(gl.TRIANGLES, 0, 6);

      // PASS 2: Opaque 3D Solids
      gl.enable(gl.DEPTH_TEST); gl.depthMask(true);
      gl.useProgram(this.prog);
      M4.perspective(this._proj, fovy, aspect, 0.5, 120.0);
      M4.lookAt(this._view, eye, camTarget, [0,1,0]);
      M4.multiply(this._vp, this._proj, this._view);
      const fb = this.lightningFlash * 1.15;
      gl.uniformMatrix4fv(this.locs.uVP, false, this._vp);
      gl.uniform3fv(this.locs.uSunDir, pal.sunDir);
      gl.uniform3f(this.locs.uSunCol, pal.sunCol[0]+fb, pal.sunCol[1]+fb, pal.sunCol[2]+fb*1.1);
      gl.uniform3f(this.locs.uAmbCol, pal.ambCol[0]+fb*.35, pal.ambCol[1]+fb*.4, pal.ambCol[2]+fb*.45);
      gl.uniform3fv(this.locs.uFogCol, pal.fogCol); gl.uniform1f(this.locs.uFogDensity, pal.fogDensity);
      gl.uniform3fv(this.locs.uCamPos, eye);
      gl.uniform3f(this.locs.uLampPos, 2.88, 1.05, 0.35); gl.uniform3f(this.locs.uLampCol, 1,.76,.42); gl.uniform1f(this.locs.uLampPower, pal.lamp*(1+Math.sin(t*2.2)*.04));
      gl.uniform3f(this.locs.uLampPos2, -1.35, 2.38, -1.55); gl.uniform3f(this.locs.uLampCol2, 1,.88,.68); gl.uniform1f(this.locs.uLampPower2, pal.lamp2);
      gl.uniform3f(this.locs.uStreetLampPos, -5.6, 2.85, 1.2); gl.uniform3f(this.locs.uStreetLampCol, 1,.80,.48); gl.uniform1f(this.locs.uStreetLampPower, pal.streetLamp);

      this._drawHorizonAndSea(t, pal);
      this._drawStreetscapeOpaque(t, pal);
      this._drawInteriorOpaque(t, pal);
      this._drawCompanion(t, walking);

      // PASS 3: Soft Translucent Clouds, Glow Halos, Glass & Outdoor-Only Weather
      gl.depthMask(false);
      this._drawClouds3D(t, pal);
      this._drawStreetHalosAndSmoke(t, pal);
      this._drawInteriorGlass(t);
      this._drawOutdoorWeather3D(t);
      gl.depthMask(true);

      if (typeof this.onOverlayUpdate === "function") {
        const hs = {};
        for (const h of HOTSPOT_ANCHORS_3D) {
          const pr = M4.project(this._vp, h.pos[0], h.pos[1], h.pos[2], cssW, cssH);
          if (pr) hs[h.id] = pr;
        }
        const actor = M4.project(this._vp, this.actorPos[0], this.isSleeping ? 1.15 : 1.56, this.actorPos[2], cssW, cssH);
        this.onOverlayUpdate({ hotspots: hs, actor });
      }
    }

    _drawHorizonAndSea(t, pal) {
      const sp = pal.season;
      this._box(0, -1.05, -22.0, 140.0, 0.46, 56.0, pal.ocean, { gloss: 0.62 });
      for (let i = 0; i < 9; i++) {
        this._box(((i*6.4+t*.42)%34)-17, -0.80, -13.6-(i%3)*2.0, 2.5, 0.03, 0.15, "#e0f2fe", { unlit: true, alpha: .28 });
      }
      if (this.season !== "winter") {
        const bx = 11.4 + Math.sin(t*.35)*1.2, bz = -14.0 + Math.cos(t*.25)*.3;
        this._box(bx, -0.68, bz, 1.15, 0.26, 0.48, "#92400e", { ry: .18 });
        this._cyl(bx, -0.15, bz, 0.06, 1.05, 0.06, "#e2e8f0");
        this._roof(bx+.22, -0.10, bz, 0.44, 0.85, 0.08, "#f8fafc", { ry: .18 });
      }
      this._sph(15.2, -0.95, -15.4, 6.4, 1.9, 5.2, sp.hill1);
      this._cyl(14.8, 0.65, -15.2, 0.92, 1.65, 0.92, "#f8fafc");
      this._cyl(14.8, 1.78, -15.2, 0.78, 0.70, 0.78, "#dc2626");
      this._cyl(14.8, 2.55, -15.2, 0.68, 0.88, 0.68, "#f8fafc");
      this._cone(14.8, 3.22, -15.2, 0.88, 0.56, 0.88, "#b91c1c");
      const lh = pal.streetLamp > 0.15;
      this._sph(14.8, 2.86, -15.2, 0.42, 0.36, 0.42, lh ? "#fef08a" : "#cbd5e1", { emissive: lh ? "#fde047" : "#000", emissivePower: lh ? 1.4 : 0 });
      this._sph(-14.2, -0.85, -18.5, 13.8, 4.1, 7.6, sp.hill1);
      this._sph(-3.4,  -0.90, -20.2, 16.5, 4.6, 8.2, sp.hill2);
      this._sph(9.2,   -0.85, -19.2, 13.6, 4.0, 7.6, sp.hill1);
      if (this.season === "winter") {
        this._sph(-14.2, 0.98, -18.5, 6.0, 1.25, 3.6, "#f4f8fd");
        this._sph(-3.4,  1.22, -20.2, 7.4, 1.40, 4.2, "#ffffff");
        this._sph(9.2,   0.92, -19.2, 6.2, 1.25, 3.6, "#f4f8fd");
      }
    }

    _drawSeasonalTree(x, z, s, pal, kind = "round", seed = 1) {
      const sp = pal.season, sw = Math.sin(performance.now()*0.0012+seed*1.7)*(this.weather==="thunder"?.09:.025);
      this._cyl(x, -0.45+.65*s, z, .22*s, 1.32*s, .22*s, "#6f4e34");
      if (this.season === "winter" || kind === "pine") {
        for (const [y,r,h,c] of [[1.05,1.38,1.08,this.season==="winter"?"#265947":sp.canopyC],[1.66,1.04,.96,this.season==="winter"?"#2f6b55":sp.canopyA],[2.24,.70,.86,this.season==="winter"?"#3b7f66":sp.canopyB]]) {
          this._pine(x+sw*y*.24, -0.45+y*s, z, r*s, h*s, r*s, c);
          if (this.season === "winter") this._pine(x+sw*y*.24, -0.45+(y+.22)*s, z, r*.82*s, .36*s, r*.82*s, "#f4f8fd");
        }
      } else {
        const tx = x + sw*.35;
        this._sph(tx, -0.45+1.64*s, z, 1.46*s, 1.08*s, 1.38*s, sp.canopyA);
        this._sph(tx-.54*s, -0.45+1.38*s, z+.28*s, 1.0*s, .84*s, .94*s, sp.canopyB);
        this._sph(tx+.52*s, -0.45+1.44*s, z-.25*s, .96*s, .82*s, .96*s, sp.canopyC);
        this._sph(tx+.10*s, -0.45+2.08*s, z+.08*s, .92*s, .68*s, .88*s, sp.canopyB);
      }
      if (sp.fallen) this._cyl(x, -0.425, z, 1.56*s, .032, 1.56*s, sp.fallen, { alpha: this.season==="winter"?.92:.74 });
    }

    _drawCottage(x, z, w, h, d, wallCol, roofCol, awningCol, pal) {
      this._box(x, -0.45+h*.5, z, w, h, d, wallCol);
      this._roof(x, -0.45+h+.72, z, w+.44, 1.48, d+.44, roofCol);
      if (pal.season.roofCap) this._roof(x, -0.45+h+.82, z, w+.40, 1.36, d+.40, pal.season.roofCap);
      const lit = pal.streetLamp > 0.15, wc = lit ? "#fde68a" : "#bae6fd", we = lit ? "#f59e0b" : "#38bdf8", wp = lit ? .90 : .16;
      this._box(x-w*.26, -0.45+h*.72, z+d*.5+.03, .52, .50, .06, wc, { emissive: we, emissivePower: wp });
      this._box(x+w*.26, -0.45+h*.72, z+d*.5+.03, .52, .50, .06, wc, { emissive: we, emissivePower: wp });
      this._box(x, -0.45+.52, z+d*.5+.03, .60, 1.04, .06, "#7c4a2d");
      if (awningCol) {
        this._box(x, -0.45+1.16, z+d*.5+.26, w*.76, .11, .52, awningCol, { rx: .26 });
        if (pal.season.roofCap) this._box(x, -0.45+1.23, z+d*.5+.26, w*.76, .06, .48, "#f8fafc", { rx: .26 });
      }
      this._box(x+w*.28, -0.45+h+1.18, z-d*.12, .42, .88, .42, "#94a3b8");
    }

    _drawStreetscapeOpaque(t, pal) {
      const sp = pal.season, wetG = (this.weather==="rain"||this.weather==="thunder") ? .85 : .06;
      const roadC = (this.weather==="rain"||this.weather==="thunder") ? "#263143" : "#475569";
      const walkC = this.season==="winter" ? "#e8f1fa" : "#cbd5e1";

      this._box(-0.6, -0.68, -2.0, 29.0, 0.46, 20.0, sp.grass);
      this._box(-6.4, -0.43, 0.2, 4.6, 0.08, 13.0, walkC, { gloss: wetG });
      this._box(-0.5, -0.43, -5.6, 17.5, 0.08, 3.8, walkC, { gloss: wetG });
      this._box(6.6,  -0.43, 0.2, 4.2, 0.08, 12.0, walkC, { gloss: wetG });
      this._box(-0.5, -0.45, -8.2, 23.0, 0.05, 2.8, roadC, { gloss: wetG });
      this._box(-9.8, -0.45, 0.0, 2.6, 0.05, 19.0, roadC, { gloss: wetG });
      for (let x = -8.6; x <= 9.6; x += 2.2) this._box(x, -0.42, -8.2, 1.0, .012, .14, "#f8fafc", { alpha: .88 });
      for (let z = -6.0; z <= 6.2; z += 2.2) this._box(-9.8, -0.42, z, .14, .012, 1.0, "#f8fafc", { alpha: .88 });
      for (let i = 0; i < 4; i++) this._box(-7.5+i*.48, -0.42, -8.2, .24, .012, 2.2, "#e2e8f0");

      this._drawCottage(-6.6, -11.0, 3.2, 2.5, 2.6, "#fde68a", "#c2410c", "#fb7185", pal);
      this._drawCottage(-1.4, -11.2, 3.6, 2.9, 2.8, "#f1f5f9", "#334155", "#38bdf8", pal);
      this._drawCottage(3.8,  -10.9, 3.1, 2.3, 2.5, "#fed7aa", "#9a3412", "#22c55e", pal);

      const lit = pal.streetLamp > 0.1;
      for (const [lx, lz] of [[-5.4,1.45],[-4.9,-5.0],[5.8,-4.8]]) {
        this._cyl(lx, 0.90, lz, .10, 2.7, .10, "#334155");
        this._cyl(lx, -0.30, lz, .26, .30, .26, "#475569");
        this._box(lx+.26, 2.21, lz, .58, .08, .08, "#334155");
        this._sph(lx+.50, 2.07, lz, .26, .28, .26, lit ? "#fef08a" : "#e2e8f0", { emissive: lit ? "#fbbf24" : "#000", emissivePower: lit ? 1.25 : 0 });
      }
      this._box(-5.35, -.18, -.35, .46, .08, 1.48, "#92400e");
      this._box(-5.55, .08,  -.35, .08, .46, 1.48, "#78350f");
      this._box(-5.35, -.30, -.95, .42, .26, .08, "#334155");
      this._box(-5.35, -.30,  .25, .42, .26, .08, "#334155");
      this._cyl(-4.55, -.10, 2.25, .08, .72, .08, "#475569");
      this._box(-4.55, .30, 2.25, .36, .26, .48, "#ef4444");
      if (this.season === "winter") this._box(-4.55, .45, 2.25, .38, .06, .50, "#f8fafc");
      for (let z = -3.4; z <= 2.4; z += 0.65) this._box(-4.35, -.12, z, .06, .62, .14, this.season==="winter"?"#e2e8f0":"#f5f0e6");
      this._box(-4.35, -.02, -.5, .04, .08, 6.0, "#e5e0d5");

      for (const [tx,tz,ts,tk,sd] of [[-7.1,-3.2,1.18,"round",1],[-7.0,3.6,.96,"pine",2],[-3.4,-6.2,1.08,"round",3],[2.4,-6.0,1.24,"round",4],[6.8,-4.2,1.04,"pine",5],[7.2,1.6,1.06,"round",6],[-10.0,-7.2,1.32,"round",7],[8.4,-9.6,1.26,"pine",8]]) {
        this._drawSeasonalTree(tx, tz, ts, pal, tk, sd);
      }

      if (sp.flower) {
        for (let i = 0; i < 10; i++) this._sph(-4.65-(i%2)*.44, -.32, -2.6+i*.56, .20, .18, .20, i%2===0?sp.accent:"#fef08a");
        for (let i = 0; i < 6; i++) this._sph(5.3+(i%2)*.55, -.32, -1.6+i*.65, .22, .18, .22, sp.accent);
      } else if (this.season === "autumn") {
        this._sph(-4.85, -.30, -1.2, .34, .26, .34, "#ea580c");
        this._sph(-4.72, -.32, -.82, .26, .20, .26, "#f59e0b");
        this._cyl(-5.1, -.42, .8, 1.2, .03, 1.6, "#d97706", { alpha: .72 });
      } else if (this.season === "winter") {
        this._sph(-4.88, -.34, -1.6, .88, .30, 1.18, "#f4f8fd");
        this._sph(-4.74, -.34, 1.8,  .80, .28, .96, "#fff");
        this._sph(5.8,   -.34, 1.2,  1.15, .30, 1.45, "#f4f8fd");
        this._box(-3.88, 1.21, -.35, .26, .12, 2.50, "#f8fafc");
        this._box(-3.70, 3.43, 0, .38, .10, 5.75, "#f8fafc");
        this._box(0, 3.43, -2.70, 7.78, .10, .38, "#f8fafc");
      }
      this._box(-3.90, 1.04, -.35, .26, .18, 2.15, "#78350f");
      for (let i = 0; i < 6; i++) this._sph(-3.92, 1.20, -1.10+i*.30, .22, .20, .22, this.season==="winter"?"#f4f8fd":(i%2===0?sp.accent:sp.canopyA));
    }

    _drawStreetHalosAndSmoke(t, pal) {
      if (pal.streetLamp > 0.1) {
        for (const [lx, lz] of [[-5.4,1.45],[-4.9,-5.0],[5.8,-4.8]]) {
          this._sph(lx+.50, 2.07, lz, 1.35, 1.35, 1.35, "#fde68a", { softMode: 2, alpha: .42*pal.streetLamp });
        }
        const a = t * 0.9;
        this._box(14.8+Math.cos(a)*2.6, 2.86, -15.2+Math.sin(a)*2.6, 5.2, .20, .52, "#fef9c3", { unlit: true, ry: -a, alpha: .18 });
      }
      for (const [cx, ch, cz] of [[-6.6,2.5,-11.0],[-1.4,2.9,-11.2],[3.8,2.3,-10.9]]) {
        const smk = (performance.now()*.0006 + cx) % 1.0;
        this._sph(cx+.88+smk*.5, -0.45+ch+1.84+smk*1.15, cz-.32, .38+smk*.36, .34+smk*.32, .38+smk*.36, "#e2e8f0", { softMode: 2, alpha: (1-smk)*.52 });
      }
      if (this.weather === "rain" || this.weather === "thunder") {
        for (let i = 0; i < 10; i++) {
          const p = (t*1.45+i*.33)%1, rx = i<5?-6.2-(i%3)*1.2:-6.5+(i-5)*2.4, rz = i<5?-2.5+i*1.1:-8.2+(i%2)*.8;
          if (!isBlockedZone(rx, rz)) this._cyl(rx, -.38, rz, .16+p*.72, .014, .16+p*.72, "#bae6fd", { alpha: (1-p)*.56, unlit: true });
        }
      }
    }

    _drawInteriorOpaque(t, pal) {
      this._box(0, -.30, 0, 7.9, .34, 6.1, "#6f5038");
      this._box(0, -.11, 0, 7.56, .12, 5.76, "#b7885a", { gloss: .16 });
      for (let z = -2.35; z <= 2.35; z += .68) this._box(0, -.048, z, 7.50, .01, .025, "#8e643d");
      this._box(0, -.07, 2.82, 7.68, .22, .18, "#6b4f3a");
      this._box(0, -.07, -2.82, 7.68, .22, .18, "#6b4f3a");
      this._box(0, 1.62, -2.72, 7.6, 3.36, .24, "#dfd2bf");
      this._box(0, .14, -2.58, 7.6, .28, .08, "#8c6544");
      this._box(0, 3.30, -2.69, 7.76, .20, .34, "#6f4e34");
      this._box(-3.68, .52, 0, .24, 1.15, 5.6, "#dad0bf");
      this._box(-3.68, 2.82, 0, .24, .96, 5.6, "#dad0bf");
      this._box(-3.68, 1.65, -2.05, .24, 1.62, 1.5, "#dad0bf");
      this._box(-3.68, 1.65, 1.75, .24, 1.62, 2.1, "#dad0bf");
      this._box(-3.68, 3.30, 0, .34, .20, 5.75, "#6f4e34");
      this._box(-3.66, 1.12, -.35, .36, .12, 2.58, "#9b724f");
      this._box(-3.66, 2.38, -.35, .30, .10, 2.52, "#7f5b3d");

      this._box(-1.55, 2.74, -2.48, 1.32, .38, .32, "#e5e7eb", { gloss: .30 });
      this._box(-1.55, 2.60, -2.32, 1.12, .05, .04, "#94a3b8");
      const hLed = this.hvacMode==="heat"?"#f97316":(this.hvacMode==="cool"?"#38bdf8":(this.hvacMode==="auto"?"#22c55e":"#64748b"));
      this._box(-1.02, 2.72, -2.31, .14, .06, .03, hLed, { emissive: hLed, emissivePower: 1.4 });

      this._box(-2.48, .88, -2.10, .94, 1.88, .86, "#60a5fa", { gloss: .48 });
      this._box(-2.48, 1.24, -1.66, .90, .03, .03, "#1d4ed8");
      this._box(-2.08, 1.48, -1.64, .05, .28, .06, "#e2e8f0", { gloss: .85 });
      this._box(-2.08, .88, -1.64, .05, .34, .06, "#e2e8f0", { gloss: .85 });
      this._box(-1.35, .46, -2.15, 1.30, .90, .78, "#c29b70");
      this._box(-1.35, .94, -2.15, 1.34, .08, .84, "#cbd5e1", { gloss: .32 });
      this._box(-1.35, .985, -2.15, .96, .015, .56, "#334155");
      this._cyl(-1.52, 1.12, -2.12, .36, .24, .36, "#c2410c", { gloss: .45 });
      this._cyl(-1.05, 1.07, -2.15, .24, .16, .24, "#94a3b8", { gloss: .65 });
      this._cyl(-1.35, 2.94, -1.55, .02, .86, .02, "#475569");
      this._cone(-1.35, 2.46, -1.55, .42, .20, .42, "#fde68a", { emissive: "#fbbf24", emissivePower: pal.lamp2*.78 });

      this._box(-2.42, .28, 1.62, .96, .56, .68, "#4338ca", { gloss: .35 });
      this._box(-2.42, .58, 1.62, 1.00, .14, .72, "#eab308", { gloss: .62 });
      this._box(-2.42, .30, 1.97, .22, .18, .05, "#fbbf24", { gloss: .75 });
      this._sph(-2.42, .60, 1.97, .16, .16, .10, "#38bdf8", { emissive: "#38bdf8", emissivePower: 1.05 });

      this._box(.55, 1.25, -2.52, 1.72, 2.46, .08, "#5d3f26");
      this._box(-.28, 1.25, -2.28, .10, 2.46, .52, "#7c5534");
      this._box(1.38, 1.25, -2.28, .10, 2.46, .52, "#7c5534");
      for (const sy of [.06,.66,1.26,1.86,2.45]) this._box(.55, sy, -2.28, 1.74, .07, .54, "#8c623d");
      const bc = ["#dc2626","#2563eb","#059669","#d97706","#7c3aed","#db2777","#0891b2"];
      for (let i = 0; i < 7; i++) {
        this._box(-.10+i*.20, .27, -2.26, .12, .34-(i%2)*.05, .30, bc[(i+2)%7]);
        this._box(-.08+i*.20, .87, -2.25, .12, .32+(i%2)*.06, .30, bc[i]);
        this._box(-.06+i*.19, 1.48, -2.26, .12, .30+((i+1)%2)*.07, .28, bc[(i+4)%7]);
      }
      this._sph(.55, 2.08, -2.22, .24, .28, .24, "#93c5fd", { emissive: "#60a5fa", emissivePower: .9 });

      this._box(1.92, 2.12, -2.56, 1.00, .88, .06, "#c29b70");
      this._box(1.68, 2.24, -2.51, .28, .32, .03, "#f1f5f9"); this._box(1.68, 2.26, -2.49, .21, .21, .02, "#38bdf8");
      this._box(2.14, 2.08, -2.51, .28, .32, .03, "#f1f5f9"); this._box(2.14, 2.10, -2.49, .21, .21, .02, "#fb7185");
      this._box(1.92, 1.22, -2.55, .54, .42, .10, "#94a3b8", { gloss: .30 });
      this._box(1.92, 1.26, -2.49, .16, .13, .03, "#f59e0b", { emissive: "#fbbf24", emissivePower: .65 });
      this._box(2.72, 2.86, -2.38, .82, .50, .44, "#1e293b", { gloss: .68 });
      this._sph(2.72, 2.86, -2.14, .24, .24, .10, "#ef4444", { emissive: "#ef4444", emissivePower: (.55+.45*Math.sin(t*2.8))*1.4 });

      this._box(3.20, 1.32, -.82, .72, 2.52, 1.62, "#d8cfc2", { gloss: .14 });
      this._box(2.83, 1.32, -.82, .03, 2.42, .03, "#9c856d");
      this._sph(2.80, 1.28, -.64, .08, .08, .08, "#eab308", { gloss: .82 });
      this._sph(2.80, 1.28, -1.00, .08, .08, .08, "#eab308", { gloss: .82 });
      this._cyl(3.24, 1.00, .48, .12, 1.84, .68, "#b45309", { gloss: .45 });
      this._cyl(3.17, 1.00, .48, .04, 1.68, .56, "#bae6fd", { gloss: .94 });

      this._cyl(-.12, -.040, .62, 3.05, .04, 3.05, "#a5b4fc");
      this._cyl(-.12, -.033, .62, 2.42, .04, 2.42, "#fde68a");
      this._cyl(-.12, .24, .62, .18, .52, .18, "#6f4e34");
      this._cyl(-.12, .52, .62, 1.72, .09, 1.72, "#9a6c42", { gloss: .26 });
      this._box(.02, .59, .64, .56, .04, .56, "#eab308");
      this._cyl(-.48, .64, .44, .16, .15, .16, "#e2e8f0", { gloss: .6 });
      if (this.deskCount > 0) this._cyl(.36, .64, .36, .22, .14, .22, "#fb7185");
      this._cyl(-1.26, .12, .96, .72, .22, .72, "#60a5fa");
      this._cyl(.68, .12, 1.56, .72, .22, .72, "#a78bfa");

      this._box(2.42, .16, 1.32, 2.08, .32, 1.68, "#6f4e34");
      this._box(3.38, .66, 1.32, .14, .88, 1.68, "#7f5b3d");
      this._box(2.42, .38, 1.32, 1.92, .24, 1.54, "#e2e8f0");
      this._box(2.26, .50, 1.32, 1.58, .14, 1.50, "#818cf8");
      this._box(3.04, .55, .92, .42, .18, .68, "#fef08a");
      this._box(3.04, .55, 1.70, .42, .18, .68, "#fbcfe8");
      this._box(2.88, .28, .26, .58, .56, .54, "#7c5534");
      this._sph(2.88, .74, .26, .34, .34, .34, "#fef3c7", { emissive: "#fde047", emissivePower: pal.lamp*.95 });

      this.placedDecor.slice(0, 4).forEach((d, i) => {
        const loc = d.location==="shelf"?[.15+i*.26,2.02,-2.24]:(d.location==="bed_nook"?[2.62,.64,.26]:[-3.56,1.26,-.78+i*.42]);
        this._sph(loc[0], loc[1], loc[2], .18, .18, .18, i%2===0?"#38bdf8":"#f472b6", { emissive: i%2===0?"#38bdf8":"#f472b6", emissivePower: .42 });
      });
    }

    _drawInteriorGlass(t) {
      const a = this.windowState==="open"?.92:(this.windowState==="cracked_vent"?.28:0);
      this._box(-3.55-Math.sin(a)*.30, 1.75, -.98+(1-Math.cos(a))*.08, .05, 1.16, 1.00, "#dff4ff", { alpha: .24, ry: -a, gloss: .85 });
      this._box(-3.55-Math.sin(a)*.30, 1.75, .28-(1-Math.cos(a))*.08, .05, 1.16, 1.00, "#dff4ff", { alpha: .24, ry: a, gloss: .85 });
      if (this.hvacMode !== "off") {
        const c = this.hvacMode==="heat"?"#fdba74":(this.hvacMode==="cool"?"#7dd3fc":"#86efac");
        this._box(-1.55, 2.40-(t*.24)%.34, -2.18, .92, .035, .22, c, { alpha: .20+.08*Math.sin(t*3) });
      }
    }

    _drawCompanion(t, walking) {
      const ax = this.isSleeping ? 2.24 : this.actorPos[0];
      const az = this.isSleeping ? 1.32 : this.actorPos[2];
      const isPat = this.patTimer > 0;
      const hop = isPat ? Math.abs(Math.sin(t*14))*.24 : (walking ? Math.abs(Math.sin(t*11))*.08 : Math.sin(t*2.4)*.025);
      const yB = this.isSleeping ? 0.56 : hop, ry = this.isSleeping ? -1.1 : this.actorFacing;
      const sxF = Math.sin(ry), cxF = Math.cos(ry), tilt = this.isSleeping ? 1.15 : 0;

      if (!this.isSleeping) this._cyl(ax, -.04, az, .58, .014, .58, "#1e293b", { alpha: .26 });
      this._cone(ax, yB+.34, az, .52, .50, .48, "#6366f1", { rx: tilt, ry });
      this._cyl(ax, yB+.56, az, .28, .06, .26, "#f8fafc", { rx: tilt, ry });
      if (!this.isSleeping) {
        this._sph(ax-.11, yB+.07, az+.04, .14, .12, .20, "#334155");
        this._sph(ax+.11, yB+.07, az+.04, .14, .12, .20, "#334155");
      }
      const hx = ax, hy = yB+(this.isSleeping?.48:.84), hz = az;
      this._sph(hx, hy, hz, .56, .52, .52, "#fde6d8");
      if (!this.isSleeping) {
        const fwX=sxF*.24, fwZ=cxF*.24, rtX=cxF*.12, rtZ=-sxF*.12;
        this._sph(hx+fwX-rtX, hy-.02, hz+fwZ-rtZ, .075, .095, .06, "#1e1b4b");
        this._sph(hx+fwX+rtX, hy-.02, hz+fwZ+rtZ, .075, .095, .06, "#1e1b4b");
        this._sph(hx+fwX*.95-rtX*1.55, hy-.09, hz+fwZ*.95-rtZ*1.55, .09, .05, .04, "#fb7185", { alpha: .72 });
        this._sph(hx+fwX*.95+rtX*1.55, hy-.09, hz+fwZ*.95+rtZ*1.55, .09, .05, .04, "#fb7185", { alpha: .72 });
      }
      this._sph(hx-sxF*.04, hy+.09, hz-cxF*.04, .62, .50, .58, "#4f46e5");
      this._sph(hx-cxF*.26, hy-.06, hz+sxF*.26, .18, .36, .20, "#6366f1");
      this._sph(hx+cxF*.26, hy-.06, hz-sxF*.26, .18, .36, .20, "#6366f1");
      this._sph(hx-cxF*.18, hy+.34, hz+sxF*.18, .14, .22, .12, "#4338ca");
      this._sph(hx+cxF*.18, hy+.34, hz-sxF*.18, .14, .22, .12, "#4338ca");
      this._sph(hx, hy+.40, hz, .08, .14, .08, "#818cf8");
      const armW = isPat ? .75+Math.sin(t*16)*.25 : .20;
      this._cyl(ax-cxF*.28, yB+.46+(isPat?.12:0), az+sxF*.28, .10, .28, .10, "#fde6d8", { rz: armW });
      this._cyl(ax+cxF*.28, yB+.46+(isPat?.12:0), az-sxF*.28, .10, .28, .10, "#fde6d8", { rz: -armW });
      if (isPat) this._sph(hx, hy+.56+Math.sin(t*10)*.06, hz, .22, .22, .12, "#fb7185", { emissive: "#fb7185", emissivePower: 1.25 });
    }

    _drawClouds3D(t, pal) {
      const cc = pal.cloud, n = Math.min(CLOUD_LAYOUT.length, cc.count), isS = this.weather === "thunder";
      for (let i = 0; i < n; i++) {
        const cl = CLOUD_LAYOUT[i];
        const dx = ((cl.x + t * cl.spd + 22) % 44) - 22;
        const s = cl.sz * cc.scale, cy = cl.y + Math.sin(t*.38+i*1.1)*.12, cz = cl.z;
        const fg = isS ? this.lightningFlash * .85 : 0;
        const po = { softMode: 1, botCol: cc.bot, alpha: cc.alpha, emissive: isS ? "#7dd3fc" : "#000", emissivePower: fg * .55 };

        // Soft feathered overlapping puffs — no plastic egg seams!
        this._sph(dx,        cy-.20*s, cz,     3.60*s, 1.05*s, 2.00*s, cc.top, { ...po, alpha: cc.alpha*.90 });
        this._sph(dx-1.35*s, cy+.04*s, cz+.14, 2.15*s, 1.22*s, 1.65*s, cc.top, po);
        this._sph(dx-.32*s,  cy+.48*s, cz,     2.50*s, 1.56*s, 1.80*s, cc.top, po);
        this._sph(dx+.85*s,  cy+.28*s, cz-.10, 2.18*s, 1.32*s, 1.68*s, cc.top, po);
        this._sph(dx+1.68*s, cy-.04*s, cz+.12, 1.72*s, 1.00*s, 1.42*s, cc.top, po);
        if (cl.puffs >= 8) {
          this._sph(dx+.26*s,  cy+.72*s, cz-.14, 1.85*s, 1.20*s, 1.42*s, cc.top, po);
          this._sph(dx-1.92*s, cy-.12*s, cz-.08, 1.52*s, 0.90*s, 1.28*s, cc.top, po);
        }
        if (cl.puffs >= 9) {
          this._sph(dx-.76*s,  cy+.82*s, cz-.18, 1.92*s, 1.26*s, 1.46*s, cc.top, po);
          this._sph(dx+1.15*s, cy+.58*s, cz-.16, 1.56*s, 1.04*s, 1.32*s, cc.top, po);
        }
        if (cl.puffs >= 10) {
          this._sph(dx-.06*s, cy+1.12*s, cz-.12, 1.62*s, 1.18*s, 1.36*s, cc.top, po);
        }
      }

      // Connected continuous forked 3D lightning bolt strictly outdoors behind street!
      if (isS && this.lightningFlash > .15) {
        const pts = [[-6.8,6.2,-9.6],[-7.4,4.7,-9.6],[-6.6,3.4,-9.6],[-7.2,1.9,-9.6],[-6.8,0.1,-9.6]];
        for (let i = 0; i < pts.length - 1; i++) {
          const [x0,y0,z0] = pts[i], [x1,y1,z1] = pts[i+1];
          this._drawSeg(x0,y0,z0, x1,y1,z1, 0.28, "#7dd3fc", { unlit: true, alpha: this.lightningFlash*.45 });
          this._drawSeg(x0,y0,z0, x1,y1,z1, 0.11, "#f0f9ff", { unlit: true, alpha: this.lightningFlash });
        }
        this._drawSeg(-6.6,3.4,-9.6, -5.7,2.2,-9.6, 0.08, "#e0f2fe", { unlit: true, alpha: this.lightningFlash*.85 });
      }
    }

    _drawOutdoorWeather3D(t) {
      let rendered = 0, leaks = 0;
      if (this.weather === "rain" || this.weather === "thunder") {
        const isS = this.weather === "thunder", pool = isS ? this._rainPool : this._rainPool.slice(0, 68);
        const mul = isS ? 1.48 : 1.0, sl = isS ? .18 : .08;
        for (let i = 0; i < pool.length; i++) {
          const d = pool[i], f = (t*6.4*mul*d.speed + d.phase*8.2) % 8.6;
          const ry = 7.4 - f, rx = d.x - f*sl, rz = d.z;
          if (isBlockedZone(rx, rz)) continue;
          if (rx>-3.72 && rx<3.72 && rz>-2.74 && rz<2.86 && ry<3.46) leaks++;
          rendered++;
          this._box(rx, ry, rz, .028, .48*d.size, .028, "#bae6fd", { unlit: true, alpha: .68, rz: sl });
        }
      } else if (this.weather === "snow") {
        for (let i = 0; i < this._snowPool.length; i++) {
          const d = this._snowPool[i], f = (t*1.38*d.speed + d.phase*8.6) % 8.4;
          const ry = 7.6 - f, rx = d.x + Math.sin(t*1.1+i)*.34, rz = d.z + Math.cos(t*.9+i)*.24;
          if (isBlockedZone(rx, rz)) continue;
          if (rx>-3.72 && rx<3.72 && rz>-2.74 && rz<2.86 && ry<3.46) leaks++;
          rendered++;
          this._sph(rx, ry, rz, .11*d.size, .11*d.size, .11*d.size, "#ffffff", { unlit: true, alpha: .88, emissive: "#e0f2fe", emissivePower: .28 });
        }
      }
      if ((this.season === "spring" || this.season === "autumn") && this.weather !== "thunder") {
        const col = this.season === "spring" ? "#fbcfe8" : "#ea580c";
        for (let i = 0; i < this._petalPool.length; i++) {
          const d = this._petalPool[i], f = (t*.95*d.speed + d.phase*6.0) % 5.6;
          const ry = 4.6 - f, rx = d.x + Math.sin(t*1.4+i)*.52, rz = d.z + Math.cos(t+i)*.28;
          if (isBlockedZone(rx, rz)) continue;
          rendered++;
          this._box(rx, ry, rz, .14*d.size, .035, .10*d.size, col, { unlit: true, alpha: .86, ry: t*1.8+i, rz: Math.sin(t*2.2+i)*.5 });
        }
      }
      this._lastRenderedDrops = rendered; this._lastIndoorLeaks = leaks;
    }
  }
  window.InnerHabitat3D = InnerHabitat3D;
})();
