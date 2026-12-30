/* Лампа, яку можна поклацати. Розташування, кольори й шрифт ті самі, що в прошивці (include/ui/ScreenRenderer.h). */
import { uk, still, clamp, mix, ease, el, button, seen, alive, sharp } from './kit.js';

const T = uk ? {
  tabs: { clock: 'Годинник', song: 'Музика', message: 'Повідомлення', timer: 'Таймер' }, screen: 'Екран', prev: 'Ліва кнопка лампи', next: 'Права кнопка лампи', light: 'Світло', lights: ['Як екран', 'Тепле', 'Корал', 'Ліс', 'Море', 'Бузок'],
  days: ['неділя', 'понеділок', 'вівторок', 'середа', 'четвер', "п'ятниця", 'субота'],
  months: ['січня', 'лютого', 'березня', 'квітня', 'травня', 'червня', 'липня', 'серпня', 'вересня', 'жовтня', 'листопада', 'грудня'],
  date: (w, d, m) => `${w}, ${d} ${m}`, home: 'вдома', humidity: 'вологість', mm: 'мм ↑', sky: { clear: 'ясно', rain: 'дощ', snow: 'сніг', cloud: 'хмарно' }, comma: ',',
  hands: 'Зі стрілками', digits: 'З цифрами', cover: 'Обкладинка', vinyl: 'Платівка', quick: 'На 10 секунд', write: 'Напиши щось на лампу',
  from: 'Максим', you: 'Ти', hello: 'Привіт! Як минув день? Я вже їду додому, купити щось смачне до чаю?', touch: 'Торкнись кришки',
  timer: 'Таймер', pause: 'Пауза', start: 'Старт', go: 'Далі', min: 'хв', done: 'Готово!', passed: s => s < 60 ? `${s} с минуло` : `${s / 60} хв минуло`, close: 'Торкнись, щоб закрити', exit: 'Утримуй ліву: вихід',
  songs: [['Обійми', 'Океан Ельзи'], ['Плакала', 'KAZKA'], ['Відпусти', 'Один в каное']],
  note: { clock: 'Час справжній, погода для прикладу. Торкнися екрана.', song: 'Торкнися екрана, щоб поставити на паузу.', message: 'Текст бачиш лише ти, на справжню лампу він не йде.', timer: 'Торкнися екрана, щоб запустити.' },
} : {
  tabs: { clock: 'Clock', song: 'Music', message: 'Message', timer: 'Timer' }, screen: 'Screen', prev: 'Left lamp button', next: 'Right lamp button', light: 'Light', lights: ['Match the screen', 'Warm', 'Coral', 'Forest', 'Sea', 'Lilac'],
  days: ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'],
  months: ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'],
  date: (w, d, m) => `${w}, ${d} ${m}`, home: 'indoors', humidity: 'humidity', mm: 'mm ↑', sky: { clear: 'clear', rain: 'rain', snow: 'snow', cloud: 'cloudy' }, comma: '.',
  hands: 'With hands', digits: 'With digits', cover: 'Cover', vinyl: 'Record', quick: 'For 10 seconds', write: 'Write something on the lamp',
  from: 'Max', you: 'You', hello: 'Hi! How was your day? I am on my way home, shall I get something nice for tea?', touch: 'Touch the lid',
  timer: 'Timer', pause: 'Pause', start: 'Start', go: 'Resume', min: 'min', done: 'Done!', passed: s => s < 60 ? `${s} s passed` : `${s / 60} min passed`, close: 'Touch to close', exit: 'Hold left to exit',
  songs: [['Obiymy', 'Okean Elzy'], ['Plakala', 'KAZKA'], ['Vidpusty', 'Odyn v Kanoe']],
  note: { clock: 'The time is real, the weather is an example. Touch the screen.', song: 'Touch the screen to pause.', message: 'Only you see this text, it does not go to the real lamp.', timer: 'Touch the screen to start.' },
};

