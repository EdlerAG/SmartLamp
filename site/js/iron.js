/* Живий екран паяльника. Малювання повторює ui_code.c з прошивки
 * (github.com/EdlerAG/hs02a-obikhod), шрифти взято звідти ж. Нагрів вигаданий. */
'use strict';
const IronScreen = (() => {
  const bytes = s => Uint8Array.from(atob(s), c => c.charCodeAt(0));
  const FONT = {
    6: { chars: ' %0123456789BDHIKOV', data: bytes('AAAAAAAAAAAAAAAAACcVDQ4cLCo5AAAAAAwSEhISEhIMAAAAAAwKCggICAgeAAAAAAwSEBAIBAYeAAAAAB4IDAwQEBIOAAAAAAgEBBISHhAQAAAAAB4CAg4QEBIOAAAAAAgEBA4SEhIMAAAAAB4SEBAICAQEAAAAAB4SEgwSEhIMAAAAAAwSEhIeCAgEAAAAAB4SEg4SEhIeAAAAAA4SEhISEhIOAAAAABISEh4SEhISAAAAAB4EBAQEBAQeAAAAADISCg4KEhIyAAAAAAwSEhISEhIMAAAAADMSEhISDAwMAAAA') },
    8: { chars: ' 0123456789:', data: bytes('AAAAAAAAAAAAAAAAAAAAAAAAADx+ZmZmZmZmfjwAAAAAAAAYHhISEBAQEH5+AAAAAAAAPH5mYCAwGAx+fgAAAAAAAH5+MBg4YGBifjwAAAAAAAAwGAgMZmZ+fmBgAAAAAAAAfn4GHj5gYGJ+PAAAAAAAABgYDAw+ZmJifjwAAAAAAAB+fmYgMDAYGAgMAAAAAAAAPH5mPjxmQmJ+PAAAAAAAADx+YmJ+fDAQGAwAAAAAAAAAABgYAAAAABgYAAAA') },
    12: { chars: ' 0123456789', data: bytes('AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA+AD8A/4DjgeOB44HDgcOBw4HDgcOBw4HjgeOB/4D/AP4AAAAAAAAAAAAAAAAAAAA8AD4APgA+ADoAOAA4ADgAOAA4ADgAOAA4ADgAOAA4ADgAAAAAAAAAAAAAAAAAAAA8AH8A/wHHgcOBwAHgAfAA8AD4AHwAPgAeAA8AP4H/gf+BwAAAAAAAAAAAAAAAAAA+AD8Af4DzwOPA4ADwAPwAfAA8AHAA4ADgAPPA/8D/gH4AAAAAAAAAAAAAAAAAAAA4AHgAPAA8AB4AHgAPAC8A5wDngOOA/8P/w//D4ADgAOAAwAAAAAAAAAAAAAAAAAA/gP+A/4DDgAOAP4A/gP+A54DjgeAB4AHjgOOA/4D/AH4AAAAAAAAAAAAAAAAAAAAwAHgAeAA8ABwAHgAOAD8AfwD/AeeBw4HDgeeB/wH/APwAQAAAAAAAAAAAAAAAAAA/gf+B/4HjgOOA44DwAPAAcAB4AHgAeAA4ADwAPAAcABwAAAAAAAAAAAAAAAAAAAA+AD8A/4DjgcOBw4HjgP8A/wB/gOOBw8HDwePB/4H/AP4AAAAAAAAAAAAAAAAAAAA8AH8A/wHngcOBw4Hngf8B/wD+APAA8AB4AHgAOAA8ABwAAAAAAAAAAAA') },
    big: bytes('AAAAAP8AwP8D8P8P8P8P+P8f+P8f/MM//IE//IE//AA//AA//AA//AA//AA//AA//AA//AA/AAAA/AA//AA//AA/AAAA/AA//AA//IE/AAAA/MM/+P8f+P8fAAAAAAAAwP8DAP8AAAAAAAAAAAAAAP4AgP8AwP8AwP8AwP8AwP8AwP8AwP8AQPwAAPwAAPwAAPwAAPwAAPwAAPwAAPwAAPwAAAAAAPwAAPwAAPwAAAAAAPwAAPwAAPwAAAAAAPwAAPwAAPwAAAAAAAAAAPwAAPwAAAAAAAAAAAAAAP4AwP8D4P8P8P8f8P8f+P8/+MM//IE//AE//IE/AIA/AIA/AMAfAOAfAOAfAPAPAPgHAAAAAP4DAP4BAP8AAAAAwD8AwD8A4B8AAAAA+AcA/P8//P8/AAAAAAAA/P8//P8/AAAAAAAAAAAAAH8AwP8B8P8D+P8H+P8P/P8P/OEP/uAf/sAf/sAfAMAPAOAPAOAPAP8HAP8DAP8BAP8DAAAAAP8PAOAPAMAfAAAAAMAfAMAffsAfAAAA/uEf/v8f/P8PAAAAAAAA4P8BgH8AAAAAAAAAAAAAAPgDAPwBAPwBAP4AAP4AAH8AAH8AgH8AgD8AwD8AwB8A4B8A4A8A4A8A8McP8McP+MMPAAAA/MMP/MEP/sEPAAAA/v9//v9//v9/AAAA/v9//v9/AMAPAAAAAAAAAMAPAMAPAAAAAAAAAAAA+P8f+P8f+P8f+P8f+P8f+P8f+AEA+AEA+AEA+AEA+PkB+P8D+P8H+P8P+P8f+P8f+MMfAAAA+IE/AIA/AIA/AAAAAIA//IA//IE/AAAA+MMf+P8f+P8PAAAAAAAAwP8DAH8AAAAAAAAAAAAAAPgDAPgDAPwBAPwBAP4AAP4AAH8AAH8AgD8AgD8AwB8AwB8A4A8A4P8A8P8D8P8H8P8PAAAA+P8f+MMf/IE/AAAA/IE//AE//IE/AAAA+MMf+P8f+P8fAAAAAAAAwP8DAP8AAAAAAAAAAAAA/P8f/P8f/P8f/P8f/P8f/P8f/MAf/MAP/OAP/OAP/OAPAOAHAPAHAPAHAPADAPADAPgDAAAAAPgBAPwBAPwBAAAAAPwAAP4AAP4AAAAAAH4AAH8AAH8AAAAAAAAAgD8AgD8AAAAAAAAAAAAAAP8AwP8D4P8P8P8f+P8f+P8//MM//IE//AE//AE//AE/+IE/+MMf8P8P4P8HgP8D4P8HAAAA+P8f+IM//AE/AAAA/AB//AB//AB/AAAA/MM//P8/+P8/AAAAAAAAwP8DAP8AAAAAAAAAAAAAAP8AwP8D4P8H8P8P8P8f+P8f+MMf+IE//IE//AE//AE//IE//IE/+MMf+P8f+P8f8P8PAAAAwP8PAP8HAOAHAAAAAPADAPgDAPgBAAAAAPwAAP4AAH4AAAAAAAAAAD8AgD8AAAAAAAAA'),
    deg16: bytes('AAAAAA4Amw/bH+4YYABgAGAAYADgGMAfgA8AAAAAAAA='),
    deg12: bytes('BgDJA+kHNgQwADAAMAAwADAE4AfAAwAA'),
    name: bytes('AAAAAAAAAAAAAAAAAAAAAAAAAAAAwB8A/x/ABx7ghwfwAfAHwP8DAADwfwD/f8AHHvCDB/AB/B/A/w8AAPj/AP//wAce8IMH8AH+P8D/HwAA/P8B///BBx74gQfwAf9/wP8/AAD+/wH//8EHHviAB/CB/3/A/38AAH7wAw/wwQce/IAH8IEf/MADfgAAP+ADD+DDBx5+gAfwwQ/4wAP8AAAf4AMP4MEHHj6AB/DBB/jAA/gAAB/gAw/wwQceH4AH8MEH+MAD+AAAH+AD///BB54fgAfwwQf4wAP4AAAf4AP//8AHng+A///BB/jAA/gAAB/gA/8/wAf+H4D//8EH+MAD+AAAH+AD/3/AB/4fgP//wQf4wAP4AAAf4AP//8AH/j+A///BB/jAA/gAAB/gAw/wwQf+P4D//8EH+MAD+AAAH+ADD+DBB/5+gAfwwQf4wAP4AAAf4AMP4MMH/vyAB/DBB/jAA/gAAB/gAw/gwwd++IAH8MEH+MAD+AAAP+ADD+DDBz74gQfwwQ/4wAP8AAB+8AMP8MMHPvCBB/CBH/zAA34AAP7/Af//wQce8IMH8IH/f8D/fwAA/P8B///BBx7ghwfwAf9/wP8/AAD4/wD//8AHHuCHB/AB/j/A/x8AAPB/AP9/wAcewI8H8AH8H8D/DwAAwB8A/z/ABx6AjwfwAfAHwP8DAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA='),
    foot: bytes('AAAAAAAAAAAAAAAAAAAAAAAAAAAAQjyAw2EAAAAAAAAAQADADwsAAABCJsBmYQAAAAAAAABAAMAACwAAAEICQCZzAAAAAAAAAEAAQAALAAAAZgZABvEAAAAAAAAAwDPD4IvzAAB+PECGkQAAAAAAAADAJsEnSzYAAEJgT8aYAAAAAAAAAEAkQSDLFwAAQmBAxvgBAAAAAAAAQMRBIEsQAABCZsBmCAEAAAAAAADAxsAgyxIAAEI+gOMPAQAAAAAAAMDDwO+bEwAAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAAAAAAAAYAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=='),
  };
  const W = 160, H = 80, N = 80;
  const rgb = v => ((255 << 24) | ((v & 31) * 255 / 31 << 16) | ((v >> 5 & 63) * 255 / 63 << 8) | ((v >> 11) * 255 / 31 | 0)) >>> 0;
  const C = { AMBER: 0xfe20, CREAM: 0xff76, PANEL: 0x3142, DARK: 0x51a0, COLD: 0xb3c0, READY: 0xffd0, OVER: 0xfb80, GRID: 0x9384, GRID_DIM: 0x5a23, COLD_NAME: 0x2901, WARM: 0xff08, WHITE: 0xff76, BLACK: 0 };
  for (const k in C) C[k] = rgb(C[k]);

  const fb = new Uint32Array(W * H);
  const put = (x, y, c) => { if (x >= 0 && x < W && y >= 0 && y < H) fb[y * W + x] = c; };
  const rect = (x0, y0, x1, y1, c) => { for (let y = y0; y <= y1; y++) for (let x = x0; x <= x1; x++) put(x, y, c); };
  function glyph(g, o, x, y, w, h, fg, bg) {
    for (let j = 0; j < h; j++, o += w + 7 >> 3)
      for (let i = 0; i < w; i++) put(x + i, y + j, g[o + (i >> 3)] >> (i & 7) & 1 ? fg : bg);
  }
  function text(s, x, y, w, fg, bg) {
    const f = FONT[w];
    for (const ch of s) { glyph(f.data, f.chars.indexOf(ch) * w * 2 * (w + 7 >> 3), x, y, w, w * 2, fg, bg); x += w; }
  }
  const pad = (v, n, c) => String(v).padStart(n, c);
  const clear = () => fb.fill(C.BLACK);

  /* s: temp (що показують цифри), set, power, volts, preset, hist (1/16 градуса, від найстаршої), sleep (с), tick (10 мс) */
  function graph(s) {
    const GY = 40, GH = 40, h = [0];
    let lo = 0xFFFF, hi = s.set * 16, set = hi;
    for (const v of s.hist) { if (v && v < lo) lo = v; if (v > hi) hi = v; }
    hi += 96;
    lo = Math.min(lo, set - 96, hi - 640);
    const row = v => Math.max(0, Math.min(GH - 1, GH - 1 - Math.trunc((v - lo) * (GH - 1) / (hi - lo))));
    for (let i = 0; i < N; i++) {
      const a = s.hist[i], b = s.hist[i + (i < N - 1)] || a;
      h.push(a ? row(a) : GH, a ? row(a + b >> 1) : GH);
    }
    h[0] = h[1];
    set = row(set);
    for (let y = 0; y < GH; y++) for (let x = 0; x < W; x++) {
      const top = h[x + 1], d = y - top, prev = h[x] === GH ? top : h[x];
      let c = C.BLACK;
      if (d === 0 || (d > 0 && y < prev) || (d < 0 && y > prev)) c = top === GH ? C.BLACK : C.AMBER;
      else if (y === set && x % 6 < 3) c = C.GRID;
      else if (d > 0 && (d < 5 || d % 3)) c = C.DARK;
      fb[(GY + y) * W + x] = c;
    }
  }

  function home(s) {
    clear();
    rect(104, 0, 157, 37, C.PANEL); rect(102, 2, 103, 35, C.PANEL); rect(103, 1, 103, 36, C.PANEL);
    rect(158, 1, 158, 36, C.PANEL); rect(159, 2, 159, 35, C.PANEL);
    const d = s.temp - s.set, c = s.temp < 50 ? C.COLD : d < -5 ? C.AMBER : d <= 10 ? C.READY : C.OVER;
    [...pad(s.temp, 3, '0')].forEach((n, i) => glyph(FONT.big, n * 108, 2 + i * 24, 1, 24, 36, c, C.BLACK));
    glyph(FONT.deg16, 0, 78, 3, 16, 16, C.AMBER, C.BLACK);
    text(pad(s.set, 3, ' '), 107, 0, 12, C.AMBER, C.PANEL);
    glyph(FONT.deg12, 0, 145, 5, 12, 12, C.AMBER, C.PANEL);
    for (let i = 0; i < 3; i++) rect(106 + i * 18, 33, 119 + i * 18, 34, i === s.preset ? C.AMBER : C.GRID_DIM);
    text(pad(s.power, 3, ' ') + '%', 105, 21, 6, C.CREAM, C.PANEL);
    text(pad(s.volts, 2, ' ') + 'V', 138, 21, 6, C.CREAM, C.PANEL);
    graph(s);
  }

  const STARS = [[8, 30], [22, 44], [35, 24], [44, 8], [118, 40], [126, 24], [140, 34], [152, 46], [104, 4], [150, 22]];
  function sleep(s) {
    const HZ = 54, f = s.tick >> 3, ph = -f * 14;
    clear();
    for (let y = -30; y < HZ - 36; y++) for (let x = -30; x <= 30; x++)
      put(80 + x, 36 + y, x * x + y * y > 915 || (y >= 0 && y % 5 < 1 + (y / 9 | 0)) ? C.BLACK : C.AMBER);
    text('OBIKHOD', 59, 21, 6, C.BLACK, C.AMBER);
    rect(0, HZ, 159, HZ, C.AMBER);
    text(pad(s.temp, 3, ' '), 0, 1, 8, C.CREAM, C.BLACK);
    glyph(FONT.deg16, 0, 25, 1, 16, 16, C.AMBER, C.BLACK);
    const t = pad(s.sleep / 60 | 0, 2, '0') + ':' + pad(s.sleep % 60, 2, '0');
    rect(102, 1, 109, 16, C.BLACK);
    if (s.sleep) text(t, 158 - t.length * 8, 1, 8, C.CREAM, C.BLACK);
    for (let y = 1; y < 80 - HZ; y++) {
      const line = ((12000 / (y + 6) | 0) + ph ^ (12000 / (y + 7) | 0) + ph) >> 8, k = 9 + y;
      for (let x = 0; x < W; x++) fb[(HZ + y) * W + x] = line || (x - 80 + 20 * k) % k === 0 ? C.GRID : C.BLACK;
    }
    STARS.forEach(([x, y], i) => put(x, y, ((f / 6 | 0) + i * 3) % 8 < 2 ? C.GRID_DIM : i & 1 ? C.CREAM : C.GRID));
  }

  /* Старт: жало з іскрами випалює OBIKHOD. Генератор, кадр кожні 30 мс. */
  const X0 = 8, X1 = 152, TAIL = 32, STEP = 5, BH = 66;
  const named = (x, y) => y >= 25 && y < 53 && FONT.name[(y - 25) * 20 + (x >> 3)] >> (x & 7) & 1;
  function tool(dx, up) {
    const u = dx + up, w = Math.abs(dx - up);
    if (u < 0) return 0;
    if (u < 22) return w <= (u >> 2) ? C.CREAM : 0;
    if (u < 44) return w <= 5 ? C.GRID : 0;
    if (w > 11 || (u < 47 && w > 8)) return 0;
    return w >= 10 || u < 46 ? C.GRID : w < 2 && u > 56 ? C.DARK : C.PANEL;
  }
  function burn(x0, x1, front, tip) {
    for (let y = 0; y < BH; y++) for (let x = Math.max(0, x0); x <= Math.min(159, x1); x++) {
      const age = front - x;
      fb[y * W + x] = tool(x - front, tip - y) || (!named(x, y) ? C.BLACK : age <= 0 ? C.COLD_NAME :
        age < 8 ? C.WHITE : age < 18 ? C.READY : age < 26 ? C.WARM : C.AMBER);
    }
  }
  function* boot() {
    const s = Array.from({ length: 18 }, () => ({ x: 0, y: 0x7FF, vx: 0, vy: 0 }));
    let seed = 77, n = 0;
    clear(); burn(0, 159, -1000, 0); yield;
    for (let front = X0; front < X1 + TAIL; front += STEP, n++) {
      const tip = 46 + (n % 6 < 3 ? n % 3 : 3 - n % 3) * 2;
      burn(front - TAIL - STEP, front + 62, front, tip);
      s.forEach((p, i) => {
        if (p.y >= BH * 16 && front < X1 && i % 3 === n % 3) {
          seed = Math.imul(seed, 1103515245) + 12345 >>> 0;
          p.x = front * 16; p.y = tip * 16;
          p.vx = (seed >>> 15 & 255) - 75;
          p.vy = -((seed >>> 23 & 127) * 3 / 4 | 0) - 6;
        }
        for (let k = 0; k < 4; k++) {
          p.x += p.vx / 4 | 0; p.y += p.vy / 4 | 0;
          const x = p.x >> 4, y = p.y >> 4;
          if (x > front - TAIL && x < front + 62 - STEP && x >= 0 && x < W && y >= 0 && y < BH)
            rect(x, y, x + (k === 3 && x < front + 60 && x < 159), y, k > 1 ? C.READY : C.AMBER);
        }
        if (p.y < BH * 16) p.vy += 11;
      });
      yield;
    }
    burn(0, 159, 1000, 0);
    for (let x = X0; x < X1; x += 2) put(x, 60, C.GRID);
    for (let y = 0; y < 14; y++) for (let x = 0; x < W; x++)
      put(x, 64 + y, FONT.foot[y * 20 + (x >> 3)] >> (x & 7) & 1 ? (x < 80 ? C.CREAM : C.GRID) : C.BLACK);
    yield;
  }
  return { fb, W, H, N, home, sleep, boot };
})();

