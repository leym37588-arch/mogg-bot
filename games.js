/* MOGG BOT — мини-игры. Подключается из index.html. Награду считает сервер (/api/game/*). */
(function () {
  const ov = document.createElement('div');
  ov.id = 'gameov';
  ov.innerHTML = '<div class="ghead"><b id="gtitle"></b><span id="gscore"></span><button id="gquit">✕ Выйти</button></div><div id="gbody"></div>';
  document.body.appendChild(ov);
  const st = document.createElement('style');
  st.textContent = `
  #gameov{position:fixed;inset:0;z-index:60;background:#070910;display:none;flex-direction:column;padding:calc(10px + env(safe-area-inset-top,0px)) 12px calc(12px + env(safe-area-inset-bottom,0px))}
  #gameov.on{display:flex}
  .ghead{display:flex;align-items:center;gap:10px;font-weight:800}
  .ghead b{flex:1;font-size:17px}.ghead span{color:var(--gold);font-size:16px}
  #gquit{padding:7px 12px;border-radius:12px;background:rgba(255,255,255,.1);font-weight:700;font-size:13px}
  #gbody{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:10px;min-height:0;touch-action:none}
  #gbody canvas{border-radius:14px;background:#0d1019;border:1px solid var(--line);max-width:100%;touch-action:none}
  .pad{display:grid;grid-template-columns:repeat(5,1fr);gap:8px;width:100%;max-width:360px}
  .pad button{padding:15px 0;border-radius:14px;background:rgba(255,255,255,.1);font-size:20px;font-weight:800;touch-action:manipulation}
  .pad button:active{background:rgba(124,92,255,.5)}
  .gcard{display:grid;grid-template-columns:1fr 1fr;gap:12px}
  .gcard button{padding:16px 10px;border-radius:18px;background:var(--card);border:1px solid var(--line);text-align:center;font-weight:800;transition:transform .15s}
  .gcard button:active{transform:scale(.96)}
  .gcard button i{display:block;font-style:normal;font-size:34px;margin-bottom:4px}
  .gcard button small{display:block;color:var(--muted);font-weight:600;font-size:11.5px;margin-top:3px}
  .mem{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;width:100%;max-width:340px}
  .mem button{aspect-ratio:1;border-radius:14px;background:rgba(255,255,255,.09);font-size:30px;transition:transform .25s,background .25s}
  .mem button{animation:none}.mem button.up{background:rgba(124,92,255,.35);animation:flipc .3s}@keyframes flipc{0%{transform:scaleX(1)}50%{transform:scaleX(0)}100%{transform:scaleX(1)}} .mem button.ok{background:rgba(74,222,128,.25)}
  #rbox{width:100%;max-width:340px;height:260px;border-radius:20px;display:flex;align-items:center;justify-content:center;font-weight:900;font-size:22px;text-align:center;padding:16px;user-select:none}
  `;
  document.head.appendChild(st);

  const $o = s => ov.querySelector(s);
  let cur = null;          // {stop(), sid, game}
  const rnd = (a, b) => a + Math.random() * (b - a);
  const setScore = t => $o('#gscore').textContent = t;
  const sizeCanvas = (w, h, maxH) => {
    const c = document.createElement('canvas'), dpr = Math.min(2, window.devicePixelRatio || 1);
    const avail = Math.min(innerWidth - 24, 380), s = Math.min(1, avail / w, (maxH || innerHeight - 250) / h);
    c.width = Math.round(w * dpr); c.height = Math.round(h * dpr); c.style.width = (w * s) + 'px'; c.style.height = (h * s) + 'px';
    c.getContext('2d').scale(dpr, dpr);
    return c;
  };
  const rr = (g, x, y, w, h, r) => { g.beginPath(); g.moveTo(x + r, y); g.arcTo(x + w, y, x + w, y + h, r); g.arcTo(x + w, y + h, x, y + h, r); g.arcTo(x, y + h, x, y, r); g.arcTo(x, y, x + w, y, r); g.closePath(); };
  const lerp = (a, b, t) => a + (b - a) * t;
  const loadImg = src => { const i = new Image(); i.src = src; return i; };
  const portrait = (g, img, x, y, r, ring, flash) => {
    g.save(); g.beginPath(); g.arc(x, y, r, 0, 7); g.closePath();
    if (img && img.complete && img.naturalWidth) { g.clip(); g.drawImage(img, x - r, y - r, r * 2, r * 2); if (flash) { g.fillStyle = `rgba(255,70,70,${flash})`; g.fillRect(x - r, y - r, r * 2, r * 2); } }
    else { g.fillStyle = ring; g.fill(); }
    g.restore(); g.lineWidth = 2.5; g.strokeStyle = ring; g.beginPath(); g.arc(x, y, r, 0, 7); g.stroke();
  };
  const burst = (arr, x, y, n, col, sp) => { for (let i = 0; i < n; i++) { const a = rnd(0, 6.283), v = rnd(.3, 1) * (sp || 120); arr.push({ x, y, vx: Math.cos(a) * v, vy: Math.sin(a) * v, life: rnd(.35, .7), max: .7, c: col, r: rnd(1.5, 3.2) }); } };
  const stepParts = (arr, dt) => { arr.forEach(p => { p.x += p.vx * dt; p.y += p.vy * dt; p.vx *= .96; p.vy *= .96; p.life -= dt; }); for (let i = arr.length - 1; i >= 0; i--) if (arr[i].life <= 0) arr.splice(i, 1); };
  const drawParts = (g, arr) => arr.forEach(p => { g.globalAlpha = Math.max(0, p.life / p.max); g.fillStyle = p.c; g.beginPath(); g.arc(p.x, p.y, p.r, 0, 7); g.fill(); g.globalAlpha = 1; });

  /* ---------------- змейка (плавное движение) ---------------- */
  function snake(body, end) {
    const N = 16, C = 22, cv = sizeCanvas(N * C, N * C), g = cv.getContext('2d');
    body.appendChild(cv);
    let sn = [[8, 8], [7, 8], [6, 8]], prev = sn.map(p => p.slice()), dir = [1, 0], nd = dir, food = [12, 8];
    let score = 0, alive = true, acc = 0, speed = 135, last = performance.now(), raf, parts = [], t = 0;
    const place = () => { do { food = [Math.floor(rnd(0, N)), Math.floor(rnd(0, N))]; } while (sn.some(p => p[0] === food[0] && p[1] === food[1])); };
    const turn = d => { if (d[0] !== -dir[0] || d[1] !== -dir[1]) nd = d; };
    const dirs = { L: [-1, 0], R: [1, 0], U: [0, -1], D: [0, 1] };
    const pad = document.createElement('div'); pad.className = 'pad';
    pad.innerHTML = '<span></span><button data-d="U">↑</button><span></span><span></span><span></span><button data-d="L">←</button><button data-d="D">↓</button><button data-d="R">→</button><span></span><span></span>';
    pad.querySelectorAll('button').forEach(b => b.onpointerdown = e => { e.preventDefault(); turn(dirs[b.dataset.d]); });
    body.appendChild(pad);
    let sx, sy; cv.ontouchstart = e => { sx = e.touches[0].clientX; sy = e.touches[0].clientY; };
    cv.ontouchmove = e => { const q = e.touches[0], dx = q.clientX - sx, dy = q.clientY - sy; if (Math.max(Math.abs(dx), Math.abs(dy)) > 18) { turn(Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? dirs.R : dirs.L) : (dy > 0 ? dirs.D : dirs.U)); sx = q.clientX; sy = q.clientY; } };
    const key = e => { const m = { ArrowLeft: 'L', ArrowRight: 'R', ArrowUp: 'U', ArrowDown: 'D', a: 'L', d: 'R', w: 'U', s: 'D' }[e.key]; if (m) turn(dirs[m]); };
    addEventListener('keydown', key);
    function step() {
      dir = nd; prev = sn.map(p => p.slice());
      const h = [sn[0][0] + dir[0], sn[0][1] + dir[1]];
      if (h[0] < 0 || h[1] < 0 || h[0] >= N || h[1] >= N || sn.slice(0, -1).some(p => p[0] === h[0] && p[1] === h[1])) { alive = false; burst(parts, (sn[0][0] + .5) * C, (sn[0][1] + .5) * C, 24, '#ff4d6d', 140); draw(1); setTimeout(() => end(score, false), 450); return; }
      sn.unshift(h);
      if (h[0] === food[0] && h[1] === food[1]) { score++; speed = Math.max(78, speed - 2.5); setScore('🍎 ' + score); burst(parts, (food[0] + .5) * C, (food[1] + .5) * C, 14, '#ff7a8f', 110); prev.push(prev[prev.length - 1].slice()); place(); hap('light'); }
      else sn.pop();
    }
    function draw(p) {
      const W = N * C; g.clearRect(0, 0, W, W);
      const bg = g.createLinearGradient(0, 0, W, W); bg.addColorStop(0, '#0f1424'); bg.addColorStop(1, '#0a0d18'); g.fillStyle = bg; g.fillRect(0, 0, W, W);
      for (let x = 0; x < N; x++) for (let y = 0; y < N; y++) if ((x + y) % 2) { g.fillStyle = 'rgba(255,255,255,.025)'; g.fillRect(x * C, y * C, C, C); }
      // яблоко
      const pulse = 1 + Math.sin(t * 6) * .08, fx = (food[0] + .5) * C, fy = (food[1] + .5) * C;
      const gl = g.createRadialGradient(fx, fy, 2, fx, fy, C); gl.addColorStop(0, 'rgba(255,77,109,.55)'); gl.addColorStop(1, 'rgba(255,77,109,0)'); g.fillStyle = gl; g.fillRect(fx - C, fy - C, C * 2, C * 2);
      g.fillStyle = '#ff4d6d'; g.beginPath(); g.arc(fx, fy, C * .36 * pulse, 0, 7); g.fill(); g.fillStyle = '#4ade80'; g.beginPath(); g.ellipse(fx + 3, fy - C * .34, 4, 2, -.6, 0, 7); g.fill();
      // тело: плавная лента
      const pts = sn.map((q, i) => { const o = prev[i] || q; return [lerp(o[0], q[0], p) * C + C / 2, lerp(o[1], q[1], p) * C + C / 2]; });
      g.lineCap = 'round'; g.lineJoin = 'round';
      g.strokeStyle = 'rgba(74,222,128,.25)'; g.lineWidth = C * .95; g.beginPath(); pts.forEach((q, i) => i ? g.lineTo(q[0], q[1]) : g.moveTo(q[0], q[1])); g.stroke();
      const sg = g.createLinearGradient(pts[0][0], pts[0][1], pts[pts.length - 1][0], pts[pts.length - 1][1]); sg.addColorStop(0, '#86efac'); sg.addColorStop(1, '#16a34a');
      g.strokeStyle = sg; g.lineWidth = C * .74; g.beginPath(); pts.forEach((q, i) => i ? g.lineTo(q[0], q[1]) : g.moveTo(q[0], q[1])); g.stroke();
      const hd = pts[0]; g.fillStyle = '#bbf7d0'; g.beginPath(); g.arc(hd[0], hd[1], C * .42, 0, 7); g.fill();
      const px = -dir[1], py = dir[0]; g.fillStyle = '#0a0d18';
      [-1, 1].forEach(sd => { g.beginPath(); g.arc(hd[0] + dir[0] * 4 + px * sd * 4.2, hd[1] + dir[1] * 4 + py * sd * 4.2, 2.1, 0, 7); g.fill(); });
      drawParts(g, parts);
    }
    function frame(now) {
      const dt = Math.min(.05, (now - last) / 1000); last = now; t += dt; stepParts(parts, dt);
      if (alive) { acc += dt * 1000; while (acc >= speed && alive) { acc -= speed; step(); } }
      draw(alive ? Math.min(1, acc / speed) : 1);
      if (alive || parts.length) raf = requestAnimationFrame(frame);
    }
    setScore('🍎 0'); raf = requestAnimationFrame(frame);
    return { stop() { alive = false; cancelAnimationFrame(raf); removeEventListener('keydown', key); }, score: () => score };
  }

  /* ---------------- тетрис (плавное падение, тень, следующая фигура) ---------------- */
  function tetris(body, end) {
    const W = 10, H = 20, C = 24, SIDE = 84, cv = sizeCanvas(W * C + SIDE, H * C, innerHeight - 300), g = cv.getContext('2d');
    body.appendChild(cv);
    const SH = [[[1, 1, 1, 1]], [[1, 1], [1, 1]], [[0, 1, 0], [1, 1, 1]], [[1, 0, 0], [1, 1, 1]], [[0, 0, 1], [1, 1, 1]], [[0, 1, 1], [1, 1, 0]], [[1, 1, 0], [0, 1, 1]]];
    const COL = ['#22d3ee', '#ffc23c', '#a855f7', '#3b9cff', '#ff7a45', '#4ade80', '#ff4d6d'];
    const bd = Array.from({ length: H }, () => Array(W).fill(0));
    let p, nextK = Math.floor(rnd(0, 7)), score = 0, alive = true, acc = 0, drop = 700, last = performance.now(), raf, parts = [], flash = null, t = 0, shake = 0;
    const rot = m => m[0].map((_, i) => m.map(r => r[i]).reverse());
    const hit = (m, x, y) => m.some((r, j) => r.some((v, i) => v && (x + i < 0 || x + i >= W || y + j >= H || (y + j >= 0 && bd[y + j][x + i]))));
    const spawn = () => { const k = nextK; nextK = Math.floor(rnd(0, 7)); p = { m: SH[k].map(r => r.slice()), x: Math.floor((W - SH[k][0].length) / 2), y: 0, c: k + 1 }; acc = 0; if (hit(p.m, p.x, p.y)) { alive = false; setTimeout(() => end(score, false), 350); } };
    const move = dx => { if (alive && !flash && !hit(p.m, p.x + dx, p.y)) p.x += dx; };
    const turn = () => { if (!alive || flash) return; const r = rot(p.m); for (const k of [0, -1, 1, -2, 2]) if (!hit(r, p.x + k, p.y)) { p.m = r; p.x += k; break; } };
    function lock() {
      p.m.forEach((r, j) => r.forEach((v, i) => { if (v && p.y + j >= 0) bd[p.y + j][p.x + i] = p.c; }));
      const rows = []; for (let y = 0; y < H; y++) if (bd[y].every(v => v)) rows.push(y);
      if (rows.length) { flash = { rows, t: .25 }; rows.forEach(y => burst(parts, W * C / 2, (y + .5) * C, 14, '#ffffff', 170)); shake = rows.length * 3; hap('medium'); }
      else spawn();
    }
    const down = () => { if (!alive || flash) return; if (!hit(p.m, p.x, p.y + 1)) { p.y++; acc = 0; } else lock(); };
    const hard = () => { if (!alive || flash) return; while (!hit(p.m, p.x, p.y + 1)) p.y++; lock(); };
    function block(x, y, c, a) {
      g.globalAlpha = a == null ? 1 : a; const col = COL[c - 1], px = x * C, py = y * C;
      const gr = g.createLinearGradient(px, py, px, py + C); gr.addColorStop(0, col); gr.addColorStop(1, 'rgba(0,0,0,.45)');
      g.fillStyle = col; rr(g, px + 1, py + 1, C - 2, C - 2, 5); g.fill(); g.fillStyle = gr; g.globalAlpha *= .55; g.fill();
      g.globalAlpha = (a == null ? 1 : a) * .55; g.fillStyle = '#fff'; rr(g, px + 3, py + 3, C - 9, 3, 1.5); g.fill(); g.globalAlpha = 1;
    }
    function draw(frac) {
      g.save(); g.clearRect(0, 0, W * C + SIDE, H * C);
      if (shake > 0) g.translate(rnd(-shake, shake), rnd(-shake, shake));
      const bg = g.createLinearGradient(0, 0, 0, H * C); bg.addColorStop(0, '#10152a'); bg.addColorStop(1, '#090c16'); g.fillStyle = bg; g.fillRect(0, 0, W * C + SIDE, H * C);
      g.strokeStyle = 'rgba(255,255,255,.04)'; g.lineWidth = 1; for (let i = 0; i <= W; i++) { g.beginPath(); g.moveTo(i * C, 0); g.lineTo(i * C, H * C); g.stroke(); } for (let j = 0; j <= H; j++) { g.beginPath(); g.moveTo(0, j * C); g.lineTo(W * C, j * C); g.stroke(); }
      bd.forEach((r, y) => r.forEach((v, x) => v && block(x, y, v)));
      if (flash) flash.rows.forEach(y => { g.fillStyle = `rgba(255,255,255,${.35 + .55 * Math.abs(Math.sin(t * 40))})`; g.fillRect(0, y * C, W * C, C); });
      if (p && alive && !flash) {
        let gy = p.y; while (!hit(p.m, p.x, gy + 1)) gy++;
        p.m.forEach((r, j) => r.forEach((v, i) => v && block(p.x + i, gy + j, p.c, .16)));
        const canFall = !hit(p.m, p.x, p.y + 1), off = canFall ? Math.min(1, acc / drop) : 0;
        p.m.forEach((r, j) => r.forEach((v, i) => v && block(p.x + i, p.y + j + off, p.c)));
      }
      // боковая панель
      g.fillStyle = 'rgba(255,255,255,.04)'; g.fillRect(W * C, 0, SIDE, H * C);
      g.fillStyle = '#8e97ad'; g.font = 'bold 12px sans-serif'; g.textAlign = 'center'; g.fillText('ДАЛЕЕ', W * C + SIDE / 2, 24);
      const nm = SH[nextK], ox = W * C + SIDE / 2 - nm[0].length * 9, oy = 40;
      nm.forEach((r, j) => r.forEach((v, i) => { if (v) { g.fillStyle = COL[nextK]; rr(g, ox + i * 18, oy + j * 18, 16, 16, 4); g.fill(); } }));
      g.fillStyle = '#8e97ad'; g.fillText('ЛИНИИ', W * C + SIDE / 2, 130); g.fillStyle = '#fff'; g.font = 'bold 26px sans-serif'; g.fillText(score, W * C + SIDE / 2, 162);
      drawParts(g, parts); g.restore();
    }
    const pad = document.createElement('div'); pad.className = 'pad';
    pad.innerHTML = '<button data-a="l">←</button><button data-a="r">→</button><button data-a="t">⟳</button><button data-a="d">↓</button><button data-a="h">⤓</button>';
    const act = { l: () => move(-1), r: () => move(1), t: turn, d: down, h: hard };
    pad.querySelectorAll('button').forEach(b => b.onpointerdown = e => { e.preventDefault(); act[b.dataset.a](); });
    body.appendChild(pad);
    const key = e => { const m = { ArrowLeft: 'l', ArrowRight: 'r', ArrowUp: 't', ArrowDown: 'd', ' ': 'h' }[e.key]; if (m) { e.preventDefault(); act[m](); } };
    addEventListener('keydown', key);
    function frame(now) {
      const dt = Math.min(.05, (now - last) / 1000); last = now; t += dt; stepParts(parts, dt); shake = Math.max(0, shake - dt * 14);
      if (alive) {
        if (flash) { flash.t -= dt; if (flash.t <= 0) { flash.rows.forEach(y => { bd.splice(y, 1); bd.unshift(Array(W).fill(0)); }); score += flash.rows.length; drop = Math.max(140, 700 - score * 12); setScore('📏 ' + score); flash = null; spawn(); } }
        else { acc += dt * 1000; if (acc >= drop) { acc = 0; down(); } }
      }
      draw(0);
      if (alive || parts.length) raf = requestAnimationFrame(frame);
    }
    spawn(); setScore('📏 0'); raf = requestAnimationFrame(frame);
    return { stop() { alive = false; cancelAnimationFrame(raf); removeEventListener('keydown', key); }, score: () => score };
  }

  /* ---------------- арена: Absolute beauty of Adam против сабов, 10 минут ---------------- */
  function arena(body, end) {
    const W = 360, H = 500, cv = sizeCanvas(W, H, innerHeight - 190), g = cv.getContext('2d');
    body.appendChild(cv);
    const imgH = loadImg('/portrait/12.png?v=6'), imgS = loadImg('/portrait/0.png?v=6');   // уровень 13 и уровень 1
    const TOTAL = 600;
    const hero = { x: W / 2, y: H / 2, vx: 0, vy: 0, hp: 100, max: 100, r: 21, spd: 125, dmg: 12, cd: 0, rate: .55, lvl: 1, hurt: 0 };
    let subs = [], shots = [], parts = [], nums = [], rings = [], kills = 0, t = 0, spawnT = 0, ult = 0, alive = true, joy = null, last = performance.now(), raf, shake = 0, banner = { t: 2.5, s: 'Волна 1' }, wave = 1;
    const ultBtn = document.createElement('button');
    ultBtn.className = 'btn'; ultBtn.style.maxWidth = '360px'; ultBtn.textContent = '💥 УЛЬТА';
    body.appendChild(ultBtn);
    const cast = () => {
      if (ult > 0 || !alive) return; ult = 12; shake = 10; hap('heavy');
      rings.push({ x: hero.x, y: hero.y, r: 8, max: 130, life: .55, c: '#7c5cff' }, { x: hero.x, y: hero.y, r: 4, max: 90, life: .4, c: '#22d3ee' });
      subs = subs.filter(s => { if (Math.hypot(s.x - hero.x, s.y - hero.y) < 130) { kills++; burst(parts, s.x, s.y, 10, '#ff4d6d', 150); nums.push({ x: s.x, y: s.y, s: '💥', life: .6 }); return false; } return true; });
      setScore(`⚔️ ${kills}`);
    };
    ultBtn.onpointerdown = e => { e.preventDefault(); cast(); };
    const pos = e => { const r = cv.getBoundingClientRect(), tt = e.touches ? e.touches[0] : e; return [(tt.clientX - r.left) * W / r.width, (tt.clientY - r.top) * H / r.height]; };
    const jd = e => { e.preventDefault(); const [x, y] = pos(e); joy = joy ? { ...joy, x, y } : { sx: x, sy: y, x, y }; };
    cv.addEventListener('touchstart', jd, { passive: false }); cv.addEventListener('touchmove', jd, { passive: false });
    cv.addEventListener('touchend', () => joy = null);
    cv.addEventListener('mousedown', e => { const [x, y] = pos(e); joy = { sx: x, sy: y, x, y }; });
    cv.addEventListener('mousemove', e => { if (joy) { const [x, y] = pos(e); joy.x = x; joy.y = y; } });
    const mu = () => joy = null; addEventListener('mouseup', mu);
    const keys = {}; const kd = e => { keys[e.key.toLowerCase()] = 1; if (e.key === ' ') { e.preventDefault(); cast(); } }, ku = e => delete keys[e.key.toLowerCase()];
    addEventListener('keydown', kd); addEventListener('keyup', ku);
    function spawn() {
      const side = Math.floor(rnd(0, 4)), x = side < 2 ? rnd(0, W) : (side === 2 ? -20 : W + 20), y = side < 2 ? (side ? H + 20 : -20) : rnd(0, H);
      const k = t / 60, big = Math.random() < Math.min(.25, k * .03);
      const hp = big ? 40 + k * 6 : 14 + k * 2.5;
      subs.push({ x, y, hp, max: hp, r: big ? 22 : 14, spd: (big ? 38 : 52) + Math.min(40, k * 3), big, hit: 0, ph: rnd(0, 6) });
    }
    function loop(now) {
      if (!alive) return;
      const dt = Math.min(.05, (now - last) / 1000); last = now; t += dt; ult = Math.max(0, ult - dt); shake = Math.max(0, shake - dt * 22);
      ultBtn.textContent = ult > 0 ? `💥 УЛЬТА ${Math.ceil(ult)}с` : '💥 УЛЬТА';
      let dx = 0, dy = 0;
      if (joy) { dx = joy.x - joy.sx; dy = joy.y - joy.sy; const l = Math.hypot(dx, dy); if (l > 6) { const m = Math.min(1, l / 40); dx = dx / l * m; dy = dy / l * m; } else dx = dy = 0; }
      if (keys.a || keys.arrowleft) dx = -1; if (keys.d || keys.arrowright) dx = 1; if (keys.w || keys.arrowup) dy = -1; if (keys.s || keys.arrowdown) dy = 1;
      const k = Math.min(1, dt * 11); hero.vx += (dx * hero.spd - hero.vx) * k; hero.vy += (dy * hero.spd - hero.vy) * k;
      hero.x = Math.max(hero.r, Math.min(W - hero.r, hero.x + hero.vx * dt)); hero.y = Math.max(hero.r, Math.min(H - hero.r, hero.y + hero.vy * dt)); hero.hurt = Math.max(0, hero.hurt - dt * 3);
      spawnT -= dt; if (spawnT <= 0) { spawnT = Math.max(.18, 1.1 - t / 600 * .9); const n = 1 + Math.floor(t / 150); for (let i = 0; i < n; i++) spawn(); }
      const w = 1 + Math.floor(t / 60); if (w > wave) { wave = w; banner = { t: 2.2, s: 'Волна ' + w }; }
      hero.cd -= dt;
      if (hero.cd <= 0 && subs.length) {
        let best = null, bd = 170; subs.forEach(s => { const d = Math.hypot(s.x - hero.x, s.y - hero.y); if (d < bd) { bd = d; best = s; } });
        if (best) { hero.cd = hero.rate; shots.push({ x: hero.x, y: hero.y, t: best, life: 1, tr: [] }); }
      }
      shots.forEach(s => { const tx = s.t.x - s.x, ty = s.t.y - s.y, l = Math.hypot(tx, ty) || 1; s.tr.push([s.x, s.y]); if (s.tr.length > 6) s.tr.shift(); s.x += tx / l * 460 * dt; s.y += ty / l * 460 * dt;
        if (l < s.t.r + 4) { s.t.hp -= hero.dmg; s.t.hit = .15; s.life = 0; nums.push({ x: s.t.x, y: s.t.y - s.t.r, s: hero.dmg, life: .55 }); burst(parts, s.t.x, s.t.y, 4, '#ffc23c', 80); } });
      shots = shots.filter(s => s.life > 0 && subs.includes(s.t));
      const before = subs.length;
      subs = subs.filter(s => { if (s.hp > 0) return true; burst(parts, s.x, s.y, 12, s.big ? '#a855f7' : '#ff4d6d', 130); return false; });
      const kn = before - subs.length;
      if (kn) { kills += kn; setScore(`⚔️ ${kills}`); const lv = 1 + Math.floor(kills / 25); if (lv > hero.lvl) { hero.lvl = lv; hero.dmg += 3; hero.rate = Math.max(.25, hero.rate - .03); hero.max += 10; hero.hp = Math.min(hero.max, hero.hp + 30); rings.push({ x: hero.x, y: hero.y, r: 6, max: 70, life: .6, c: '#ffc23c' }); nums.push({ x: hero.x, y: hero.y - 30, s: 'LVL ' + lv, life: 1, c: '#ffc23c' }); hap('ok'); } }
      subs.forEach(s => { const tx = hero.x - s.x, ty = hero.y - s.y, l = Math.hypot(tx, ty) || 1; s.x += tx / l * s.spd * dt; s.y += ty / l * s.spd * dt; s.hit = Math.max(0, s.hit - dt);
        if (l < s.r + hero.r - 4) { hero.hp -= (s.big ? 22 : 9) * dt; hero.hurt = .5; } });
      stepParts(parts, dt); nums.forEach(n => { n.y -= 28 * dt; n.life -= dt; }); nums = nums.filter(n => n.life > 0); rings.forEach(r => { r.life -= dt; r.r += (r.max - r.r) * Math.min(1, dt * 9); }); rings = rings.filter(r => r.life > 0);
      // ---- рисуем
      g.save(); g.clearRect(0, 0, W, H); if (shake > 0) g.translate(rnd(-shake, shake), rnd(-shake, shake));
      const bg = g.createRadialGradient(W / 2, H / 2, 40, W / 2, H / 2, H * .7); bg.addColorStop(0, '#161b30'); bg.addColorStop(1, '#080a14'); g.fillStyle = bg; g.fillRect(-20, -20, W + 40, H + 40);
      g.strokeStyle = 'rgba(255,255,255,.035)'; g.lineWidth = 1; for (let i = 0; i < W; i += 36) { g.beginPath(); g.moveTo(i, 0); g.lineTo(i, H); g.stroke(); } for (let j = 0; j < H; j += 36) { g.beginPath(); g.moveTo(0, j); g.lineTo(W, j); g.stroke(); }
      rings.forEach(r => { g.globalAlpha = Math.max(0, r.life * 1.8); g.strokeStyle = r.c; g.lineWidth = 5; g.beginPath(); g.arc(r.x, r.y, r.r, 0, 7); g.stroke(); g.globalAlpha = 1; });
      subs.forEach(s => { const bob = 1 + Math.sin(t * 8 + s.ph) * .05, rr0 = s.r * bob; portrait(g, imgS, s.x, s.y, rr0, s.big ? '#a855f7' : '#ff4d6d', s.hit > 0 ? .55 : 0);
        if (s.big) { g.fillStyle = 'rgba(0,0,0,.5)'; g.fillRect(s.x - 18, s.y - s.r - 9, 36, 4); g.fillStyle = '#a855f7'; g.fillRect(s.x - 18, s.y - s.r - 9, 36 * Math.max(0, s.hp / s.max), 4); } });
      shots.forEach(s => { s.tr.forEach((q, i) => { g.globalAlpha = i / 8; g.fillStyle = '#ffc23c'; g.beginPath(); g.arc(q[0], q[1], 2.5, 0, 7); g.fill(); }); g.globalAlpha = 1; g.fillStyle = '#fff3c4'; g.shadowColor = '#ffc23c'; g.shadowBlur = 10; g.beginPath(); g.arc(s.x, s.y, 3.6, 0, 7); g.fill(); g.shadowBlur = 0; });
      g.shadowColor = '#22d3ee'; g.shadowBlur = 18; portrait(g, imgH, hero.x, hero.y, hero.r, '#22d3ee', hero.hurt > 0 ? hero.hurt * .6 : 0); g.shadowBlur = 0;
      g.fillStyle = 'rgba(0,0,0,.5)'; g.fillRect(hero.x - 22, hero.y + hero.r + 5, 44, 5); g.fillStyle = hero.hp / hero.max > .35 ? '#4ade80' : '#ff4d6d'; g.fillRect(hero.x - 22, hero.y + hero.r + 5, 44 * Math.max(0, hero.hp / hero.max), 5);
      drawParts(g, parts);
      g.textAlign = 'center'; g.font = 'bold 13px sans-serif'; nums.forEach(n => { g.globalAlpha = Math.min(1, n.life * 2); g.fillStyle = n.c || '#fff'; g.fillText(n.s, n.x, n.y); g.globalAlpha = 1; });
      g.restore();
      // HUD поверх без тряски
      g.fillStyle = 'rgba(255,255,255,.14)'; rr(g, 10, 10, 130, 9, 4.5); g.fill(); g.fillStyle = hero.hp / hero.max > .35 ? '#4ade80' : '#ff4d6d'; rr(g, 10, 10, Math.max(0, 130 * hero.hp / hero.max), 9, 4.5); g.fill();
      const left = Math.max(0, TOTAL - t), mm = Math.floor(left / 60), ss = String(Math.floor(left % 60)).padStart(2, '0');
      g.fillStyle = '#fff'; g.font = 'bold 14px sans-serif'; g.textAlign = 'right'; g.fillText(`${mm}:${ss}  ур.${hero.lvl}`, W - 10, 19);
      if (banner.t > 0) { banner.t -= dt; g.globalAlpha = Math.min(1, banner.t); g.textAlign = 'center'; g.font = 'bold 30px sans-serif'; g.fillStyle = '#fff'; g.fillText(banner.s, W / 2, 70); g.globalAlpha = 1; }
      if (hero.hp <= 0) { alive = false; end(kills, false); return; }
      if (t >= TOTAL) { alive = false; end(kills, true); return; }
      raf = requestAnimationFrame(loop);
    }
    setScore('⚔️ 0'); raf = requestAnimationFrame(loop);
    return { stop() { alive = false; cancelAnimationFrame(raf); removeEventListener('keydown', kd); removeEventListener('keyup', ku); removeEventListener('mouseup', mu); }, score: () => kills };
  }

  /* ---------------- реакция ---------------- */
  function reaction(body, end) {
    const box = document.createElement('button'); box.id = 'rbox'; body.appendChild(box);
    let round = 0, score = 0, state = 'idle', t0 = 0, to, alive = true;
    function next() {
      if (!alive) return;
      if (round >= 5) { alive = false; end(score, false); return; }
      round++; state = 'wait'; box.style.background = '#7a1f2e'; box.textContent = `Раунд ${round}/5\nЖди зелёного…`;
      to = setTimeout(() => { state = 'go'; t0 = performance.now(); box.style.background = '#14803c'; box.textContent = 'ЖМИ!'; }, rnd(1000, 3000));
    }
    box.onpointerdown = e => {
      e.preventDefault();
      if (state === 'idle') { next(); return; }
      if (state === 'wait') { clearTimeout(to); state = 'idle'; box.style.background = '#444'; box.textContent = 'Рано! 0 очков. Тапни для следующего раунда'; round = round; setTimeout(() => { state = 'between'; }, 0); return; }
      if (state === 'go') { const ms = performance.now() - t0, pts = Math.max(0, 30 - Math.floor(ms / 20)); score += pts; setScore('⚡ ' + score); state = 'between'; box.style.background = '#1f3a8a'; box.textContent = `${Math.round(ms)} мс · +${pts}\nТапни дальше`; return; }
      if (state === 'between') next();
    };
    box.style.background = '#1f3a8a'; box.textContent = 'Тапни, чтобы начать.\nКогда станет зелёным, жми как можно быстрее. 5 раундов.'; setScore('⚡ 0');
    return { stop() { alive = false; clearTimeout(to); }, score: () => score };
  }

  /* ---------------- мемори ---------------- */
  function memory(body, end) {
    const EM = ['🦁', '🐺', '🔥', '❄️', '👑', '💎', '🎯', '🚀'];
    const deck = [...EM, ...EM].sort(() => Math.random() - .5), grid = document.createElement('div');
    grid.className = 'mem'; body.appendChild(grid);
    let open = [], found = 0, lock = false, alive = true;
    deck.forEach((e, i) => {
      const b = document.createElement('button'); b.textContent = '❔'; grid.appendChild(b);
      b.onclick = () => {
        if (lock || !alive || b.classList.contains('up') || b.classList.contains('ok')) return;
        b.textContent = e; b.classList.add('up'); open.push([b, e]);
        if (open.length === 2) {
          lock = true;
          setTimeout(() => {
            const [[a, ea], [c, ec]] = open;
            if (ea === ec) { a.className = c.className = 'ok'; found++; setScore(`🃏 ${found}/8`); if (found === 8) { alive = false; end(1, true); } }
            else { a.textContent = c.textContent = '❔'; a.className = c.className = ''; }
            open = []; lock = false;
          }, 600);
        }
      };
    });
    setScore('🃏 0/8');
    return { stop() { alive = false; }, score: () => (found === 8 ? 1 : 0) };
  }

  const IMPL = { snake, tetris, arena, reaction, memory };
  const HINT = {
    snake: 'Свайпай или жми стрелки. 3 MOGG за яблоко.', tetris: 'Собирай линии. 8 MOGG за линию.',
    arena: 'Absolute beauty of Adam против сабов, 10 минут. Двигай пальцем, бьёт сам. 2 MOGG за саба, +200 за победу.',
    reaction: '5 раундов, чем быстрее тап, тем больше MOGG.', memory: 'Найди 8 пар. Чем быстрее, тем больше MOGG.',
  };

  /* ---------------- запуск / завершение ---------------- */
  async function launch(game) {
    if (cur) return;
    let r;
    try { r = await api('/api/game/start', { game }); } catch (e) { toast(e.message); return; }
    const gi = S.games[game];
    $o('#gtitle').textContent = gi.icon + ' ' + gi.title; setScore('');
    const body = $o('#gbody'); body.innerHTML = ''; ov.classList.add('on');
    let done = false;
    const finish = async (score, win) => {
      if (done) return; done = true;
      cur && cur.stop(); cur = null;
      let res;
      try { res = await api('/api/game/finish', { sid: r.sid, score, win }); } catch (e) { ov.classList.remove('on'); toast(e.message); return; }
      ov.classList.remove('on'); body.innerHTML = '';
      S.balance = res.balance; S.game_earned = res.earned; hap('ok');
      const title = win ? '🏆 Победа!' : 'Игра окончена';
      sheet(`<h3>${title}</h3><div class="reveal"><div class="prize">💰</div><h3>+${fmt(res.coins)} MOGG</h3><p>Результат: ${score}${res.note ? '<br>' + esc(res.note) : ''}<br>Сегодня заработано в играх: ${fmt(res.earned)} из ${fmt(res.cap)}</p></div><button class="btn" id="again">Играть ещё</button><div style="height:10px"></div><button class="btn alt" onclick="closeSheet()">Закрыть</button>`);
      const a = $('#again'); if (a) a.onclick = () => { closeSheet(); launch(game); };
      renderAll();
    };
    cur = IMPL[game](body, finish);
    $o('#gquit').onclick = () => finish(cur ? cur.score() : 0, false);
  }

  window.MoggGames = { launch, hint: HINT };
})();