const C = { text: '#faf4ea', soft: '#b0a598', warm: '#ec8868', cool: '#92cadc', good: '#86c898', amber: '#fab854', line: '#423b35', tick: '#524a42', major: '#9e9284', surface: '#221e1b' };
const TAU = Math.PI * 2, VX = 119.5, VY = 82;
const rgb = (c, a = 1) => `rgb(${c.map(Math.round).join(' ')} / ${a})`;
const vivid = (c, peak, lift) => { const k = Math.max(1, peak / Math.max(1, ...c)); return c.map(v => { v = Math.min(255, v * k); return v + (255 - v) * lift; }); };

/* Ті самі вигадані обкладинки, що й у прикладах прошивки */
const COVERS = [
  { len: 227, bpm: 118, c: [[224, 146, 99], [122, 31, 88], [184, 108, 102]], draw(g) {
    const s = g.createLinearGradient(0, 0, 0, 480); s.addColorStop(0, '#fab060'); s.addColorStop(1, '#782860'); g.fillStyle = s; g.fillRect(0, 0, 480, 480);
    g.fillStyle = '#ffe8aa'; g.beginPath(); g.arc(240, 200, 90, 0, TAU); g.fill();
    for (let i = 0; i < 9; i++) { g.fillStyle = `rgb(${70 + i * 4} 28 78)`; g.fillRect(0, 300 + i * 20, 480, 5 + i * 2); }
    g.fillStyle = '#40163c'; g.beginPath(); g.moveTo(0, 330); g.lineTo(120, 230); g.lineTo(210, 330); g.fill();
    g.fillStyle = '#341236'; g.beginPath(); g.moveTo(270, 330); g.lineTo(400, 200); g.lineTo(480, 285); g.lineTo(480, 330); g.fill();
  } },
  { len: 214, bpm: 124, c: [[208, 66, 45], [30, 65, 122], [170, 64, 82]], draw(g) {
    g.fillStyle = '#f0ece2'; g.fillRect(0, 0, 480, 480); g.fillStyle = '#d63c2c'; g.fillRect(90, 90, 210, 210);
    g.fillStyle = '#1c3e78'; g.beginPath(); g.arc(300, 300, 90, 0, TAU); g.fill(); g.fillStyle = '#282624'; g.fillRect(60, 427, 360, 6);
  } },
  { len: 251, bpm: 84, c: [[84, 100, 190], [99, 77, 163], [58, 81, 132]], draw(g) {
    const s = g.createLinearGradient(0, 0, 0, 480); s.addColorStop(0, '#0a0e22'); s.addColorStop(1, '#1c2650'); g.fillStyle = s; g.fillRect(0, 0, 480, 480);
    const h = g.createRadialGradient(320, 130, 20, 320, 130, 150); h.addColorStop(0, 'rgb(120 140 200 / 0.6)'); h.addColorStop(1, 'rgb(120 140 200 / 0)'); g.fillStyle = h; g.fillRect(0, 0, 480, 480);
    g.fillStyle = '#e2e6f6'; g.beginPath(); g.arc(320, 130, 40, 0, TAU); g.fill();
    for (let i = 0; i < 70; i++) { g.globalAlpha = 0.35 + (i % 5) * 0.15; g.fillRect((i * 137) % 480, (i * 89) % 330, 2.4, 2.4); }
    g.globalAlpha = 1; g.fillStyle = '#070a18'; g.beginPath(); g.moveTo(0, 480); g.lineTo(0, 400); g.quadraticCurveTo(150, 340, 280, 400); g.quadraticCurveTo(380, 440, 480, 390); g.lineTo(480, 480); g.fill();
  } },
].map(s => { const pic = el('canvas', { width: 480, height: 480 }); s.draw(pic.getContext('2d')); return { ...s, pic }; });

const month = new Date().getMonth();
const WEATHER = month < 2 || month === 11 ? ['−3°', 'snow'] : month < 5 ? ['12°', 'cloud'] : month < 8 ? ['24°', 'clear'] : ['9°', 'rain'];

/* ---- Що зараз на лампі ---- */
let screen = 'clock', since = 0, analog = false, msg = { from: T.from, text: T.hello, at: '21:47', page: 0 };
const song = { i: 0, pos: 94, playing: true, spin: 0, arm: 1, open: 0, intro: 0, stay: false };
const timer = { min: 5, total: 0, left: 0, mark: 0, run: false, done: false };