/* Керування і вигаданий нагрів */
(() => {
  const box = document.getElementById('iron-live');
  if (!box) return;
  const T = document.documentElement.lang === 'uk' ? {
    on: 'Увімкнути паяльник', off: 'Вимкнути', solder: 'Паяти', sleep: 'Сон', wake: 'Розбудити', less: 'На 10 градусів менше', more: 'На 10 градусів більше',
    screen: 'Живий екран паяльника', hot: 'Нагрівається.', ready: 'Готово. Затисни «Паяти» і дивись на графік.', busy: 'Паяємо. Тепло йде в деталь.', asleep: 'Спить, жало остигає.',
    dip: (d, n) => `Просідання ${d}°. Пайок: ${n}.`,
    board: 'Плата на вісім ніжок', pad: n => `Ніжка ${n}`, task: 'Запаяй плату: затисни ніжку, доки кільце не заповниться, і відпусти.', now: 'Відпускай!', much: 'Перегріваєш!', wait: 'Жало ще не нагрілося.',
    joint: { cold: 'Холодна пайка, замало тепла. Торкнися ще раз.', good: 'Гарна пайка.', burnt: 'Перегріта пайка.' }, left: n => `Лишилося ${n}.`,
    finish: n => n === 8 ? 'Усі вісім пайок гарні, плата працює!' : n >= 6 ? `Плата працює, гарних пайок ${n} з 8.` : `Гарних пайок ${n} з 8. Плата не запрацювала.`, fresh: 'Нова плата',
  } : {
    on: 'Switch the iron on', off: 'Switch off', solder: 'Solder', sleep: 'Sleep', wake: 'Wake up', less: '10 degrees less', more: '10 degrees more',
    screen: 'Live screen of the soldering iron', hot: 'Heating up.', ready: 'Ready. Hold “Solder” and watch the graph.', busy: 'Soldering. The heat goes into the joint.', asleep: 'Asleep, the tip is cooling down.',
    dip: (d, n) => `The tip dropped by ${d}°. Joints: ${n}.`,
    board: 'A board with eight pins', pad: n => `Pin ${n}`, task: 'Solder the board: hold a pin until the ring is full, then let go.', now: 'Let go!', much: 'Too hot!', wait: 'The tip is not hot yet.',
    joint: { cold: 'A cold joint, not enough heat. Touch it again.', good: 'A good joint.', burnt: 'An overheated joint.' }, left: n => `${n} left.`,
    finish: n => n === 8 ? 'All eight joints are good, the board works!' : n >= 6 ? `The board works, ${n} good joints out of 8.` : `${n} good joints out of 8. The board did not start.`, fresh: 'New board',
  };
  const S = IronScreen, picture = box.firstElementChild;
  const el = (tag, props) => Object.assign(document.createElement(tag), props);
  const canvas = el('canvas', { width: 960, height: 480, hidden: true });
  canvas.setAttribute('role', 'img'); canvas.setAttribute('aria-label', T.screen);
  const small = el('canvas', { width: S.W, height: S.H }), sctx = small.getContext('2d'), ctx = canvas.getContext('2d');
  const image = new ImageData(new Uint8ClampedArray(S.fb.buffer), S.W, S.H);
  const keys = el('div', { className: 'keys' }), say = el('p', { className: 'say' });
  say.setAttribute('role', 'status');
  const key = (text, label) => { const b = el('button', { type: 'button', textContent: text }); if (label) b.setAttribute('aria-label', label); keys.append(b); return b; };
  const power = key(T.on), solder = key(T.solder), nap = key(T.sleep), less = key('−', T.less), more = key('+', T.more);
  const extra = [solder, less, more, nap];
  power.className = solder.className = 'main';
  extra.forEach(b => b.hidden = true);
  /* Плата: вісім ніжок, кожну треба прогріти рівно стільки, скільки треба */
  const board = el('div', { className: 'board', hidden: true }), chip = el('span', { className: 'chip', textContent: 'HS-02A' }), lamp = el('i', { className: 'led' });
  board.setAttribute('role', 'group'); board.setAttribute('aria-label', T.board);
  const pads = Array.from({ length: 8 }, (_, i) => { const b = el('button', { type: 'button', className: 'pad' }); b.style.gridArea = `${i < 4 ? 1 : 3} / ${i % 4 + 1}`; b.setAttribute('aria-label', T.pad(i + 1)); return { b, heat: 0, state: '' }; });
  const fresh = el('button', { type: 'button', textContent: T.fresh, hidden: true });
  board.append(...pads.map(p => p.b), chip, lamp);
  box.append(canvas, keys, say, board);
  keys.append(fresh);
  let pad = null;
  const COLD = 0.75, BURNT = 1.45;
  function mark(p) {
    p.b.style.setProperty('--p', Math.min(1, p.heat / COLD));
    p.b.className = 'pad ' + (p === pad ? 'hot ' : '') + (p.heat > BURNT ? 'burnt' : p.heat >= COLD ? 'good' : p.state);
  }
  function reset() { pads.forEach(p => { p.heat = 0; p.state = ''; p.b.disabled = false; mark(p); }); lamp.classList.remove('on'); fresh.hidden = true; }
  function judge(p) {
    p.state = p.heat < COLD ? 'cold' : p.heat > BURNT ? 'burnt' : 'good';
    if (p.state === 'cold' && p.heat < 0.04) { p.state = ''; p.heat = 0; mark(p); return tell(T.wait); }
    p.b.disabled = p.state !== 'cold';
    mark(p);
    const todo = pads.filter(q => !q.b.disabled).length, good = pads.filter(q => q.state === 'good').length;
    if (todo) return tell(`${T.joint[p.state]} ${T.left(todo)}`);
    lamp.classList.toggle('on', good >= 6); fresh.hidden = false; tell(T.finish(good));
    dispatchEvent(new CustomEvent('seen', { detail: 'joint' }));
  }
  fresh.onclick = () => { reset(); tell(T.task); };

  const PRESETS = [300, 330, 350];
  let mode = 'off', set = 350, temp, tick, hist, watt, left, joints, low, touching = false, ready, script, last, seen = true, raf = 0;
  const tell = t => { if (say.textContent !== t) say.textContent = t; };

  /* 10 мс життя паяльника */
  function step() {
    tick++;
    if (mode === 'boot') {
      if (tick % 3 === 0) script.next();
      if (tick >= 180) { mode = 'home'; tell(T.hot); extra.forEach(b => b.hidden = false); }
      return;
    }
    const hold = 0.03 * (set - 25) / 85 * 100;                       /* % на втрати в повітря */
    watt = mode === 'sleep' ? 0 : Math.max(0, Math.min(100, hold + (set - temp) * 6));
    temp += 0.01 * (watt * 0.85 - (temp - 25) * (touching ? 0.34 : 0.03));
    if (mode === 'sleep') {
      left = Math.max(0, left - 0.01);
      return;
    }
    if (tick % 40 === 0) { hist.shift(); hist.push(Math.round((temp + Math.random() * 1.6 - 0.8) * 16)); }
    if (touching) low = Math.min(low, temp);
    if (pad) {
      pad.heat += 0.01 * Math.max(0, temp - 190) / 150;
      if (tick % 4 === 0) { mark(pad); tell(pad.heat > BURNT ? T.much : pad.heat >= COLD ? T.now : T.busy); }
    }
    if (!ready && Math.abs(temp - set) < 3) { ready = true; if (!touching && !joints) tell(T.task); }
  }
  function draw() {
    const now = Math.round(temp);
    if (mode === 'home') S.home({ temp: Math.abs(now - set) < 10 ? set : now, set, power: Math.round(watt), volts: 20, preset: PRESETS.indexOf(set), hist });
    if (mode === 'sleep') S.sleep({ temp: now, sleep: Math.ceil(left), tick });
    sctx.putImageData(image, 0, 0);
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(small, 0, 0, canvas.width, canvas.height);
  }
  function frame(t) {
    raf = 0;
    if (mode === 'off' || !seen) return;
    const n = Math.min(20, Math.floor((t - last) / 10));             /* після паузи не наздоганяємо */
    if (n > 0) { last = n === 20 ? t : last + n * 10; for (let i = 0; i < n; i++) step(); draw(); }
    raf = requestAnimationFrame(frame);
  }
  const run = () => { if (!raf && mode !== 'off') { last = performance.now(); raf = requestAnimationFrame(frame); } };
  new IntersectionObserver(e => { seen = e[e.length - 1].isIntersecting; run(); }).observe(box);

  function touch(on, target) {
    if (on === touching || (on && mode !== 'home')) return;
    touching = on;
    if (on && target) { pad = target; low = temp; tell(T.busy); return; }
    if (!on && pad) { const p = pad; pad = null; const dip = Math.round(set - low); if (ready && dip > 3) joints++; judge(p); return; }
    solder.classList.toggle('down', on);
    if (on) { low = temp; tell(T.busy); return; }
    const dip = Math.round(set - low);
    if (ready && dip > 3) joints++;
    tell(dip > 3 && joints ? T.dip(dip, joints) : ready ? T.ready : T.hot);
  }
  power.onclick = () => {
    const on = mode === 'off';
    touch(false);
    picture.hidden = on; canvas.hidden = !on; board.hidden = !on;
    if (on) reset(); else fresh.hidden = true;
    power.textContent = on ? T.off : T.on;
    power.classList.toggle('main', !on);
    nap.textContent = T.sleep;
    if (on) {
      mode = 'boot'; temp = 25; tick = 0; watt = 0; joints = 0; ready = false; hist = Array(S.N).fill(0);
      script = S.boot(); script.next(); tell(''); draw(); run();
      dispatchEvent(new CustomEvent('seen', { detail: 'play' }));
    } else {
      mode = 'off'; tell('');
      extra.forEach(b => b.hidden = true);
    }
  };
  const turn = d => () => { set = Math.max(100, Math.min(450, set + d)); ready = false; if (!touching) tell(T.hot); };
  less.onclick = turn(-10); more.onclick = turn(10);
  nap.onclick = () => {
    touch(false);
    const sleeping = mode === 'sleep';
    mode = sleeping ? 'home' : 'sleep';
    left = 1800; ready = false;
    if (sleeping) hist = Array(S.N).fill(0);
    nap.textContent = sleeping ? T.sleep : T.wake;
    solder.disabled = less.disabled = more.disabled = !sleeping;
    board.classList.toggle('idle', !sleeping);
    tell(sleeping ? T.hot : T.asleep);
  };
  /* Тримати можна пальцем, мишкою або пробілом; target вирішує, куди йде тепло */
  function hold(b, target) {
    b.onpointerdown = e => { if (!e.button) { b.setPointerCapture(e.pointerId); touch(true, target); } };
    b.onpointerup = b.onpointercancel = b.onlostpointercapture = b.onblur = () => touch(false);
    b.oncontextmenu = e => e.preventDefault();
    b.onkeydown = e => { if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); touch(true, target); } };
    b.onkeyup = e => { if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); touch(false); } };
    b.onclick = e => { if (e.detail === 0 && !touching) { touch(true, target); setTimeout(touch, 1200, false); } };   /* програми екранного доступу */
  }
  hold(solder);
  pads.forEach(p => hold(p.b, p));
})();
