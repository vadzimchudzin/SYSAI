/* SYSAI motion landing: the logo inside a particle sphere with agents on orbits, and the path of an object,
   where every stage (ТЗ, теги, ST, LD, экран) is assembled from particles and then comes into focus. Vanilla JS. */
(() => {
  const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v)), lerp = (a, b, t) => a + (b - a) * t;
  const smooth = x => x <= 0 ? 0 : x >= 1 ? 1 : x * x * (3 - 2 * x);
  const ease = x => x <= 0 ? 0 : x >= 1 ? 1 : 1 - Math.pow(1 - x, 3);
  const inOut = x => x < .5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2;
  const C1 = [243, 168, 162], C2 = [234, 154, 164], C3 = [187, 167, 232], C4 = [134, 172, 238];
  function brand(t) { /* 0..1 across the brand gradient */
    t = clamp(t, 0, 1); const st = [[0, C1], [.4, C2], [.68, C3], [1, C4]];
    for (let i = 1; i < st.length; i++) if (t <= st[i][0]) { const [a, ca] = st[i - 1], [b, cb] = st[i], k = (t - a) / (b - a); return [lerp(ca[0], cb[0], k), lerp(ca[1], cb[1], k), lerp(ca[2], cb[2], k)]; }
    return C4;
  }
  const fmt = n => String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ' ');

  /* ====================== 1. hero: a boiling surface that reaches for the cursor ====================== */
  (() => {
    const cv = $('#n-sphere'), stage = $('#n-stage'); if (!cv) return;
    const ctx = cv.getContext('2d'); let W = 0, H = 0, D = 1, HOR = 0, DEP = 0;
    const MONO = '"Geist Mono",ui-monospace,monospace', SANS = '"Geist",system-ui,sans-serif';
    const mob = () => W < 700;
    let NX = 150, NZ = 62, PT = [];
    /* --- value noise in 3D, for the boil --- */
    const PERM = new Uint8Array(512); { const p = [...Array(256).keys()]; for (let i = 255; i > 0; i--) { const j = (Math.random() * (i + 1)) | 0; [p[i], p[j]] = [p[j], p[i]]; } for (let i = 0; i < 512; i++) PERM[i] = p[i & 255]; }
    const hs = (x, y, z) => PERM[PERM[PERM[x & 255] + (y & 255)] + (z & 255)] / 127.5 - 1;
    const sm = t => t * t * (3 - 2 * t);
    function vn(x, y, z) { const X = Math.floor(x), Y = Math.floor(y), Z = Math.floor(z), u = sm(x - X), v = sm(y - Y), w = sm(z - Z);
      const a = lerp(hs(X, Y, Z), hs(X + 1, Y, Z), u), b = lerp(hs(X, Y + 1, Z), hs(X + 1, Y + 1, Z), u), c = lerp(hs(X, Y, Z + 1), hs(X + 1, Y, Z + 1), u), d = lerp(hs(X, Y + 1, Z + 1), hs(X + 1, Y + 1, Z + 1), u);
      return lerp(lerp(a, b, v), lerp(c, d, v), w); }

    function grid() { NX = mob() ? 86 : 150; NZ = mob() ? 44 : 62; PT = [];
      for (let k = 0; k < NZ; k++) for (let i = 0; i < NX; i++) PT.push({ u: (i + (k % 2) * .5) / (NX - 1), z: k / (NZ - 1), j: Math.random() * 6.283, s0: .7 + Math.random() * .6, bx: 0, by: 0, x: 0, y: 0 }); }
    /* perspective of the plane: z=0 far edge (horizon), z=1 near edge */
    const sc = z => .42 + .58 * z;
    const sy = z => HOR + DEP * Math.pow(z, 1.55);
    const sx = (u, z) => W / 2 + (u - .5) * W * 1.55 * sc(z);
    const toUZ = (x, y) => { const z = clamp(Math.pow(clamp((y - HOR) / DEP, 0, 1), 1 / 1.55), 0, 1); return [(x - W / 2) / (W * 1.55 * sc(z)) + .5, z]; };
    function size() { const b = stage.getBoundingClientRect(); D = Math.min(2, devicePixelRatio || 1); W = b.width; H = b.height; cv.width = W * D; cv.height = H * D; HOR = H * .5; DEP = H * .56; grid(); }
    size(); addEventListener('resize', size);

    /* --- ripples, in plane units so they keep the perspective --- */
    const RIP = []; /* {u,z,t0,a} */
    function ripple(u, z, a) { if (RIP.length > 12) RIP.shift(); RIP.push({ u, z, t0: T, a }); }
    /* --- agents float on the surface --- */
    const AG = [
      { n: 'Слух', s: 'речь в текст', t: 'var(--lx-blue)', u: .1, z: .3 }, { n: 'Кто говорит', s: 'голоса по памяти', t: 'var(--lx-violet)', u: .9, z: .28 },
      { n: 'Секретарь', s: 'протокол и задачи', t: 'var(--lx-coral)', u: .26, z: .66 }, { n: 'Ассистент', s: 'сроки в Telegram', t: 'var(--lx-amber)', u: .76, z: .64 },
      { n: 'Инженер ПЛК', s: 'код ST и LD', t: 'var(--lx-coral)', u: .42, z: .78, st: 'пишет' }, { n: 'Экраны', s: 'мнемосхемы панели', t: 'var(--lx-green)', u: .6, z: .8 }];
    const host = $('#n-agents');
    AG.forEach(g => { const el = document.createElement('div'); el.className = 'n-chip'; el.style.setProperty('--tone', g.t);
      el.innerHTML = `<i class="lx-sq"></i><span><b>${g.n}</b><small>${g.s}</small></span>` + (g.st ? `<em>${g.st}</em>` : ''); host.appendChild(el); g.el = el; });

    /* --- shapes that surface from the boil: files, code, logos --- */
    const ICON = window.SYSAI_ICONS || {};
    const SHAPES = [
      ['file', 'ТЗ_ЛР-1', 'PDF', '#e0605a'], ['code', ['xRun := DI_Start', '   AND DI_EStop;']], ['logo', 'telegram'], ['file', 'main', 'ST', '#bba7e8'],
      ['word', 'Machine Expert'], ['code', ['fbFill(IN := xFill,', '       PT := T#8S);']], ['logo', 'openai'], ['file', 'io_map', 'CSV', '#8fd3a0'],
      ['word', 'Hermes'], ['ladder'], ['logo', 'claude'], ['file', 'hmi_main', 'EMTP', '#86acee'], ['word', 'EasyBuilder Pro'], ['code', ['%IX0.0  DI_BottleIn', '%QX1.1  DQ_FillValve']],
      ['logo', 'googlegemini'], ['word', 'OpenClaw'], ['file', 'main', 'LD', '#e9b872'], ['logo', 'github'], ['word', 'CODESYS'], ['code', ['IF GVL.xAlarm THEN', '  DQ_Lamp := TRUE;']], ['logo', 'deepseek'], ['word', 'Modbus TCP']];
    let shapeI = 0;
    function raster(sh) { /* draw a shape offscreen and return its points */
      const oc = document.createElement('canvas'), w = 190, h = 120; oc.width = w; oc.height = h; const c = oc.getContext('2d'); c.fillStyle = '#fff'; c.strokeStyle = '#fff'; c.textBaseline = 'middle';
      const [kind, a, b, col] = sh; let tone = null;
      if (kind === 'file') { c.lineWidth = 3; c.beginPath(); c.moveTo(62, 8); c.lineTo(112, 8); c.lineTo(130, 26); c.lineTo(130, 96); c.lineTo(62, 96); c.closePath(); c.stroke();
        c.beginPath(); c.moveTo(112, 8); c.lineTo(112, 26); c.lineTo(130, 26); c.stroke(); for (let i = 0; i < 4; i++) c.fillRect(72, 38 + i * 10, 44 - (i % 2) * 14, 3);
        c.fillRect(54, 74, 52, 20); c.globalCompositeOperation = 'destination-out'; c.font = `700 13px ${SANS}`; c.textAlign = 'center'; c.fillText(b, 80, 85); c.globalCompositeOperation = 'source-over';
        c.font = `500 12px ${MONO}`; c.fillText(a + '.' + b.toLowerCase(), 96, 112); tone = col; }
      else if (kind === 'code') { c.font = `600 16px ${MONO}`; c.textAlign = 'left'; a.forEach((l, i) => c.fillText(l, 6, 40 + i * 26)); }
      else if (kind === 'word') { c.font = `600 ${a.length > 10 ? 21 : 27}px ${SANS}`; c.textAlign = 'center'; c.fillText(a, w / 2, h / 2); }
      else if (kind === 'ladder') { c.lineWidth = 3; c.beginPath(); c.moveTo(8, 14); c.lineTo(8, 106); c.moveTo(182, 14); c.lineTo(182, 106);
        [40, 84].forEach(y => { c.moveTo(8, y); c.lineTo(44, y); c.moveTo(44, y - 12); c.lineTo(44, y + 12); c.moveTo(56, y - 12); c.lineTo(56, y + 12); c.moveTo(56, y); c.lineTo(92, y);
          c.moveTo(92, y - 12); c.lineTo(92, y + 12); c.moveTo(104, y - 12); c.lineTo(104, y + 12); c.moveTo(104, y); c.lineTo(136, y); c.moveTo(164, y); c.lineTo(182, y); }); c.stroke();
        [40, 84].forEach(y => { c.beginPath(); c.arc(150, y, 13, Math.PI * .6, Math.PI * 1.4); c.stroke(); c.beginPath(); c.arc(150, y, 13, -Math.PI * .4, Math.PI * .4); c.stroke(); }); }
      else if (kind === 'logo' && ICON[a]) { c.save(); c.translate(w / 2 - 42, 18); c.scale(3.5, 3.5); c.fill(new Path2D(ICON[a])); c.restore(); }
      const d = c.getImageData(0, 0, w, h).data, pts = [], st = mob() ? 3 : 2;
      for (let y = 0; y < h; y += st) for (let x = 0; x < w; x += st) if (d[(y * w + x) * 4 + 3] > 110) pts.push([x - w / 2, y - h]);
      return { pts, tone };
    }
    const APP = []; /* shapes rising out of the surface */
    function spawn() {
      const sh = SHAPES[shapeI++ % SHAPES.length], r = raster(sh); let u, z, tries = 0;
      do { u = .1 + Math.random() * .8; z = .18 + Math.random() * .62; tries++; } while (tries < 20 && (Math.abs(u - .5) < .2 && z < .55 || APP.some(a => Math.abs(a.u - u) < .22 && Math.abs(a.z - z) < .3)));
      const k = sc(z) * (mob() ? .7 : 1.2), P = r.pts.map(([x, y]) => ({ tx: x * k, ty: y * k, ox: (Math.random() - .5) * 60 * k, j: Math.random() * 6.283, d: Math.random() * .35 }));
      APP.push({ u, z, t0: T, P, tone: r.tone, life: 3.6 }); ripple(u, z, 7); msgs++;
    }

    /* --- the cursor: pull, rhythm, tear-off --- */
    let mx = -1e4, my = -1e4, inside = false, tens = 0, teff = 0, tv = 0, cool = 0, pmx = 0, pmy = 0;
    const DROP = []; /* torn piece, falling back */
    stage.addEventListener('pointermove', e => { const b = stage.getBoundingClientRect(); mx = e.clientX - b.left; my = e.clientY - b.top; inside = true; });
    stage.addEventListener('pointerleave', () => { inside = false; });
    const tensEl = $('#n-tens');

    let T = 0, last = performance.now(), visible = true, nextSpawn = 1.2, msgs = 0;
    new IntersectionObserver(([e]) => { visible = e.isIntersecting; }).observe(stage);
    setTimeout(() => $('#n-word').classList.add('on'), 60);
    const NB = 6, NA = 9; const BX = Array.from({ length: NB * NA }, () => []);

    function height(p, t) { /* boil: two octaves of moving noise + slow swell */
      const n = vn(p.u * 7, p.z * 5, t * .55) * .7 + vn(p.u * 17 + 40, p.z * 12, t * 1.25) * .3;
      let h = n * 22 + Math.sin(p.u * 9 + t * .7) * Math.sin(p.z * 6 - t * .5) * 4;
      for (const r of RIP) { const age = t - r.t0, dx = (p.u - r.u) * 3.1, dz = (p.z - r.z) * 1.3, d = Math.sqrt(dx * dx + dz * dz), f = d - age * .55;
        if (f < -1.2 || f > .25) continue; h += r.a * Math.sin(f * 26) * Math.exp(-f * f * 18) * Math.exp(-age * .75) * (1 / (1 + d * 2)); }
      return h * sc(p.z);
    }

    function frame(now) {
      requestAnimationFrame(frame);
      const dt = Math.min(.05, (now - last) / 1000); last = now; T += dt; if (!visible) return;
      while (RIP.length && T - RIP[0].t0 > 5) RIP.shift();
      if (!reduced && T > nextSpawn && APP.length < (mob() ? 2 : 3)) { spawn(); nextSpawn = T + 1.5 + Math.random() * 1.1; }
      /* tension builds while the cursor stays near the surface; 5 s and a piece tears off */
      const near = inside && my > HOR - H * .38 && !reduced; cool = Math.max(0, cool - dt);
      const sp = Math.hypot(mx - pmx, my - pmy) / Math.max(dt, .001); pmx = mx; pmy = my;
      if (near && !cool) tens = Math.min(1, tens + dt / 5 - (sp > 1500 ? dt * .4 : 0)); else tens = Math.max(0, tens - dt * .7);
      tv += ((near && !cool ? .25 + tens * .75 : 0) - teff) * 60 * dt - tv * 7 * dt; teff += tv * dt; /* spring: overshoots when it snaps back */
      if (tensEl) tensEl.textContent = near && !cool ? Math.round(tens * 100) + '%' : '—';
      const beat = .5 + .5 * Math.sin(T * 6.283 * (1.3 + tens * 1.7)), beatK = Math.pow(beat, 3);
      const sig = (mob() ? 56 : 84) + 90 * Math.max(0, teff);
      const ax = mx, ay = my > HOR ? my - (24 + 150 * tens) * (mob() ? .6 : 1) : my; /* below the horizon the surface rises up toward the cursor */
      let tip = [];
      for (const b of BX) b.length = 0;
      for (let i = 0; i < PT.length; i++) { const p = PT[i];
        p.bx = sx(p.u, p.z); p.by = sy(p.z) - height(p, T);
        let x = p.bx, y = p.by, lift = 0;
        if (teff > .01 || teff < -.01) { const dx = ax - x, dy = ay - y, ex = mx - x, ey = my - y, dd = (ex * ex) / (sig * sig) + (ey * ey) / (sig * sig * 4);
          if (dd < 9) { const I = Math.exp(-dd), P = clamp(I * teff * 1.05, -.25, .96), shiver = (1.2 + 7 * tens * beatK) * I * Math.max(0, teff);
            x += dx * P + Math.sin(T * 47 + p.j) * shiver; y += dy * P + Math.cos(T * 53 + p.j * 1.3) * shiver * .7; lift = P;
            if (P > .5) tip.push(p); } }
        p.x = x; p.y = y;
        const depth = p.z, crest = clamp((sy(p.z) - p.by) / (22 * sc(p.z)), -1, 1);
        const a = clamp((.12 + depth * .55 + crest * .22 + lift * .5) * (T < 2.2 && !reduced ? smooth(T / 2.2 - (1 - p.z) * .4 + .4) : 1), 0, 1);
        const ci = Math.min(NB - 1, (clamp((x / W - .5) * .8 + .5, 0, .999) * NB) | 0), ai = Math.min(NA - 1, (a * NA) | 0);
        const s = (.7 + 1.5 * sc(p.z)) * p.s0 * (1 + lift * .6); BX[ci * NA + ai].push(x, y, s);
      }
      /* tear */
      if (tens >= 1 && tip.length > 12) {
        let cx = 0, cy = 0; tip.forEach(p => { cx += p.x; cy += p.y; }); cx /= tip.length; cy /= tip.length;
        const take = tip.length > 800 ? tip.filter((_, i) => i % Math.ceil(tip.length / 800) === 0) : tip;
        take.forEach(p => DROP.push({ x: p.x, y: p.y, vx: (p.x - cx) * .6 + (Math.random() - .5) * 30, vy: -60 - Math.random() * 60, u: p.u, z: p.z, j: p.j, s: (.9 + 1.6 * sc(p.z)) * p.s0, cx, cy }));
        tens = 0; cool = 1.6; tv = -6; /* snap back with an overshoot */
        const [u0, z0] = toUZ(cx, Math.max(cy, HOR + 4)); ripple(u0, z0, 9);
      }
      ctx.setTransform(D, 0, 0, D, 0, 0); ctx.clearRect(0, 0, W, H);
      /* horizon glow */
      const g = ctx.createLinearGradient(0, HOR - 60, 0, HOR + DEP * .5); g.addColorStop(0, 'rgba(0,0,0,0)'); g.addColorStop(.35, 'rgba(187,167,232,.05)'); g.addColorStop(1, 'rgba(0,0,0,0)');
      ctx.fillStyle = g; ctx.fillRect(0, HOR - 60, W, DEP);
      /* cursor tension glow */
      if (teff > .05 && inside) { const rg = ctx.createRadialGradient(mx, my, 0, mx, my, 60 + tens * 50); rg.addColorStop(0, `rgba(243,168,162,${(.07 + .12 * tens * beatK).toFixed(3)})`); rg.addColorStop(1, 'rgba(0,0,0,0)'); ctx.fillStyle = rg; ctx.fillRect(mx - 120, my - 120, 240, 240); }
      for (let ci = 0; ci < NB; ci++) { const c = brand((ci + .5) / NB);
        for (let ai = 0; ai < NA; ai++) { const arr = BX[ci * NA + ai]; if (!arr.length) continue; ctx.fillStyle = `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${((ai + .5) / NA).toFixed(2)})`;
          for (let k = 0; k < arr.length; k += 3) { const s = arr[k + 2]; ctx.fillRect(arr[k] - s / 2, arr[k + 1] - s / 2, s, s); } } }
      /* agents ride the surface */
      AG.forEach(a => { const p = { u: a.u, z: a.z }; const x = sx(a.u, a.z), y = sy(a.z) - height(p, T) - 14, w = a.el.offsetWidth, h = a.el.offsetHeight;
        ctx.strokeStyle = 'rgba(243,240,233,.18)'; ctx.beginPath(); ctx.moveTo(x, y + 14); ctx.lineTo(x, y + 2); ctx.stroke(); ctx.fillStyle = 'rgba(243,240,233,.8)'; ctx.beginPath(); ctx.arc(x, y + 14, 2, 0, 6.283); ctx.fill();
        a.el.style.transform = `translate(${clamp(x - w / 2, 4, W - w - 4).toFixed(1)}px,${(y - h).toFixed(1)}px) scale(${(.82 + .18 * a.z).toFixed(3)})`;
        a.el.style.opacity = (T < 2.4 ? smooth((T - 1.4) / 1) : 1) * (.55 + .45 * a.z); a.el.style.zIndex = 2 + Math.round(a.z * 5); });
      /* shapes rise out of the boil, hold and tremble, then sink back */
      for (let k = APP.length - 1; k >= 0; k--) { const A = APP[k], age = T - A.t0;
        if (age > A.life) { ripple(A.u, A.z, 8); APP.splice(k, 1); continue; }
        const bx = sx(A.u, A.z), by = sy(A.z) - height({ u: A.u, z: A.z }, T) - 6, c = A.tone ? null : brand(bx / W);
        ctx.fillStyle = A.tone || `rgb(${c[0] | 0},${c[1] | 0},${c[2] | 0})`;
        for (const q of A.P) { const up = ease(clamp((age - q.d) / .9, 0, 1)), down = clamp((age - (A.life - .95) - q.d * .6) / .8, 0, 1), dn = down * down;
          const amp = (.6 + 1.4 * (1 - up)) * sc(A.z), tx = q.tx + Math.sin(T * 9 + q.j) * amp, ty = q.ty + Math.cos(T * 11 + q.j) * amp;
          const x = bx + lerp(q.ox, tx, up) * (1 - dn) + q.ox * dn * .4, y = by + lerp(0, ty, up) * (1 - dn);
          ctx.globalAlpha = clamp(up * (1 - dn) * .95 + .05, 0, 1) * (.45 + .55 * A.z); const s = 1.3 * sc(A.z) + .3; ctx.fillRect(x - s / 2, y - s / 2, s, s); }
        ctx.globalAlpha = 1; }
      /* the torn piece: grey, falls, merges, makes waves */
      let splash = null, n = 0;
      for (let k = DROP.length - 1; k >= 0; k--) { const d = DROP[k]; d.vy += 1500 * dt; d.vx *= .985; d.x += d.vx * dt; d.y += d.vy * dt;
        const sy0 = sy(d.z) - 2; if (d.y >= sy0 && d.vy > 0) { if (!splash) splash = [d.u, d.z]; n++; DROP.splice(k, 1); continue; }
        const wob = 1 + .12 * Math.sin(T * 30 + d.j); ctx.fillStyle = 'rgba(158,156,150,.85)'; const s = d.s * wob; ctx.fillRect(d.x - s / 2, d.y - s / 2, s, s); }
      if (splash && n > 3) { const last = RIP[RIP.length - 1]; if (!last || T - last.t0 > .12) ripple(splash[0], splash[1], Math.min(14, 4 + n * .15)); }
    }
    requestAnimationFrame(frame);
    const msgEl = $('#n-msg'), memEl = $('#n-mem'), clk = $('#n-clock'); let mem = 12480;
    setInterval(() => { const d = new Date(); clk.textContent = d.toTimeString().slice(0, 8); msgEl.textContent = fmt(msgs); mem += Math.random() < .5 ? 1 : 0; memEl.textContent = fmt(mem); }, 500);
  })();

  /* ====================== 2. path of an object: five stages from particles ====================== */
  (() => {
    const cv = $('#n-code'), pin = $('#n-pin'); if (!cv) return;
    const ctx = cv.getContext('2d'); let W = 0, H = 0, D = 1;
    const MONO = '"Geist Mono",ui-monospace,monospace', SANS = '"Geist",system-ui,sans-serif';
    const COL = { ink: '#f3f0e9', soft: '#c8c5bb', muted: '#8d8a80', faint: '#5d5b55', hair: 'rgba(240,238,230,.10)',
      kw: '#bba7e8', io: '#8fb3f0', gvl: '#ef9c99', num: '#e9b872', com: '#6e6b63', ok: '#8fd3a0', fn: '#e7c9a8' };

    /* ---------- the five drawings: bottling line ЛР-1 ---------- */
    function pdfThumb(c, x, y, w, h, seed, hot) { /* a small page with lines and a red PDF tag */
      c.fillStyle = hot ? '#2a2825' : '#22211e'; rr(c, x, y, w, h, 4); c.fill(); c.strokeStyle = hot ? 'rgba(240,128,122,.55)' : 'rgba(240,238,230,.12)'; c.lineWidth = 1; c.stroke();
      c.fillStyle = 'rgba(240,238,230,.32)'; c.fillRect(x + 8, y + 10, w * .5, 3);
      for (let k = 0; k < 9; k++) { const lw = (w - 16) * (.55 + ((seed * 7 + k * 13) % 10) / 22); c.fillStyle = 'rgba(240,238,230,.14)'; c.fillRect(x + 8, y + 20 + k * 6.5, lw, 2); }
      if (seed % 2) { c.strokeStyle = 'rgba(240,238,230,.16)'; c.strokeRect(x + 8, y + h - 30, w - 16, 18); }
      c.fillStyle = '#e0605a'; rr(c, x + w - 30, y + h - 15, 24, 11, 2); c.fill(); c.fillStyle = '#fff'; c.font = `700 7.5px ${SANS}`; c.fillText('PDF', x + w - 26, y + h - 7);
    }
    function T0(c, w, h) { /* the object folder: PDFs, one opened, requirements highlighted */
      c.fillStyle = '#1b1a18'; rr(c, 14, 12, w - 28, 30, 6); c.fill(); c.strokeStyle = COL.hair; c.stroke();
      c.font = `500 10.5px ${MONO}`; c.fillStyle = COL.muted; c.fillText('ЛР-1  ›  Документы  ›', 26, 31); c.fillStyle = COL.ink; c.fillText('6 файлов · 86 стр.', 186, 31);
      c.textAlign = 'right'; c.fillStyle = COL.faint; c.fillText('⌕  сигналы, режимы, аварии', w - 26, 31); c.textAlign = 'left';
      const FILES = [['ТЗ_ЛР-1.pdf', '14 стр. · 2.1 МБ', 'читает', COL.gvl], ['Схема_Э3.pdf', '22 стр. · 6.8 МБ', 'прочитан', COL.ok], ['Спецификация.pdf', '6 стр. · 0.4 МБ', 'прочитан', COL.ok],
        ['Перечень_сигналов.pdf', '4 стр. · 0.3 МБ', 'прочитан', COL.ok], ['Паспорт_дозатора.pdf', '38 стр. · 11 МБ', 'в очереди', COL.muted], ['Протокол_15.11.pdf', '2 стр. · 0.1 МБ', 'прочитан', COL.ok]];
      const gw = Math.min(330, w * .42), cw = (gw - 14) / 2, top = 56, ch = Math.min(150, (h - top - 40) / 3 - 10);
      FILES.forEach(([n, m, st, col], i) => { const x = 14 + (i % 2) * (cw + 14), y = top + Math.floor(i / 2) * (ch + 10), hot = i === 0;
        c.fillStyle = hot ? 'rgba(240,128,122,.07)' : 'rgba(255,255,255,.015)'; rr(c, x, y, cw, ch, 7); c.fill(); c.strokeStyle = hot ? 'rgba(240,128,122,.35)' : COL.hair; c.stroke();
        const tw = Math.min(cw - 24, 92), th = ch - 58; pdfThumb(c, x + (cw - tw) / 2, y + 10, tw, th, i + 2, hot);
        c.font = `500 10.5px ${SANS}`; c.fillStyle = COL.ink; c.fillText(n.length > 20 ? n.slice(0, 19) + '…' : n, x + 10, y + ch - 31);
        c.font = `400 9.5px ${MONO}`; c.fillStyle = COL.faint; c.fillText(m, x + 10, y + ch - 18);
        c.fillStyle = col; c.fillText((st === 'прочитан' ? '✓ ' : st === 'читает' ? '● ' : '○ ') + st, x + 10, y + ch - 6); });
      /* opened page */
      const px = 14 + gw + 18, pw = w - px - 14, py = top, ph = h - top - 14;
      c.fillStyle = '#1d1c1a'; rr(c, px, py, pw, ph, 8); c.fill(); c.strokeStyle = 'rgba(240,238,230,.14)'; c.stroke();
      c.font = `500 9.5px ${MONO}`; c.fillStyle = COL.faint; c.fillText('ТЗ_ЛР-1.pdf · СТР. 4 ИЗ 14', px + 18, py + 22); c.textAlign = 'right'; c.fillText('ЗАО «НАПИТКИ ЮГ»', px + pw - 18, py + 22); c.textAlign = 'left';
      c.font = `600 16px ${SANS}`; c.fillStyle = COL.ink; c.fillText('Линия розлива ЛР-1', px + 18, py + 48);
      c.font = `400 11.5px ${SANS}`; c.fillStyle = COL.soft; c.fillText('Раздел 4. Алгоритм работы оборудования', px + 18, py + 66);
      c.fillStyle = COL.hair; c.fillRect(px + 18, py + 78, pw - 36, 1);
      const REQ = [['Т-03', 'сигнал', COL.io, 'Фотодатчик B1 на входе дозатора, сухой контакт.'],
        ['Т-06', 'режим', COL.kw, 'Бутылка под дозатором: стоп конвейера, открыть клапан Y1.'],
        ['Т-07', 'режим', COL.kw, 'Налив до 0,50 кг по тензодатчику U1, затем закрыть Y1.'],
        ['Т-09', 'сигнал', COL.num, 'Тензодатчик U1: 4–20 мА, диапазон 0–1 кг.'],
        ['Т-11', 'авария', COL.gvl, 'Нет крышки после укупорки: сбросить бутылку толкателем Y3.'],
        ['Т-14', 'авария', COL.gvl, 'Аварийный стоп S0: остановить линию, включить лампу H1.'],
        ['Т-19', 'экран', COL.ok, 'Мнемосхема: счётчик, скорость шт/ч, брак, журнал аварий.']];
      const lh = Math.min(50, (ph - 130) / REQ.length);
      REQ.forEach(([id, kind, col, txt], i) => { const yy = py + 104 + i * lh;
        c.fillStyle = col; c.globalAlpha = .1; rr(c, px + 14, yy - 15, pw - 28, lh - 8, 5); c.fill(); c.globalAlpha = 1;
        c.fillStyle = col; c.fillRect(px + 14, yy - 15, 2, lh - 8);
        c.font = `500 10px ${MONO}`; c.fillText(`${id} · ${kind}`, px + 26, yy + 1);
        c.font = `400 12px ${SANS}`; c.fillStyle = COL.ink; wrapText(c, txt, px + 122, yy + 1, pw - 146, 15); });
      c.font = `400 10px ${MONO}`; c.fillStyle = COL.faint; c.fillText('найдено 23 требования · 18 сигналов · 7 режимов · 4 аварии', px + 18, py + ph - 16);
    }
    function T1(c, w, h) { /* signal map: field devices wired to module terminals */
      const IN = [['B1', 'Фотодатчик, вход дозатора', 'DI_BottleIn', '%IX0.0', COL.io], ['B2', 'Датчик наличия крышки', 'DI_CapOK', '%IX0.1', COL.io], ['B3', 'Позиция контроля крышки', 'DI_CapCheck', '%IX0.2', COL.io],
        ['S1', 'Кнопка «Пуск»', 'DI_Start', '%IX0.3', COL.io], ['S2', 'Кнопка «Стоп»', 'DI_Stop', '%IX0.4', COL.io], ['S0', 'Аварийный стоп', 'DI_EStop', '%IX0.5', COL.gvl], ['U1', 'Тензодатчик 4–20 мА', 'AI_Weight', '%IW2.0', COL.num]];
      const OUT = [['M1', 'Конвейер через КМ1', 'DQ_Conveyor', '%QX1.0'], ['Y1', 'Клапан налива', 'DQ_FillValve', '%QX1.1'], ['Y2', 'Укупорщик', 'DQ_Capper', '%QX1.2'],
        ['Y3', 'Толкатель брака', 'DQ_Reject', '%QX1.3'], ['H1', 'Лампа «Авария»', 'DQ_Lamp', '%QX1.4']];
      const top = 34, bot = h - 40, cardW = Math.min(214, w * .29), mx = w / 2 - 58, mw = 116;
      c.font = `500 9.5px ${MONO}`; c.fillStyle = COL.faint; c.fillText('ДАТЧИКИ И КНОПКИ', 14, 20); c.textAlign = 'center'; c.fillText('КОНТРОЛЛЕР M241', w / 2, 20); c.textAlign = 'right'; c.fillText('ИСПОЛНИТЕЛИ', w - 14, 20); c.textAlign = 'left';
      /* modules stacked */
      const MODS = [['TM241CE24T', 'CPU · Modbus TCP', COL.gvl, 0], ['TM3DI16', 'DI ×16 · 24 V', COL.io, 6], ['TM3AI4', 'AI ×4 · 4–20 мА', COL.num, 1], ['TM3DQ16T', 'DQ ×16 · 0.5 A', COL.ok, 5]];
      const mgap = 8, mh = (bot - top - mgap * 3) / 4, termY = {}; let y = top;
      MODS.forEach(([n, t, col, used], i) => { const hh = i === 0 ? mh * .7 : i === 2 ? mh * .55 : mh * 1.25; MODS[i].h = hh; });
      const sum = MODS.reduce((a, m) => a + m.h, 0), k = (bot - top - mgap * 3) / sum;
      MODS.forEach((m, i) => { const hh = m.h * k; const [n, t, col] = m;
        c.fillStyle = '#201f1c'; rr(c, mx, y, mw, hh, 5); c.fill(); c.strokeStyle = 'rgba(240,238,230,.16)'; c.lineWidth = 1; c.stroke(); c.fillStyle = col; c.fillRect(mx, y, 3, hh);
        c.font = `600 10px ${MONO}`; c.fillStyle = COL.ink; c.fillText(n, mx + 12, y + 17); c.font = `400 9px ${MONO}`; c.fillStyle = COL.muted; c.fillText(t, mx + 12, y + 30);
        m.y = y; m.hh = hh; y += hh + mgap; });
      const term = (m, idx, n, side) => { const yy = m.y + 42 + idx * ((m.hh - 50) / Math.max(1, n - 1 || 1)); const xx = side < 0 ? mx : mx + mw;
        c.fillStyle = '#34322d'; c.fillRect(xx - 5, yy - 4, 10, 8); c.strokeStyle = 'rgba(240,238,230,.3)'; c.strokeRect(xx - 5, yy - 4, 10, 8); return [xx, yy]; };
      /* inputs */
      const ih = (bot - top) / IN.length;
      IN.forEach(([id, name, tag, addr, col], i) => { const cy = top + ih * (i + .5), x = 14;
        c.fillStyle = 'rgba(255,255,255,.02)'; rr(c, x, cy - ih / 2 + 4, cardW, ih - 8, 6); c.fill(); c.strokeStyle = COL.hair; c.stroke();
        c.font = `600 11px ${MONO}`; c.fillStyle = col; c.fillText(id, x + 10, cy - 3); c.font = `400 10.5px ${SANS}`; c.fillStyle = COL.soft; c.fillText(name, x + 36, cy - 3);
        c.font = `500 10px ${MONO}`; c.fillStyle = col; c.fillText(tag, x + 36, cy + 12); c.fillStyle = COL.num; c.textAlign = 'right'; c.fillText(addr, x + cardW - 10, cy + 12); c.textAlign = 'left';
        const m = id === 'U1' ? MODS[2] : MODS[1], [tx, ty] = term(m, id === 'U1' ? 0 : i, id === 'U1' ? 1 : 6, -1);
        c.strokeStyle = col; c.globalAlpha = .75; c.lineWidth = 1.3; c.beginPath(); c.moveTo(x + cardW, cy); const mid = (x + cardW + tx) / 2; c.bezierCurveTo(mid, cy, mid, ty, tx - 5, ty); c.stroke(); c.globalAlpha = 1;
        c.fillStyle = col; c.beginPath(); c.arc(x + cardW, cy, 2.5, 0, 6.283); c.fill();
        c.font = `400 8.5px ${MONO}`; c.fillStyle = COL.muted; c.fillText(id === 'U1' ? 'I0' : 'I' + i, tx + 8, ty + 3); });
      /* outputs */
      const oh = (bot - top) / OUT.length;
      OUT.forEach(([id, name, tag, addr], i) => { const cy = top + oh * (i + .5), x = w - 14 - cardW, col = id === 'H1' ? COL.gvl : COL.ok;
        c.fillStyle = 'rgba(255,255,255,.02)'; rr(c, x, cy - oh / 2 + 6, cardW, oh - 12, 6); c.fill(); c.strokeStyle = COL.hair; c.stroke();
        c.font = `600 11px ${MONO}`; c.fillStyle = col; c.fillText(id, x + 10, cy - 3); c.font = `400 10.5px ${SANS}`; c.fillStyle = COL.soft; c.fillText(name, x + 36, cy - 3);
        c.font = `500 10px ${MONO}`; c.fillStyle = col; c.fillText(tag, x + 36, cy + 12); c.fillStyle = COL.num; c.textAlign = 'right'; c.fillText(addr, x + cardW - 10, cy + 12); c.textAlign = 'left';
        const [tx, ty] = term(MODS[3], i, 5, 1);
        c.strokeStyle = col; c.globalAlpha = .75; c.lineWidth = 1.3; c.beginPath(); c.moveTo(tx + 5, ty); const mid = (tx + x) / 2; c.bezierCurveTo(mid, ty, mid, cy, x, cy); c.stroke(); c.globalAlpha = 1;
        c.fillStyle = col; c.beginPath(); c.arc(x, cy, 2.5, 0, 6.283); c.fill();
        c.font = `400 8.5px ${MONO}`; c.fillStyle = COL.muted; c.textAlign = 'right'; c.fillText('Q' + i, tx - 8, ty + 3); c.textAlign = 'left'; });
      c.font = `400 10px ${MONO}`; c.fillStyle = COL.faint; c.fillText('12 тегов · 0 конфликтов адресов · резерв: DI 10 · AI 3 · DQ 11', 14, h - 14);
      c.textAlign = 'right'; c.fillStyle = COL.ok; c.fillText('✓ совпадает со схемой Э3', w - 14, h - 14); c.textAlign = 'left';
    }
    const ST = `PROGRAM LR1_Main
VAR
    fbFill    : TON;    (* контроль времени налива *)
    fbReject  : TP;     (* импульс толкателя брака *)
    rWeight   : REAL;   (* вес бутылки, кг *)
    xRun      : BOOL;
    udCount   : UDINT;  (* счётчик бутылок *)
END_VAR

(* Т-14: пуск, стоп и аварийный стоп *)
xRun := (DI_Start OR xRun) AND DI_Stop AND DI_EStop;

(* Т-09: тензодатчик 4–20 мА в килограммы *)
rWeight := INT_TO_REAL(AI_Weight) * 0.0000305;

(* Т-06, Т-07: бутылка под дозатором — налив по весу *)
xFilling := xRun AND DI_BottleIn AND rWeight < GVL.rFillKg;
DQ_Conveyor := xRun AND NOT xFilling;
DQ_FillValve := xFilling;

(* налив дольше 8 с — авария дозатора *)
fbFill(IN := xFilling, PT := T#8S);

(* Т-11: нет крышки — сбросить бутылку *)
fbReject(IN := DI_CapCheck AND NOT DI_CapOK, PT := T#300MS);
DQ_Reject := fbReject.Q;

IF fbCapEdge.Q THEN
    udCount := udCount + 1;
END_IF;

GVL.xAlarm := fbFill.Q OR NOT DI_EStop;
DQ_Lamp := GVL.xAlarm;`.split('\n');
    const KW = /^(PROGRAM|VAR|END_VAR|IF|THEN|ELSIF|ELSE|END_IF|AND|OR|NOT|TRUE|FALSE|BOOL|REAL|INT|UDINT|TON|TP)$/;
    function T2(c, w, h) { /* ST with line numbers and syntax colours */
      const lh = Math.min(19, (h - 36) / ST.length), fs = Math.min(12.5, lh * .7); let y = 22 + lh * .75;
      c.fillStyle = 'rgba(255,255,255,.018)'; c.fillRect(0, 0, 44, h); c.fillStyle = COL.hair; c.fillRect(44, 0, 1, h);
      ST.forEach((line, i) => { c.font = `400 ${fs}px ${MONO}`; c.fillStyle = COL.faint; c.textAlign = 'right'; c.fillText(String(i + 1), 34, y); c.textAlign = 'left';
        let x = 60; const cm = line.indexOf('(*');
        const code = cm >= 0 ? line.slice(0, cm) : line, com = cm >= 0 ? line.slice(cm) : '';
        code.split(/(\s+|[():=;<>*,+]+)/).forEach(tok => { if (!tok) return;
          let col = COL.ink;
          if (KW.test(tok)) col = COL.kw; else if (/^(DI_|DQ_|AI_)/.test(tok)) col = COL.io; else if (/^GVL\./.test(tok)) col = COL.gvl;
          else if (/^(T#|\d)/.test(tok)) col = COL.num; else if (/^(INT_TO_REAL|fbFill|fbReject|fbCapEdge)/.test(tok)) col = COL.fn; else if (/^[():=;<>*,+]+$/.test(tok)) col = COL.muted;
          c.fillStyle = col; c.fillText(tok, x, y); x += c.measureText(tok).width; });
        if (com) { c.fillStyle = COL.com; c.font = `italic 400 ${fs}px ${MONO}`; c.fillText(com, x, y); }
        y += lh; });
    }
    function T3(c, w, h) { /* ladder: rails, contacts, coils, timers */
      const L = 34, Rr = w - 30, rungs = [
        { t: 'Цепь 1 · Т-14 пуск и стоп', e: [['NO', 'DI_Start'], ['NO', 'DI_Stop'], ['NO', 'DI_EStop'], ['COIL', 'xRun']], seal: 'xRun', on: [1, 1, 1, 1] },
        { t: 'Цепь 2 · Т-06 налив', e: [['NO', 'xRun'], ['NO', 'DI_BottleIn'], ['NO', 'xWeightLow'], ['COIL', 'DQ_FillValve']], on: [1, 1, 1, 1] },
        { t: 'Цепь 3 · конвейер', e: [['NO', 'xRun'], ['NC', 'DQ_FillValve'], ['COIL', 'DQ_Conveyor']], on: [1, 0, 0] },
        { t: 'Цепь 4 · контроль налива', e: [['NO', 'DQ_FillValve'], ['TON', 'fbFill', 'T#8S', 'TON'], ['SET', 'GVL.xAlarm']], on: [1, 1, 0] },
        { t: 'Цепь 5 · Т-11 брак', e: [['NO', 'DI_CapCheck'], ['NC', 'DI_CapOK'], ['TON', 'fbReject', 'T#300MS', 'TP'], ['COIL', 'DQ_Reject']], on: [0, 0, 0, 0] },
        { t: 'Цепь 6 · сброс аварии', e: [['NO', 'DI_Reset'], ['RST', 'GVL.xAlarm']], on: [0, 0] }];
      const gap = (h - 30) / rungs.length, top = 22;
      c.lineWidth = 2; c.strokeStyle = COL.soft; c.beginPath(); c.moveTo(L, top - 6); c.lineTo(L, h - 10); c.moveTo(Rr, top - 6); c.lineTo(Rr, h - 10); c.stroke();
      rungs.forEach((r, i) => { const y = top + gap * i + gap * .58; c.font = `500 9.5px ${MONO}`; c.fillStyle = COL.faint; c.textAlign = 'right'; c.fillText(r.t.toUpperCase(), Rr - 8, top + gap * i + 10); c.textAlign = 'left';
        c.fillStyle = COL.faint; c.textAlign = 'right'; c.fillText(String(i + 1).padStart(3, '0'), L - 8, y + 3); c.textAlign = 'left';
        const n = r.e.length, slot = (Rr - L - 40) / n; let x = L, pow = true;
        r.e.forEach((el, k) => { const cx = L + 20 + slot * (k + .5);
          const isCoil = el[0] === 'COIL' || el[0] === 'SET' || el[0] === 'RST', ex = isCoil ? Rr - 46 : cx;
          const hot = pow && r.on[k]; c.lineWidth = 1.6; c.strokeStyle = pow ? COL.ok : COL.muted; c.beginPath(); c.moveTo(x, y); c.lineTo(ex - (el[0] === 'TON' ? 34 : 12), y); c.stroke();
          if (!r.on[k]) pow = false; c.strokeStyle = hot ? COL.ok : COL.soft; c.fillStyle = hot ? COL.ok : COL.soft;
          if (el[0] === 'TON') { c.lineWidth = 1.4; c.strokeRect(ex - 34, y - 22, 68, 44); c.font = `600 10px ${MONO}`; c.textAlign = 'center'; c.fillText(el[3], ex, y - 9); c.textAlign = 'left';
            c.font = `400 9px ${MONO}`; c.fillStyle = COL.muted; c.fillText('IN', ex - 30, y + 3); c.fillText('Q', ex + 24, y + 3); c.fillText('PT', ex - 30, y + 17); c.fillText('ET', ex + 18, y + 17);
            c.fillStyle = COL.fn; c.textAlign = 'center'; c.fillText(el[1], ex, y - 28); c.fillStyle = COL.num; c.textAlign = 'right'; c.fillText(el[2], ex - 38, y + 20); c.textAlign = 'left'; x = ex + 34; }
          else if (isCoil) { c.lineWidth = 1.6; c.beginPath(); c.arc(ex, y, 12, Math.PI * .62, Math.PI * 1.38); c.stroke(); c.beginPath(); c.arc(ex, y, 12, -Math.PI * .38, Math.PI * .38); c.stroke();
            if (el[0] !== 'COIL') { c.font = `600 10px ${MONO}`; c.textAlign = 'center'; c.fillText(el[0] === 'SET' ? 'S' : 'R', ex, y + 3.5); c.textAlign = 'left'; }
            c.font = `400 10px ${MONO}`; c.textAlign = 'center'; c.fillStyle = /^(DQ_)/.test(el[1]) ? COL.io : /^GVL/.test(el[1]) ? COL.gvl : COL.ink; c.fillText(el[1], ex, y - 19); c.textAlign = 'left';
            c.strokeStyle = hot ? COL.ok : COL.muted; c.beginPath(); c.moveTo(ex + 12, y); c.lineTo(Rr, y); c.stroke(); x = Rr; }
          else { c.lineWidth = 1.6; c.beginPath(); c.moveTo(ex - 12, y); c.lineTo(ex - 6, y); c.moveTo(ex - 6, y - 11); c.lineTo(ex - 6, y + 11); c.moveTo(ex + 6, y - 11); c.lineTo(ex + 6, y + 11); c.moveTo(ex + 6, y); c.lineTo(ex + 12, y); c.stroke();
            if (el[0] === 'NC') { c.beginPath(); c.moveTo(ex - 8, y + 10); c.lineTo(ex + 8, y - 10); c.stroke(); }
            c.font = `400 10px ${MONO}`; c.textAlign = 'center'; c.fillStyle = /^(DI_|DQ_)/.test(el[1]) ? COL.io : /^GVL/.test(el[1]) ? COL.gvl : COL.ink; c.fillText(el[1], ex, y - 17); c.textAlign = 'left'; x = ex + 12; }
          if (k === 0 && r.seal) { const ex2 = cx, d = 19; c.strokeStyle = COL.ok; c.lineWidth = 1.4; c.beginPath(); c.moveTo(ex2 - 26, y); c.lineTo(ex2 - 26, y + d); c.lineTo(ex2 - 6, y + d);
            c.moveTo(ex2 - 6, y + d - 8); c.lineTo(ex2 - 6, y + d + 8); c.moveTo(ex2 + 6, y + d - 8); c.lineTo(ex2 + 6, y + d + 8); c.moveTo(ex2 + 6, y + d); c.lineTo(ex2 + 26, y + d); c.lineTo(ex2 + 26, y); c.stroke();
            c.font = `400 9px ${MONO}`; c.fillStyle = COL.muted; c.fillText(r.seal, ex2 + 32, y + d + 3); }
        });
      });
    }
    function T4(c, w, h) { /* HMI: bottling line mnemonic + build log */
      const pw = Math.min(w * .66, w - 220), px = 22, py = 22, ph = h - 44;
      c.fillStyle = '#0e0e0d'; rr(c, px - 8, py - 8, pw + 16, ph + 16, 10); c.fill(); c.strokeStyle = 'rgba(240,238,230,.16)'; c.stroke();
      c.fillStyle = '#16202b'; rr(c, px, py, pw, ph, 4); c.fill();
      c.fillStyle = '#1e2c3b'; c.fillRect(px, py, pw, 24); c.font = `600 10.5px ${SANS}`; c.fillStyle = '#e6eef8'; c.fillText('ЛР-1 · Линия розлива', px + 10, py + 16);
      c.font = `400 10px ${MONO}`; c.textAlign = 'right'; c.fillText('смена 2 · 14:32:08', px + pw - 10, py + 16); c.textAlign = 'left';
      /* counters */
      const KP = [['Выпуск', '12 480', 'шт', '#e6eef8'], ['Скорость', '1 850', 'шт/ч', '#8fb3f0'], ['Брак', '0,4', '%', '#e9b872'], ['Вес налива', '0,50', 'кг', '#8fd3a0']];
      const kw = (pw - 20 - 30) / 4; KP.forEach(([l, v, u, col], i) => { const x = px + 10 + i * (kw + 10), y = py + 34;
        c.fillStyle = '#1b2632'; rr(c, x, y, kw, 46, 4); c.fill(); c.font = `400 9px ${MONO}`; c.fillStyle = '#9fb3c8'; c.fillText(l.toUpperCase(), x + 8, y + 14);
        c.font = `600 16px ${MONO}`; c.fillStyle = col; c.fillText(v, x + 8, y + 36); const vw = c.measureText(v).width; c.font = `400 9.5px ${MONO}`; c.fillStyle = '#9fb3c8'; c.fillText(u, x + 12 + vw, y + 36); });
      /* conveyor */
      const cy = py + ph - 82, x0 = px + 16, x1 = px + pw - 16;
      c.fillStyle = '#2a3a4c'; rr(c, x0, cy, x1 - x0, 14, 7); c.fill(); c.strokeStyle = '#7f95ab'; c.lineWidth = 1.2; c.stroke();
      for (let k = x0 + 10; k < x1 - 6; k += 16) { c.fillStyle = '#4a5d72'; c.fillRect(k, cy + 5, 8, 4); }
      [x0 + 7, x1 - 7].forEach(xx => { c.strokeStyle = '#9fb3c8'; c.beginPath(); c.arc(xx, cy + 7, 5, 0, 6.283); c.stroke(); });
      c.font = `400 9px ${MONO}`; c.fillStyle = '#8fd3a0'; c.fillText('M1 · конвейер · 0.42 м/с', x0, cy + 30);
      /* stations */
      const SX = [['ДОЗАТОР', .3, '#8fd3a0', 'Y1 налив'], ['УКУПОРКА', .52, '#8fd3a0', 'Y2'], ['КОНТРОЛЬ', .7, '#8fb3f0', 'B2 крышка'], ['БРАК', .86, '#e9b872', 'Y3']];
      SX.forEach(([n, f, col, s]) => { const x = x0 + (x1 - x0) * f;
        c.strokeStyle = col; c.lineWidth = 1.5; c.strokeRect(x - 30, cy - 92, 60, 30); c.fillStyle = col; c.font = `600 8.5px ${SANS}`; c.textAlign = 'center'; c.fillText(n, x, cy - 100);
        c.font = `400 8.5px ${MONO}`; c.fillStyle = '#9fb3c8'; c.fillText(s, x, cy - 73); c.textAlign = 'left';
        c.strokeStyle = col; c.beginPath(); c.moveTo(x, cy - 62); c.lineTo(x, cy - 50); c.stroke(); });
      /* bottles */
      for (let k = 0; k < 11; k++) { const x = x0 + 30 + k * ((x1 - x0 - 60) / 10); const filled = x > x0 + (x1 - x0) * .3, capped = x > x0 + (x1 - x0) * .52, bad = k === 9;
        c.strokeStyle = '#9fb3c8'; c.lineWidth = 1.1; c.beginPath(); c.moveTo(x - 6, cy); c.lineTo(x - 6, cy - 26); c.lineTo(x - 3, cy - 33); c.lineTo(x - 3, cy - 40); c.lineTo(x + 3, cy - 40); c.lineTo(x + 3, cy - 33); c.lineTo(x + 6, cy - 26); c.lineTo(x + 6, cy); c.stroke();
        if (filled) { c.fillStyle = 'rgba(95,143,214,.85)'; c.fillRect(x - 5, cy - 22, 10, 21); }
        if (capped && !bad) { c.fillStyle = '#ef9c99'; c.fillRect(x - 4, cy - 44, 8, 4); }
        if (bad) { c.strokeStyle = '#e9b872'; c.setLineDash([2, 2]); c.strokeRect(x - 10, cy - 48, 20, 50); c.setLineDash([]); } }
      /* fill-weight trend: the last 40 bottles */
      const gx = px + 10, gy = py + 126, gw2 = pw * .62, gh = Math.max(60, cy - 130 - gy);
      c.fillStyle = '#1b2632'; rr(c, gx, gy, gw2, gh, 4); c.fill(); c.font = `400 9px ${MONO}`; c.fillStyle = '#9fb3c8'; c.fillText('ВЕС НАЛИВА · ПОСЛЕДНИЕ 40 БУТЫЛОК', gx + 8, gy + 14);
      const gl = gx + 34, gr = gx + gw2 - 10, gt = gy + 26, gb = gy + gh - 18, vy = v => gb - (v - .46) / .08 * (gb - gt);
      [.46, .48, .50, .52, .54].forEach(v => { c.fillStyle = 'rgba(159,179,200,.12)'; c.fillRect(gl, vy(v), gr - gl, 1); c.fillStyle = '#6f849a'; c.fillText(v.toFixed(2), gx + 6, vy(v) + 3); });
      c.setLineDash([3, 3]); c.strokeStyle = 'rgba(233,184,114,.6)'; [.49, .51].forEach(v => { c.beginPath(); c.moveTo(gl, vy(v)); c.lineTo(gr, vy(v)); c.stroke(); }); c.setLineDash([]);
      c.strokeStyle = '#8fd3a0'; c.lineWidth = 1.4; c.beginPath();
      for (let k = 0; k < 40; k++) { const v = .5 + Math.sin(k * 1.7) * .0035 + Math.sin(k * .43) * .004 + (k === 27 ? -.012 : 0); const xx = gl + k / 39 * (gr - gl); k ? c.lineTo(xx, vy(v)) : c.moveTo(xx, vy(v)); } c.stroke();
      for (let k = 0; k < 40; k += 1) { const v = .5 + Math.sin(k * 1.7) * .0035 + Math.sin(k * .43) * .004 + (k === 27 ? -.012 : 0); c.fillStyle = k === 27 ? '#e9b872' : '#8fd3a0'; c.fillRect(gl + k / 39 * (gr - gl) - 1.5, vy(v) - 1.5, 3, 3); }
      /* alarm and event log */
      const ax = gx + gw2 + 10, aw = px + pw - 10 - ax; c.fillStyle = '#1b2632'; rr(c, ax, gy, aw, gh, 4); c.fill(); c.fillStyle = '#9fb3c8'; c.fillText('ЖУРНАЛ', ax + 8, gy + 14);
      [['14:31:52', 'брак: нет крышки', '#e9b872'], ['14:28:10', 'смена партии 0,5 л', '#9fb3c8'], ['14:12:44', 'налив > 8 с · сброшено', '#ef9c99'], ['14:00:00', 'начало смены 2', '#9fb3c8'], ['13:58:31', 'линия в работе', '#8fd3a0']]
        .forEach(([t, m, col], k) => { const yy = gy + 34 + k * 20; if (yy > gy + gh - 6) return; c.fillStyle = '#6f849a'; c.fillText(t, ax + 8, yy); c.fillStyle = col; c.fillText(m.length > 22 ? m.slice(0, 21) + '…' : m, ax + 62, yy); });
      /* buttons + status */
      const by = py + 92; [['ПУСК', '#2f7a4f', '#e6f8ec'], ['СТОП', '#22303e', '#9fb3c8'], ['СБРОС', '#22303e', '#9fb3c8']].forEach(([t, bg, fg], k) => { c.fillStyle = bg; rr(c, px + 10 + k * 58, by, 52, 22, 3); c.fill(); c.fillStyle = fg; c.font = `600 9.5px ${SANS}`; c.textAlign = 'center'; c.fillText(t, px + 36 + k * 58, by + 14.5); c.textAlign = 'left'; });
      c.font = `400 9.5px ${MONO}`; c.fillStyle = '#9fb3c8'; c.textAlign = 'right'; c.fillText('режим: АВТО · уставка 0,50 кг', px + pw - 10, by + 14.5); c.textAlign = 'left';
      c.fillStyle = '#1b2632'; c.fillRect(px, py + ph - 26, pw, 26); c.fillStyle = '#8fd3a0'; c.font = `400 10px ${MONO}`; c.fillText('● нет активных аварий · связь с ПЛК: норма', px + 10, py + ph - 9);
      /* build log */
      const lx = px + pw + 30; let y = py + 10; c.font = `500 10px ${MONO}`; c.fillStyle = COL.faint; c.fillText('ВЫВОД · СБОРКА', lx, y); y += 22;
      [['> Сборка проекта ЛР-1', COL.ink], ['main.st ......... ok', COL.ok], ['main.ld ......... ok', COL.ok], ['GVL ............. ok', COL.ok], ['адреса и типы ... ok', COL.ok],
        ['hmi_main ........ ok', COL.ok], ['', ''], ['> Загрузка в M241', COL.ink], ['192.168.1.10 .... связь', COL.io], ['приложение ...... 100%', COL.num], ['', ''],
        ['0 ошибок', COL.ok], ['0 предупреждений', COL.ok], ['время сборки 00:41', COL.muted]].forEach(([t, col]) => { if (t) { c.font = `400 11px ${MONO}`; c.fillStyle = col; c.fillText(t, lx, y); } y += 19; });
    }
    function rr(c, x, y, w, h, r) { c.beginPath(); c.moveTo(x + r, y); c.arcTo(x + w, y, x + w, y + h, r); c.arcTo(x + w, y + h, x, y + h, r); c.arcTo(x, y + h, x, y, r); c.arcTo(x, y, x + w, y, r); c.closePath(); }
    function wrapText(c, t, x, y, mw, lh) { let line = ''; for (const wd of t.split(' ')) { const tr = line ? line + ' ' + wd : wd; if (c.measureText(tr).width > mw && line) { c.fillText(line, x, y); line = wd; y += lh; } else line = tr; } c.fillText(line, x, y); }

    const DRAW = [T0, T1, T2, T3, T4];
    const META = [
      { file: 'ЛР-1 / Документы', env: '6 PDF · 86 стр.', ag: 'читает папку объекта и выписывает требования', s1: 'агент читает документы', s2: 'ТЗ_ЛР-1.pdf · стр. 4 из 14', s3: '23 требования найдено' },
      { file: 'ЛР-1 / Контроллер / io_map', env: 'Machine Expert 2.2', ag: 'разводит датчики и приводы по входам и выходам', s1: 'агент строит карту сигналов', s2: 'TM241CE24T · 3 модуля', s3: '12 тегов · 0 конфликтов' },
      { file: 'ЛР-1 / Application / main.st', env: 'Machine Expert 2.2', ag: 'пишет логику линии на ST', s1: 'агент пишет код', s2: 'ST · МЭК 61131-3 · UTF-8', s3: '0 ошибок · 0 предупреждений' },
      { file: 'ЛР-1 / Application / main.ld', env: 'Machine Expert 2.2', ag: 'переводит логику в релейные цепи', s1: 'агент рисует LD', s2: 'LD · 6 цепей · TON, TP, S/R', s3: 'совпадает с main.st' },
      { file: 'ЛР-1 / Панель / hmi_main.emtp', env: 'EasyBuilder Pro 6', ag: 'рисует экран и собирает проект', s1: 'агент собирает проект', s2: 'MT8071iE · 800 × 480', s3: '0 ошибок · загружено в ПЛК' }];

    /* ---------- particles ---------- */
    const NP = 7000; const PX = new Float32Array(NP), PY = new Float32Array(NP); let targets = [], tgCanvas = [], ready = false;
    function build() {
      const b = cv.getBoundingClientRect(); D = Math.min(2, devicePixelRatio || 1); W = b.width; H = b.height; if (W < 10 || H < 10) return;
      cv.width = W * D; cv.height = H * D; targets = []; tgCanvas = [];
      DRAW.forEach(fn => { const oc = document.createElement('canvas'); oc.width = W * D; oc.height = H * D; const c = oc.getContext('2d'); const Z = W < 700 ? W / 660 : clamp(Math.min(W / 840, H / 560), .8, 1.4); c.scale(D * Z, D * Z); c.textBaseline = 'alphabetic'; fn(c, W / Z, H / Z);
        const im = c.getImageData(0, 0, oc.width, oc.height).data, pts = [], step = Math.max(1, Math.round(D));
        for (let y = 0; y < oc.height; y += step) for (let x = 0; x < oc.width; x += step) { const i = (y * oc.width + x) * 4, a = im[i + 3]; if (a < 90) continue;
          const r = im[i], g = im[i + 1], bl = im[i + 2]; if (r + g + bl < 190) continue; pts.push(x / D, y / D, r, g, bl); }
        /* pick NP points; order: top-to-bottom then left-to-right so the drawing "types" in */
        const n = pts.length / 5, out = new Float32Array(NP * 6);
        const idx = Array.from({ length: n }, (_, i) => i); for (let i = n - 1; i > 0; i--) { const j = Math.random() * (i + 1) | 0; [idx[i], idx[j]] = [idx[j], idx[i]]; }
        for (let k = 0; k < NP; k++) { const s = idx[k % n] * 5; out[k * 6] = pts[s]; out[k * 6 + 1] = pts[s + 1]; out[k * 6 + 2] = pts[s + 2]; out[k * 6 + 3] = pts[s + 3]; out[k * 6 + 4] = pts[s + 4];
          out[k * 6 + 5] = (pts[s + 1] / H) * .8 + (pts[s] / W) * .2 + Math.random() * .08; }
        targets.push(out); tgCanvas.push(oc); });
      ready = true;
    }
    const SC = new Float32Array(NP * 2); for (let k = 0; k < NP; k++) { SC[k * 2] = Math.random(); SC[k * 2 + 1] = Math.random(); }

    const steps = $$('#n-steps li'), tabs = $$('#n-tabs span'), tree = $$('.n-tree li');
    steps.forEach((li, i) => li.addEventListener('click', () => { const r = pin.getBoundingClientRect(), top = scrollY + r.top, span = pin.offsetHeight - innerHeight;
      scrollTo({ top: top + span * (i + .62) / 5, behavior: 'smooth' }); }));
    let goal = 0, cur = 0, lastStage = -1;
    function readScroll() { const r = pin.getBoundingClientRect(), span = pin.offsetHeight - innerHeight; goal = clamp(-r.top / span, 0, 1) * 5; if (goal > 4.999) goal = 4.999; }
    addEventListener('scroll', readScroll, { passive: true }); readScroll();
    let bTimer; addEventListener('resize', () => { clearTimeout(bTimer); bTimer = setTimeout(build, 200); });
    (document.fonts ? document.fonts.ready : Promise.resolve()).then(build);

    function setUI(s, local) {
      if (s !== lastStage) { lastStage = s; const m = META[s];
        steps.forEach((li, i) => li.classList.toggle('on', i === s)); tabs.forEach((t, i) => t.classList.toggle('on', i === s));
        tree.forEach(li => li.classList.toggle('on', li.classList.contains('s' + s)));
        $('#n-file').textContent = m.file; $('#n-env').textContent = m.env; $('#n-agent-st').textContent = m.ag; $('#n-st1').textContent = m.s1; $('#n-st2').textContent = m.s2; $('#n-st3').textContent = m.s3; }
      steps.forEach((li, i) => li.querySelector('.n-bar i').style.setProperty('--p', i < s ? 1 : i === s ? local.toFixed(3) : 0));
      $('#n-pct').textContent = Math.round(clamp(local / .46, 0, 1) * 100) + '%';
    }

    function frame() {
      requestAnimationFrame(frame);
      if (!ready) return;
      cur += (goal - cur) * (reduced ? 1 : .085); if (Math.abs(goal - cur) < 1e-4) cur = goal;
      const s = Math.min(4, Math.floor(cur)), local = cur - s; setUI(s, local);
      const prev = s - 1, A = prev >= 0 ? targets[prev] : null, B = targets[s];
      ctx.setTransform(D, 0, 0, D, 0, 0); ctx.clearRect(0, 0, W, H);
      /* phases inside a stage: 0–.07 previous dissolves, .03–.38 particles fly, .3–.46 focus, .46–1 the finished stage holds */
      const out = prev >= 0 ? 1 - smooth(local / .07) : 0;
      if (out > .01) { ctx.save(); ctx.globalAlpha = out; ctx.filter = `blur(${((1 - out) * 6).toFixed(2)}px)`; ctx.drawImage(tgCanvas[prev], 0, 0, W, H); ctx.restore(); }
      const fly = clamp((local - .03) / .35, 0, 1), crisp = smooth((local - .3) / .16), partA = (1 - crisp) * (prev >= 0 ? smooth(local / .06) : 1);
      if (partA > .01) {
        let lastStyle = '';
        for (let k = 0; k < NP; k++) { const o = k * 6, delay = B[o + 5] * .55, u = inOut(clamp((fly - delay) / .45, 0, 1));
          let sx, sy, sr, sg, sb;
          if (A) { sx = A[o]; sy = A[o + 1]; sr = A[o + 2]; sg = A[o + 3]; sb = A[o + 4]; }
          else { sx = SC[k * 2] * W; sy = SC[k * 2 + 1] * H; const c = brand(SC[k * 2]); sr = c[0]; sg = c[1]; sb = c[2]; }
          /* a curved path: swing sideways mid-flight */
          const sw = Math.sin(u * Math.PI) * (SC[k * 2] - .5) * 60;
          const x = lerp(sx, B[o], u) + sw, y = lerp(sy, B[o + 1], u) - Math.sin(u * Math.PI) * 18 * SC[k * 2 + 1];
          const q = Math.round(u * 6) / 6, r = lerp(sr, B[o + 2], q) | 0, g = lerp(sg, B[o + 3], q) | 0, b = lerp(sb, B[o + 4], q) | 0;
          const al = (A ? .85 : .25 + .6 * u) * partA; const st = `rgba(${r},${g},${b},${(Math.round(al * 10) / 10)})`;
          if (st !== lastStyle) { ctx.fillStyle = st; lastStyle = st; }
          const sz = u > .98 ? 1.1 : 1.5; ctx.fillRect(x, y, sz, sz); }
      }
      if (crisp > .01) { ctx.save(); ctx.globalAlpha = crisp; ctx.filter = `blur(${((1 - crisp) * 7).toFixed(2)}px)`; ctx.drawImage(tgCanvas[s], 0, 0, W, H); ctx.restore(); }
    }
    requestAnimationFrame(frame);
  })();
})();
