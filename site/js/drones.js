/* Поле, яке можна змінити: маршрут дрона перераховується одразу. Модель спрощена, числа для прикладу. */
import { uk, el, button, seen, alive, sharp, clamp, still } from './kit.js';

const T = uk ? {
  title: 'Сплануй обліт сам', hint: 'Перетягни кут поля. Маршрут шукає напрям, у якому летіти найменше.', corner: n => `Кут поля ${n}`, width: 'Смуга', m: 'м', again: 'Полетіти ще раз',
  area: 'Поле', path: 'Маршрут', time: 'Політ', tank: 'Заправок бака', ha: 'га', km: 'км', min: 'хв', field: 'Поле з маршрутом дрона', note: 'Числа для прикладу: 6 м/с, бак на 10 л, 10 л на гектар.',
} : {
  title: 'Plan a flight yourself', hint: 'Drag a corner of the field. The route looks for the direction with the shortest flight.', corner: n => `Field corner ${n}`, width: 'Strip', m: 'm', again: 'Fly again',
  area: 'Field', path: 'Route', time: 'Flight', tank: 'Tank fills', ha: 'ha', km: 'km', min: 'min', field: 'A field with the drone route', note: 'Example numbers: 6 m/s, a 10 l tank, 10 l per hectare.',
};
const num = (v, d) => v.toFixed(d).replace('.', uk ? ',' : '.');
const METERS = 280;                                                   /* ширина всієї картинки */

const box = document.getElementById('field-live');
const canvas = el('canvas', { role: 'img', ariaLabel: T.field }), sky = el('div', { className: 'sky' }, canvas), facts = el('dl', { className: 'numbers' });
let corners = [[0.1, 0.24], [0.46, 0.1], [0.9, 0.3], [0.82, 0.88], [0.2, 0.8]], strip = 6, route, W = 1, H = 1, K = 1, at = 0;
const widths = [4, 6, 8].map(w => button(`${w} ${T.m}`, () => { strip = w; build(); seen('field'); }, { className: 'tab' }));
box.replaceChildren(el('div', { className: 'head' }, el('h3', { textContent: T.title }), el('p', { textContent: T.hint })), sky, facts,
  el('div', { className: 'keys' }, el('span', { className: 'cap', textContent: T.width }), ...widths, button(T.again, () => { at = 0; wake(); })), el('p', { className: 'note', textContent: T.note }));

const handles = corners.map((c, i) => {
  const b = el('button', { type: 'button', className: 'corner', ariaLabel: T.corner(i + 1) });
  const move = (x, y) => { corners[i] = [clamp(x, 0.03, 0.97), clamp(y, 0.05, 0.95)]; build(); };
  b.onpointerdown = e => { b.setPointerCapture(e.pointerId); b.dataset.on = 1; };
  b.onpointermove = e => { if (!b.dataset.on) return; const r = sky.getBoundingClientRect(); move((e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height); };
  b.onpointerup = b.onpointercancel = () => { if (b.dataset.on) { delete b.dataset.on; seen('field'); } };
  b.onkeydown = e => { const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key]; if (d) { e.preventDefault(); move(corners[i][0] + d[0] * 0.02, corners[i][1] + d[1] * 0.02); } };
  sky.append(b);
  return b;
});

/* Смуги під кутом a: перетини поля з паралельними лініями, з'єднані змійкою */
function lay(poly, a) {
  const c = Math.cos(a), s = Math.sin(a), p = poly.map(([x, y]) => [x * c + y * s, y * c - x * s]);
  const lo = Math.min(...p.map(q => q[1])), hi = Math.max(...p.map(q => q[1])), n = Math.max(1, Math.ceil((hi - lo) / strip)), pts = [];
  for (let i = 0; i < n; i++) {
    const y = lo + (hi - lo) * (i + 0.5) / n, cut = [];
    p.forEach(([x0, y0], k) => { const [x1, y1] = p[(k + 1) % p.length]; if (y0 <= y !== y1 <= y) cut.push(x0 + (y - y0) / (y1 - y0) * (x1 - x0)); });
    cut.sort((u, v) => u - v);
    if (i % 2) cut.reverse();
    for (let k = 0; k + 1 < cut.length; k += 2) pts.push([cut[k], y], [cut[k + 1], y]);
  }
  const back = pts.map(([x, y]) => [x * c - y * s, x * s + y * c]), legs = [];
  let len = 0;
  for (let i = 1; i < back.length; i++) { const l = Math.hypot(back[i][0] - back[i - 1][0], back[i][1] - back[i - 1][1]); legs.push({ a: back[i - 1], b: back[i], from: len, l, spray: i % 2 === 1 }); len += l; }
  return { legs, len, n };
}
function build() {
  const poly = corners.map(([x, y]) => [x * METERS, y * METERS * H / W]);
  for (let a = 0; a < 180; a += 5) { const r = lay(poly, a * Math.PI / 180); if (!a || r.len + r.n * 12 < route.len + route.n * 12) route = r; }
  const area = Math.abs(poly.reduce((s, [x, y], i) => { const [u, v] = poly[(i + 1) % poly.length]; return s + x * v - u * y; }, 0)) / 2 / 10000;
  facts.replaceChildren(...[[T.area, `${num(area, 1)} ${T.ha}`], [T.path, `${num(route.len / 1000, 1)} ${T.km}`], [T.time, `${Math.ceil((route.len / 6 + route.n * 3) / 60)} ${T.min}`], [T.tank, Math.max(1, Math.ceil(area - 0.02))]].map(([t, v]) => el('div', {}, el('dt', { textContent: t }), el('dd', { textContent: v }))));
  handles.forEach((b, i) => { b.style.left = corners[i][0] * 100 + '%'; b.style.top = corners[i][1] * 100 + '%'; });
  widths.forEach((b, i) => b.setAttribute('aria-pressed', [4, 6, 8][i] === strip));
  at = still ? 1 : 0;
  wake();
}

