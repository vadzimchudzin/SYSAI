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

    /* ---------- the five drawings ---------- */
    function T0(c, w, h) { /* the ТЗ document with numbered requirements */
      const px = 26, pw = w - 52; c.fillStyle = '#1b1a18'; rr(c, px, 16, pw, h - 32, 8); c.fill(); c.strokeStyle = COL.hair; c.stroke();
      let y = 50; c.fillStyle = COL.muted; c.font = `500 10px ${MONO}`; c.fillText('ТЕХНИЧЕСКОЕ ЗАДАНИЕ · РЕД. 3 · СТР. 4 ИЗ 14', px + 24, y);
      c.textAlign = 'right'; c.fillText('ООО «ВОДОКАНАЛ-СЕРВИС»', px + pw - 24, y); c.textAlign = 'left';
      y += 30; c.fillStyle = COL.ink; c.font = `600 19px ${SANS}`; c.fillText('КНС-2. Система управления насосами', px + 24, y);
      y += 22; c.fillStyle = COL.soft; c.font = `400 12.5px ${SANS}`; c.fillText('Раздел 4. Алгоритм работы и защиты', px + 24, y);
      y += 16; c.fillStyle = COL.hair; c.fillRect(px + 24, y, pw - 48, 1);
      const REQ = [['Т-04', 'сигнал', COL.io, 'Уровень в резервуаре — датчик 4–20 мА, диапазон 0–5 м.'],
        ['Т-07', 'режим', COL.kw, 'Пуск основного насоса при уровне выше 2,4 м, стоп ниже 0,8 м.'],
        ['Т-09', 'режим', COL.kw, 'Чередование насосов каждые 6 часов наработки.'],
        ['Т-10', 'сигнал', COL.io, 'Готовность насоса — сухой контакт с щита ЩУ-1.'],
        ['Т-12', 'авария', COL.gvl, 'Сухой ход дольше 5 с — стоп насоса и авария на панели.'],
        ['Т-15', 'авария', COL.gvl, 'Перегрев или неисправность — переход на резервный насос.'],
        ['Т-18', 'экран', COL.ok, 'Мнемосхема: уровень, состояние насосов, журнал аварий.']];
      const lh = Math.min(44, (h - y - 70) / REQ.length);
      REQ.forEach(([id, kind, col, txt], i) => { const yy = y + 26 + i * lh;
        c.fillStyle = col; c.globalAlpha = .14; rr(c, px + 24, yy - 13, 92, 20, 5); c.fill(); c.globalAlpha = 1;
        c.font = `500 10.5px ${MONO}`; c.fillStyle = col; c.fillText(`${id} · ${kind}`, px + 32, yy + 1);
        c.font = `400 12.5px ${SANS}`; c.fillStyle = COL.soft; wrapText(c, txt, px + 130, yy + 1, pw - 160, 16); });
      c.font = `400 10px ${MONO}`; c.fillStyle = COL.faint; c.fillText('найдено 23 требования · 14 сигналов · 6 режимов · 3 аварии', px + 24, h - 32);
    }
    function T1(c, w, h) { /* rack + I/O table */
      const mods = [['TM241CE24T', 'CPU', COL.gvl, 14], ['TM3DI16', 'DI ×16', COL.io, 16], ['TM3DQ16T', 'DQ ×16', COL.ok, 16], ['TM3AI4', 'AI ×4', COL.num, 4]];
      let x = 26; const y0 = 22, mh = 92;
      c.fillStyle = '#26241f'; c.fillRect(20, y0 + mh / 2 - 6, w - 40, 12); /* DIN rail */
      c.strokeStyle = COL.hair; for (let k = 26; k < w - 26; k += 18) { c.beginPath(); c.moveTo(k, y0 + mh / 2 - 6); c.lineTo(k, y0 + mh / 2 + 6); c.stroke(); }
      mods.forEach(([n, t, col, leds], i) => { const mw = i ? 74 : 132; c.fillStyle = '#20201d'; rr(c, x, y0, mw, mh, 4); c.fill(); c.strokeStyle = 'rgba(240,238,230,.16)'; c.stroke();
        c.fillStyle = col; c.fillRect(x, y0, mw, 3);
        c.fillStyle = COL.ink; c.font = `500 10px ${MONO}`; c.fillText(n, x + 7, y0 + 18); c.fillStyle = COL.muted; c.font = `400 9.5px ${MONO}`; c.fillText(t, x + 7, y0 + 31);
        for (let l = 0; l < leds; l++) { const lx = x + 8 + (l % 8) * 8, ly = y0 + 46 + Math.floor(l / 8) * 9; c.fillStyle = (l * 7 + i) % 3 ? 'rgba(240,238,230,.16)' : col; c.fillRect(lx, ly, 4, 4); }
        for (let s = 0; s < (i ? 6 : 10); s++) { c.fillStyle = '#34322d'; c.fillRect(x + 7 + s * ((mw - 14) / (i ? 6 : 10)), y0 + mh - 14, (mw - 14) / (i ? 6 : 10) - 3, 8); }
        x += mw + 6; });
      c.fillStyle = COL.faint; c.font = `400 10px ${MONO}`; c.fillText('Modbus TCP · 192.168.1.10', x + 10, y0 + 22); c.fillText('24 V DC · 1.4 A', x + 10, y0 + 38);
      const rows = [['DI_P1_Ready', 'BOOL', '%IX0.0', 'TM3DI16', 'Т-10'], ['DI_P2_Ready', 'BOOL', '%IX0.1', 'TM3DI16', 'Т-10'], ['DI_P1_Fault', 'BOOL', '%IX0.2', 'TM3DI16', 'Т-15'],
        ['DI_P2_Fault', 'BOOL', '%IX0.3', 'TM3DI16', 'Т-15'], ['DI_DryRun', 'BOOL', '%IX0.4', 'TM3DI16', 'Т-12'], ['DI_Reset', 'BOOL', '%IX0.5', 'TM3DI16', 'Т-12'],
        ['AI_Level', 'INT', '%IW2.0', 'TM3AI4', 'Т-04'], ['DQ_Pump1', 'BOOL', '%QX1.0', 'TM3DQ16T', 'Т-07'], ['DQ_Pump2', 'BOOL', '%QX1.1', 'TM3DQ16T', 'Т-07'],
        ['DQ_Alarm', 'BOOL', '%QX1.2', 'TM3DQ16T', 'Т-12'], ['GVL.rStartLvl', 'REAL', '2.4', 'уставка', 'Т-07'], ['GVL.rStopLvl', 'REAL', '0.8', 'уставка', 'Т-07']];
      const cols = [0, .3, .45, .62, .84].map(f => 26 + f * (w - 52)); let y = y0 + mh + 34;
      c.font = `500 9.5px ${MONO}`; c.fillStyle = COL.faint; ['ТЕГ', 'ТИП', 'АДРЕС', 'МОДУЛЬ', 'ТЗ'].forEach((t, i) => c.fillText(t, cols[i], y));
      y += 10; c.fillStyle = 'rgba(240,238,230,.16)'; c.fillRect(26, y, w - 52, 1);
      const lh = Math.min(26, (h - y - 20) / rows.length);
      rows.forEach((r, k) => { const yy = y + lh * (k + .7); c.font = `400 11.5px ${MONO}`;
        c.fillStyle = r[0].startsWith('GVL') ? COL.gvl : COL.io; c.fillText(r[0], cols[0], yy);
        c.fillStyle = COL.kw; c.fillText(r[1], cols[1], yy); c.fillStyle = COL.num; c.fillText(r[2], cols[2], yy);
        c.fillStyle = COL.soft; c.fillText(r[3], cols[3], yy); c.fillStyle = COL.muted; c.fillText(r[4], cols[4], yy);
        c.fillStyle = COL.hair; c.fillRect(26, y + lh * (k + 1) - 1, w - 52, 1); });
    }
    const ST = `PROGRAM KNS2_Main
VAR
    fbAlt     : TON;   (* чередование насосов *)
    fbDryRun  : TON;   (* защита от сухого хода *)
    rLevel    : REAL;  (* уровень, м *)
    xLeadP1   : BOOL := TRUE;
END_VAR

(* Т-04: 4–20 мА в метры *)
rLevel := INT_TO_REAL(AI_Level) * 0.000153;

(* Т-07: пуск по верхнему, стоп по нижнему уровню *)
IF rLevel >= GVL.rStartLvl AND NOT GVL.xAlarm THEN
    xRunMain := TRUE;
ELSIF rLevel <= GVL.rStopLvl THEN
    xRunMain := FALSE;
END_IF;

(* Т-09: чередование каждые 6 часов *)
fbAlt(IN := xRunMain, PT := T#6H);
IF fbAlt.Q THEN
    xLeadP1 := NOT xLeadP1;
    fbAlt(IN := FALSE);
END_IF;

DQ_Pump1 := xRunMain AND xLeadP1 AND DI_P1_Ready;
DQ_Pump2 := xRunMain AND NOT xLeadP1 AND DI_P2_Ready;

(* Т-12: сухой ход — стоп и авария через 5 с *)
fbDryRun(IN := DI_DryRun AND xRunMain, PT := T#5S);
GVL.xAlarm := fbDryRun.Q OR DI_P1_Fault OR DI_P2_Fault;
DQ_Alarm := GVL.xAlarm;`.split('\n');
    const KW = /^(PROGRAM|VAR|END_VAR|IF|THEN|ELSIF|ELSE|END_IF|AND|OR|NOT|TRUE|FALSE|BOOL|REAL|INT|TON)$/;
    function T2(c, w, h) { /* ST with line numbers and syntax colours */
      const lh = Math.min(19, (h - 36) / ST.length), fs = Math.min(12.5, lh * .7); let y = 22 + lh * .75;
      c.fillStyle = 'rgba(255,255,255,.018)'; c.fillRect(0, 0, 44, h); c.fillStyle = COL.hair; c.fillRect(44, 0, 1, h);
      ST.forEach((line, i) => { c.font = `400 ${fs}px ${MONO}`; c.fillStyle = COL.faint; c.textAlign = 'right'; c.fillText(String(i + 1), 34, y); c.textAlign = 'left';
        let x = 60; const cm = line.indexOf('(*');
        const code = cm >= 0 ? line.slice(0, cm) : line, com = cm >= 0 ? line.slice(cm) : '';
        code.split(/(\s+|[():=;<>*,]+)/).forEach(tok => { if (!tok) return;
          let col = COL.ink;
          if (KW.test(tok)) col = COL.kw; else if (/^(DI_|DQ_|AI_)/.test(tok)) col = COL.io; else if (/^GVL\./.test(tok)) col = COL.gvl;
          else if (/^(T#|\d)/.test(tok)) col = COL.num; else if (/^(INT_TO_REAL|fbAlt|fbDryRun)/.test(tok)) col = COL.fn; else if (/^[():=;<>*,]+$/.test(tok)) col = COL.muted;
          c.fillStyle = col; c.fillText(tok, x, y); x += c.measureText(tok).width; });
        if (com) { c.fillStyle = COL.com; c.font = `italic 400 ${fs}px ${MONO}`; c.fillText(com, x, y); }
        y += lh; });
    }
    function T3(c, w, h) { /* ladder: rails, contacts, coils, timers */
      const L = 34, Rr = w - 30, rungs = [
        { t: 'Цепь 1 · Т-07 пуск', e: [['NO', 'xLevelHi'], ['NC', 'GVL.xAlarm'], ['COIL', 'xRunMain']], seal: 'xRunMain', on: [1, 1, 1] },
        { t: 'Цепь 2 · Т-09 чередование', e: [['NO', 'xRunMain'], ['TON', 'fbAlt', 'T#6H'], ['COIL', 'xAltPulse']], on: [1, 1, 0] },
        { t: 'Цепь 3 · насос 1', e: [['NO', 'xRunMain'], ['NO', 'xLeadP1'], ['NO', 'DI_P1_Ready'], ['COIL', 'DQ_Pump1']], on: [1, 1, 1, 1] },
        { t: 'Цепь 4 · насос 2', e: [['NO', 'xRunMain'], ['NC', 'xLeadP1'], ['NO', 'DI_P2_Ready'], ['COIL', 'DQ_Pump2']], on: [1, 0, 0, 0] },
        { t: 'Цепь 5 · Т-12 сухой ход', e: [['NO', 'DI_DryRun'], ['NO', 'xRunMain'], ['TON', 'fbDryRun', 'T#5S'], ['SET', 'GVL.xAlarm']], on: [0, 0, 0, 0] },
        { t: 'Цепь 6 · сброс аварии', e: [['NO', 'DI_Reset'], ['RST', 'GVL.xAlarm']], on: [0, 0] }];
      const gap = (h - 30) / rungs.length, top = 22;
      c.lineWidth = 2; c.strokeStyle = COL.soft; c.beginPath(); c.moveTo(L, top - 6); c.lineTo(L, h - 10); c.moveTo(Rr, top - 6); c.lineTo(Rr, h - 10); c.stroke();
      rungs.forEach((r, i) => { const y = top + gap * i + gap * .58; c.font = `500 9.5px ${MONO}`; c.fillStyle = COL.faint; c.textAlign = 'right'; c.fillText(r.t.toUpperCase(), Rr - 8, top + gap * i + 10); c.textAlign = 'left';
        c.fillStyle = COL.faint; c.textAlign = 'right'; c.fillText(String(i + 1).padStart(3, '0'), L - 8, y + 3); c.textAlign = 'left';
        const n = r.e.length, slot = (Rr - L - 40) / n; let x = L, pow = true;
        r.e.forEach((el, k) => { const cx = L + 20 + slot * (k + .5) + (el[0].length > 3 || el[0] === 'SET' || el[0] === 'RST' || el[0] === 'COIL' ? 0 : 0);
          const isCoil = el[0] === 'COIL' || el[0] === 'SET' || el[0] === 'RST', ex = isCoil ? Rr - 46 : cx;
          const hot = pow && r.on[k]; c.lineWidth = 1.6; c.strokeStyle = pow ? COL.ok : COL.muted; c.beginPath(); c.moveTo(x, y); c.lineTo(ex - (el[0] === 'TON' ? 34 : 12), y); c.stroke();
          if (!r.on[k]) pow = false; c.strokeStyle = hot ? COL.ok : COL.soft; c.fillStyle = hot ? COL.ok : COL.soft;
          if (el[0] === 'TON') { c.lineWidth = 1.4; c.strokeRect(ex - 34, y - 22, 68, 44); c.font = `600 10px ${MONO}`; c.fillText('TON', ex - 10, y - 9);
            c.font = `400 9px ${MONO}`; c.fillStyle = COL.muted; c.fillText('IN', ex - 30, y + 3); c.fillText('Q', ex + 24, y + 3); c.fillText('PT', ex - 30, y + 17); c.fillText('ET', ex + 18, y + 17);
            c.fillStyle = COL.fn; c.textAlign = 'center'; c.fillText(el[1], ex, y - 28); c.fillStyle = COL.num; c.fillText(el[2], ex - 52, y + 20); c.textAlign = 'left'; x = ex + 34; }
          else if (isCoil) { c.lineWidth = 1.6; c.beginPath(); c.arc(ex, y, 12, Math.PI * .62, Math.PI * 1.38); c.stroke(); c.beginPath(); c.arc(ex, y, 12, -Math.PI * .38, Math.PI * .38); c.stroke();
            if (el[0] !== 'COIL') { c.font = `600 10px ${MONO}`; c.textAlign = 'center'; c.fillText(el[0] === 'SET' ? 'S' : 'R', ex, y + 3.5); c.textAlign = 'left'; }
            c.font = `400 10px ${MONO}`; c.textAlign = 'center'; c.fillStyle = /^(DQ_)/.test(el[1]) ? COL.io : /^GVL/.test(el[1]) ? COL.gvl : COL.ink; c.fillText(el[1], ex, y - 19); c.textAlign = 'left';
            c.strokeStyle = hot ? COL.ok : COL.muted; c.beginPath(); c.moveTo(ex + 12, y); c.lineTo(Rr, y); c.stroke(); x = Rr; }
          else { c.lineWidth = 1.6; c.beginPath(); c.moveTo(ex - 12, y); c.lineTo(ex - 6, y); c.moveTo(ex - 6, y - 11); c.lineTo(ex - 6, y + 11); c.moveTo(ex + 6, y - 11); c.lineTo(ex + 6, y + 11); c.moveTo(ex + 6, y); c.lineTo(ex + 12, y); c.stroke();
            if (el[0] === 'NC') { c.beginPath(); c.moveTo(ex - 8, y + 10); c.lineTo(ex + 8, y - 10); c.stroke(); }
            c.font = `400 10px ${MONO}`; c.textAlign = 'center'; c.fillStyle = /^(DI_)/.test(el[1]) ? COL.io : /^GVL/.test(el[1]) ? COL.gvl : COL.ink; c.fillText(el[1], ex, y - 17); c.textAlign = 'left'; x = ex + 12; }
          if (k === 0 && r.seal) { const ex2 = cx, d = 19; c.strokeStyle = COL.ok; c.lineWidth = 1.4; c.beginPath(); c.moveTo(ex2 - 26, y); c.lineTo(ex2 - 26, y + d); c.lineTo(ex2 - 6, y + d);
            c.moveTo(ex2 - 6, y + d - 8); c.lineTo(ex2 - 6, y + d + 8); c.moveTo(ex2 + 6, y + d - 8); c.lineTo(ex2 + 6, y + d + 8); c.moveTo(ex2 + 6, y + d); c.lineTo(ex2 + 26, y + d); c.lineTo(ex2 + 26, y); c.stroke();
            c.font = `400 9px ${MONO}`; c.fillStyle = COL.muted; c.fillText(r.seal, ex2 + 32, y + d + 3); }
        });
      });
    }
    function T4(c, w, h) { /* HMI screen + build log */
      const pw = Math.min(w * .6, w - 230), px = 22, py = 22, ph = h - 44;
      c.fillStyle = '#0e0e0d'; rr(c, px - 8, py - 8, pw + 16, ph + 16, 10); c.fill(); c.strokeStyle = 'rgba(240,238,230,.16)'; c.stroke();
      c.fillStyle = '#16202b'; rr(c, px, py, pw, ph, 4); c.fill();
      c.fillStyle = '#1e2c3b'; c.fillRect(px, py, pw, 24); c.font = `600 10.5px ${SANS}`; c.fillStyle = '#e6eef8'; c.fillText('КНС-2 · Главная', px + 10, py + 16);
      c.font = `400 10px ${MONO}`; c.textAlign = 'right'; c.fillText('14:32:08', px + pw - 10, py + 16); c.textAlign = 'left';
      /* tank */
      const tx = px + 18, ty = py + 44, tw = pw * .26, th = ph - 110, lvl = .62;
      c.strokeStyle = '#9fb3c8'; c.lineWidth = 1.5; c.strokeRect(tx, ty, tw, th);
      const lg = c.createLinearGradient(0, ty + th * (1 - lvl), 0, ty + th); lg.addColorStop(0, '#5f8fd6'); lg.addColorStop(1, '#2d5a9c');
      c.fillStyle = lg; c.fillRect(tx + 2, ty + th * (1 - lvl), tw - 4, th * lvl - 2);
      c.fillStyle = '#9fb3c8'; c.font = `400 9px ${MONO}`; for (let k = 0; k <= 5; k++) { const yy = ty + th - th * k / 5; c.fillRect(tx + tw + 3, yy, 6, 1); c.fillText(k + ' м', tx + tw + 12, yy + 3); }
      [[.48, '#ef9c99', 'пуск 2.4'], [.16, '#e9b872', 'стоп 0.8']].forEach(([f, col, t]) => { const yy = ty + th * (1 - f); c.setLineDash([4, 3]); c.strokeStyle = col; c.beginPath(); c.moveTo(tx, yy); c.lineTo(tx + tw, yy); c.stroke(); c.setLineDash([]); c.fillStyle = col; c.fillText(t, tx + 4, yy - 4); });
      c.fillStyle = '#e6eef8'; c.font = `600 15px ${MONO}`; c.fillText('3.12 м', tx, ty + th + 22);
      /* pipe and pumps */
      const ox = tx + tw + 50, pyy = ty + th - 20; c.strokeStyle = '#7f95ab'; c.lineWidth = 5; c.beginPath(); c.moveTo(tx + tw, pyy); c.lineTo(px + pw - 20, pyy); c.moveTo(ox + 40, pyy); c.lineTo(ox + 40, pyy - 70); c.moveTo(ox + 110, pyy); c.lineTo(ox + 110, pyy - 70); c.lineTo(px + pw - 20, pyy - 70); c.moveTo(ox + 40, pyy - 70); c.lineTo(ox + 110, pyy - 70); c.stroke();
      [[ox + 40, 'Н1', '#8fd3a0', 'работа · 48 Гц'], [ox + 110, 'Н2', '#6b7785', 'резерв']].forEach(([x, n, col, s]) => { c.fillStyle = '#16202b'; c.beginPath(); c.arc(x, pyy - 35, 17, 0, 6.283); c.fill();
        c.strokeStyle = col; c.lineWidth = 2; c.stroke(); c.fillStyle = col; c.beginPath(); c.moveTo(x - 7, pyy - 44); c.lineTo(x + 9, pyy - 35); c.lineTo(x - 7, pyy - 26); c.closePath(); c.fill();
        c.font = `600 10px ${SANS}`; c.fillStyle = '#e6eef8'; c.textAlign = 'center'; c.fillText(n, x, pyy - 60 - 22); c.font = `400 9px ${MONO}`; c.fillStyle = col; c.fillText(s, x, pyy + 18); c.textAlign = 'left'; });
      /* buttons and alarms */
      const bx = ox, by = ty; [['АВТО', '#2f5f9a', '#e6eef8'], ['РУЧН', '#22303e', '#9fb3c8'], ['СБРОС', '#22303e', '#9fb3c8']].forEach(([t, bg, fg], k) => { c.fillStyle = bg; rr(c, bx + k * 54, by, 48, 22, 3); c.fill(); c.fillStyle = fg; c.font = `600 9.5px ${SANS}`; c.textAlign = 'center'; c.fillText(t, bx + k * 54 + 24, by + 14.5); c.textAlign = 'left'; });
      c.fillStyle = '#1b2632'; c.fillRect(px, py + ph - 26, pw, 26); c.fillStyle = '#8fd3a0'; c.font = `400 10px ${MONO}`; c.fillText('● нет активных аварий · связь с ПЛК: норма', px + 10, py + ph - 9);
      /* build log */
      const lx = px + pw + 30; let y = py + 10; c.font = `500 10px ${MONO}`; c.fillStyle = COL.faint; c.fillText('ВЫВОД · СБОРКА', lx, y); y += 22;
      [['> Сборка проекта KNS-2', COL.ink], ['main.st ............ ok', COL.ok], ['main.ld ............ ok', COL.ok], ['GVL ................ ok', COL.ok], ['типы и адреса ...... ok', COL.ok],
        ['hmi_main.emtp ...... ok', COL.ok], ['', ''], ['> Загрузка в M241', COL.ink], ['192.168.1.10 ....... связь', COL.io], ['приложение ......... 100%', COL.num], ['', ''],
        ['0 ошибок', COL.ok], ['0 предупреждений', COL.ok], ['время сборки 00:41', COL.muted]].forEach(([t, col]) => { if (t) { c.font = `400 11px ${MONO}`; c.fillStyle = col; c.fillText(t, lx, y); } y += 19; });
    }
    function rr(c, x, y, w, h, r) { c.beginPath(); c.moveTo(x + r, y); c.arcTo(x + w, y, x + w, y + h, r); c.arcTo(x + w, y + h, x, y + h, r); c.arcTo(x, y + h, x, y, r); c.arcTo(x, y, x + w, y, r); c.closePath(); }
    function wrapText(c, t, x, y, mw, lh) { let line = ''; for (const wd of t.split(' ')) { const tr = line ? line + ' ' + wd : wd; if (c.measureText(tr).width > mw && line) { c.fillText(line, x, y); line = wd; y += lh; } else line = tr; } c.fillText(line, x, y); }

    const DRAW = [T0, T1, T2, T3, T4];
    const META = [
      { file: 'KNS-2 / Документы / tz_kns2.pdf', env: 'PDF · 14 стр.', ag: 'читает задание и выписывает требования', s1: 'агент читает ТЗ', s2: 'tz_kns2.pdf · стр. 4', s3: '23 требования найдено' },
      { file: 'KNS-2 / Контроллер / io_map.csv', env: 'Machine Expert 2.2', ag: 'подбирает модули и адреса', s1: 'агент строит таблицу тегов', s2: 'TM241CE24T · 3 модуля', s3: '12 тегов · 0 конфликтов' },
      { file: 'KNS-2 / Application / main.st', env: 'Machine Expert 2.2', ag: 'пишет логику насосов на ST', s1: 'агент пишет код', s2: 'ST · МЭК 61131-3 · UTF-8', s3: '0 ошибок · 0 предупреждений' },
      { file: 'KNS-2 / Application / main.ld', env: 'Machine Expert 2.2', ag: 'переводит логику в релейные цепи', s1: 'агент рисует LD', s2: 'LD · 6 цепей · TON, S/R', s3: 'совпадает с main.st' },
      { file: 'KNS-2 / Панель / hmi_main.emtp', env: 'EasyBuilder Pro 6', ag: 'рисует экран и собирает проект', s1: 'агент собирает проект', s2: 'MT8071iE · 800 × 480', s3: '0 ошибок · загружено в ПЛК' }];

    /* ---------- particles ---------- */
    const NP = 7000; const PX = new Float32Array(NP), PY = new Float32Array(NP); let targets = [], tgCanvas = [], ready = false;
    function build() {
      const b = cv.getBoundingClientRect(); D = Math.min(2, devicePixelRatio || 1); W = b.width; H = b.height; if (W < 10 || H < 10) return;
      cv.width = W * D; cv.height = H * D; targets = []; tgCanvas = [];
      DRAW.forEach(fn => { const oc = document.createElement('canvas'); oc.width = W * D; oc.height = H * D; const c = oc.getContext('2d'); c.scale(D, D); c.textBaseline = 'alphabetic'; fn(c, W, H);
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
      scrollTo({ top: top + span * (i + .78) / 5, behavior: 'smooth' }); }));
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
      $('#n-pct').textContent = Math.round(clamp(local / .85, 0, 1) * 100) + '%';
    }

    function frame() {
      requestAnimationFrame(frame);
      if (!ready) return;
      cur += (goal - cur) * (reduced ? 1 : .085); if (Math.abs(goal - cur) < 1e-4) cur = goal;
      const s = Math.min(4, Math.floor(cur)), local = cur - s; setUI(s, local);
      const prev = s - 1, A = prev >= 0 ? targets[prev] : null, B = targets[s];
      ctx.setTransform(D, 0, 0, D, 0, 0); ctx.clearRect(0, 0, W, H);
      /* phases inside a stage: 0–.12 previous dissolves, .08–.62 particles fly, .5–.85 the drawing comes into focus */
      const out = prev >= 0 ? 1 - smooth(local / .12) : 0;
      if (out > .01) { ctx.save(); ctx.globalAlpha = out; ctx.filter = `blur(${((1 - out) * 6).toFixed(2)}px)`; ctx.drawImage(tgCanvas[prev], 0, 0, W, H); ctx.restore(); }
      const fly = clamp((local - .06) / .58, 0, 1), crisp = smooth((local - .5) / .35), partA = (1 - crisp) * (prev >= 0 ? smooth(local / .1) : 1);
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