/* ---- Сторінка ---- */
const root = document.getElementById('lamp'), hero = root.closest('.hero');
const canvas = el('canvas'), lid = el('button', { type: 'button', className: 'lamp' }, canvas);
const left = button('', () => side(-1), { className: 'side', ariaLabel: T.prev }), right = button('', () => side(1), { className: 'side', ariaLabel: T.next });
const tabs = el('div', { className: 'picks', role: 'group', ariaLabel: T.screen });
const tab = Object.fromEntries(Object.entries(T.tabs).map(([id, name]) => { const b = button(name, () => go(id)); tabs.append(b); return [id, b]; }));
const extra = button('', () => more(), { className: 'extra' });
const input = el('input', { type: 'text', maxLength: 120, placeholder: T.write, ariaLabel: T.write, autocomplete: 'off', enterKeyHint: 'done' });
const lights = el('div', { className: 'lights', role: 'group', ariaLabel: T.light });
const GLOWS = [null, '#c98a3c', '#d2523c', '#3f8f56', '#2f7fae', '#8a56c4'];
const swatches = GLOWS.map((c, i) => { const b = button('', () => light(i), { ariaLabel: T.lights[i], title: T.lights[i] }); b.style.setProperty('--c', c || 'conic-gradient(#d2523c, #c98a3c, #3f8f56, #2f7fae, #8a56c4, #d2523c)'); lights.append(b); return b; });
const note = el('p');
root.replaceChildren(el('div', { className: 'body' }, left, lid, right), tabs, el('div', { className: 'extras' }, extra, input, lights), note);

let lit = 0;
const GLOW = { clock: '#b4692e', message: '#9c5038', timer: '#c4553f' };
function refresh() {
  for (const id in tab) tab[id].setAttribute('aria-pressed', id === screen);
  swatches.forEach((b, i) => b.setAttribute('aria-pressed', i === lit));
  const s = COVERS[song.i];
  hero.style.setProperty('--glow', GLOWS[lit] || GLOW[screen] || rgb(vivid(s.c[0], 170, 0)));
  hero.classList.toggle('beat', screen === 'song' && song.playing);
  hero.style.setProperty('--beat', 60 / s.bpm + 's');
  input.hidden = screen !== 'message';
  extra.hidden = !input.hidden;
  extra.textContent = screen === 'clock' ? (analog ? T.digits : T.hands) : screen === 'song' ? (song.stay ? T.vinyl : T.cover) : T.quick;
  note.textContent = T.note[screen];
  const [title, artist] = T.songs[song.i];
  lid.setAttribute('aria-label', { clock: `${T.tabs.clock}, ${clockText()}`, song: `${title}, ${artist}`, message: `${msg.from}: ${msg.text}`, timer: timer.done ? T.done : `${T.timer}: ${timer.run ? T.pause : T.start}` }[screen]);
  wake();
}
const now = () => performance.now();
function go(id) { if (id !== screen) { screen = id; since = now(); if (id === 'song') intro(); seen('lamp'); } refresh(); }
function intro() { song.intro = still ? 0 : now(); if (!still) song.open = 1; }
function side(d) {
  if (screen === 'song') { song.i = (song.i + d + COVERS.length) % COVERS.length; song.pos = 0; song.playing = true; song.arm = 0; intro(); }
  else if (screen === 'timer' && !timer.done) {
    if (timer.total) { timer.left = clamp(timer.left + d * 60, 1, 10800); timer.total = Math.max(timer.total, timer.left); }
    else timer.min = clamp(timer.min + d * 5, 5, 180);
  } else { const k = Object.keys(tab); return go(k[(k.indexOf(screen) + d + 4) % 4]); }
  seen('lamp'); refresh();
}
function touch() {
  if (screen === 'clock') analog = !analog;
  if (screen === 'song') song.playing = !song.playing;
  if (screen === 'message') return go('clock');
  if (screen === 'timer') {
    if (timer.done) { timer.done = false; timer.total = 0; }
    else if (!timer.total) { timer.total = timer.left = timer.min * 60; timer.run = true; timer.mark = now(); }
    else { timer.run = !timer.run; timer.mark = now(); }
  }
  seen('lamp'); refresh();
}
function more() {
  if (screen === 'clock') return touch();
  if (screen === 'song') { song.stay = !song.stay; song.intro = 0; }
  if (screen === 'timer') Object.assign(timer, { total: 10, left: 10, run: true, done: false, mark: now() });
  refresh();
}
function light(i) { lit = i; seen('lamp'); refresh(); }
input.oninput = () => { msg = input.value.trim() ? { from: T.you, text: input.value.trim(), at: clockText(), since: now() } : { from: T.from, text: T.hello, at: '21:47' }; seen('lamp'); refresh(); };
input.onkeydown = e => { if (e.key === 'Enter') input.blur(); };

