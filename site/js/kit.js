/* Спільне для всіх живих блоків: мова, елементи, анімація лише на видному місці, графік із курсором */
export const uk = document.documentElement.lang === 'uk';
export const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
export const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
export const mix = (a, b, t) => a + (b - a) * t;
export const ease = t => t * t * (3 - 2 * t);
export const seen = name => dispatchEvent(new CustomEvent('seen', { detail: name }));

export function el(tag, props = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) k in n ? n[k] = v : n.setAttribute(k, v);
  n.append(...kids);
  return n;
}
const NS = 'http://www.w3.org/2000/svg';
export function svg(tag, props = {}, ...kids) {
  const n = document.createElementNS(NS, tag);
  for (const k in props) n.setAttribute(k, props[k]);
  n.append(...kids);
  return n;
}
export const button = (text, onclick, props = {}) => el('button', { type: 'button', textContent: text, onclick, ...props });
export const status = () => el('p', { className: 'say', role: 'status' });
export const say = (node, text) => { if (node.textContent !== text) node.textContent = text; };

/* Кадри йдуть, лише поки блок видно. frame(now, dt) повертає false, коли малювати більше нічого, і чекає на wake(). */
export function alive(node, frame) {
  let id = 0, last = 0, visible = false, asleep = false;
  const tick = now => {
    id = 0;
    const dt = Math.min(100, now - last);
    last = now;
    asleep = frame(now, dt) === false;
    plan();
  };
  const plan = () => { if (!id && visible && !asleep) id = requestAnimationFrame(tick); };
  const wake = () => { if (asleep || !id) { asleep = false; if (!id) last = performance.now(); plan(); } };
  new IntersectionObserver(l => { visible = l.at(-1).isIntersecting; if (visible) wake(); else if (id) { cancelAnimationFrame(id); id = 0; } }).observe(node);
  return wake;
}

/* Полотно з чіткими лініями на будь-якому екрані. draw(ctx, w, h) у звичайних пікселях. */
export function sharp(canvas, onsize) {
  const fit = () => {
    const w = canvas.clientWidth, h = canvas.clientHeight, k = Math.min(3, devicePixelRatio || 1);
    if (!w || (canvas.width === Math.round(w * k) && canvas.height === Math.round(h * k))) return;
    canvas.width = Math.round(w * k); canvas.height = Math.round(h * k);
    onsize(w, h, k);
  };
  new ResizeObserver(fit).observe(canvas);
  fit();
}

/* Лінійний графік: points = [[x, y], …]. Наведення, палець або стрілки показують точне значення. */
export function lineChart(box, { points, y: [lo, hi], ticks, tip, labels = [], bands = [], zero = null, label, height = 240 }) {
  const W = 1000, H = 300, x0 = points[0][0], x1 = points.at(-1)[0];
  const px = x => (x - x0) / (x1 - x0) * W, py = y => (hi - y) / (hi - lo) * H;
  const d = points.map(([x, y], i) => (i ? 'L' : 'M') + px(x).toFixed(1) + ' ' + py(y).toFixed(1)).join('');
  const floor = py(zero ?? lo).toFixed(1);
  const art = svg('svg', { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: 'none', 'aria-hidden': 'true' },
    ...bands.map(([a, b]) => svg('rect', { class: 'off', x: px(a), width: Math.max(2, px(b) - px(a)), height: H })),
    svg('path', { class: 'grid', d: ticks.map(([v]) => `M0 ${py(v).toFixed(1)}H${W}`).join('') }),
    svg('path', { class: 'wash', d: `${d}L${W} ${floor}L0 ${floor}Z` }), svg('path', { class: 'line', d }));
  const dot = el('i', { className: 'dot' }), rule = el('i', { className: 'rule' }), note = el('output', { className: 'tip' });
  const area = el('div', { className: 'area', tabIndex: 0, role: 'slider', ariaLabel: label }, art, rule, dot, note);
  area.style.height = `clamp(${Math.round(height * 0.75)}px, 26vw, ${height}px)`;
  area.setAttribute('aria-valuemin', 0); area.setAttribute('aria-valuemax', points.length - 1);
  const axis = el('div', { className: 'y', ariaHidden: 'true' }, ...ticks.map(([v, t]) => { const s = el('span', { textContent: t }); s.style.top = py(v) / H * 100 + '%'; return s; }));
  const foot = el('div', { className: 'x', ariaHidden: 'true' }, ...labels.map(t => el('span', { textContent: t })));
  box.replaceChildren(axis, area, foot);
  let at = points.length - 1;
  const show = i => {
    at = clamp(i, 0, points.length - 1);
    const [x, y] = points[at], l = px(x) / W * 100;
    area.classList.add('on');
    rule.style.left = dot.style.left = l + '%';
    dot.style.top = py(y) / H * 100 + '%';
    note.textContent = tip(x, y);
    note.style.left = l + '%';
    note.style.transform = `translateX(${-l}%)`;
    area.setAttribute('aria-valuenow', at); area.setAttribute('aria-valuetext', note.textContent);
  };
  const hide = () => area.classList.remove('on');
  area.onpointermove = area.onpointerdown = e => {
    const r = area.getBoundingClientRect(), x = x0 + clamp((e.clientX - r.left) / r.width, 0, 1) * (x1 - x0);
    let a = 0, b = points.length - 1;
    while (b - a > 1) { const m = a + b >> 1; points[m][0] < x ? a = m : b = m; }
    show(x - points[a][0] < points[b][0] - x ? a : b);
  };
  area.onpointerleave = area.onblur = hide;
  area.onfocus = () => { if (area.matches(':focus-visible')) show(at); };
  area.onkeydown = e => {
    const s = { ArrowLeft: -1, ArrowRight: 1, PageDown: -10, PageUp: 10, Home: -1e9, End: 1e9 }[e.key];
    if (s) { e.preventDefault(); show(at + s); }
  };
  area.setAttribute('aria-valuenow', at); area.setAttribute('aria-valuetext', tip(...points[at]));
}
