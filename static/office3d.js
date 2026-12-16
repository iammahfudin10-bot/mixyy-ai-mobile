/* MIXYY AI Office - scene 3D (three.js r128, low-poly).
   API: Office3D.supported(), Office3D.create(container,{onPick}) -> {setCompany,setAgents,setLive,setRunning,cheer,dispose} */
(function () {
  "use strict";
  const T = window.THREE;

  function supported() {
    if (!window.THREE) return false;
    try {
      const c = document.createElement("canvas");
      return !!(c.getContext("webgl") || c.getContext("experimental-webgl"));
    } catch (e) { return false; }
  }

  const ROLES = ["technical", "fundamental", "execution", "report", "review"];
  const LABEL = { technical: "Teknikal", fundamental: "Fundamental", execution: "Execution", report: "Report", review: "Review" };
  const DESK = { technical: { x: -4.8, z: -3.2 }, fundamental: { x: 0, z: -3.2 }, execution: { x: 4.8, z: -3.2 }, report: { x: -2.4, z: 2.2 }, review: { x: 2.4, z: 2.2 } };
  const LOOK = {
    technical: { skin: 0xf2c9a0, hair: 0x2b2118, pants: 0x2b3446, style: "short" },
    fundamental: { skin: 0xe0ac80, hair: 0x1b1b2a, pants: 0x30324a, style: "short" },
    execution: { skin: 0xf5d0b0, hair: 0x6b4423, pants: 0x3a3226, style: "long" },
    report: { skin: 0xc98f66, hair: 0x14141a, pants: 0x35283f, style: "bun" },
    review: { skin: 0xe8bf9a, hair: 0x4a2f5e, pants: 0x3b2f33, style: "long" }
  };
  const SEAT_Z = 0.85;
  const ROOM_W = 16, ROOM_D = 12;
  const TARGET0 = [0, 1.0, 0.4];

  // ---------- graf jalan (koridor bebas meja) ----------
  const NODES = {
    L1: [-6.4, -1.2], ET: [-4.8, -1.2], GA: [-2.4, -1.2], EF: [0, -1.2], GB: [2.4, -1.2], EE: [4.8, -1.2], R1: [6.4, -1.2],
    L2: [-6.4, 0.4], C0: [0, 0.4], R2: [6.4, 0.4],
    L3: [-6.4, 4.4], ERp: [-2.4, 4.4], C2: [0, 4.4], ERv: [2.4, 4.4], R3: [6.4, 4.4],
    WN: [-2.4, -4.6], WN2: [2.4, -4.6]
  };
  const EDGES = [["L1", "ET"], ["ET", "GA"], ["GA", "EF"], ["EF", "GB"], ["GB", "EE"], ["EE", "R1"], ["L1", "L2"], ["L2", "L3"],
    ["R1", "R2"], ["R2", "R3"], ["L2", "C0"], ["C0", "R2"], ["EF", "C0"], ["L3", "ERp"], ["ERp", "C2"], ["C2", "ERv"], ["ERv", "R3"],
    ["C0", "C2"], ["GA", "WN"], ["GB", "WN2"]];
  const ADJ = {};
  EDGES.forEach(([a, b]) => { (ADJ[a] = ADJ[a] || []).push(b); (ADJ[b] = ADJ[b] || []).push(a); });
  const EXIT = { technical: "ET", fundamental: "EF", execution: "EE", report: "ERp", review: "ERv" };
  const POIS = [
    { node: "L3", yaw: -Math.PI / 2, what: "minum" },
    { node: "L1", yaw: -Math.PI / 2, what: "papan" },
    { node: "R1", yaw: Math.PI / 2, what: "kopi" },
    { node: "R3", yaw: Math.PI / 2, what: "tanaman" },
    { node: "WN", yaw: Math.PI, what: "tv" },
    { node: "WN2", yaw: Math.PI, what: "buku" }
  ];
  function bfs(from, to) {
    if (from === to) return [from];
    const prev = { [from]: null }, q = [from];
    while (q.length) {
      const n = q.shift();
      for (const m of ADJ[n] || []) if (!(m in prev)) { prev[m] = n; if (m === to) { q.length = 0; break; } q.push(m); }
    }
    if (!(to in prev)) return [from];
    const out = []; for (let c = to; c; c = prev[c]) out.unshift(c);
    return out;
  }

  const lerp = (a, b, t) => a + (b - a) * t;
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const ease = t => t * t * (3 - 2 * t);
  function angDiff(a, b) { let d = (b - a) % (Math.PI * 2); if (d > Math.PI) d -= Math.PI * 2; if (d < -Math.PI) d += Math.PI * 2; return d; }

  function create(container, opts) {
    opts = opts || {};
    const W0 = container.clientWidth || 400, H0 = container.clientHeight || 400;
    const renderer = new T.WebGLRenderer({ antialias: true, alpha: false, powerPreference: "high-performance" });
    let pr = Math.min(window.devicePixelRatio || 1, 1.75);
    renderer.setPixelRatio(pr);
    renderer.setSize(W0, H0);
    renderer.outputEncoding = T.sRGBEncoding;
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = T.PCFSoftShadowMap;
    renderer.setClearColor(0x10131a);
    const cv = renderer.domElement;
    cv.style.cssText = "position:absolute;inset:0;width:100%;height:100%;display:block;touch-action:pan-y;cursor:grab";
    container.innerHTML = "";
    container.appendChild(cv);

    const scene = new T.Scene();
    scene.fog = new T.Fog(0x10131a, 60, 110);
    const camera = new T.PerspectiveCamera(32, W0 / H0, 0.5, 160);
    const target = new T.Vector3(TARGET0[0], TARGET0[1], TARGET0[2]), targetT = target.clone();
    const cam = { th: 0.72, ph: 0.6, r: 35, thT: 0.72, phT: 0.6, rT: 35 };
    function placeCamera() {
      target.lerp(targetT, 0.12); cam.th = lerp(cam.th, cam.thT, 0.18); cam.ph = lerp(cam.ph, cam.phT, 0.18); cam.r = lerp(cam.r, cam.rT, 0.18);
      camera.position.set(target.x + cam.r * Math.cos(cam.ph) * Math.sin(cam.th), target.y + cam.r * Math.sin(cam.ph),
        target.z + cam.r * Math.cos(cam.ph) * Math.cos(cam.th));
      camera.lookAt(target);
    }
    function fitRadius() {
      const a = (container.clientWidth || 400) / (container.clientHeight || 400);
      return clamp(Math.max(35 / a, 25), 22, 60);        // lebar ruangan menentukan zoom; tinggi minimum dijaga
    }
    cam.rT = cam.r = fitRadius();

    // ---------- helper geometri ----------
    const mats = {};
    const M = (c, o) => new T.MeshLambertMaterial(Object.assign({ color: c }, o || {}));
    function box(w, h, d, mat, x, y, z, parent, noShadow) {
      const m = new T.Mesh(new T.BoxGeometry(w, h, d), mat);
      m.position.set(x || 0, y || 0, z || 0);
      if (!noShadow) { m.castShadow = true; m.receiveShadow = true; }
      if (parent) parent.add(m);
      return m;
    }
    function sph(r, mat, x, y, z, parent, seg) {
      const m = new T.Mesh(new T.SphereGeometry(r, seg || 14, seg ? Math.ceil(seg * 0.75) : 10), mat);
      m.position.set(x || 0, y || 0, z || 0); m.castShadow = true;
      if (parent) parent.add(m);
      return m;
    }
    function cyl(rt, rb, h, mat, x, y, z, parent, seg) {
      const m = new T.Mesh(new T.CylinderGeometry(rt, rb, h, seg || 14), mat);
      m.position.set(x || 0, y || 0, z || 0); m.castShadow = true; m.receiveShadow = true;
      if (parent) parent.add(m);
      return m;
    }
    function canvasTex(w, h) {
      const canvas = document.createElement("canvas"); canvas.width = w; canvas.height = h;
      const ctx = canvas.getContext("2d");
      const tex = new T.CanvasTexture(canvas); tex.encoding = T.sRGBEncoding; tex.anisotropy = 4;
      return { canvas, ctx, tex, w, h };
    }

    // ---------- cahaya ----------
    scene.add(new T.HemisphereLight(0xcfdcff, 0x3b3347, 0.78));
    const sun = new T.DirectionalLight(0xfff1dc, 0.85);
    sun.position.set(9, 18, 12);
    sun.castShadow = true;
    sun.shadow.mapSize.set(1024, 1024);
    Object.assign(sun.shadow.camera, { left: -12, right: 12, top: 11, bottom: -11, near: 1, far: 50 });
    sun.shadow.bias = -0.0006;
    scene.add(sun);
    const warm = new T.PointLight(0xffd9a0, 0.45, 20); warm.position.set(0, 4.2, 0.5); scene.add(warm);

    // ---------- ruangan ----------
    const room = new T.Group(); scene.add(room);
    const floorTex = (() => {
      const c = canvasTex(128, 128), x = c.ctx;
      x.fillStyle = "#6b7488"; x.fillRect(0, 0, 128, 128);
      x.fillStyle = "#737d92"; x.fillRect(0, 0, 64, 64); x.fillRect(64, 64, 64, 64);
      x.strokeStyle = "#5a6377"; x.lineWidth = 2; x.strokeRect(1, 1, 126, 126); x.beginPath(); x.moveTo(64, 0); x.lineTo(64, 128); x.moveTo(0, 64); x.lineTo(128, 64); x.stroke();
      c.tex.wrapS = c.tex.wrapT = T.RepeatWrapping; c.tex.repeat.set(ROOM_W / 2, ROOM_D / 2); c.tex.anisotropy = 8;
      c.tex.needsUpdate = true;
      return c.tex;
    })();
    const floor = new T.Mesh(new T.PlaneGeometry(ROOM_W, ROOM_D), new T.MeshLambertMaterial({ map: floorTex }));
    floor.rotation.x = -Math.PI / 2; floor.receiveShadow = true; room.add(floor);
    box(ROOM_W + 0.5, 0.4, ROOM_D + 0.5, M(0x1e2330), 0, -0.2, 0, room, true);
    const rug = new T.Mesh(new T.CircleGeometry(3.2, 44), M(0x4a3a63)); rug.rotation.x = -Math.PI / 2; rug.position.set(0, 0.012, 0.4); rug.scale.set(1.7, 1, 0.55); rug.receiveShadow = true; room.add(rug);

    const WH = 5.6, WZ = -ROOM_D / 2 - 0.12, WX = -ROOM_W / 2 - 0.12;
    box(ROOM_W + 0.4, WH, 0.25, M(0x424b63), 0, WH / 2, WZ, room);
    box(0.25, WH, ROOM_D + 0.4, M(0x394159), WX, WH / 2, 0, room);
    box(ROOM_W + 0.4, 0.24, 0.3, M(0x262c3d), 0, 0.12, WZ + 0.17, room); box(0.3, 0.24, ROOM_D + 0.4, M(0x262c3d), WX + 0.17, 0.12, 0, room);
    box(ROOM_W + 0.5, 0.14, 0.34, M(0xd8b45c), 0, WH + 0.02, WZ + 0.02, room, true);
    box(0.34, 0.14, ROOM_D + 0.5, M(0xd8b45c), WX + 0.02, WH + 0.02, 0, room, true);
    const BZ = -ROOM_D / 2 + 0.05, LX = -ROOM_W / 2 + 0.05;                    // permukaan dinding dalam

    // dua jendela di dinding belakang
    const winTex = (() => {
      const c = canvasTex(256, 192), x = c.ctx, g = x.createLinearGradient(0, 0, 0, 192);
      g.addColorStop(0, "#2d5b94"); g.addColorStop(0.7, "#e0a86a"); g.addColorStop(1, "#c98a5a");
      x.fillStyle = g; x.fillRect(0, 0, 256, 192);
      x.fillStyle = "#fff3c4"; x.beginPath(); x.arc(190, 120, 18, 0, 7); x.fill();
      x.fillStyle = "#1c2433"; [[20, 140, 38, 52], [62, 120, 30, 72], [100, 150, 40, 42], [150, 132, 26, 60], [210, 150, 36, 42]].forEach(r => x.fillRect(r[0], r[1], r[2], r[3]));
      c.tex.needsUpdate = true; return c.tex;
    })();
    [-5.6, 5.6].forEach(wx => {
      box(3.0, 2.3, 0.12, M(0x1a1e27), wx, 3.0, BZ + 0.06, room, true);
      const win = new T.Mesh(new T.PlaneGeometry(2.7, 2.0), new T.MeshBasicMaterial({ map: winTex })); win.position.set(wx, 3.0, BZ + 0.14); room.add(win);
      box(0.08, 2.0, 0.06, M(0x1a1e27), wx, 3.0, BZ + 0.16, room, true); box(2.7, 0.08, 0.06, M(0x1a1e27), wx, 3.0, BZ + 0.16, room, true);
    });

    // papan nama perusahaan (dinding kiri, besar)
    const sign = canvasTex(512, 128);
    const signMesh = new T.Mesh(new T.PlaneGeometry(4.4, 1.1), new T.MeshBasicMaterial({ map: sign.tex }));
    signMesh.position.set(LX + 0.06, 4.1, 1.2); signMesh.rotation.y = Math.PI / 2; room.add(signMesh);
    function drawSign(name) {
      const x = sign.ctx; x.fillStyle = "#1b1608"; x.fillRect(0, 0, 512, 128);
      x.strokeStyle = "#d8b45c"; x.lineWidth = 8; x.strokeRect(6, 6, 500, 116);
      let fs = 60; x.font = "bold " + fs + "px Georgia, serif";
      while (x.measureText(name).width > 440 && fs > 18) { fs -= 2; x.font = "bold " + fs + "px Georgia, serif"; }
      x.fillStyle = "#d8b45c"; x.textAlign = "center"; x.textBaseline = "middle"; x.fillText(name, 256, 68);
      sign.tex.needsUpdate = true;
    }
    drawSign("MIXYY AI");

    // TV harga BESAR di dinding belakang tengah (tap untuk zoom)
    const tv = canvasTex(768, 432);
    box(6.2, 3.5, 0.14, M(0x0c0e13), 0, 3.85, BZ + 0.08, room, true);
    const tvMesh = new T.Mesh(new T.PlaneGeometry(5.9, 3.2), new T.MeshBasicMaterial({ map: tv.tex })); tvMesh.position.set(0, 3.85, BZ + 0.17); tvMesh.userData.role = "tv"; room.add(tvMesh);
    let live = { price: null, prev: null, pos: [] };
    function drawTV() {
      const x = tv.ctx, W = 768, H = 432; x.textBaseline = "middle";
      x.fillStyle = "#0b1018"; x.fillRect(0, 0, W, H);
      x.fillStyle = "#1b2433"; x.fillRect(0, 0, W, 64);
      x.fillStyle = "#d8b45c"; x.font = "bold 40px system-ui,sans-serif"; x.textAlign = "left"; x.fillText("XAU/USD", 26, 34);
      x.fillStyle = "#8f98a8"; x.font = "28px system-ui,sans-serif"; x.textAlign = "right"; x.fillText(new Date().toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit" }), W - 26, 34);
      const p = live.price, up = live.prev == null || p >= live.prev;
      x.textAlign = "left"; x.fillStyle = p ? (up ? "#4cc2a3" : "#ef7b62") : "#59627a";
      x.font = "bold 128px system-ui,sans-serif"; x.fillText(p ? p.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : "--", 26, 150);
      x.font = "bold 70px system-ui,sans-serif"; if (p) x.fillText(up ? "\u25B2" : "\u25BC", W - 100, 150);
      x.fillStyle = "#151c29"; x.fillRect(20, 214, W - 40, 198);
      const op = (live.pos || []).filter(q => q.status === "OPEN" && q.pips != null)[0];
      if (op) {
        const col = op.pips >= 0 ? "#4cc2a3" : "#ef7b62";
        x.textAlign = "left"; x.fillStyle = op.side === "BUY" ? "#4cc2a3" : "#ef7b62"; x.font = "bold 46px system-ui,sans-serif"; x.fillText(op.side + "  @ " + op.entry.toFixed(2), 42, 252);
        x.fillStyle = col; x.font = "bold 92px system-ui,sans-serif"; x.fillText((op.pips >= 0 ? "+" : "") + op.pips.toFixed(1) + " pips", 42, 322);
        x.textAlign = "right"; x.font = "bold 50px system-ui,sans-serif"; x.fillText((op.total_pnl >= 0 ? "+$" : "-$") + Math.abs(op.total_pnl).toFixed(2), W - 42, 252);
        x.fillStyle = "#8f98a8"; x.font = "28px system-ui,sans-serif"; x.textAlign = "left";
        x.fillText("SL " + (op.to_sl_pips != null ? op.to_sl_pips.toFixed(1) : "-") + " pips", 42, 392);
        x.textAlign = "right"; x.fillText((op.next_tp || "TP") + " " + (op.to_tp_pips != null ? op.to_tp_pips.toFixed(1) : "-") + " pips lagi", W - 42, 392);
      } else {
        const pend = (live.pos || [])[0];
        x.textAlign = "left"; x.fillStyle = "#8f98a8"; x.font = "bold 44px system-ui,sans-serif";
        x.fillText(pend ? "Menunggu entry " + pend.side : "Tidak ada posisi aktif", 42, 270);
        x.font = "32px system-ui,sans-serif"; x.fillText(pend ? "@ " + pend.entry.toFixed(2) + (pend.to_entry_pips != null ? "  \u00b7  jarak " + pend.to_entry_pips.toFixed(1) + " pips" : "") : "Tim sedang memantau pasar", 42, 340);
      }
      tv.tex.needsUpdate = true;
    }
    drawTV();

    // jam dinding (dinding kiri)
    const clock = new T.Group(); clock.position.set(LX + 0.08, 4.5, -3.4); clock.rotation.y = Math.PI / 2; room.add(clock);
    cyl(0.45, 0.45, 0.08, M(0xe9e4d2), 0, 0, 0, clock, 24).rotation.x = Math.PI / 2;
    const hH = box(0.05, 0.24, 0.03, M(0x222222), 0, 0.11, 0.06, new T.Group(), true), hM = box(0.035, 0.34, 0.03, M(0x222222), 0, 0.16, 0.07, new T.Group(), true);
    const hHg = new T.Group(), hMg = new T.Group(); hHg.add(hH); hMg.add(hM); clock.add(hHg); clock.add(hMg);

    // papan tulis (dinding kiri)
    box(0.08, 1.6, 2.6, M(0xeeeeee), LX + 0.08, 2.1, -1.2, room);
    box(0.1, 1.7, 2.7, M(0x8a8f9c), LX + 0.04, 2.1, -1.2, room, true);
    for (let i = 0; i < 5; i++) box(0.02, 0.04, 0.5 + Math.random() * 0.9, M([0x4cc2a3, 0xef7b62, 0x6aa9ff][i % 3]), LX + 0.14, 2.6 - i * 0.22, -1.6 + Math.random() * 0.3, room, true);
    // rak buku (dinding belakang, di antara meja)
    box(2.0, 2.0, 0.5, M(0x5e432b), 2.4, 1.0, BZ + 0.3, room);
    for (let i = 0; i < 4; i++) for (let j = 0; j < 5; j++) box(0.3, 0.34, 0.3, M([0xd8b45c, 0x6aa9ff, 0xef7b62, 0x4cc2a3, 0xc38bff][(i + j) % 5]), 1.7 + j * 0.34, 0.4 + i * 0.45, BZ + 0.58, room, true);
    // dispenser air
    { const g = new T.Group(); g.position.set(-7.4, 0, 4.4); room.add(g);
      box(0.5, 1.0, 0.5, M(0xdfe6f0), 0, 0.5, 0, g); cyl(0.2, 0.2, 0.5, M(0x6aa9ff, { transparent: true, opacity: 0.8 }), 0, 1.3, 0, g, 16); box(0.12, 0.1, 0.14, M(0xef7b62), 0.28, 0.75, 0, g, true); }
    // mesin kopi
    { const g = new T.Group(); g.position.set(7.4, 0, -1.2); room.add(g);
      box(0.8, 0.8, 1.0, M(0x6a4a2a), 0, 0.4, 0, g); box(0.5, 0.55, 0.5, M(0x20242d), 0, 1.08, 0, g); sph(0.05, M(0xef7b62), -0.2, 1.2, 0.26, g, 8); }
    // sofa kecil + meja (sudut depan kanan, pemanis)
    { const g = new T.Group(); g.position.set(7.0, 0, 2.2); g.rotation.y = -Math.PI / 2; room.add(g);
      box(1.8, 0.4, 0.8, M(0x5a4a7a), 0, 0.3, 0, g); box(1.8, 0.5, 0.2, M(0x4d3f6a), 0, 0.7, -0.3, g); box(0.2, 0.3, 0.8, M(0x4d3f6a), -0.9, 0.55, 0, g); box(0.2, 0.3, 0.8, M(0x4d3f6a), 0.9, 0.55, 0, g); }
    function plant(x, z, s) { const g = new T.Group(); g.position.set(x, 0, z); g.scale.setScalar(s || 1); room.add(g);
      cyl(0.3, 0.24, 0.5, M(0x6a4a2a), 0, 0.25, 0, g); sph(0.4, M(0x2f7d4f), 0, 0.85, 0, g, 10); sph(0.3, M(0x3a9a60), 0.2, 1.1, 0.1, g, 8); sph(0.26, M(0x3a9a60), -0.2, 1.05, -0.1, g, 8); }
    plant(7.4, 4.8, 1.2); plant(-7.4, -5.4, 1.1); plant(7.4, -5.4, 1.1); plant(-7.4, 2.6, 0.9);

    // jalur data (lampu lantai) antar meja
    const FLOW = [
      [[-4.8, -1.2], [0, -1.2]],
      [[0, -1.2], [4.8, -1.2]],
      [[4.8, -1.2], [4.8, 0.4], [0, 0.4], [0, 4.4], [-2.4, 4.4]]
    ];
    const flowMats = [], flowCurves = [];
    FLOW.forEach((pts, i) => {
      const mat = new T.MeshBasicMaterial({ color: 0x3a4152 }); flowMats.push(mat);
      let len = 0; const segs = [];
      for (let k = 0; k < pts.length - 1; k++) {
        const a = pts[k], b = pts[k + 1], l = Math.hypot(b[0] - a[0], b[1] - a[1]); segs.push({ a, b, l, s0: len }); len += l;
        const m = new T.Mesh(new T.PlaneGeometry(l + 0.08, 0.1), mat); m.rotation.x = -Math.PI / 2;
        m.rotation.z = Math.atan2(b[1] - a[1], b[0] - a[0]) * -1; m.position.set((a[0] + b[0]) / 2, 0.02, (a[1] + b[1]) / 2); room.add(m);
      }
      flowCurves.push({ segs, len });
    });
    const packet = new T.Mesh(new T.SphereGeometry(0.2, 14, 10), new T.MeshBasicMaterial({ color: 0xffd36b })); packet.visible = false; scene.add(packet);
    const packetGlow = new T.PointLight(0xffd36b, 0.9, 5); packet.add(packetGlow);
    function flowPoint(ci, t) {
      const c = flowCurves[ci], d = t * c.len; let s = c.segs[c.segs.length - 1];
      for (const q of c.segs) if (d <= q.s0 + q.l) { s = q; break; }
      const u = clamp((d - s.s0) / s.l, 0, 1);
      return [lerp(s.a[0], s.b[0], u), lerp(s.a[1], s.b[1], u)];
    }

    // ---------- meja + monitor ----------
    const desks = {};
    const SCR = {};
    function drawScreen(role, t, working, info) {
      const s = SCR[role], x = s.ctx, w = s.w, h = s.h;
      if (role === "technical") {
        x.fillStyle = "#0b1620"; x.fillRect(0, 0, w, h);
        x.strokeStyle = "#16283a"; x.lineWidth = 1; for (let i = 1; i < 6; i++) { x.beginPath(); x.moveTo(0, i * h / 6); x.lineTo(w, i * h / 6); x.stroke(); }
        const cs = s.candles; if (working && t - s.last > 0.35) { s.last = t; const l = cs[cs.length - 1]; const o = l.c, c = clamp(o + (Math.random() - 0.5) * 36, 20, h - 20); cs.push({ o, c, h: Math.max(o, c) + Math.random() * 12, l: Math.min(o, c) - Math.random() * 12 }); cs.shift(); }
        const cw = w / cs.length;
        cs.forEach((k, i) => { const up = k.c < k.o; x.strokeStyle = x.fillStyle = up ? "#4cc2a3" : "#ef7b62"; x.beginPath(); x.moveTo(i * cw + cw / 2, k.h); x.lineTo(i * cw + cw / 2, k.l); x.stroke(); x.fillRect(i * cw + 3, Math.min(k.o, k.c), cw - 6, Math.max(3, Math.abs(k.o - k.c))); });
        if (working) { x.fillStyle = "#ffd36b"; x.fillRect(0, cs[cs.length - 1].c, w, 1.5); }
      } else if (role === "fundamental") {
        x.fillStyle = "#0b1220"; x.fillRect(0, 0, w, h);
        const cx = 62, cy = h / 2, r = 44; x.strokeStyle = "#6aa9ff"; x.lineWidth = 2; x.beginPath(); x.arc(cx, cy, r, 0, 7); x.stroke();
        for (let i = 0; i < 3; i++) { const a = r * Math.abs(Math.cos(t * (working ? 1.4 : 0.3) + i * 1.05)); x.beginPath(); x.ellipse(cx, cy, Math.max(a, 2), r, 0, 0, 7); x.stroke(); }
        x.beginPath(); x.moveTo(cx - r, cy); x.lineTo(cx + r, cy); x.stroke();
        for (let i = 0; i < 5; i++) { const ww = 70 + ((Math.sin(t * (working ? 2 : 0.4) + i * 1.7) + 1) * 40); x.fillStyle = i % 2 ? "#9db9e8" : "#6aa9ff"; x.fillRect(128, 22 + i * 26, ww, 12); }
      } else if (role === "execution") {
        x.fillStyle = "#17130a"; x.fillRect(0, 0, w, h);
        const side = info && info.side;
        x.fillStyle = side === "SELL" ? "#3a2a26" : "#4cc2a3"; x.fillRect(14, 14, 108, 44); x.fillStyle = side === "BUY" ? "#2a3a36" : "#ef7b62"; x.fillRect(134, 14, 108, 44);
        x.fillStyle = "#0b0b0b"; x.font = "bold 22px system-ui"; x.textAlign = "center"; x.textBaseline = "middle"; x.fillText("BUY", 68, 37); x.fillText("SELL", 188, 37);
        x.textAlign = "left"; x.fillStyle = "#d8b45c";
        const lines = info && info.entry ? ["Entry " + info.entry, "SL " + info.sl, "TP1 " + info.tp1] : ["Menunggu setup...", "", ""];
        lines.forEach((l, i) => { x.font = "bold 20px system-ui"; x.fillText(l, 18, 86 + i * 26 + (working ? Math.sin(t * 8 + i) * 1.5 : 0)); });
      } else if (role === "review") {
        x.fillStyle = "#1c1410"; x.fillRect(0, 0, w, h);
        for (let i = 0; i < 5; i++) { const ok = i % 3 !== 0; x.fillStyle = ok ? "#4cc2a3" : "#ef7b62"; x.font = "bold 26px system-ui"; x.textAlign = "left"; x.textBaseline = "middle"; x.fillText(ok ? "\u2713" : "\u2717", 16, 26 + i * 28); x.fillStyle = "#ffb59c"; x.fillRect(52, 18 + i * 28, 80 + ((Math.sin(t * (working ? 2 : 0.3) + i * 1.9) + 1) * 55), 12); }
      } else {
        x.fillStyle = "#150f1e"; x.fillRect(0, 0, w, h);
        for (let i = 0; i < 8; i++) { const base = 30 + ((i * 37) % 70); const hh = base + (working ? (Math.sin(t * 3 + i) + 1) * 22 : 18); x.fillStyle = i % 2 ? "#c38bff" : "#a569e8"; x.fillRect(18 + i * 29, h - 14 - hh, 20, hh); }
        x.fillStyle = "#ffffff55"; x.fillRect(10, h - 14, w - 20, 2);
      }
      s.tex.needsUpdate = true;
    }
    function buildDesk(role) {
      const g = new T.Group(); g.position.set(DESK[role].x, 0, DESK[role].z); room.add(g);
      const wood = M(0x8a6844), dark = M(0x4b3522), metal = M(0x2a2f3a);
      box(2.4, 0.08, 1.15, wood, 0, 0.75, 0, g);
      box(0.08, 0.75, 1.0, dark, -1.12, 0.375, 0, g); box(0.08, 0.75, 1.0, dark, 1.12, 0.375, 0, g); box(2.2, 0.5, 0.05, dark, 0, 0.5, -0.48, g);
      box(0.5, 0.45, 0.9, dark, 0.8, 0.48, 0, g);
      // monitor (layar menghadap +z)
      const s = canvasTex(256, 160); SCR[role] = Object.assign(s, { candles: [], last: 0 });
      if (role === "technical") { let c = 80; for (let i = 0; i < 18; i++) { const o = c, cl = clamp(o + (Math.random() - 0.5) * 36, 20, 140); SCR[role].candles.push({ o, c: cl, h: Math.max(o, cl) + 6, l: Math.min(o, cl) - 6 }); c = cl; } }
      box(1.15, 0.72, 0.07, metal, 0, 1.2, -0.25, g); box(0.1, 0.25, 0.1, metal, 0, 0.9, -0.25, g); box(0.5, 0.04, 0.3, metal, 0, 0.8, -0.25, g);
      const scr = new T.Mesh(new T.PlaneGeometry(1.05, 0.62), new T.MeshBasicMaterial({ map: s.tex })); scr.position.set(0, 1.2, -0.21); g.add(scr);
      // keyboard + mouse + mug
      box(0.7, 0.03, 0.22, M(0x1a1e27), -0.05, 0.8, 0.3, g); box(0.12, 0.03, 0.18, M(0x1a1e27), 0.5, 0.8, 0.3, g, true);
      cyl(0.07, 0.06, 0.12, M(0xe8e8f0), 0.95, 0.85, 0.2, g, 10);
      if (role === "technical") { cyl(0.12, 0.1, 0.18, M(0x6a4a2a), -0.95, 0.88, -0.1, g, 10); sph(0.17, M(0x2f7d4f), -0.95, 1.1, -0.1, g, 8); }
      if (role === "execution") { box(0.35, 0.04, 0.45, M(0xf2eedf), -0.9, 0.81, 0.1, g, true); box(0.35, 0.04, 0.45, M(0xe4dfcb), -0.88, 0.85, 0.12, g, true); }
      if (role === "review") { box(0.45, 0.06, 0.34, M(0xff8f6b), -0.85, 0.81, 0.1, g, true); box(0.42, 0.05, 0.3, M(0xf2eedf), -0.85, 0.86, 0.1, g, true); box(0.4, 0.05, 0.3, M(0x6aa9ff), -0.85, 0.91, 0.1, g, true); }
      if (role === "report") { box(0.5, 0.05, 0.38, M(0x20242d), -0.85, 0.81, 0.1, g, true); box(0.5, 0.03, 0.34, M(0xc38bff), -0.85, 0.85, 0.1, g, true); }
      // kursi
      const chair = new T.Group(); chair.position.set(0, 0, SEAT_Z); g.add(chair);
      const chBase = { x: 0, z: SEAT_Z };
      cyl(0.05, 0.05, 0.42, metal, 0, 0.22, 0, chair, 8); box(0.62, 0.09, 0.58, M(0x2f3646), 0, 0.46, 0, chair); box(0.6, 0.62, 0.08, M(0x2f3646), 0, 0.82, 0.31, chair);
      for (let i = 0; i < 5; i++) { const a = i * Math.PI * 2 / 5; box(0.34, 0.04, 0.05, metal, Math.cos(a) * 0.17, 0.05, Math.sin(a) * 0.17, chair, true).rotation.y = -a; }
      desks[role] = { g, chair, seat: new T.Vector3(DESK[role].x, 0, DESK[role].z + SEAT_Z), chBase };
    }
    ROLES.forEach(buildDesk);

    // ---------- karakter ----------
    const agents = {};
    const pickables = [];
    function makeAgent(role) {
      const L = LOOK[role];
      const shirtMat = M(0x4cc2a3), skinMat = M(L.skin), hairMat = M(L.hair), pantsMat = M(L.pants), shoeMat = M(0x151820);
      const root = new T.Group(); scene.add(root);
      const body = new T.Group(); root.add(body);
      box(0.44, 0.54, 0.26, shirtMat, 0, 0.3, 0, body).userData.role = role;
      box(0.46, 0.12, 0.28, pantsMat, 0, 0.02, 0, body);
      const head = new T.Group(); head.position.set(0, 0.72, 0); body.add(head);
      sph(0.17, skinMat, 0, 0.16, 0, head, 18).userData.role = role;
      const hair = sph(0.18, hairMat, 0, 0.18, -0.025, head, 16); hair.scale.set(1.04, 1.02, 1.04);
      hair.geometry.dispose(); hair.geometry = new T.SphereGeometry(0.18, 18, 12, 0, Math.PI * 2, 0, Math.PI * 0.62);
      if (L.style === "long") box(0.34, 0.3, 0.1, hairMat, 0, 0.0, -0.13, head);
      if (L.style === "bun") sph(0.08, hairMat, 0, 0.36, -0.1, head, 8);
      const eyeMat = M(0x1a1a1a);
      sph(0.022, eyeMat, -0.06, 0.18, 0.155, head, 6); sph(0.022, eyeMat, 0.06, 0.18, 0.155, head, 6);
      box(0.06, 0.014, 0.01, M(0x7a3b2e), 0, 0.09, 0.168, head, true);
      function arm(side) {
        const sh = new T.Group(); sh.position.set(side * 0.28, 0.5, 0); body.add(sh);
        box(0.11, 0.3, 0.11, shirtMat, 0, -0.15, 0, sh);
        const el = new T.Group(); el.position.set(0, -0.3, 0); sh.add(el);
        box(0.09, 0.28, 0.09, skinMat, 0, -0.14, 0, el); sph(0.058, skinMat, 0, -0.3, 0, el, 8);
        return { sh, el };
      }
      function leg(side) {
        const hip = new T.Group(); hip.position.set(side * 0.11, -0.02, 0); body.add(hip);
        box(0.15, 0.45, 0.15, pantsMat, 0, -0.225, 0, hip);
        const knee = new T.Group(); knee.position.set(0, -0.45, 0); hip.add(knee);
        box(0.13, 0.4, 0.13, pantsMat, 0, -0.2, 0, knee); box(0.14, 0.07, 0.25, shoeMat, 0, -0.42, 0.05, knee);
        return { hip, knee };
      }
      const A = { L: arm(-1), R: arm(1) }, Lg = { L: leg(-1), R: leg(1) };
      root.traverse(o => { if (o.isMesh && o.userData.role === role) pickables.push(o); });
      // hit area besar supaya gampang di-tap
      const hit = new T.Mesh(new T.CylinderGeometry(0.5, 0.5, 1.9, 8), new T.MeshBasicMaterial({ visible: false })); hit.position.y = 0.95; hit.userData.role = role; root.add(hit); pickables.push(hit);
      const seat = desks[role].seat;
      root.position.copy(seat); root.rotation.y = Math.PI;
      const a = {
        role, root, body, head, A, Lg, shirtMat, sit: 1, yaw: Math.PI, state: "seated", path: [], pi: 0, pathHome: false,
        working: false, hasBubble: false, idleT: 4 + Math.random() * 8 + ROLES.indexOf(role) * 2.5, action: null, actT: 0, actDur: 0,
        poiT: 0, phase: Math.random() * 6, look: 0, swivel: 0, chairSlide: 0, speed: 1.5, face: Math.PI, tmpHeading: Math.PI, name: "", color: ""
      };
      return a;
    }
    ROLES.forEach(r => { agents[r] = makeAgent(r); });

    // ---------- pose ----------
    function poseSeated(a, t, dt) {
      const working = a.working, s = a.sit;
      const hipY = lerp(0.96, 0.53, s);
      a.body.position.y = hipY + Math.sin(t * 1.6 + a.phase) * 0.004 * s;
      Object.values(a.Lg).forEach(l => { l.hip.rotation.x = lerp(0, -Math.PI / 2, s); l.knee.rotation.x = lerp(0, Math.PI / 2, s); });
      // lengan: posisi mengetik / diam di meja
      const type = working ? Math.sin(t * 15 + a.phase) : 0, type2 = working ? Math.sin(t * 15 + a.phase + 2.2) : 0;
      const baseSh = lerp(-0.1, -0.78, s), baseEl = lerp(-0.1, -0.85, s);
      a.A.L.sh.rotation.set(baseSh + type * 0.06, 0, 0.04); a.A.R.sh.rotation.set(baseSh + type2 * 0.06, 0, -0.04);
      a.A.L.el.rotation.set(baseEl + type * 0.14, 0, 0); a.A.R.el.rotation.set(baseEl + type2 * 0.14, 0, 0);
      a.head.rotation.set(0.07 + (working ? Math.sin(t * 2.4 + a.phase) * 0.05 : Math.sin(t * 0.8 + a.phase) * 0.02), a.look + (working ? 0 : Math.sin(t * 0.5 + a.phase) * 0.12), 0);
      a.body.rotation.set(0, 0, 0);
    }
    function applyAction(a, t, dt) {
      if (!a.action) return;
      a.actT += dt; const u = clamp(a.actT / a.actDur, 0, 1), k = Math.sin(u * Math.PI);   // 0 -> 1 -> 0
      const e = Math.min(1, k * 2.2);
      if (a.action === "stretch") {
        [a.A.L, a.A.R].forEach(r => { r.sh.rotation.x = lerp(r.sh.rotation.x, -2.9, e); r.el.rotation.x = lerp(r.el.rotation.x, -0.15, e); r.sh.rotation.z = (r === a.A.L ? 1 : -1) * 0.25 * e; });
        a.body.rotation.x = -0.12 * e; a.head.rotation.x = -0.3 * e;
      } else if (a.action === "cheer") {
        [a.A.L, a.A.R].forEach((r, i) => { r.sh.rotation.x = lerp(r.sh.rotation.x, -2.8 + Math.sin(t * 14 + i * 3) * 0.25, e); r.el.rotation.x = lerp(r.el.rotation.x, -0.3, e); });
        a.body.position.y += Math.abs(Math.sin(t * 9)) * 0.04 * e;
      } else if (a.action === "coffee") {
        a.A.R.sh.rotation.x = lerp(a.A.R.sh.rotation.x, -1.45, e); a.A.R.el.rotation.x = lerp(a.A.R.el.rotation.x, -1.9, e); a.head.rotation.x = 0.05 - 0.1 * e * Math.sin(t * 4) * 0.3;
      } else if (a.action === "look") {
        a.look = a.lookDir * 1.0 * e; a.swivel = a.lookDir * 0.7 * e;
      }
      if (u >= 1) { a.action = null; a.look = 0; a.swivel = 0; a.idleT = 5 + Math.random() * 11; }
    }
    function poseWalk(a, t, moving) {
      const sw = moving ? Math.sin(a.phase) : 0, amp = a.speed > 2 ? 0.95 : 0.7;
      a.body.position.y = 0.96 + (moving ? Math.abs(Math.cos(a.phase)) * 0.035 : 0);
      a.Lg.L.hip.rotation.x = sw * amp; a.Lg.R.hip.rotation.x = -sw * amp;
      a.Lg.L.knee.rotation.x = Math.max(0, -sw) * 0.9; a.Lg.R.knee.rotation.x = Math.max(0, sw) * 0.9;
      a.A.L.sh.rotation.set(-sw * amp * 0.8, 0, 0.05); a.A.R.sh.rotation.set(sw * amp * 0.8, 0, -0.05);
      a.A.L.el.rotation.set(-0.25, 0, 0); a.A.R.el.rotation.set(-0.25, 0, 0);
      a.head.rotation.set(0, 0, 0); a.body.rotation.set(0, 0, 0);
    }

    // ---------- logika gerak ----------
    function nearestNodeName(p) { let best = null, bd = 1e9; for (const k in NODES) { const d = Math.hypot(NODES[k][0] - p.x, NODES[k][1] - p.z); if (d < bd) { bd = d; best = k; } } return best; }
    function startWalk(a, nodes, tail) {
      a.path = nodes.map(n => new T.Vector3(NODES[n][0], 0, NODES[n][1])); a.pi = 0; a.tailAction = tail || null;
    }
    function leaveSeat(a, targetNode, poi) {
      a.state = "standing"; a.stT = 0; a.poi = poi || null; a.destNode = targetNode;
      a.chairDir = desks[a.role].g.position.x < 0 ? -1 : 1;
    }
    function goHome(a) {
      const from = nearestNodeName(a.root.position), ex = EXIT[a.role];
      const nodes = bfs(from, ex);
      a.path = nodes.map(n => new T.Vector3(NODES[n][0], 0, NODES[n][1])); a.path.push(desks[a.role].seat.clone());
      a.pi = 0; a.state = "walking"; a.homing = true; a.poi = null;
    }
    function pickIdle(a) {
      const r = Math.random();
      if (!a.hasBubble && r < 0.5) {
        const others = ROLES.filter(x => x !== a.role && agents[x].state === "seated");
        if (others.length && Math.random() < 0.3) { const o = others[(Math.random() * others.length) | 0]; return leaveSeat(a, EXIT[o], { yaw: null, what: "ngobrol", face: o }); }
        const p = POIS[(Math.random() * POIS.length) | 0]; return leaveSeat(a, p.node, p);
      }
      a.action = ["stretch", "look", "coffee", "stretch", "look"][(Math.random() * 5) | 0]; a.actT = 0; a.actDur = a.action === "look" ? 2.6 : 2.4; a.lookDir = Math.random() < 0.5 ? -1 : 1;
    }
    function updateAgent(a, t, dt) {
      const d = desks[a.role], root = a.root;
      if (a.state === "seated") {
        if (a.action) { /* aksi berjalan */ } else if (!a.working) { a.idleT -= dt; if (a.idleT <= 0) pickIdle(a); }
        if (a.working && a.action) { a.action = null; a.look = 0; a.swivel = 0; }
        poseSeated(a, t, dt); applyAction(a, t, dt);
        const targetYaw = Math.PI + a.swivel;
        a.yaw = lerp(a.yaw, targetYaw, 0.2); root.rotation.y = a.yaw; root.position.copy(d.seat);
        d.chair.rotation.y = a.swivel * 0.9; d.chair.position.set(0, 0, SEAT_Z); a.chairSlide = 0;
        a.phase += dt * 6;
      } else if (a.state === "standing") {
        a.stT += dt; const u = clamp(a.stT / 0.55, 0, 1); a.sit = 1 - ease(u);
        d.chair.position.x = a.chairDir * 0.9 * ease(u); d.chair.rotation.y = a.chairDir * 0.5 * ease(u);
        poseSeated(a, t, dt); root.position.copy(d.seat);
        if (u >= 1) { a.sit = 0; a.state = "walking"; a.homing = false; startWalk(a, bfs(EXIT[a.role], a.destNode)); a.path.unshift(new T.Vector3(NODES[EXIT[a.role]][0], 0, NODES[EXIT[a.role]][1])); }
      } else if (a.state === "walking") {
        const tgt = a.path[a.pi];
        if (!tgt) { a.state = a.homing ? "sitting" : "poi"; a.stT = 0; a.poiT = 0; a.poiDur = 3 + Math.random() * 4; }
        else {
          const dx = tgt.x - root.position.x, dz = tgt.z - root.position.z, dist = Math.hypot(dx, dz);
          const sp = (a.working ? 2.6 : 1.5) * dt; a.speed = a.working ? 2.6 : 1.5;
          if (dist < sp + 0.02) { root.position.x = tgt.x; root.position.z = tgt.z; a.pi++; }
          else { root.position.x += dx / dist * sp; root.position.z += dz / dist * sp; a.tmpHeading = Math.atan2(dx, dz); }
          a.yaw += angDiff(a.yaw, a.tmpHeading) * Math.min(1, dt * 9); root.rotation.y = a.yaw;
          a.phase += dt * (a.working ? 12 : 8.5); poseWalk(a, t, true);
        }
        if (a.working && !a.homing) goHome(a);
      } else if (a.state === "poi") {
        a.poiT += dt;
        let fy = a.poi && a.poi.yaw != null ? a.poi.yaw : a.yaw;
        if (a.poi && a.poi.face) { const o = agents[a.poi.face].root.position; fy = Math.atan2(o.x - root.position.x, o.z - root.position.z); }
        a.yaw += angDiff(a.yaw, fy) * Math.min(1, dt * 6); root.rotation.y = a.yaw;
        poseWalk(a, t, false);
        // gerak kecil sesuai tempat
        const w = a.poi && a.poi.what;
        if (w === "kopi" || w === "minum") { a.A.R.sh.rotation.x = -1.35 - Math.sin(t * 3) * 0.1; a.A.R.el.rotation.x = -1.7; }
        else if (w === "papan") { a.A.R.sh.rotation.x = -1.2 + Math.sin(t * 5) * 0.25; a.A.R.el.rotation.x = -0.6; }
        else if (w === "ngobrol") { a.A.R.sh.rotation.x = -0.6 + Math.sin(t * 4) * 0.3; a.A.R.el.rotation.x = -1.0; a.head.rotation.x = Math.sin(t * 4) * 0.05; }
        else a.head.rotation.x = -0.1;
        a.phase += dt;
        if (a.poiT > a.poiDur || a.working) goHome(a);
      } else if (a.state === "sitting") {
        a.stT += dt; const u = clamp(a.stT / 0.55, 0, 1); a.sit = ease(u);
        root.position.copy(d.seat); a.yaw += angDiff(a.yaw, Math.PI) * Math.min(1, dt * 10); root.rotation.y = a.yaw;
        d.chair.position.x = a.chairDir * 0.9 * (1 - ease(u)); d.chair.rotation.y = a.chairDir * 0.5 * (1 - ease(u));
        poseSeated(a, t, dt);
        if (u >= 1) { a.sit = 1; a.state = "seated"; a.idleT = 6 + Math.random() * 10; }
      }
    }

    // ---------- overlay DOM (nama + bubble) ----------
    const ov = {};
    ROLES.forEach(r => {
      const chip = document.createElement("div"); chip.className = "chipn"; chip.style.cssText = "left:0;top:0;opacity:0";
      const bub = document.createElement("div"); bub.className = "bub hidden"; bub.dataset.role = r; bub.style.cssText = "left:0;top:0";
      bub.onclick = () => opts.onPick && opts.onPick(r);
      container.appendChild(chip); container.appendChild(bub); ov[r] = { chip, bub, last: "" };
    });
    const tmpV = new T.Vector3();
    function projectOverlays() {
      const W = container.clientWidth, H = container.clientHeight;
      ROLES.forEach(r => {
        const a = agents[r], o = ov[r];
        tmpV.set(0, a.state === "seated" || a.state === "standing" || a.state === "sitting" ? 1.0 + 0.55 * a.sit - 0.0 : 1.75, 0).add(a.root.position);
        tmpV.y = a.root.position.y + (a.body.position.y + 0.95);
        tmpV.project(camera);
        if (tmpV.z > 1) { o.chip.style.opacity = 0; o.bub.classList.add("hidden"); return; }
        const x = (tmpV.x * 0.5 + 0.5) * W, y = (-tmpV.y * 0.5 + 0.5) * H;
        o.chip.style.left = x + "px"; o.chip.style.top = (y - 38) + "px"; o.chip.style.opacity = 1;
        const bx = clamp(x, W * 0.23, W * 0.77);
        o.bub.style.left = bx + "px"; o.bub.style.top = (y - 46) + "px";
      });
    }

    // ---------- kontrol kamera (drag / pinch / wheel) + tap ----------
    const ptrs = new Map(); let downAt = null, pinch0 = 0, r0 = 0;
    cv.addEventListener("pointerdown", e => { cv.setPointerCapture(e.pointerId); ptrs.set(e.pointerId, { x: e.clientX, y: e.clientY }); downAt = { x: e.clientX, y: e.clientY, t: performance.now(), moved: 0 }; if (ptrs.size === 2) { const [p, q] = [...ptrs.values()]; pinch0 = Math.hypot(p.x - q.x, p.y - q.y); r0 = cam.rT; } cv.style.cursor = "grabbing"; });
    cv.addEventListener("pointermove", e => {
      const p = ptrs.get(e.pointerId); if (!p) return;
      const dx = e.clientX - p.x, dy = e.clientY - p.y; p.x = e.clientX; p.y = e.clientY;
      if (downAt) downAt.moved += Math.abs(dx) + Math.abs(dy);
      if (ptrs.size === 2) { const [a, b] = [...ptrs.values()]; const d = Math.hypot(a.x - b.x, a.y - b.y); if (pinch0) cam.rT = clamp(r0 * pinch0 / d, 8, 56); }
      else { cam.thT = clamp(cam.thT - dx * 0.006, -0.2, 1.4); cam.phT = clamp(cam.phT + dy * 0.005, 0.3, 1.1); }
    });
    function up(e) {
      ptrs.delete(e.pointerId); cv.style.cursor = "grab";
      if (downAt && downAt.moved < 8 && performance.now() - downAt.t < 500 && ptrs.size === 0) pick(e);
      if (ptrs.size < 2) pinch0 = 0; if (ptrs.size === 0) downAt = null;
    }
    cv.addEventListener("pointerup", up); cv.addEventListener("pointercancel", up);
    cv.addEventListener("wheel", e => { e.preventDefault(); cam.rT = clamp(cam.rT * (1 + Math.sign(e.deltaY) * 0.08), 8, 56); }, { passive: false });
    const ray = new T.Raycaster(), ndc = new T.Vector2();
    function pick(e) {
      const rc = cv.getBoundingClientRect(); ndc.set(((e.clientX - rc.left) / rc.width) * 2 - 1, -((e.clientY - rc.top) / rc.height) * 2 + 1);
      ray.setFromCamera(ndc, camera); const hits = ray.intersectObjects(pickables.concat([tvMesh]), false);
      if (!hits.length) return;
      const r = hits[0].object.userData.role;
      if (r === "tv") toggleFocusTV(); else if (opts.onPick) opts.onPick(r);
    }

    let tvFocus = false;
    function toggleFocusTV() {
      tvFocus = !tvFocus;
      if (tvFocus) { targetT.set(0, 3.6, -5.5); cam.thT = 0.12; cam.phT = 0.1; cam.rT = 11; }
      else resetView();
    }
    function resetView() { tvFocus = false; targetT.set(TARGET0[0], TARGET0[1], TARGET0[2]); cam.thT = 0.72; cam.phT = 0.6; cam.rT = fitRadius(); }

    // ---------- loop ----------
    let raf = 0, last = performance.now(), tAcc = 0, disposed = false, frames = 0, slowMs = 0, visible = true, running = null, flowT = 0, execInfo = null, lastScr = 0;
    const io = ("IntersectionObserver" in window) ? new IntersectionObserver(es => { visible = es[0].isIntersecting; }, { threshold: 0.02 }) : null; if (io) io.observe(container);
    function frame(now) {
      if (disposed) return; raf = requestAnimationFrame(frame);
      if (document.hidden || !visible) { last = now; return; }
      const dt = Math.min(0.06, (now - last) / 1000); last = now; tAcc += dt;
      // adaptif: kalau berat, turunkan kualitas
      frames++; slowMs += dt * 1000;
      if (frames === 90) { const avg = slowMs / frames; if (avg > 38 && pr > 1) { pr = 1; renderer.setPixelRatio(1); resize(); } if (avg > 55) { renderer.shadowMap.enabled = false; sun.castShadow = false; scene.traverse(o => { if (o.material) o.material.needsUpdate = true; }); } }
      ROLES.forEach(r => updateAgent(agents[r], tAcc, dt));
      // layar monitor
      if (now - lastScr > 110) { lastScr = now; ROLES.forEach(r => drawScreen(r, tAcc, agents[r].working, r === "execution" ? execInfo : null)); }
      // jam
      if (Math.floor(tAcc) % 5 === 0) { const n = new Date(); hHg.rotation.z = -((n.getHours() % 12) * 30 + n.getMinutes() / 2) * Math.PI / 180; hMg.rotation.z = -n.getMinutes() * 6 * Math.PI / 180; }
      // aliran data
      const stepIdx = running ? ["technical", "fundamental", "execution"].indexOf(running) : -1;
      flowMats.forEach((m, i) => m.color.setHex(stepIdx >= 0 && i <= stepIdx ? 0xd8b45c : 0x3a4152));
      if (stepIdx >= 0) { flowT = (flowT + dt * 0.45) % 1; const p = flowPoint(Math.min(stepIdx, 2), flowT); packet.visible = true; packet.position.set(p[0], 0.5 + Math.sin(flowT * 18) * 0.08, p[1]); }
      else packet.visible = false;
      placeCamera(); projectOverlays();
      renderer.render(scene, camera);
    }
    function resize() { const w = container.clientWidth || 400, h = container.clientHeight || 400; renderer.setSize(w, h); camera.aspect = w / h; camera.updateProjectionMatrix(); }
    const ro = ("ResizeObserver" in window) ? new ResizeObserver(() => { resize(); if (!tvFocus) cam.rT = fitRadius(); }) : null; if (ro) ro.observe(container);
    resize(); placeCamera(); raf = requestAnimationFrame(frame);

    // ---------- API ----------
    return {
      setCompany(name) { if (name !== this._name) { this._name = name; drawSign(name || "MIXYY AI"); } },
      setAgents(list) {
        list.forEach(x => {
          const a = agents[x.role]; if (!a) return;
          if (x.color && x.color !== a.color) { a.color = x.color; a.shirtMat.color.set(x.color); }
          a.working = x.status === "working"; a.hasBubble = !!x.showBubble; a.name = x.name;
          const o = ov[x.role], chipHtml = '<b><span class="dot ' + (a.working ? "working" : "idle") + '"></span>' + esc(x.name) + ' <small>\u00b7 ' + LABEL[x.role] + "</small></b>";
          if (o.chipHtml !== chipHtml) { o.chip.innerHTML = chipHtml; o.chipHtml = chipHtml; }
          const show = !!(x.bubble && x.showBubble);
          o.bub.classList.toggle("hidden", !show); o.bub.classList.toggle("work", a.working);
          if (show && o.last !== x.bubble) { o.bub.innerHTML = "<span>" + esc(x.bubble) + "</span>"; o.last = x.bubble; }
        });
      },
      setLive(l) { if (!l) return; live = { price: l.price, prev: l.prev, pos: l.positions || [] }; drawTV(); const p = live.pos.find(q => q.status === "OPEN") || live.pos[0]; execInfo = p ? { side: p.side, entry: p.entry.toFixed(2), sl: p.sl.toFixed(2), tp1: (p.tp1 != null ? p.tp1.toFixed(2) : "-") } : null; },
      setExecInfo(i) { execInfo = i; },
      setRunning(step) { running = step; },
      walkTo(role, i) { const a = agents[role], p = POIS[i % POIS.length]; if (a && a.state === "seated") leaveSeat(a, p.node, p); },
      cheer(role) { const a = agents[role]; if (a && a.state === "seated") { a.action = "cheer"; a.actT = 0; a.actDur = 2.2; } },
      resetView,
      focusTV: toggleFocusTV,
      dispose() { disposed = true; cancelAnimationFrame(raf); if (ro) ro.disconnect(); if (io) io.disconnect(); renderer.dispose(); scene.traverse(o => { if (o.geometry) o.geometry.dispose(); }); container.innerHTML = ""; },
      _debug: { agents, camera, cam, renderer }
    };
    function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }
  }

  window.Office3D = { supported, create };
})();