let down = null;
lid.onpointerdown = e => { down = e.clientX; };
lid.onclick = e => {
  const dx = down === null || !e.detail ? 0 : e.clientX - down;
  down = null;
  if (Math.abs(dx) < 30) return touch();
  const k = Object.keys(tab); go(k[(k.indexOf(screen) + (dx < 0 ? 1 : 3)) % 4]);
};
lid.onkeydown = e => { const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (d) { e.preventDefault(); side(d); } };

/* ---- Малювання у клітинках екрана лампи, 240 на 240 ---- */
const g = canvas.getContext('2d');
let scale = 1;
function text(s, size, x, y, color, { w = 500, align = 'center', max = 0 } = {}) {
  g.font = `${w} ${size}px Onest, sans-serif`; g.textAlign = align; g.fillStyle = color;
  if (max) { const m = g.measureText(s).width; if (m > max) g.font = `${w} ${size * max / m}px Onest, sans-serif`; }
  g.fillText(s, x, y + size * 0.35);
}
const width = (s, size, w = 500) => { g.font = `${w} ${size}px Onest, sans-serif`; return g.measureText(s).width; };
const disc = (x, y, r, c) => { g.fillStyle = c; g.beginPath(); g.arc(x, y, Math.max(0, r), 0, TAU); g.fill(); };
const line = (x0, y0, x1, y1, w, c) => { g.strokeStyle = c; g.lineWidth = w; g.lineCap = 'round'; g.beginPath(); g.moveTo(x0, y0); g.lineTo(x1, y1); g.stroke(); };
const ring = (x, y, r, w, c, part = 1) => { g.strokeStyle = c; g.lineWidth = w; g.lineCap = part < 1 ? 'round' : 'butt'; g.beginPath(); g.arc(x, y, r, -TAU / 4, -TAU / 4 + TAU * part); g.stroke(); };
const pill = (x, y, w, h, c) => { g.fillStyle = c; g.beginPath(); g.roundRect(x, y, w, h, h / 2); g.fill(); };
function aura(a, b) { const s = g.createRadialGradient(120, 120, 0, 120, 120, 118); s.addColorStop(0, rgb(a)); s.addColorStop(1, rgb(b)); g.fillStyle = s; g.fillRect(0, 0, 240, 240); }
const clockText = () => { const d = new Date(); return String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0'); };

function bezel(sec) {
  for (let i = 0; i < 60; i++) {
    const a = i * TAU / 60, s = Math.sin(a), c = -Math.cos(a), big = i % 5 === 0, back = sec < 0 ? 99 : (sec - i + 60) % 60;
    line(120 + s * (big ? 108 : 111), 120 + c * (big ? 108 : 111), 120 + s * 115, 120 + c * 115, big ? 1.8 : 1.2, big ? C.major : C.tick);
    if (back < 12) { g.globalAlpha = (12 - back) / 12; line(120 + s * (big ? 108 : 111), 120 + c * (big ? 108 : 111), 120 + s * 115, 120 + c * 115, big ? 1.8 : 1.4, C.amber); g.globalAlpha = 1; }
  }
}
function sky(kind, x, y) {
  if (kind === 'clear') { disc(x, y, 4.2, C.amber); for (let i = 0; i < 8; i++) { const a = i * TAU / 8, c = Math.cos(a), s = Math.sin(a); line(x + c * 6.6, y + s * 6.6, x + c * 8.6, y + s * 8.6, 1.5, C.amber); } return; }
  const cy = kind === 'cloud' ? y + 2 : y - 1.5;
  disc(x - 4.5, cy, 3.6, C.text); disc(x + 0.5, cy - 2.6, 5, C.text); disc(x + 5.5, cy + 0.2, 3.4, C.text); pill(x - 7.5, cy, 16, 4, C.text);
  for (let i = -1; i < 2; i++) kind === 'rain' ? line(x + i * 4.5 + 1, cy + 6, x + i * 4.5 - 0.5, cy + 9.5, 1.6, C.cool) : kind === 'snow' && disc(x + i * 4.5, cy + 7.5 + (i ? 0 : 1.5), 1.3, C.cool);
}
function drawClock() {
  const d = new Date(), sec = d.getSeconds(), part = d.getMilliseconds() / 1000;
  if (analog) {
    aura([46, 36, 29], [6, 5, 4]); bezel(-1);
    const s = sec + (still ? 0 : part), m = d.getMinutes() + s / 60, h = d.getHours() % 12 + m / 60;
    const hand = (turn, tail, len, w, c) => { const a = turn * TAU, x = Math.sin(a), y = -Math.cos(a); line(121.5 - x * tail, 123 - y * tail, 121.5 + x * len, 123 + y * len, w, 'rgb(0 0 0 / 0.35)'); line(120 - x * tail, 120 - y * tail, 120 + x * len, 120 + y * len, w, c); };
    hand(h / 12, 0, 54, 7.5, C.text); hand(m / 60, 0, 86, 5.5, C.text); hand(s / 60, 20, 96, 2, C.warm); disc(120, 120, 6.5, C.warm); disc(120, 120, 2, '#000');
    return !still;
  }
  aura([38, 32, 27], [5, 4, 4]);
  text(T.date(T.days[d.getDay()], d.getDate(), T.months[d.getMonth()]), 14, 120, 46, C.amber);
  text(clockText(), 68, 120, 90, C.text);
  const m = [['22' + T.comma + '4°', T.home, C.text], ['47%', T.humidity, C.cool], ['751', T.mm, C.good]].map(v => [...v, Math.max(width(v[0], 25, 600), width(v[1], 14))]);
  let x = 120 - (m.reduce((a, v) => a + v[3], 0) + 28) / 2;
  for (const [v, l, c, w] of m) { text(v, 25, x + w / 2, 141, c, { w: 600 }); text(l, 14, x + w / 2, 162, C.soft); x += w + 14; }
  const out = `${WEATHER[0]}, ${T.sky[WEATHER[1]]}`;
  sky(WEATHER[1], 114 - width(out, 17) / 2, 194); text(out, 17, 131, 193, C.text);
  /* секундна мітка перестрибує м'яко, а не ривком */
  const at = still ? sec : sec + ease(clamp((part - 0.72) / 0.28, 0, 1)), a = at * TAU / 60;
  bezel(sec); disc(120 + Math.sin(a) * 112.5, 120 - Math.cos(a) * 112.5, 3.4, C.amber);
  return true;
}

function armAngle(on, frac) {
  const X = VX - 197, Y = VY - 45, d2 = X * X + Y * Y, r = 65 - frac * 11;
  return mix(1.47, Math.atan2(Y, X) - Math.acos(clamp((d2 + 77 * 77 - r * r) / (2 * Math.sqrt(d2) * 77), -1, 1)), on);
}
function drawSong(t, dt) {
  const s = COVERS[song.i], [title, artist] = T.songs[song.i];
  if (song.playing) { song.pos += dt / 1000; if (song.pos >= s.len) { song.i = (song.i + 1) % COVERS.length; song.pos = 0; intro(); refresh(); } }
  const goal = song.stay || (song.intro && t - song.intro < 1700) ? 1 : 0;
  song.open = still ? goal : clamp(song.open + Math.sign(goal - song.open) * dt / 620, 0, 1);
  const open = ease(song.open), playing = song.playing && song.open === 0;
  song.arm = clamp(song.arm + (playing ? dt / 420 : -dt / 360), 0, 1);
  if (song.playing && !still && song.open < 1) song.spin = (song.spin + 108 * dt / 1000) % 360;
  if (song.open === 1) song.spin = 0;
  const [c0, c1, c2] = s.c, accent = vivid(c0, 205, 0.12), accent2 = vivid(c1, 215, 0.2), pastel = rgb(vivid(c0, 190, 0.48)), frac = song.pos / s.len;

  if (open < 1) {
    let f = g.createLinearGradient(0, 0, 240, 0); f.addColorStop(0, rgb(c0.map(v => v * 0.72))); f.addColorStop(1, rgb(c1.map(v => v * 0.72))); g.fillStyle = f; g.fillRect(0, 0, 240, 240);
    f = g.createLinearGradient(0, 0, 0, 240); f.addColorStop(0, rgb(c2, 0)); f.addColorStop(1, rgb(c2.map(v => v * 0.6), 0.45)); g.fillStyle = f; g.fillRect(0, 0, 240, 240);
    f = g.createRadialGradient(VX, VY, 66, VX, VY, 154); f.addColorStop(0, 'rgb(0 0 0 / 0)'); f.addColorStop(1, 'rgb(0 0 0 / 0.55)'); g.fillStyle = f; g.fillRect(0, 0, 240, 240);
    f = g.createLinearGradient(0, 148, 0, 180); f.addColorStop(0, 'rgb(0 0 0 / 0)'); f.addColorStop(1, 'rgb(0 0 0 / 0.55)'); g.fillStyle = f; g.fillRect(0, 148, 240, 92);
    const tt = t / 1000, sp = s.bpm / 120;
    for (let i = 0; i < 60; i++) {
      const env = clamp((Math.abs(i / 60 - 0.5) - 0.14) / 0.1, 0, 1), rad = i * TAU / 60;
      if (!env) continue;
      const v = song.playing && !still ? clamp((Math.sin(rad * 3 + tt * 7 * sp) * 0.5 + Math.sin(rad * 7 - tt * 4.3 * sp) * 0.3 + Math.sin(rad * 11 + tt * 9.1) * 0.2 + 1) * 0.47, 0.1, 1) : 0.12;
      const x = Math.sin(rad), y = -Math.cos(rad), l = 77 + v * env * 13;
      g.globalAlpha = song.playing ? 1 : 0.45; line(VX + x * 77, VY + y * 77, VX + x * l, VY + y * l, 2.5, rgb(accent.map((a, k) => mix(a, accent2[k], v)))); g.globalAlpha = 1;
    }
    disc(VX, VY, 68, '#0e0c0b');
    for (let r = 57; r < 67; r += 2.4) ring(VX, VY, r, 0.7, 'rgb(255 240 220 / 0.09)');
    g.save(); g.beginPath(); g.arc(VX, VY, 54, 0, TAU); g.clip(); g.translate(VX, VY); g.rotate(song.spin * TAU / 360); g.drawImage(s.pic, -54, -54, 108, 108); g.restore();
    disc(VX, VY, 5.4, '#141210'); ring(VX, VY, 5, 1, 'rgb(255 255 255 / 0.18)');
    /* два відблиски стоять на місці, доки диск крутиться */
    const shine = g.createConicGradient(0.5, VX, VY); [0, 0.12, 0.24, 0.5, 0.62, 0.74, 1].forEach((p, i) => shine.addColorStop(p, `rgb(255 255 255 / ${i === 1 || i === 4 ? 0.13 : 0})`));
    g.fillStyle = shine; g.beginPath(); g.arc(VX, VY, 68, 0, TAU); g.arc(VX, VY, 6, 0, TAU, true); g.fill();
    ring(VX, VY, 72, 3, rgb(accent), Math.max(0.001, frac));
    const pa = frac * TAU; disc(VX + Math.sin(pa) * 72, VY - Math.cos(pa) * 72, 4.6, rgb(accent)); disc(VX + Math.sin(pa) * 72, VY - Math.cos(pa) * 72, 2.4, C.text);
    const a = armAngle(ease(song.arm), frac), c = Math.cos(a), q = Math.sin(a), hx = 197 + c * 64, hy = 45 + q * 64;
    line(199, 49, hx + 2, hy + 4, 3, 'rgb(0 0 0 / 0.35)'); line(197, 45, 197 - c * 15, 45 - q * 15, 8, '#26221f'); line(197, 45, hx, hy, 3, '#d6cec4');
    line(hx, hy, hx + Math.cos(a + 0.42) * 13, hy + Math.sin(a + 0.42) * 13, 6, rgb(accent)); disc(197, 45, 8.5, '#26221f'); ring(197, 45, 7.5, 1.6, '#d6cec4'); disc(197, 45, 2.4, '#d6cec4');
  }
  if (open > 0) {
    const r = mix(54, 122, open), y = mix(VY, 120, open);
    g.save(); g.beginPath(); g.arc(120, y, r, 0, TAU); g.clip(); g.translate(120, y); g.rotate(song.spin * TAU / 360 * (1 - open)); g.drawImage(s.pic, -r, -r, r * 2, r * 2); g.restore();
    const f = g.createLinearGradient(0, 120, 0, 210); f.addColorStop(0, 'rgb(0 0 0 / 0)'); f.addColorStop(1, `rgb(10 6 8 / ${0.78 * open})`); g.fillStyle = f; g.fillRect(0, 120, 240, 120);
    if (open === 1) ring(120, 120, 116.6, 3, rgb(accent), Math.max(0.001, frac));
  }
  text(title, 21, 120, 172, C.text, { w: 600, max: 196 }); text(artist, 14, 120, 193, pastel, { max: 176 });
  const mmss = v => `${v / 60 | 0}:${String(Math.floor(v % 60)).padStart(2, '0')}`;
  text(`${mmss(song.pos)} / ${mmss(s.len)}`, 14, 120, 210, C.soft);
  if (!song.playing) { const y = mix(VY, VY, open); disc(120, y, 21, 'rgb(0 0 0 / 0.7)'); g.fillStyle = C.text; g.beginPath(); g.roundRect(111, y - 9, 6, 18, 2); g.roundRect(123, y - 9, 6, 18, 2); g.fill(); }
  return song.playing || song.open !== goal || (song.arm > 0 && !playing);
}

function wrap(str, max) {
  g.font = '500 17px Onest, sans-serif';
  const out = [];
  let row = '';
  for (let word of str.split(/\s+/)) {
    while (g.measureText(word).width > max) { let n = word.length; while (n > 1 && g.measureText(word.slice(0, n)).width > max) n--; if (row) { out.push(row); row = ''; } out.push(word.slice(0, n)); word = word.slice(n); }
    if (g.measureText(row + ' ' + word).width > max && row) { out.push(row); row = word; } else row = row ? row + ' ' + word : word;
  }
  if (row) out.push(row);
  return out;
}
function drawMessage(t) {
  aura([50, 34, 27], [5, 4, 3]);
  g.globalAlpha = still ? 0.6 : 0.27 + (Math.sin(t * 0.003) + 1) * 0.36; ring(120, 120, 115, 4, C.warm); g.globalAlpha = 1;
  g.fillStyle = C.warm; g.beginPath(); g.roundRect(106, 24, 28, 20, 4); g.fill(); line(109.5, 28, 120, 36, 2, C.surface); line(120, 36, 130.5, 28, 2, C.surface);
  text(`${msg.from}, ${msg.at}`, 14, 120, 61, C.warm, { max: 170 });
  const rows = wrap(msg.text, 184), pages = Math.max(1, Math.ceil(rows.length / 4)), page = Math.floor((t - (msg.since || since)) / 4000) % pages || 0, some = rows.slice(page * 4, page * 4 + 4);
  some.forEach((r, i) => text(r, 17, 120, 123 - (some.length - 1) * 11.5 + i * 23, C.text));
  if (pages > 1) for (let i = 0; i < pages; i++) disc(120 + (i - (pages - 1) / 2) * 10, 177, i === page ? 2.8 : 1.8, i === page ? C.warm : '#786a5d');
  text(T.touch, 14, 120, 197, C.soft);
  return !still || pages > 1;
}

function drawTimer(t) {
  if (timer.run) {                                            /* за годинником, тож відлік іде й тоді, коли лампи не видно */
    timer.left -= Math.max(0, t - timer.mark) / 1000; timer.mark = t;
    if (timer.left <= 0) { timer.left = 0; timer.run = false; timer.done = true; refresh(); }
  }
  if (timer.done) {
    const p = still ? 0.5 : (Math.sin(t * 0.004) + 1) / 2;
    aura([52 + 40 * p, 34 + 22 * p, 25 + 14 * p], [6, 5, 4]); g.globalAlpha = 0.5 + 0.5 * p; ring(120, 120, 110, 7, C.warm); g.globalAlpha = 1;
    text(T.done, 21, 120, 104, C.text, { w: 600 }); text(T.passed(timer.total), 17, 120, 134, C.amber); text(T.close, 14, 120, 168, C.soft);
    return !still;
  }
  const on = timer.total > 0, paused = on && !timer.run, left = Math.ceil(on ? timer.left : timer.min * 60);
  aura([46, 30, 23], [5, 4, 3]); ring(120, 120, 110, 7, C.line);
  g.globalAlpha = paused && !still ? 0.45 + 0.4 * (Math.sin(t * 0.004) + 1) / 2 : 1; ring(120, 120, 110, 7, C.warm, on ? Math.max(0.0005, timer.left / timer.total) : 1); g.globalAlpha = 1;
  text(paused ? T.pause : T.timer, 17, 120, 56, on ? C.warm : C.soft);
  const long = left >= 6000, a = long ? left / 3600 | 0 : left / 60 | 0, b = long ? left / 60 % 60 | 0 : left % 60, colon = width(':', 68) / 2;
  text(':', 68, 120, 99, C.text); text(String(a).padStart(2, '0'), 68, 120 - colon, 99, C.text, { align: 'right' }); text(String(b).padStart(2, '0'), 68, 120 + colon, 99, C.text, { align: 'left' });
  const n = on ? 1 : 5;
  line(38, 146, 34, 150, 2, C.soft); line(34, 150, 38, 154, 2, C.soft); text(`−${n} ${T.min}`, 14, 62, 149, C.soft); text(`+${n} ${T.min}`, 14, 178, 149, C.soft); line(202, 146, 206, 150, 2, C.soft); line(206, 150, 202, 154, 2, C.soft);
  pill(88, 136, 64, 28, C.warm); text(!on ? T.start : paused ? T.go : T.pause, 14, 120, 149, '#22140e', { max: 52 }); text(T.exit, 14, 120, 188, C.soft);
  return timer.run || (paused && !still);
}

let ago = 0;
const wake = alive(lid, (t, dt) => {
  /* 60 кадрів потрібні лише руху; спокійним екранам вистачає 20 */
  ago += dt;
  const calm = (screen === 'clock' && !analog) || (screen === 'timer' && timer.run) || screen === 'message';
  if (calm && ago < 48 && t - since > 400) return true;
  dt = ago; ago = 0;
  g.setTransform(scale, 0, 0, scale, 0, 0);
  g.clearRect(0, 0, 240, 240);
  const more = { clock: drawClock, song: drawSong, message: drawMessage, timer: drawTimer }[screen](t, dt);
  const fresh = still ? 1 : clamp((t - since) / 260, 0, 1);
  if (fresh < 1) { g.fillStyle = `rgb(0 0 0 / ${1 - ease(fresh)})`; g.fillRect(0, 0, 240, 240); }
  return more || fresh < 1;
});
sharp(canvas, w => { scale = canvas.width / 240; wake(); });
refresh();
document.fonts.load('500 17px Onest').then(wake);
