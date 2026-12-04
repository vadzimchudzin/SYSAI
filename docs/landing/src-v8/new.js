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

  /* ====================== 1. hero: particle sphere, orbits, agents ====================== */
  (() => {
    const cv = $('#n-sphere'), stage = $('#n-stage'); if (!cv) return;
    const ctx = cv.getContext('2d'); let W = 0, H = 0, D = 1, R = 200;
    const N = 4200, P = [];
    for (let i = 0; i < N; i++) { /* fibonacci sphere, start scattered */
      const y = 1 - (i + .5) / N * 2, r = Math.sqrt(1 - y * y), th = i * 2.399963229728653;
      const a = Math.random() * 6.283, d = 1.6 + Math.random() * 2.2;
      P.push({ x: Math.cos(th) * r, y, z: Math.sin(th) * r, sx: Math.cos(a) * d, sy: (Math.random() - .5) * 2.4, sz: Math.sin(a) * d, dl: Math.random() * .9 + Math.abs(y) * .4, sz0: .6 + Math.random() * .8 });
    }
    /* three orbits: radius, tilt around X, tilt around Z, speed */
    const RINGS = [{ r: 1.34, ax: 1.24, az: .16, sp: .11 }, { r: 1.52, ax: 1.4, az: -.28, sp: -.075 }, { r: 1.16, ax: .42, az: 1.12, sp: .09 }];
    const AG = [
      { n: 'Слух', s: 'речь в текст', t: 'var(--lx-blue)', ring: 0, a: 0 },
      { n: 'Кто говорит', s: 'голоса по памяти', t: 'var(--lx-violet)', ring: 0, a: 2.1 },
      { n: 'Секретарь', s: 'протокол и задачи', t: 'var(--lx-coral)', ring: 0, a: 4.2 },
      { n: 'Ассистент', s: 'сроки в Telegram', t: 'var(--lx-amber)', ring: 1, a: 1.0 },
      { n: 'Инженер ПЛК', s: 'код ST и LD', t: 'var(--lx-coral)', ring: 1, a: 3.3, st: 'пишет' },
      { n: 'Экраны', s: 'мнемосхемы панели', t: 'var(--lx-green)', ring: 1, a: 5.3 }
    ];
    const host = $('#n-agents');
    AG.forEach(g => { const el = document.createElement('div'); el.className = 'n-chip'; el.style.setProperty('--tone', g.t);
      el.innerHTML = `<i class="lx-sq"></i><span><b>${g.n}</b><small>${g.s}</small></span>` + (g.st ? `<em>${g.st}</em>` : ''); host.appendChild(el); g.el = el; });
    const COMETS = [{ ring: 0, a: .3, sp: .55 }, { ring: 1, a: 2.4, sp: -.42 }, { ring: 2, a: 4.1, sp: .5 }, { ring: 0, a: 3.6, sp: .38 }];
    let msgs = 0; const msgEl = $('#n-msg'), memEl = $('#n-mem'), clk = $('#n-clock'); let mem = 12480;

    function size() { const b = stage.getBoundingClientRect(); D = Math.min(2, devicePixelRatio || 1); W = b.width; H = b.height; cv.width = W * D; cv.height = H * D; R = Math.min(H * .31, W * .2); }
    size(); addEventListener('resize', size);
    let mx = 0, my = 0, tmx = 0, tmy = 0;
    stage.addEventListener('pointermove', e => { const b = stage.getBoundingClientRect(); tmx = (e.clientX - b.left) / b.width - .5; tmy = (e.clientY - b.top) / b.height - .5; });
    stage.addEventListener('pointerleave', () => { tmx = tmy = 0; });

    function rotRing(rg, a) { /* point on a tilted ring */
      let x = Math.cos(a) * rg.r, y = 0, z = Math.sin(a) * rg.r;
      const c1 = Math.cos(rg.ax), s1 = Math.sin(rg.ax); [y, z] = [y * c1 - z * s1, y * s1 + z * c1];
      const c2 = Math.cos(rg.az), s2 = Math.sin(rg.az); [x, y] = [x * c2 - y * s2, x * s2 + y * c2];
      return [x, y, z];
    }
    let t0 = performance.now(), visible = true, last = t0;
    new IntersectionObserver(([e]) => { visible = e.isIntersecting; }).observe(stage);
    setTimeout(() => $('#n-word').classList.add('on'), 60);

    function frame(now) {
      requestAnimationFrame(frame);
      const dt = Math.min(.05, (now - last) / 1000); last = now; const t = (now - t0) / 1000;
      if (!visible) return;
      mx += (tmx - mx) * .04; my += (tmy - my) * .04;
      const rotY = t * .09 + mx * .5, tilt = .32 + my * .25, cy = Math.cos(rotY), sy = Math.sin(rotY), ct = Math.cos(tilt), st = Math.sin(tilt);
      const cx0 = W / 2, cy0 = H / 2, F = 3.4;
      const proj = (x, y, z) => { /* rotate Y then X, perspective */
        let X = x * cy - z * sy, Z = x * sy + z * cy, Y = y;
        [Y, Z] = [Y * ct - Z * st, Y * st + Z * ct];
        const k = F / (F + Z); return [cx0 + X * R * k, cy0 + Y * R * k, Z, k];
      };
      ctx.setTransform(D, 0, 0, D, 0, 0); ctx.clearRect(0, 0, W, H);
      /* soft core light */
      const g = ctx.createRadialGradient(cx0, cy0, R * .1, cx0, cy0, R * 1.5);
      g.addColorStop(0, 'rgba(187,167,232,.10)'); g.addColorStop(.55, 'rgba(234,154,164,.04)'); g.addColorStop(1, 'rgba(0,0,0,0)');
      ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
      /* back halves of rings first */
      const ringPts = RINGS.map((rg, ri) => { const pts = []; for (let k = 0; k < 220; k++) { const a = k / 220 * 6.283 + t * rg.sp * .3; const [x, y, z] = rotRing(rg, a); pts.push(proj(x, y, z)); } return pts; });
      const drawRing = front => ringPts.forEach((pts, ri) => { for (let k = 0; k < pts.length; k += 1) { const p = pts[k]; if ((p[2] < 0) !== front) continue;
        const al = (front ? .38 : .12) * (k % 3 === 0 ? 1 : .45); const c = brand((p[0] - cx0) / (R * 3.4) + .5);
        ctx.fillStyle = `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${al})`; ctx.fillRect(p[0] - .6, p[1] - .6, 1.2, 1.2); } });
      drawRing(false);
      /* sphere */
      const intro = reduced ? 1 : t / 2.6;
      for (let i = 0; i < N; i++) {
        const p = P[i], u = ease(clamp((intro - p.dl * .5) / .9, 0, 1));
        const x = lerp(p.sx, p.x, u), y = lerp(p.sy, p.y, u), z = lerp(p.sz, p.z, u);
        const [X, Y, Z, k] = proj(x, y, z); const depth = (1 - Z) / 2; /* 1 front, 0 back */
        const c = brand((X - cx0) / (R * 2.2) + .5), al = (.1 + depth * .78) * (.35 + u * .65), s = (.55 + depth * 1.15) * p.sz0 * k;
        ctx.fillStyle = `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${al.toFixed(3)})`; ctx.fillRect(X - s / 2, Y - s / 2, s, s);
      }
      /* latitude glints: a slow scan line across the sphere */
      const scan = ((t * .18) % 1.4) - .2; ctx.strokeStyle = 'rgba(243,240,233,.05)'; ctx.lineWidth = 1;
      ctx.beginPath(); for (let k = 0; k <= 80; k++) { const a = k / 80 * 6.283, yy = scan * 2 - 1, rr = Math.sqrt(Math.max(0, 1 - yy * yy)); const [X, Y] = proj(Math.cos(a) * rr, yy, Math.sin(a) * rr); k ? ctx.lineTo(X, Y) : ctx.moveTo(X, Y); } ctx.stroke();
      drawRing(true);
      /* comets on the rings: A2A messages between agents */
      COMETS.forEach(cm => { cm.a += cm.sp * dt; const rg = RINGS[cm.ring];
        for (let j = 18; j >= 0; j--) { const [x, y, z] = rotRing(rg, cm.a - Math.sign(cm.sp) * j * .028 + t * rg.sp * .3); const p = proj(x, y, z);
          const al = (1 - j / 19) * (p[2] < 0 ? .9 : .35), c = brand((p[0] - cx0) / (R * 3.4) + .5), s = (j ? 1.6 : 3.2) * p[3];
          ctx.fillStyle = `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${al})`; ctx.beginPath(); ctx.arc(p[0], p[1], s, 0, 6.283); ctx.fill(); }
        if (Math.floor(cm.a / 2.1) !== cm.k) { cm.k = Math.floor(cm.a / 2.1); msgs++; } });
      /* agents ride the first two rings */
      AG.forEach(a => { const rg = RINGS[a.ring]; const [x, y, z] = rotRing(rg, a.a + t * rg.sp * .3); const p = proj(x, y, z);
        const front = p[2] < .15; const node = brand((p[0] - cx0) / (R * 3.4) + .5);
        ctx.fillStyle = `rgba(${node[0] | 0},${node[1] | 0},${node[2] | 0},${front ? .95 : .35})`; ctx.beginPath(); ctx.arc(p[0], p[1], 2.6 * p[3], 0, 6.283); ctx.fill();
        ctx.strokeStyle = `rgba(243,240,233,${front ? .18 : .06})`; ctx.beginPath(); ctx.arc(p[0], p[1], 7 * p[3], 0, 6.283); ctx.stroke();
        const side = p[0] > cx0 ? 1 : -1, w = a.el.offsetWidth, h = a.el.offsetHeight;
        const lx = p[0] + side * 14, ly = clamp(p[1] - h / 2, 34, H - h - 34); const xx = clamp(side > 0 ? lx : lx - w, 4, W - w - 4);
        ctx.strokeStyle = `rgba(243,240,233,${front ? .22 : .07})`; ctx.beginPath(); ctx.moveTo(p[0] + side * 7 * p[3], p[1]); ctx.lineTo(lx, p[1]); ctx.stroke();
        a.el.style.transform = `translate(${xx.toFixed(1)}px,${ly.toFixed(1)}px) scale(${(.86 + .14 * (1 - p[2]) / 2).toFixed(3)})`;
        a.el.style.opacity = (intro < 1.1 ? smooth((intro - .8) / .3) : 1) * (front ? 1 : .22); a.el.style.zIndex = front ? 5 : 1; });
      if (!(now % 7 | 0)) {}
    }
    requestAnimationFrame(frame);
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