const g = canvas.getContext('2d');
let k = 1;
function outline() { g.beginPath(); corners.forEach(([x, y], i) => g[i ? 'lineTo' : 'moveTo'](x * W, y * H)); g.closePath(); }
function drone(x, y, dir, t) {
  g.save(); g.translate(x, y); g.fillStyle = 'rgb(0 0 0 / 0.28)'; g.beginPath(); g.ellipse(7, 12, 20, 13, 0, 0, 7); g.fill(); g.rotate(dir);
  g.strokeStyle = '#f4f7f2'; g.lineWidth = 3; g.lineCap = 'round';
  for (let i = 0; i < 6; i++) {
    const a = i * Math.PI / 3 + Math.PI / 6, X = Math.cos(a) * 18, Y = Math.sin(a) * 18;
    g.beginPath(); g.moveTo(0, 0); g.lineTo(X, Y); g.stroke();
    g.fillStyle = 'rgb(255 255 255 / 0.22)'; g.beginPath(); g.arc(X, Y, 8, 0, 7); g.fill();
    if (!still) { const q = t * 0.03 + i; g.save(); g.lineWidth = 1.4; g.beginPath(); g.moveTo(X - Math.cos(q) * 8, Y - Math.sin(q) * 8); g.lineTo(X + Math.cos(q) * 8, Y + Math.sin(q) * 8); g.stroke(); g.restore(); }
  }
  g.fillStyle = '#f4f7f2'; g.beginPath(); g.roundRect(-9, -7, 18, 14, 5); g.fill(); g.fillStyle = '#ffb938'; g.beginPath(); g.arc(6, 0, 2.6, 0, 7); g.fill(); g.restore();
}
const wake = alive(sky, (t, dt) => {
  if (!route) return false;
  at = Math.min(1, at + dt / clamp(route.len * 9, 9000, 26000));
  const s = at * route.len;
  g.setTransform(k, 0, 0, k, 0, 0); g.clearRect(0, 0, W, H);
  outline(); g.fillStyle = '#2f6b3c'; g.fill();
  g.save(); g.clip(); g.lineCap = 'butt'; g.lineWidth = strip * K;
  let pose = route.legs[0] && [...route.legs[0].a, 0, true];
  for (const l of route.legs) {
    if (s < l.from) break;
    const p = clamp((s - l.from) / l.l || 0, 0, 1), x = l.a[0] + (l.b[0] - l.a[0]) * p, y = l.a[1] + (l.b[1] - l.a[1]) * p;
    if (l.spray) { g.strokeStyle = '#7fbf5a'; const ex = (l.b[0] - l.a[0]) / l.l * strip * 2, ey = (l.b[1] - l.a[1]) / l.l * strip * 2, q = p === 1 ? 1 : 0; g.beginPath(); g.moveTo((l.a[0] - ex) * K, (l.a[1] - ey) * K); g.lineTo((x + ex * q) * K, (y + ey * q) * K); g.stroke(); }
    pose = [x, y, Math.atan2(l.b[1] - l.a[1], l.b[0] - l.a[0]), l.spray];
  }
  g.restore();
  g.strokeStyle = 'rgb(255 255 255 / 0.55)'; g.lineWidth = 1; g.setLineDash([4, 5]); g.beginPath();
  route.legs.forEach((l, i) => { if (!i) g.moveTo(l.a[0] * K, l.a[1] * K); g.lineTo(l.b[0] * K, l.b[1] * K); }); g.stroke(); g.setLineDash([]);
  outline(); g.strokeStyle = '#eef6ee'; g.lineWidth = 2; g.stroke();
  if (pose) {
    const [x, y, dir, on] = pose;
    if (on && at < 1 && !still) { g.fillStyle = 'rgb(220 240 255 / 0.75)'; for (let i = 0; i < 16; i++) { const u = (Math.sin(i * 12.9 + Math.floor(t / 40)) * 43758) % 1, v = (Math.sin(i * 78.2 + Math.floor(t / 40)) * 12543) % 1; g.beginPath(); g.arc(x * K - Math.cos(dir) * 14 * Math.abs(v) - Math.sin(dir) * u * strip * K / 2, y * K - Math.sin(dir) * 14 * Math.abs(v) + Math.cos(dir) * u * strip * K / 2, 1.3, 0, 7); g.fill(); } }
    drone(x * K, y * K, dir, t);
  }
  return at < 1;
});
sharp(canvas, (w, h, q) => { W = w; H = h; K = w / METERS; k = q; build(); });
