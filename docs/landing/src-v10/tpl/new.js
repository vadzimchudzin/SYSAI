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
    let NX = 170, NZ = 70, PT = [];
    /* --- value noise in 3D, for the boil --- */
    const PERM = new Uint8Array(512); { const p = [...Array(256).keys()]; for (let i = 255; i > 0; i--) { const j = (Math.random() * (i + 1)) | 0; [p[i], p[j]] = [p[j], p[i]]; } for (let i = 0; i < 512; i++) PERM[i] = p[i & 255]; }
    const hs = (x, y, z) => PERM[PERM[PERM[x & 255] + (y & 255)] + (z & 255)] / 127.5 - 1;
    const sm = t => t * t * (3 - 2 * t);
    function vn(x, y, z) { const X = Math.floor(x), Y = Math.floor(y), Z = Math.floor(z), u = sm(x - X), v = sm(y - Y), w = sm(z - Z);
      const a = lerp(hs(X, Y, Z), hs(X + 1, Y, Z), u), b = lerp(hs(X, Y + 1, Z), hs(X + 1, Y + 1, Z), u), c = lerp(hs(X, Y, Z + 1), hs(X + 1, Y, Z + 1), u), d = lerp(hs(X, Y + 1, Z + 1), hs(X + 1, Y + 1, Z + 1), u);
      return lerp(lerp(a, b, v), lerp(c, d, v), w); }

    function grid() { NX = mob() ? 92 : 156; NZ = mob() ? 50 : 64; PT = [];
      for (let k = 0; k < NZ; k++) for (let i = 0; i < NX; i++) PT.push({ u: (i + (k % 2) * .5) / (NX - 1), z: k / (NZ - 1), j: Math.random() * 6.283, s0: .7 + Math.random() * .6, bx: 0, by: 0, x: 0, y: 0 }); }
    /* perspective of the plane: z=0 far edge (horizon), z=1 near edge */
    const sc = z => .4 + .6 * z;
    const sy = z => HOR + DEP * Math.pow(z, 1.5);
    const sx = (u, z) => W / 2 + (u - .5) * W * 1.6 * sc(z);
    function size() { const b = stage.getBoundingClientRect(); D = Math.min(2, devicePixelRatio || 1); W = b.width; H = b.height; cv.width = W * D; cv.height = H * D; HOR = H * (mob() ? .4 : .37); DEP = H * .72; grid(); }
    size(); addEventListener('resize', size);

    /* --- ripples, in plane units so they keep the perspective --- */
    const RIP = []; /* {u,z,t0,a} */
    function ripple(u, z, a) { if (RIP.length > 14) RIP.shift(); RIP.push({ u, z, t0: T, a }); }
    const LATER = []; /* [time, fn] */
    const later = (dt, fn) => LATER.push([T + dt, fn]);
    let T = 0;
    /* busy zones: what is on the surface now, so new things surface elsewhere */
    const BUSY = [];
    const free = (u, z, du, dz) => !BUSY.some(b => Math.abs(b.u - u) < du && Math.abs(b.z - z) < dz) && !(Math.abs(u - .5) < .2 && z < .3);
    function place(du, dz) { let u, z, k = 0; do { u = .08 + Math.random() * .84; z = .16 + Math.random() * .7; k++; } while (k < 30 && !free(u, z, du, dz)); return [u, z]; }

    /* --- agents surface, ride the waves, then sink --- */
    const AG = [
      { n: 'Слух', s: 'речь в текст', t: 'var(--lx-blue)' }, { n: 'Кто говорит', s: 'голоса по памяти', t: 'var(--lx-violet)' },
      { n: 'Секретарь', s: 'протокол и задачи', t: 'var(--lx-coral)' }, { n: 'Ассистент', s: 'сроки в Telegram', t: 'var(--lx-amber)' },
      { n: 'Инженер ПЛК', s: 'код ST и LD', t: 'var(--lx-coral)', st: 'пишет' }, { n: 'Экраны', s: 'мнемосхемы панели', t: 'var(--lx-green)' }];
    const host = $('#n-agents');
    AG.forEach(g => { const el = document.createElement('div'); el.className = 'n-chip'; el.style.setProperty('--tone', g.t); el.style.opacity = 0;
      el.innerHTML = `<i class="lx-sq"></i><span><b>${g.n}</b><small>${g.s}</small></span>` + (g.st ? `<em>${g.st}</em>` : ''); host.appendChild(el); g.el = el; g.on = false; g.next = .6 + Math.random() * 2.5; });
    function agentUp(g) { const [u, z] = place(.2, .2); g.u = u; g.z = z; g.t0 = T; g.life = 4.5 + Math.random() * 2.5; g.on = true; g.b = { u, z }; BUSY.push(g.b); ripple(u, z, 9); }

    /* --- shapes that surface from the boil: files, code, tools of the service --- */
    const ICON = window.SYSAI_ICONS || {};
    const SHAPES = [
      ['file', 'ТЗ_ЛОЗ-1', 'PDF', '#e0605a'], ['code', ['xRun := DI_Start', '   AND DI_EStop;']], ['logo', 'telegram'], ['file', 'main', 'ST', '#bba7e8'],
      ['word', 'Machine Expert'], ['code', ['fbSpeed(IN := DQ_Elevator,', '        PT := T#3S);']], ['file', 'io_map', 'CSV', '#8fd3a0'], ['word', 'EasyBuilder Pro'],
      ['ladder'], ['file', 'hmi_main', 'EMTP', '#86acee'], ['code', ['%IX0.0  DI_Backup', '%QX1.3  DQ_Gate']], ['word', 'CODESYS'], ['file', 'Схема_Э3', 'PDF', '#e0605a'],
      ['word', 'Modbus TCP'], ['file', 'main', 'LD', '#e9b872'], ['code', ['DQ_Gate := DQ_Elevator', '  AND NOT DI_Backup;']], ['word', 'Haiwell'], ['word', 'Weintek'],
      ['file', 'Протокол_15.11', 'PDF', '#e0605a'], ['word', 'Bitrix24'], ['code', ['IF GVL.xAlarm THEN', '  DQ_Lamp := TRUE;']], ['word', 'TM241CE24T']];
    let shapeI = 0; for (let i = SHAPES.length - 1; i > 0; i--) { const j = (Math.random() * (i + 1)) | 0; [SHAPES[i], SHAPES[j]] = [SHAPES[j], SHAPES[i]]; }
    function raster(sh) { /* draw a shape offscreen and return its points */
      const oc = document.createElement('canvas'), w = 230, h = 120; oc.width = w; oc.height = h; const c = oc.getContext('2d'); c.fillStyle = '#fff'; c.strokeStyle = '#fff'; c.textBaseline = 'middle';
      const [kind, a, b, col] = sh; let tone = null;
      if (kind === 'file') { const o = 20; c.lineWidth = 3; c.beginPath(); c.moveTo(62 + o, 8); c.lineTo(112 + o, 8); c.lineTo(130 + o, 26); c.lineTo(130 + o, 96); c.lineTo(62 + o, 96); c.closePath(); c.stroke();
        c.beginPath(); c.moveTo(112 + o, 8); c.lineTo(112 + o, 26); c.lineTo(130 + o, 26); c.stroke(); for (let i = 0; i < 4; i++) c.fillRect(72 + o, 38 + i * 10, 44 - (i % 2) * 14, 3);
        c.fillRect(52 + o, 74, 56, 20); c.globalCompositeOperation = 'destination-out'; c.font = `700 13px ${SANS}`; c.textAlign = 'center'; c.fillText(b, 80 + o, 85); c.globalCompositeOperation = 'source-over';
        c.font = `500 12px ${MONO}`; c.fillText(a + '.' + b.toLowerCase(), 96 + o, 112); tone = col; }
      else if (kind === 'code') { c.font = `600 16px ${MONO}`; c.textAlign = 'left'; a.forEach((l, i) => c.fillText(l, 4, 40 + i * 26)); }
      else if (kind === 'word') { c.font = `600 ${a.length > 10 ? 23 : 29}px ${SANS}`; c.textAlign = 'center'; c.fillText(a, w / 2, h / 2); }
      else if (kind === 'ladder') { const o = 20; c.lineWidth = 3; c.beginPath(); c.moveTo(8 + o, 14); c.lineTo(8 + o, 106); c.moveTo(182 + o, 14); c.lineTo(182 + o, 106);
        [40, 84].forEach(y => { c.moveTo(8 + o, y); c.lineTo(44 + o, y); c.moveTo(44 + o, y - 12); c.lineTo(44 + o, y + 12); c.moveTo(56 + o, y - 12); c.lineTo(56 + o, y + 12); c.moveTo(56 + o, y); c.lineTo(92 + o, y);
          c.moveTo(92 + o, y - 12); c.lineTo(92 + o, y + 12); c.moveTo(104 + o, y - 12); c.lineTo(104 + o, y + 12); c.moveTo(104 + o, y); c.lineTo(136 + o, y); c.moveTo(164 + o, y); c.lineTo(182 + o, y); }); c.stroke();
        [40, 84].forEach(y => { c.beginPath(); c.arc(150 + o, y, 13, Math.PI * .6, Math.PI * 1.4); c.stroke(); c.beginPath(); c.arc(150 + o, y, 13, -Math.PI * .4, Math.PI * .4); c.stroke(); }); }
      else if (kind === 'logo' && ICON[a]) { c.save(); c.translate(w / 2 - 42, 18); c.scale(3.5, 3.5); c.fill(new Path2D(ICON[a])); c.restore(); }
      const d = c.getImageData(0, 0, w, h).data, pts = [], st = mob() ? 3 : 2;
      for (let y = 0; y < h; y += st) for (let x = 0; x < w; x += st) if (d[(y * w + x) * 4 + 3] > 110) pts.push([x - w / 2, y - h]);
      return { pts, tone };
    }
    const APP = []; /* shapes rising out of the surface */
    function spawn(u, z) {
      const sh = SHAPES[shapeI++ % SHAPES.length], r = raster(sh);
      if (u === undefined) [u, z] = place(.24, .26);
      const k = sc(z) * (mob() ? .66 : 1.1), P = r.pts.map(([x, y]) => ({ tx: x * k, ty: y * k, ox: (Math.random() - .5) * 70 * k, j: Math.random() * 6.283, d: Math.random() * .4 }));
      const A = { u, z, t0: T, P, tone: r.tone, life: 3.4 + Math.random() * 1.2 }; A.b = { u, z }; BUSY.push(A.b); APP.push(A); ripple(u, z, 10); msgs++;
    }

    /* --- the cursor: pull, rhythm, tear-off into a boiling sphere --- */
    let mx = -1e4, my = -1e4, inside = false, tens = 0, teff = 0, tv = 0, cool = 0, pmx = 0, pmy = 0;
    let SPH = null;
    stage.addEventListener('pointermove', e => { const b = stage.getBoundingClientRect(); mx = e.clientX - b.left; my = e.clientY - b.top; inside = true; });
    stage.addEventListener('pointerleave', () => { inside = false; });
    const tensEl = $('#n-tens');

    let last = performance.now(), visible = true, nextSpawn = .8, nextBub = 0, msgs = 0;
    new IntersectionObserver(([e]) => { visible = e.isIntersecting; }).observe(stage);
    setTimeout(() => $('#n-word').classList.add('on'), 60);
    const NB = 6, NA = 9; const BX = Array.from({ length: NB * NA }, () => []);

    function height(p, t) { /* boil: three octaves of moving noise, a swell, and every ripple */
      const n = vn(p.u * 6, p.z * 4.5, t * .9) * .62 + vn(p.u * 15 + 40, p.z * 10, t * 1.9) * .28 + vn(p.u * 34 + 90, p.z * 22, t * 3.2) * .1;
      let h = n * 40 + Math.sin(p.u * 8 + t * 1.1) * Math.sin(p.z * 5 - t * .8) * 7;
      for (const r of RIP) { const age = t - r.t0, dx = (p.u - r.u) * 3.1, dz = (p.z - r.z) * 1.3, d = Math.sqrt(dx * dx + dz * dz), f = d - age * .6;
        if (f < -1.4 || f > .25) continue; h += r.a * Math.sin(f * 24) * Math.exp(-f * f * 14) * Math.exp(-age * .6) * (1 / (1 + d * 1.6)); }
      return h * sc(p.z);
    }
    const ground = (u, z) => sy(z) - height({ u, z }, T);

    function tear(tip) {
      let cx = 0, cy = 0, u = 0, z = 0; tip.forEach(p => { cx += p.x; cy += p.y; u += p.u; z += p.z; }); const n = tip.length; cx /= n; cy /= n; u /= n; z /= n;
      const take = n > 700 ? tip.filter((_, i) => i % Math.ceil(n / 700) === 0) : tip, m = take.length;
      const R = clamp(Math.sqrt(m) * 1.9, 22, 52) * (mob() ? .75 : 1), ga = Math.PI * (3 - Math.sqrt(5));
      const P = take.map((p, i) => { const yy = 1 - (i + .5) / m * 2, rr = Math.sqrt(1 - yy * yy), th = i * ga; return { dx: Math.cos(th) * rr, dy: yy, dz: Math.sin(th) * rr, x0: p.x, y0: p.y, d: Math.random() * .18, j: Math.random() * 6.283 }; });
      SPH = { x: cx, y: Math.min(cy, my) - R * .6, vy: 0, R, u, z, t0: T, P, st: 'form' };
      tens = 0; cool = 2.2; tv = -7; /* the surface snaps back with an overshoot */
      ripple(u, z, 13);
    }
    function drawSphere(dt) {
      const S = SPH, age = T - S.t0;
      if (S.st !== 'merge') {
        if (age > 1.15 && S.st !== 'fall') S.st = 'fall';
        if (S.st === 'fall') { S.vy += 1700 * dt; S.y += S.vy * dt; const g = ground(S.u, S.z);
          if (S.y + S.R * .55 >= g) { S.st = 'merge'; S.t1 = T; S.gy = g; S.vimp = S.vy;
            const { u, z } = S; ripple(u, z, 18); later(.16, () => ripple(u, z, 11)); later(.38, () => ripple(u, z, 6)); later(.22, () => spawn(u, z)); } }
        else S.y -= 14 * dt;
      }
      const rot = age * 1.7, cs = Math.cos(rot), sn = Math.sin(rot), stretch = S.st === 'fall' ? 1 + Math.min(.28, S.vy / 3500) : 1;
      const mt = S.st === 'merge' ? clamp((T - S.t1) / .75, 0, 1) : 0;
      for (const q of S.P) {
        const rx = q.dx * cs - q.dz * sn, rz = q.dx * sn + q.dz * cs;
        const boil = 1 + .24 * vn(q.dx * 2.3 + age * 2.2, q.dy * 2.3, q.dz * 2.3 + age * 1.3) + .05 * Math.sin(T * 40 + q.j);
        let x = S.x + rx * S.R * boil / Math.sqrt(stretch), y = S.y + q.dy * S.R * boil * stretch;
        if (S.st === 'form' || age < .6) { const f = ease(clamp((age - q.d) / .42, 0, 1)); x = lerp(q.x0, x, f); y = lerp(q.y0, y, f); }
        if (mt > 0) { const sp = 1 + mt * 1.6; x = S.x + rx * S.R * sp; y = lerp(y, S.gy + Math.abs(q.dy) * 10 * mt + rz * 4, ease(mt * 1.5)); }
        const a = (.35 + .55 * (rz + 1) / 2) * (1 - mt * mt), s = 1.3 + (rz + 1) * .7;
        ctx.fillStyle = `rgba(172,170,164,${a.toFixed(2)})`; ctx.fillRect(x - s / 2, y - s / 2, s, s);
      }
      if (mt >= 1) SPH = null;
    }

    function frame(now) {
      requestAnimationFrame(frame);
      const dt = Math.min(.05, (now - last) / 1000); last = now; T += dt; if (!visible) return;
      while (RIP.length && T - RIP[0].t0 > 4.2) RIP.shift();
      for (let k = LATER.length - 1; k >= 0; k--) if (T >= LATER[k][0]) { const f = LATER[k][1]; LATER.splice(k, 1); f(); }
      if (!reduced) {
        /* bubbles: the boil keeps bursting by itself */
        if (T > nextBub) { ripple(.05 + Math.random() * .9, .1 + Math.random() * .85, 4 + Math.random() * 7); nextBub = T + .2 + Math.random() * .3; }
        if (T > nextSpawn && APP.length < (mob() ? 2 : 4)) { spawn(); nextSpawn = T + .9 + Math.random() * 1; }
        const shown = AG.filter(g => g.on).length;
        AG.forEach(g => { if (!g.on && T > g.next && shown < (mob() ? 2 : 3)) agentUp(g); });
      }
      /* tension builds while the cursor stays near the surface; 5 s and a piece tears off */
      const near = inside && my > HOR - H * .3 && !reduced && !SPH; cool = Math.max(0, cool - dt);
      const sp = Math.hypot(mx - pmx, my - pmy) / Math.max(dt, .001); pmx = mx; pmy = my;
      if (near && !cool) tens = Math.min(1, tens + dt / 5 - (sp > 1500 ? dt * .4 : 0)); else tens = Math.max(0, tens - dt * .7);
      tv += ((near && !cool ? .25 + tens * .75 : 0) - teff) * 60 * dt - tv * 7 * dt; teff += tv * dt; /* spring: overshoots when it snaps back */
      if (tensEl) tensEl.textContent = near && !cool ? Math.round(tens * 100) + '%' : '—';
      const beat = .5 + .5 * Math.sin(T * 6.283 * (1.3 + tens * 1.7)), beatK = Math.pow(beat, 3);
      const sig = (mob() ? 56 : 84) + 90 * Math.max(0, teff);
      const ax = mx, ay = my > HOR ? my - (24 + 150 * tens) * (mob() ? .6 : 1) : my;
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
        const crest = clamp((sy(p.z) - p.by) / (34 * sc(p.z)), -1, 1);
        const a = clamp((.1 + p.z * .55 + crest * .3 + lift * .5) * (T < 2.2 && !reduced ? smooth(T / 2.2 - (1 - p.z) * .4 + .4) : 1), 0, 1);
        if (y < -4 || y > H + 4) continue;
        const ci = Math.min(NB - 1, (clamp((x / W - .5) * .8 + .5, 0, .999) * NB) | 0), ai = Math.min(NA - 1, (a * NA) | 0);
        const s = (.7 + 1.5 * sc(p.z)) * p.s0 * (1 + lift * .6 + Math.max(0, crest) * .25); BX[ci * NA + ai].push(x, y, s);
      }
      if (tens >= 1 && tip.length > 12 && !SPH) tear(tip);
      ctx.setTransform(D, 0, 0, D, 0, 0); ctx.clearRect(0, 0, W, H);
      const g = ctx.createLinearGradient(0, HOR - 70, 0, HOR + DEP * .5); g.addColorStop(0, 'rgba(0,0,0,0)'); g.addColorStop(.3, 'rgba(187,167,232,.06)'); g.addColorStop(1, 'rgba(0,0,0,0)');
      ctx.fillStyle = g; ctx.fillRect(0, HOR - 70, W, DEP);
      if (teff > .05 && inside) { const rg = ctx.createRadialGradient(mx, my, 0, mx, my, 60 + tens * 50); rg.addColorStop(0, `rgba(243,168,162,${(.07 + .12 * tens * beatK).toFixed(3)})`); rg.addColorStop(1, 'rgba(0,0,0,0)'); ctx.fillStyle = rg; ctx.fillRect(mx - 120, my - 120, 240, 240); }
      for (let ci = 0; ci < NB; ci++) { const c = brand((ci + .5) / NB);
        for (let ai = 0; ai < NA; ai++) { const arr = BX[ci * NA + ai]; if (!arr.length) continue; ctx.fillStyle = `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${((ai + .5) / NA).toFixed(2)})`;
          for (let k = 0; k < arr.length; k += 3) { const s = arr[k + 2]; ctx.fillRect(arr[k] - s / 2, arr[k + 1] - s / 2, s, s); } } }
      /* agents rise out of the boil, ride it, and sink back */
      AG.forEach(a => { if (!a.on) return; const age = T - a.t0;
        if (age > a.life) { a.on = false; a.el.style.opacity = 0; a.next = T + 1.2 + Math.random() * 3; BUSY.splice(BUSY.indexOf(a.b), 1); ripple(a.u, a.z, 9); return; }
        const up = ease(age / .8), dn = smooth((age - (a.life - .8)) / .8), vis = up * (1 - dn);
        const x = sx(a.u, a.z), gy = ground(a.u, a.z), rise = (20 + 6 * a.z) * vis, y = gy - rise, w = a.el.offsetWidth, h = a.el.offsetHeight;
        ctx.strokeStyle = `rgba(243,240,233,${(.2 * vis).toFixed(2)})`; ctx.beginPath(); ctx.moveTo(x, gy); ctx.lineTo(x, y); ctx.stroke();
        ctx.fillStyle = `rgba(243,240,233,${(.8 * vis).toFixed(2)})`; ctx.beginPath(); ctx.arc(x, gy, 2, 0, 6.283); ctx.fill();
        a.el.style.transform = `translate(${clamp(x - w / 2, 4, W - w - 4).toFixed(1)}px,${(y - h).toFixed(1)}px) scale(${((.8 + .2 * a.z) * (.7 + .3 * vis)).toFixed(3)})`;
        a.el.style.opacity = (vis * (.6 + .4 * a.z)).toFixed(3); a.el.style.filter = `blur(${((1 - vis) * 4).toFixed(1)}px)`; a.el.style.zIndex = 2 + Math.round(a.z * 5); });
      /* shapes rise out of the boil, hold and tremble, then sink back */
      for (let k = APP.length - 1; k >= 0; k--) { const A = APP[k], age = T - A.t0;
        if (age > A.life) { ripple(A.u, A.z, 10); BUSY.splice(BUSY.indexOf(A.b), 1); APP.splice(k, 1); continue; }
        const bx = sx(A.u, A.z), by = ground(A.u, A.z) - 6, c = A.tone ? null : brand(bx / W);
        ctx.fillStyle = A.tone || `rgb(${c[0] | 0},${c[1] | 0},${c[2] | 0})`;
        for (const q of A.P) { const up = ease(clamp((age - q.d) / .9, 0, 1)), down = clamp((age - (A.life - .95) - q.d * .6) / .8, 0, 1), dn = down * down;
          const amp = (.8 + 1.8 * (1 - up)) * sc(A.z), tx = q.tx + Math.sin(T * 9 + q.j) * amp, ty = q.ty + Math.cos(T * 11 + q.j) * amp;
          const x = bx + lerp(q.ox, tx, up) * (1 - dn) + q.ox * dn * .4, y = by + lerp(0, ty, up) * (1 - dn);
          ctx.globalAlpha = clamp(up * (1 - dn) * .95 + .05, 0, 1) * (.5 + .5 * A.z); const s = 1.3 * sc(A.z) + .3; ctx.fillRect(x - s / 2, y - s / 2, s, s); }
        ctx.globalAlpha = 1; }
      if (SPH) drawSphere(dt);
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

    /* ---------- the five drawings: grain cleaning line ЛОЗ-1 ---------- */
    function pdfThumb(c, x, y, w, h, seed, hot) { /* a small page with lines and a red PDF tag */
      c.fillStyle = hot ? '#2a2825' : '#22211e'; rr(c, x, y, w, h, 4); c.fill(); c.strokeStyle = hot ? 'rgba(240,128,122,.55)' : 'rgba(240,238,230,.12)'; c.lineWidth = 1; c.stroke();
      c.fillStyle = 'rgba(240,238,230,.32)'; c.fillRect(x + 8, y + 10, w * .5, 3);
      for (let k = 0; k < 9; k++) { const lw = (w - 16) * (.55 + ((seed * 7 + k * 13) % 10) / 22); c.fillStyle = 'rgba(240,238,230,.14)'; c.fillRect(x + 8, y + 20 + k * 6.5, lw, 2); }
      if (seed % 2) { c.strokeStyle = 'rgba(240,238,230,.16)'; c.strokeRect(x + 8, y + h - 30, w - 16, 18); }
      c.fillStyle = '#e0605a'; rr(c, x + w - 30, y + h - 15, 24, 11, 2); c.fill(); c.fillStyle = '#fff'; c.font = `700 7.5px ${SANS}`; c.fillText('PDF', x + w - 26, y + h - 7);
    }
    function T0(c, w, h) { /* the object folder: PDFs, one opened, requirements highlighted */
      c.fillStyle = '#1b1a18'; rr(c, 14, 12, w - 28, 30, 6); c.fill(); c.strokeStyle = COL.hair; c.stroke();
      c.font = `500 10.5px ${MONO}`; c.fillStyle = COL.muted; c.fillText('ЛОЗ-1  ›  Документы  ›', 26, 31); c.fillStyle = COL.ink; c.fillText('6 файлов · 92 стр.', 196, 31);
      c.textAlign = 'right'; c.fillStyle = COL.faint; c.fillText('⌕  сигналы, режимы, аварии', w - 26, 31); c.textAlign = 'left';
      const FILES = [['ТЗ_ЛОЗ-1.pdf', '16 стр. · 2.4 МБ', 'читает', COL.gvl], ['Схема_Э3.pdf', '22 стр. · 6.8 МБ', 'прочитан', COL.ok], ['Спецификация.pdf', '6 стр. · 0.4 МБ', 'прочитан', COL.ok],
        ['Перечень_сигналов.pdf', '4 стр. · 0.3 МБ', 'прочитан', COL.ok], ['Паспорт_сепаратора.pdf', '42 стр. · 12 МБ', 'в очереди', COL.muted], ['Протокол_15.11.pdf', '2 стр. · 0.1 МБ', 'прочитан', COL.ok]];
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
      c.font = `500 9.5px ${MONO}`; c.fillStyle = COL.faint; c.fillText('ТЗ_ЛОЗ-1.pdf · СТР. 4 ИЗ 16', px + 18, py + 22); c.textAlign = 'right'; c.fillText('ООО «АГРОТЕРМИНАЛ»', px + pw - 18, py + 22); c.textAlign = 'left';
      c.font = `600 16px ${SANS}`; c.fillStyle = COL.ink; c.fillText('Линия очистки зерна ЛОЗ-1', px + 18, py + 48);
      c.font = `400 11.5px ${SANS}`; c.fillStyle = COL.soft; c.fillText('Раздел 4. Алгоритм работы оборудования', px + 18, py + 66);
      c.fillStyle = COL.hair; c.fillRect(px + 18, py + 78, pw - 36, 1);
      const REQ = [['Т-03', 'сигнал', COL.io, 'Датчик подпора B1 в башмаке нории, сухой контакт.'],
        ['Т-06', 'режим', COL.kw, 'Пуск против потока: аспиратор, сепаратор, нория, пауза 3 с.'],
        ['Т-07', 'режим', COL.kw, 'Задвижка Y1 открыта, пока нет подпора и силос не полон.'],
        ['Т-09', 'сигнал', COL.num, 'Ток нории A1: 4–20 мА, диапазон 0–50 А.'],
        ['Т-11', 'авария', COL.gvl, 'Нет импульсов скорости нории 3 с: обрыв ленты, стоп линии.'],
        ['Т-14', 'авария', COL.gvl, 'Аварийный стоп S0: остановить линию, включить лампу H1.'],
        ['Т-19', 'экран', COL.ok, 'Мнемосхема: т/ч, принято за смену, ток нории, журнал.']];
      const lh = Math.min(50, (ph - 130) / REQ.length);
      REQ.forEach(([id, kind, col, txt], i) => { const yy = py + 104 + i * lh;
        c.fillStyle = col; c.globalAlpha = .1; rr(c, px + 14, yy - 15, pw - 28, lh - 8, 5); c.fill(); c.globalAlpha = 1;
        c.fillStyle = col; c.fillRect(px + 14, yy - 15, 2, lh - 8);
        c.font = `500 10px ${MONO}`; c.fillText(`${id} · ${kind}`, px + 26, yy + 1);
        c.font = `400 12px ${SANS}`; c.fillStyle = COL.ink; wrapText(c, txt, px + 122, yy + 1, pw - 146, 15); });
      c.font = `400 10px ${MONO}`; c.fillStyle = COL.faint; c.fillText('найдено 26 требований · 19 сигналов · 6 режимов · 5 аварий', px + 18, py + ph - 16);
    }
    function T1(c, w, h) { /* signal map: field devices wired to module terminals */
      const IN = [['B1', 'Подпор в башмаке нории', 'DI_Backup', '%IX0.0', COL.io], ['SS1', 'Контроль скорости нории', 'DI_Speed', '%IX0.1', COL.io], ['LS2', 'Силос С-2 полный', 'DI_SiloFull', '%IX0.2', COL.io],
        ['S1', 'Кнопка «Пуск»', 'DI_Start', '%IX0.3', COL.io], ['S2', 'Кнопка «Стоп»', 'DI_Stop', '%IX0.4', COL.io], ['S0', 'Аварийный стоп', 'DI_EStop', '%IX0.5', COL.gvl], ['A1', 'Ток нории 4–20 мА', 'AI_Current', '%IW2.0', COL.num]];
      const OUT = [['M1', 'Нория через КМ1', 'DQ_Elevator', '%QX1.0'], ['M2', 'Сепаратор СВС', 'DQ_Separator', '%QX1.1'], ['M3', 'Аспиратор', 'DQ_Aspirator', '%QX1.2'],
        ['Y1', 'Задвижка бункера', 'DQ_Gate', '%QX1.3'], ['H1', 'Лампа «Авария»', 'DQ_Lamp', '%QX1.4']];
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
        c.font = `600 11px ${MONO}`; c.fillStyle = col; c.fillText(id, x + 10, cy - 3); c.font = `400 10.5px ${SANS}`; c.fillStyle = COL.soft; c.fillText(name, x + 40, cy - 3);
        c.font = `500 10px ${MONO}`; c.fillStyle = col; c.fillText(tag, x + 40, cy + 12); c.fillStyle = COL.num; c.textAlign = 'right'; c.fillText(addr, x + cardW - 10, cy + 12); c.textAlign = 'left';
        const m = id === 'A1' ? MODS[2] : MODS[1], [tx, ty] = term(m, id === 'A1' ? 0 : i, id === 'A1' ? 1 : 6, -1);
        c.strokeStyle = col; c.globalAlpha = .75; c.lineWidth = 1.3; c.beginPath(); c.moveTo(x + cardW, cy); const mid = (x + cardW + tx) / 2; c.bezierCurveTo(mid, cy, mid, ty, tx - 5, ty); c.stroke(); c.globalAlpha = 1;
        c.fillStyle = col; c.beginPath(); c.arc(x + cardW, cy, 2.5, 0, 6.283); c.fill();
        c.font = `400 8.5px ${MONO}`; c.fillStyle = COL.muted; c.fillText(id === 'A1' ? 'I0' : 'I' + i, tx + 8, ty + 3); });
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
    const ST = `PROGRAM LOZ1_Main
VAR
    fbStart   : TON;    (* пауза между пусками, 3 с *)
    fbSpeed   : TON;    (* нет импульсов скорости нории *)
    rCurrent  : REAL;   (* ток нории, А *)
    xRun      : BOOL;
    iStep     : INT;    (* шаг пуска против потока *)
END_VAR

(* Т-14: пуск, стоп и аварийный стоп *)
xRun := (DI_Start OR xRun) AND DI_Stop AND DI_EStop;

(* Т-09: ток нории 4–20 мА в амперы *)
rCurrent := INT_TO_REAL(AI_Current) * 0.0015;

(* Т-06: пуск против потока, шаг раз в 3 с *)
fbStart(IN := xRun AND NOT fbStart.Q, PT := T#3S);
IF NOT xRun THEN
    iStep := 0;
ELSIF fbStart.Q AND iStep < 3 THEN
    iStep := iStep + 1;
END_IF;
DQ_Aspirator := xRun AND iStep >= 1;
DQ_Separator := xRun AND iStep >= 2;
DQ_Elevator  := xRun AND iStep >= 3;

(* Т-07: задвижка — нет подпора, силос не полон *)
DQ_Gate := DQ_Elevator AND NOT DI_Backup AND NOT DI_SiloFull;

(* Т-11: нет импульсов скорости 3 с — обрыв ленты *)
fbSpeed(IN := DQ_Elevator AND NOT DI_Speed, PT := T#3S);

GVL.xAlarm := fbSpeed.Q OR rCurrent > GVL.rMaxA OR NOT DI_EStop;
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
          else if (/^(T#|\d)/.test(tok)) col = COL.num; else if (/^(INT_TO_REAL|fbStart|fbSpeed)/.test(tok)) col = COL.fn; else if (/^[():=;<>*,+]+$/.test(tok)) col = COL.muted;
          c.fillStyle = col; c.fillText(tok, x, y); x += c.measureText(tok).width; });
        if (com) { c.fillStyle = COL.com; c.font = `italic 400 ${fs}px ${MONO}`; c.fillText(com, x, y); }
        y += lh; });
    }
    function T3(c, w, h) { /* ladder: rails, contacts, coils, timers */
      const L = 34, Rr = w - 30, rungs = [
        { t: 'Цепь 1 · Т-14 пуск и стоп', e: [['NO', 'DI_Start'], ['NO', 'DI_Stop'], ['NO', 'DI_EStop'], ['COIL', 'xRun']], seal: 'xRun', on: [1, 1, 1, 1] },
        { t: 'Цепь 2 · Т-06 аспиратор и сепаратор', e: [['NO', 'xRun'], ['NO', 'xStep1'], ['COIL', 'DQ_Aspirator']], on: [1, 1, 1] },
        { t: 'Цепь 3 · Т-06 нория', e: [['NO', 'DQ_Separator'], ['NO', 'xStep3'], ['COIL', 'DQ_Elevator']], on: [1, 1, 1] },
        { t: 'Цепь 4 · Т-07 задвижка бункера', e: [['NO', 'DQ_Elevator'], ['NC', 'DI_Backup'], ['NC', 'DI_SiloFull'], ['COIL', 'DQ_Gate']], on: [1, 1, 1, 1] },
        { t: 'Цепь 5 · Т-11 обрыв ленты', e: [['NO', 'DQ_Elevator'], ['NC', 'DI_Speed'], ['TON', 'fbSpeed', 'T#3S', 'TON'], ['SET', 'GVL.xAlarm']], on: [1, 0, 0, 0] },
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
    function T4(c, w, h) { /* HMI: grain cleaning line mnemonic + build log */
      const pw = Math.min(w * .66, w - 220), px = 22, py = 22, ph = h - 44;
      c.fillStyle = '#0e0e0d'; rr(c, px - 8, py - 8, pw + 16, ph + 16, 10); c.fill(); c.strokeStyle = 'rgba(240,238,230,.16)'; c.stroke();
      c.fillStyle = '#16202b'; rr(c, px, py, pw, ph, 4); c.fill();
      c.fillStyle = '#1e2c3b'; c.fillRect(px, py, pw, 24); c.font = `600 10.5px ${MONO}`; c.fillStyle = '#e6eef8'; c.fillText('ЛОЗ-1 · Линия очистки зерна', px + 10, py + 16);
      c.font = `400 10px ${MONO}`; c.textAlign = 'right'; c.fillText('смена 2 · 14:32:08', px + pw - 10, py + 16); c.textAlign = 'left';
      /* counters */
      const KP = [['Производит.', '42,6', 'т/ч', '#e6eef8'], ['Принято', '318', 'т', '#8fb3f0'], ['Ток нории', '18,4', 'А', '#8fd3a0'], ['Отход', '1,2', '%', '#e9b872']];
      const kw = (pw - 20 - 30) / 4; KP.forEach(([l, v, u, col], i) => { const x = px + 10 + i * (kw + 10), y = py + 34;
        c.fillStyle = '#1b2632'; rr(c, x, y, kw, 46, 4); c.fill(); c.font = `400 9px ${MONO}`; c.fillStyle = '#9fb3c8'; c.fillText(l.toUpperCase(), x + 8, y + 14);
        c.font = `600 16px ${MONO}`; c.fillStyle = col; c.fillText(v, x + 8, y + 36); const vw = c.measureText(v).width; c.font = `400 9.5px ${MONO}`; c.fillStyle = '#9fb3c8'; c.fillText(u, x + 12 + vw, y + 36); });
      /* mnemonic: hopper → gate → elevator → separator + aspirator → silo */
      const yb = py + ph - 52, S0 = yb - 122, x0 = px + 16, x1 = px + pw - 16, X = f => x0 + (x1 - x0) * f, G = '#e9b872', ON = '#8fd3a0', LN = '#7f95ab';
      const lab = (t, x, y, col, al) => { c.font = `600 8.5px ${SANS}`; c.fillStyle = col; c.textAlign = al || 'center'; c.fillText(t, x, y); c.textAlign = 'left'; };
      const sub = (t, x, y, al) => { c.font = `400 8.5px ${MONO}`; c.fillStyle = '#9fb3c8'; c.textAlign = al || 'center'; c.fillText(t, x, y); c.textAlign = 'left'; };
      const grain = (xa, ya, xb, yb2, n) => { c.fillStyle = G; for (let k = 0; k < n; k++) { const t = (k + .5) / n; c.fillRect(lerp(xa, xb, t) - 1, lerp(ya, yb2, t) - 1 + ((k * 7) % 3) - 1, 2, 2); } };
      /* hopper */
      const hx0 = X(.02), hx1 = X(.16), ht = S0 + 30, hb = yb - 44;
      c.strokeStyle = LN; c.lineWidth = 1.3; c.beginPath(); c.moveTo(hx0, ht); c.lineTo(hx1, ht); c.lineTo((hx0 + hx1) / 2 + 8, hb); c.lineTo((hx0 + hx1) / 2 - 8, hb); c.closePath(); c.stroke();
      c.save(); c.beginPath(); c.moveTo(hx0, ht); c.lineTo(hx1, ht); c.lineTo((hx0 + hx1) / 2 + 8, hb); c.lineTo((hx0 + hx1) / 2 - 8, hb); c.closePath(); c.clip();
      c.fillStyle = 'rgba(233,184,114,.28)'; c.fillRect(hx0, ht + (hb - ht) * .35, hx1 - hx0, hb - ht); c.restore();
      lab('БУНКЕР', (hx0 + hx1) / 2, ht - 8, '#c8d3df');
      const gx = (hx0 + hx1) / 2; c.fillStyle = ON; c.fillRect(gx - 9, hb + 2, 18, 7); sub('Y1 задв.', gx, hb + 22);
      /* elevator */
      const ex = X(.32), et = S0 + 6, ew = 22;
      c.strokeStyle = LN; c.beginPath(); c.moveTo(gx, hb + 9); c.lineTo(ex - ew / 2, yb - 10); c.stroke(); grain(gx, hb + 12, ex - ew / 2, yb - 12, 9);
      c.strokeStyle = ON; c.lineWidth = 1.5; rr(c, ex - ew / 2, et, ew, yb - et, 9); c.stroke(); c.lineWidth = 1;
      c.strokeStyle = 'rgba(143,211,160,.35)'; c.beginPath(); c.moveTo(ex, et + 12); c.lineTo(ex, yb - 10); c.stroke();
      for (let y = et + 14; y < yb - 12; y += 9) { c.fillStyle = 'rgba(143,211,160,.55)'; c.fillRect(ex - 8, y, 5, 3); c.fillStyle = G; c.fillRect(ex + 3, y, 5, 3); }
      lab('НОРИЯ M1', ex - ew / 2 - 6, et + 12, ON, 'right'); sub('SS1 · 1,8 м/с', ex - ew / 2 - 6, et + 24, 'right');
      c.fillStyle = '#8fb3f0'; c.beginPath(); c.arc(ex + ew / 2 + 6, yb - 8, 3, 0, 6.283); c.fill(); sub('B1 подпор', ex + ew / 2 + 12, yb + 2, 'left');
      /* separator + aspirator */
      const sx0 = X(.5), sx1 = X(.7), st = S0 + 52, sb = yb - 14;
      c.strokeStyle = LN; c.beginPath(); c.moveTo(ex + ew / 2, et + 8); c.lineTo(sx0 + 14, st); c.stroke(); grain(ex + ew / 2 + 2, et + 10, sx0 + 14, st - 2, 10);
      c.strokeStyle = ON; c.lineWidth = 1.5; c.strokeRect(sx0, st, sx1 - sx0, sb - st); c.lineWidth = 1;
      for (let k = 0; k < 3; k++) { const y = st + 12 + k * ((sb - st - 20) / 2); c.strokeStyle = 'rgba(159,179,200,.6)'; c.setLineDash([3, 2]); c.beginPath(); c.moveTo(sx0 + 6, y); c.lineTo(sx1 - 6, y + 8); c.stroke(); c.setLineDash([]); grain(sx0 + 10, y - 2, sx1 - 14, y + 5, 7); }
      lab('СЕПАРАТОР M2', (sx0 + sx1) / 2, st - 6, ON); sub('отход 1,2 %', (sx0 + sx1) / 2, sb + 14);
      const ax = sx1 - 14, ay = S0 + 14; c.strokeStyle = ON; c.lineWidth = 1.4; c.beginPath(); c.arc(ax, ay, 10, 0, 6.283); c.stroke();
      for (let k = 0; k < 4; k++) { const a = k * Math.PI / 2 + .4; c.beginPath(); c.moveTo(ax, ay); c.lineTo(ax + Math.cos(a) * 8, ay + Math.sin(a) * 8); c.stroke(); }
      c.lineWidth = 1; c.strokeStyle = LN; c.beginPath(); c.moveTo(ax, ay + 10); c.lineTo(ax, st); c.stroke(); lab('АСПИРАТОР M3', ax - 16, ay + 3, ON, 'right');
      /* to silo */
      const cx0 = X(.82), cx1 = X(.97), ct = S0 + 4;
      c.strokeStyle = LN; c.beginPath(); c.moveTo(sx1, sb - 6); c.lineTo(cx0, sb - 6); c.stroke(); grain(sx1 + 4, sb - 6, cx0 - 4, sb - 6, 12);
      c.strokeStyle = '#8fb3f0'; c.lineWidth = 1.4; c.beginPath(); c.moveTo(cx0, ct + 10); c.lineTo(cx0, yb); c.lineTo(cx1, yb); c.lineTo(cx1, ct + 10); c.quadraticCurveTo((cx0 + cx1) / 2, ct - 6, cx0, ct + 10); c.stroke(); c.lineWidth = 1;
      const lvl = yb - (yb - ct - 10) * .64; c.fillStyle = 'rgba(233,184,114,.32)'; c.fillRect(cx0 + 1, lvl, cx1 - cx0 - 2, yb - lvl - 1); c.fillStyle = G; c.fillRect(cx0 + 1, lvl, cx1 - cx0 - 2, 1.5);
      lab('СИЛОС С-2', (cx0 + cx1) / 2, ct - 10, '#8fb3f0'); c.font = `600 12px ${MONO}`; c.fillStyle = '#e6eef8'; c.textAlign = 'center'; c.fillText('64 %', (cx0 + cx1) / 2, lvl - 6); c.textAlign = 'left';
      sub('LS2', cx1 + 4, ct + 16, 'left');
      sub('поток 42,6 т/ч · влажность 14,2 % · сорность 0,8 %', x0, yb + 20, 'left');
      /* current trend: last 40 minutes */
      const gy = py + 126, gw2 = pw * .62, gh = Math.max(50, S0 - 22 - gy), gx2 = px + 10;
      c.fillStyle = '#1b2632'; rr(c, gx2, gy, gw2, gh, 4); c.fill(); c.font = `400 9px ${MONO}`; c.fillStyle = '#9fb3c8'; c.fillText('ТОК НОРИИ, А · ПОСЛЕДНИЕ 40 МИН', gx2 + 8, gy + 14);
      const gl = gx2 + 30, gr = gx2 + gw2 - 10, gt = gy + 24, gb = gy + gh - 10, vy = v => gb - (v - 14) / 10 * (gb - gt);
      [14, 18, 22].forEach(v => { c.fillStyle = 'rgba(159,179,200,.12)'; c.fillRect(gl, vy(v), gr - gl, 1); c.fillStyle = '#6f849a'; c.fillText(String(v), gx2 + 8, vy(v) + 3); });
      c.setLineDash([3, 3]); c.strokeStyle = 'rgba(239,156,153,.6)'; c.beginPath(); c.moveTo(gl, vy(22)); c.lineTo(gr, vy(22)); c.stroke(); c.setLineDash([]);
      const cur = k => 18 + Math.sin(k * 1.3) * .5 + Math.sin(k * .37) * .8 + (k === 24 ? 2.9 : k === 25 ? 1.2 : 0);
      c.strokeStyle = '#8fd3a0'; c.lineWidth = 1.4; c.beginPath(); for (let k = 0; k < 40; k++) { const xx = gl + k / 39 * (gr - gl); k ? c.lineTo(xx, vy(cur(k))) : c.moveTo(xx, vy(cur(k))); } c.stroke();
      for (let k = 0; k < 40; k++) { c.fillStyle = k === 24 ? '#e9b872' : '#8fd3a0'; c.fillRect(gl + k / 39 * (gr - gl) - 1.5, vy(cur(k)) - 1.5, 3, 3); }
      /* log */
      const lx0 = gx2 + gw2 + 10, aw = px + pw - 10 - lx0; c.fillStyle = '#1b2632'; rr(c, lx0, gy, aw, gh, 4); c.fill(); c.fillStyle = '#9fb3c8'; c.fillText('ЖУРНАЛ', lx0 + 8, gy + 14);
      [['14:31:58', 'подпор снят · работа', '#8fd3a0'], ['14:31:52', 'подпор нории · Y1 закр.', '#e9b872'], ['14:12:44', 'С-1 полный → С-2', '#9fb3c8'], ['14:00:00', 'начало смены 2', '#9fb3c8'], ['13:58:31', 'пуск M3 → M2 → M1', '#8fd3a0']]
        .forEach(([t, m, col], k) => { const yy = gy + 32 + k * 17; if (yy > gy + gh - 6) return; c.fillStyle = '#6f849a'; c.fillText(t, lx0 + 8, yy); c.fillStyle = col; c.fillText(m.length > 23 ? m.slice(0, 22) + '…' : m, lx0 + 62, yy); });
      /* buttons + status */
      const by = py + 92; [['ПУСК', '#2f7a4f', '#e6f8ec'], ['СТОП', '#22303e', '#9fb3c8'], ['СБРОС', '#22303e', '#9fb3c8']].forEach(([t, bg, fg], k) => { c.fillStyle = bg; rr(c, px + 10 + k * 58, by, 52, 22, 3); c.fill(); c.fillStyle = fg; c.font = `600 9.5px ${SANS}`; c.textAlign = 'center'; c.fillText(t, px + 36 + k * 58, by + 14.5); c.textAlign = 'left'; });
      c.font = `400 9.5px ${MONO}`; c.fillStyle = '#9fb3c8'; c.textAlign = 'right'; c.fillText('режим: АВТО · пуск против потока', px + pw - 10, by + 14.5); c.textAlign = 'left';
      c.fillStyle = '#1b2632'; c.fillRect(px, py + ph - 26, pw, 26); c.fillStyle = '#8fd3a0'; c.font = `400 10px ${MONO}`; c.fillText('● нет активных аварий · связь с ПЛК: норма', px + 10, py + ph - 9);
      /* build log */
      const lx = px + pw + 30; let y = py + 10; c.font = `500 10px ${MONO}`; c.fillStyle = COL.faint; c.fillText('ВЫВОД · СБОРКА', lx, y); y += 22;
      [['> Сборка проекта ЛОЗ-1', COL.ink], ['main.st ......... ok', COL.ok], ['main.ld ......... ok', COL.ok], ['GVL ............. ok', COL.ok], ['адреса и типы ... ok', COL.ok],
        ['hmi_main ........ ok', COL.ok], ['', ''], ['> Загрузка в M241', COL.ink], ['192.168.1.10 .... связь', COL.io], ['приложение ...... 100%', COL.num], ['', ''],
        ['0 ошибок', COL.ok], ['0 предупреждений', COL.ok], ['время сборки 00:44', COL.muted]].forEach(([t, col]) => { if (t) { c.font = `400 11px ${MONO}`; c.fillStyle = col; c.fillText(t, lx, y); } y += 19; });
    }
    function rr(c, x, y, w, h, r) { c.beginPath(); c.moveTo(x + r, y); c.arcTo(x + w, y, x + w, y + h, r); c.arcTo(x + w, y + h, x, y + h, r); c.arcTo(x, y + h, x, y, r); c.arcTo(x, y, x + w, y, r); c.closePath(); }
    function wrapText(c, t, x, y, mw, lh) { let line = ''; for (const wd of t.split(' ')) { const tr = line ? line + ' ' + wd : wd; if (c.measureText(tr).width > mw && line) { c.fillText(line, x, y); line = wd; y += lh; } else line = tr; } c.fillText(line, x, y); }

    const DRAW = [T0, T1, T2, T3, T4];
    const META = [
      { file: 'ЛОЗ-1 / Документы', env: '6 PDF · 92 стр.', ag: 'читает папку объекта и выписывает требования', s1: 'агент читает документы', s2: 'ТЗ_ЛОЗ-1.pdf · стр. 4 из 16', s3: '26 требований найдено' },
      { file: 'ЛОЗ-1 / Контроллер / io_map', env: 'Machine Expert 2.2', ag: 'разводит датчики и приводы по входам и выходам', s1: 'агент строит карту сигналов', s2: 'TM241CE24T · 3 модуля', s3: '12 тегов · 0 конфликтов' },
      { file: 'ЛОЗ-1 / Application / main.st', env: 'Machine Expert 2.2', ag: 'пишет логику линии на ST', s1: 'агент пишет код', s2: 'ST · МЭК 61131-3 · UTF-8', s3: '0 ошибок · 0 предупреждений' },
      { file: 'ЛОЗ-1 / Application / main.ld', env: 'Machine Expert 2.2', ag: 'переводит логику в релейные цепи', s1: 'агент рисует LD', s2: 'LD · 6 цепей · TON, TP, S/R', s3: 'совпадает с main.st' },
      { file: 'ЛОЗ-1 / Панель / hmi_main.emtp', env: 'EasyBuilder Pro 6', ag: 'рисует экран и собирает проект', s1: 'агент собирает проект', s2: 'MT8071iE · 800 × 480', s3: '0 ошибок · загружено в ПЛК' }];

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
