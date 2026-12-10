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
  .mem button.up{background:rgba(124,92,255,.35)} .mem button.ok{background:rgba(74,222,128,.25)}
  #rbox{width:100%;max-width:340px;height:260px;border-radius:20px;display:flex;align-items:center;justify-content:center;font-weight:900;font-size:22px;text-align:center;padding:16px;user-select:none}
  `;
  document.head.appendChild(st);

  const $o = s => ov.querySelector(s);
  let cur = null;          // {stop(), sid, game}
  const rnd = (a, b) => a + Math.random() * (b - a);
  const setScore = t => $o('#gscore').textContent = t;
  const sizeCanvas = (w, h, maxH) => {
    const c = document.createElement('canvas');
    const avail = Math.min(innerWidth - 24, 360), s = Math.min(1, avail / w, (maxH || innerHeight - 250) / h);
    c.width = w; c.height = h; c.style.width = (w * s) + 'px'; c.style.height = (h * s) + 'px';
    return c;
  };

  /* ---------------- змейка ---------------- */
  function snake(body, end) {
    const N = 16, C = 21, cv = sizeCanvas(N * C, N * C), g = cv.getContext('2d');
    body.appendChild(cv);
    let sn = [[8, 8], [7, 8], [6, 8]], dir = [1, 0], nd = dir, food = [12, 8], score = 0, alive = true, last = 0, speed = 135;
    const place = () => { do { food = [Math.floor(rnd(0, N)), Math.floor(rnd(0, N))]; } while (sn.some(p => p[0] === food[0] && p[1] === food[1])); };
    const turn = d => { if (d[0] !== -dir[0] || d[1] !== -dir[1]) nd = d; };
    const dirs = { L: [-1, 0], R: [1, 0], U: [0, -1], D: [0, 1] };
    const pad = document.createElement('div'); pad.className = 'pad';
    pad.innerHTML = '<span></span><button data-d="U">↑</button><span></span><span></span><span></span><button data-d="L">←</button><button data-d="D">↓</button><button data-d="R">→</button><span></span><span></span>';
    pad.querySelectorAll('button').forEach(b => b.onpointerdown = e => { e.preventDefault(); turn(dirs[b.dataset.d]); });
    body.appendChild(pad);
    let sx, sy; cv.ontouchstart = e => { sx = e.touches[0].clientX; sy = e.touches[0].clientY; };
    cv.ontouchend = e => { const t = e.changedTouches[0], dx = t.clientX - sx, dy = t.clientY - sy; if (Math.max(Math.abs(dx), Math.abs(dy)) < 20) return; turn(Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? dirs.R : dirs.L) : (dy > 0 ? dirs.D : dirs.U)); };
    const key = e => { const m = { ArrowLeft: 'L', ArrowRight: 'R', ArrowUp: 'U', ArrowDown: 'D' }[e.key]; if (m) turn(dirs[m]); };
    addEventListener('keydown', key);
    function draw() {
      g.fillStyle = '#0d1019'; g.fillRect(0, 0, N * C, N * C);
      g.fillStyle = '#ff4d6d'; g.beginPath(); g.arc(food[0] * C + C / 2, food[1] * C + C / 2, C / 2 - 3, 0, 7); g.fill();
      sn.forEach((p, i) => { g.fillStyle = i ? '#4ade80' : '#a7f3d0'; g.fillRect(p[0] * C + 1, p[1] * C + 1, C - 2, C - 2); });
    }
    function tick(t) {
      if (!alive) return;
      if (t - last > speed) {
        last = t; dir = nd;
        const h = [sn[0][0] + dir[0], sn[0][1] + dir[1]];
        if (h[0] < 0 || h[1] < 0 || h[0] >= N || h[1] >= N || sn.some(p => p[0] === h[0] && p[1] === h[1])) { alive = false; end(score, false); return; }
        sn.unshift(h);
        if (h[0] === food[0] && h[1] === food[1]) { score++; speed = Math.max(70, speed - 3); setScore('🍎 ' + score); place(); } else sn.pop();
        draw();
      }
      raf = requestAnimationFrame(tick);
    }
    let raf = requestAnimationFrame(tick); draw(); setScore('🍎 0');
    return { stop() { alive = false; cancelAnimationFrame(raf); removeEventListener('keydown', key); }, score: () => score };
  }

  /* ---------------- тетрис ---------------- */
  function tetris(body, end) {
    const W = 10, H = 20, C = 22, cv = sizeCanvas(W * C, H * C, innerHeight - 300), g = cv.getContext('2d');
    body.appendChild(cv);
    const SH = [[[1, 1, 1, 1]], [[1, 1], [1, 1]], [[0, 1, 0], [1, 1, 1]], [[1, 0, 0], [1, 1, 1]], [[0, 0, 1], [1, 1, 1]], [[0, 1, 1], [1, 1, 0]], [[1, 1, 0], [0, 1, 1]]];
    const COL = ['#22d3ee', '#ffc23c', '#a855f7', '#3b9cff', '#ff7a45', '#4ade80', '#ff4d6d'];
    const bd = Array.from({ length: H }, () => Array(W).fill(0));
    let p, score = 0, alive = true, last = 0, drop = 700;
    const rot = m => m[0].map((_, i) => m.map(r => r[i]).reverse());
    const hit = (m, x, y) => m.some((r, j) => r.some((v, i) => v && (x + i < 0 || x + i >= W || y + j >= H || (y + j >= 0 && bd[y + j][x + i]))));
    const spawn = () => { const k = Math.floor(rnd(0, 7)); p = { m: SH[k].map(r => r.slice()), x: Math.floor((W - SH[k][0].length) / 2), y: 0, c: k + 1 }; if (hit(p.m, p.x, p.y)) { alive = false; end(score, false); } };
    const move = dx => { if (alive && !hit(p.m, p.x + dx, p.y)) p.x += dx; draw(); };
    const turn = () => { if (!alive) return; const r = rot(p.m); for (const k of [0, -1, 1, -2, 2]) if (!hit(r, p.x + k, p.y)) { p.m = r; p.x += k; break; } draw(); };
    function lock() {
      p.m.forEach((r, j) => r.forEach((v, i) => { if (v && p.y + j >= 0) bd[p.y + j][p.x + i] = p.c; }));
      let n = 0; for (let y = H - 1; y >= 0; y--) if (bd[y].every(v => v)) { bd.splice(y, 1); bd.unshift(Array(W).fill(0)); n++; y++; }
      if (n) { score += n; drop = Math.max(150, 700 - score * 12); setScore('📏 ' + score); }
      spawn();
    }
    const down = () => { if (!alive) return; if (!hit(p.m, p.x, p.y + 1)) p.y++; else lock(); draw(); };
    const hard = () => { if (!alive) return; while (!hit(p.m, p.x, p.y + 1)) p.y++; lock(); draw(); };
    function draw() {
      g.fillStyle = '#0d1019'; g.fillRect(0, 0, W * C, H * C);
      const cell = (x, y, c) => { g.fillStyle = COL[c - 1]; g.fillRect(x * C + 1, y * C + 1, C - 2, C - 2); };
      bd.forEach((r, y) => r.forEach((v, x) => v && cell(x, y, v)));
      if (p && alive) p.m.forEach((r, j) => r.forEach((v, i) => v && cell(p.x + i, p.y + j, p.c)));
    }
    const pad = document.createElement('div'); pad.className = 'pad';
    pad.innerHTML = '<button data-a="l">←</button><button data-a="r">→</button><button data-a="t">⟳</button><button data-a="d">↓</button><button data-a="h">⤓</button>';
    const act = { l: () => move(-1), r: () => move(1), t: turn, d: down, h: hard };
    pad.querySelectorAll('button').forEach(b => b.onpointerdown = e => { e.preventDefault(); act[b.dataset.a](); });
    body.appendChild(pad);
    const key = e => { const m = { ArrowLeft: 'l', ArrowRight: 'r', ArrowUp: 't', ArrowDown: 'd', ' ': 'h' }[e.key]; if (m) act[m](); };
    addEventListener('keydown', key);
    spawn(); draw(); setScore('📏 0');
    const iv = setInterval(() => { const t = performance.now(); if (t - last > drop) { last = t; down(); } }, 40);
    return { stop() { alive = false; clearInterval(iv); removeEventListener('keydown', key); }, score: () => score };
  }

  /* ---------------- арена: True Adam против сабов, 10 минут ---------------- */
  function arena(body, end) {
    const W = 340, H = 460, cv = sizeCanvas(W, H, innerHeight - 190), g = cv.getContext('2d');
    body.appendChild(cv);
    const TOTAL = 600;                                   // 10 минут
    const hero = { x: W / 2, y: H / 2, hp: 100, max: 100, r: 14, spd: 120, dmg: 12, cd: 0, rate: 0.55, lvl: 1 };
    let subs = [], shots = [], fx = [], kills = 0, t = 0, spawnT = 0, ult = 0, alive = true, joy = null, last = performance.now(), raf;
    const ultBtn = document.createElement('button');
    ultBtn.className = 'btn'; ultBtn.style.maxWidth = '340px'; ultBtn.textContent = '💥 УЛЬТА';
    body.appendChild(ultBtn);
    const cast = () => {
      if (ult > 0 || !alive) return; ult = 12; fx.push({ x: hero.x, y: hero.y, r: 0, life: .5 });
      subs = subs.filter(s => { if (Math.hypot(s.x - hero.x, s.y - hero.y) < 110) { kills++; return false; } return true; });
      setScore(`⚔️ ${kills}`);
    };
    ultBtn.onpointerdown = e => { e.preventDefault(); cast(); };
    const pos = e => { const r = cv.getBoundingClientRect(), tt = e.touches ? e.touches[0] : e; return [(tt.clientX - r.left) * W / r.width, (tt.clientY - r.top) * H / r.height]; };
    const jd = e => { e.preventDefault(); const [x, y] = pos(e); joy = joy ? { ...joy, x, y } : { sx: x, sy: y, x, y }; };
    cv.addEventListener('touchstart', jd, { passive: false }); cv.addEventListener('touchmove', jd, { passive: false });
    cv.addEventListener('touchend', () => joy = null);
    cv.addEventListener('mousedown', e => { joy = { sx: pos(e)[0], sy: pos(e)[1], x: pos(e)[0], y: pos(e)[1] }; });
    cv.addEventListener('mousemove', e => { if (joy) { const [x, y] = pos(e); joy.x = x; joy.y = y; } });
    addEventListener('mouseup', () => joy = null);
    const keys = {}; const kd = e => { keys[e.key.toLowerCase()] = 1; if (e.key === ' ') cast(); }, ku = e => delete keys[e.key.toLowerCase()];
    addEventListener('keydown', kd); addEventListener('keyup', ku);
    function spawn() {
      const side = Math.floor(rnd(0, 4)), x = side < 2 ? rnd(0, W) : (side === 2 ? -10 : W + 10), y = side < 2 ? (side ? H + 10 : -10) : rnd(0, H);
      const k = t / 60, big = Math.random() < Math.min(.25, k * .03);
      subs.push({ x, y, hp: big ? 40 + k * 6 : 14 + k * 2.5, r: big ? 15 : 9, spd: (big ? 38 : 52) + Math.min(40, k * 3), big, hit: 0 });
    }
    function loop(now) {
      if (!alive) return;
      const dt = Math.min(.05, (now - last) / 1000); last = now; t += dt; ult = Math.max(0, ult - dt);
      ultBtn.textContent = ult > 0 ? `💥 УЛЬТА ${Math.ceil(ult)}с` : '💥 УЛЬТА';
      // движение
      let dx = 0, dy = 0;
      if (joy) { dx = joy.x - joy.sx; dy = joy.y - joy.sy; const l = Math.hypot(dx, dy); if (l > 6) { dx /= l; dy /= l; } else dx = dy = 0; }
      if (keys.a || keys.arrowleft) dx = -1; if (keys.d || keys.arrowright) dx = 1; if (keys.w || keys.arrowup) dy = -1; if (keys.s || keys.arrowdown) dy = 1;
      hero.x = Math.max(hero.r, Math.min(W - hero.r, hero.x + dx * hero.spd * dt)); hero.y = Math.max(hero.r, Math.min(H - hero.r, hero.y + dy * hero.spd * dt));
      // спавн
      spawnT -= dt; if (spawnT <= 0) { spawnT = Math.max(.18, 1.1 - t / 600 * .9); const n = 1 + Math.floor(t / 150); for (let i = 0; i < n; i++) spawn(); }
      // авто-атака
      hero.cd -= dt;
      if (hero.cd <= 0 && subs.length) {
        let best = null, bd = 150; subs.forEach(s => { const d = Math.hypot(s.x - hero.x, s.y - hero.y); if (d < bd) { bd = d; best = s; } });
        if (best) { hero.cd = hero.rate; shots.push({ x: hero.x, y: hero.y, t: best, life: 1 }); }
      }
      shots.forEach(s => { const tx = s.t.x - s.x, ty = s.t.y - s.y, l = Math.hypot(tx, ty) || 1; s.x += tx / l * 420 * dt; s.y += ty / l * 420 * dt; if (l < 12) { s.t.hp -= hero.dmg; s.life = 0; } });
      shots = shots.filter(s => s.life > 0 && subs.includes(s.t));
      const before = subs.length; subs = subs.filter(s => s.hp > 0); const k = before - subs.length;
      if (k) { kills += k; setScore(`⚔️ ${kills}`); const lv = 1 + Math.floor(kills / 25); if (lv > hero.lvl) { hero.lvl = lv; hero.dmg += 3; hero.rate = Math.max(.25, hero.rate - .03); hero.max += 10; hero.hp = Math.min(hero.max, hero.hp + 30); fx.push({ x: hero.x, y: hero.y, r: 0, life: .6, c: '#ffc23c' }); } }
      // сабы бегут и кусают
      subs.forEach(s => { const tx = hero.x - s.x, ty = hero.y - s.y, l = Math.hypot(tx, ty) || 1; s.x += tx / l * s.spd * dt; s.y += ty / l * s.spd * dt; if (l < s.r + hero.r) hero.hp -= (s.big ? 22 : 9) * dt; });
      fx.forEach(f => { f.life -= dt; f.r += 260 * dt; }); fx = fx.filter(f => f.life > 0);
      // отрисовка
      g.fillStyle = '#0d1019'; g.fillRect(0, 0, W, H);
      g.strokeStyle = 'rgba(255,255,255,.04)'; for (let i = 0; i < W; i += 34) { g.beginPath(); g.moveTo(i, 0); g.lineTo(i, H); g.stroke(); }
      fx.forEach(f => { g.strokeStyle = (f.c || '#7c5cff'); g.globalAlpha = Math.max(0, f.life * 1.6); g.lineWidth = 4; g.beginPath(); g.arc(f.x, f.y, Math.min(f.r, 110), 0, 7); g.stroke(); g.globalAlpha = 1; });
      subs.forEach(s => { g.fillStyle = s.big ? '#a855f7' : '#ff4d6d'; g.beginPath(); g.arc(s.x, s.y, s.r, 0, 7); g.fill(); g.fillStyle = '#fff'; g.font = `${s.big ? 10 : 8}px sans-serif`; g.textAlign = 'center'; g.fillText('саб', s.x, s.y + 3); });
      g.fillStyle = '#ffc23c'; shots.forEach(s => { g.beginPath(); g.arc(s.x, s.y, 3, 0, 7); g.fill(); });
      g.fillStyle = '#22d3ee'; g.beginPath(); g.arc(hero.x, hero.y, hero.r, 0, 7); g.fill();
      g.fillStyle = '#041016'; g.font = 'bold 10px sans-serif'; g.textAlign = 'center'; g.fillText('TA', hero.x, hero.y + 3.5);
      g.fillStyle = 'rgba(255,255,255,.15)'; g.fillRect(10, 10, 140, 8); g.fillStyle = '#4ade80'; g.fillRect(10, 10, 140 * Math.max(0, hero.hp) / hero.max, 8);
      const left = Math.max(0, TOTAL - t), mm = Math.floor(left / 60), ss = String(Math.floor(left % 60)).padStart(2, '0');
      g.fillStyle = '#fff'; g.font = 'bold 13px sans-serif'; g.textAlign = 'right'; g.fillText(`${mm}:${ss}   ур.${hero.lvl}`, W - 10, 18);
      if (hero.hp <= 0) { alive = false; end(kills, false); return; }
      if (t >= TOTAL) { alive = false; end(kills, true); return; }
      raf = requestAnimationFrame(loop);
    }
    setScore('⚔️ 0'); raf = requestAnimationFrame(loop);
    return { stop() { alive = false; cancelAnimationFrame(raf); removeEventListener('keydown', kd); removeEventListener('keyup', ku); }, score: () => kills };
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
    arena: 'True Adam против сабов, 10 минут. Двигай пальцем, бьёт сам. 2 MOGG за сабa, +200 за победу.',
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
