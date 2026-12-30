/* HEMS: спрощена модель дому в браузері й справжні графіки з диплома */
import { uk, el, button, seen, status, say, lineChart } from './kit.js';

/* Заряд батареї за 72 години з soc_behavior.png і середня оцінка кожних 24 симуляцій з hems_telemetry.db (dyplom-hems-sac) */
const SOC = [26.3, 24.1, 21.6, 19.2, 42.3, 41.1, 40.2, 38.9, 37.1, 34.4, 31.6, 29.6, 28.1, 28.1, 27.7, 27.7, 27.7, 26.8, 24.4, 22.4, 21.6, 20.3, 18.6, 17.3, 37.3, 29.0, 26.5, 24.3, 22.3, 47.2, 46.1, 44.9, 42.8, 39.3, 22.1, 21.6, 21.4, 27.7, 27.8, 27.8, 26.8, 24.7, 21.5, 18.0, 17.2, 14.8, 12.7, 10.2, 36.2, 34.9, 33.3, 31.1, 29.0, 27.2, 25.2, 23.8, 22.1, 19.8, 17.5, 16.2, 15.5, 17.3, 17.9, 22.0, 23.8, 23.1, 21.2, 18.4, 16.8, 14.8, 12.4, 9.8];
const LEARN = [-39.7, -41.1, -39.1, -37.5, -35.5, -34.5, -32.6, -31.2, -29.5, -28.4, -28.8, -25.2, -24.6, -21.0, -21.0, -19.6, -18.5, -18.0, -18.0, -19.0, -17.7, -17.4, -16.5, -17.0, -16.3, -16.0, -16.1, -15.8, -17.1, -15.4, -15.6, -16.4, -15.4, -16.0, -15.6, -15.9, -15.1, -15.5, -15.7, -15.8, -16.2, -16.2, -16.4, -16.6, -16.1, -15.9, -15.8, -16.2, -16.4, -16.5, -16.3, -15.4, -15.1, -15.8, -16.4, -14.7, -15.1, -14.9, -14.5, -14.7, -14.4, -15.5, -14.6, -14.3, -14.4, -14.1, -14.2, -14.6, -13.8, -14.0, -14.3, -14.1, -14.1, -14.0, -13.9, -14.2, -14.0, -13.8, -14.0, -13.9, -14.0, -14.1];

const T = uk ? {
  title: 'Спробуй сам: вимкни світло', hint: 'Натискай на години або проведи по них. План перерахується одразу.', sun: 'Сонце', load: 'Дім споживає', soc: 'Заряд батареї', out: 'Світла немає',
  clouds: 'Хмари', random: 'Випадкові відключення', none: 'Без відключень', day: 'Одна доба, година за годиною',
  hour: (h, off, v) => `${h}:00${off ? ', світла немає' : ''}. Сонце ${v.pv} кВт, дім ${v.load} кВт, ${v.bat}, заряд ${v.soc}%.`, charge: v => `батарея бере ${v} кВт`, give: v => `батарея віддає ${v} кВт`, rest: 'батарея чекає',
  fine: (d, n) => n ? `Світло вдома є всю добу. Без батареї темно було б ${n} год.` : 'Сьогодні без відключень, тож батарея працює на дешевший рахунок.', dark: (d, n) => `Батареї не вистачить: темно ${d} год. Без неї було б ${n} год.`,
  cost: (a, b, n) => n ? `Рахунок за добу: ${a}. Без батареї ${b} і ${n} год темряви.` : `Рахунок за добу: ${a} замість ${b}.`, money: v => v < 0 ? `+${-v} ₴` : `${v} ₴`,
  model: 'Це спрощена модель: у браузері план знаходить точний перебір, і він знає години відключень наперед. У дипломі рішення приймала навчена нейромережа. Тариф, батарея на 10 кВт·год і сонце взяті звідти.',
  soc1: (h, v) => `${h}-та година: ${Math.round(v)}%${h === 25 || h === 34 ? ', світла немає' : ''}`, days: ['1 доба', '2 доба', '3 доба'], socLabel: 'Заряд батареї за годинами',
  learn: (n, v) => `Після ${n} симуляцій: ${String(v).replace('.', ',')}`, learnLabel: 'Оцінка агента під час навчання', runs: ['перша', '1000-на', '1968-ма'],
} : {
  title: 'Try it: cut the power', hint: 'Press the hours or drag across them. The plan updates at once.', sun: 'Sun', load: 'Home uses', soc: 'Battery charge', out: 'No power',
  clouds: 'Clouds', random: 'Random outages', none: 'No outages', day: 'One day, hour by hour',
  hour: (h, off, v) => `${h}:00${off ? ', no power' : ''}. Sun ${v.pv} kW, home ${v.load} kW, ${v.bat}, charge ${v.soc}%.`, charge: v => `battery takes ${v} kW`, give: v => `battery gives ${v} kW`, rest: 'battery waits',
  fine: (d, n) => n ? `The home has power all day. Without the battery it would be dark for ${n} h.` : 'No outages today, so the battery works on a smaller bill.', dark: (d, n) => `The battery is not enough: dark for ${d} h. Without it, ${n} h.`,
  cost: (a, b, n) => n ? `The bill for the day: ${a}. Without the battery ${b} and ${n} h in the dark.` : `The bill for the day: ${a} instead of ${b}.`, money: v => v < 0 ? `+${-v} UAH` : `${v} UAH`,
  model: 'This is a simplified model: in the browser an exact search finds the plan, and it knows the outage hours in advance. In the thesis a trained neural network made the decisions. The prices, the 10 kWh battery and the sun come from there.',
  soc1: (h, v) => `Hour ${h}: ${Math.round(v)}%${h === 25 || h === 34 ? ', no power' : ''}`, days: ['Day 1', 'Day 2', 'Day 3'], socLabel: 'Battery charge by hour',
  learn: (n, v) => `After ${n} simulations: ${v}`, learnLabel: 'The agent\'s score during training', runs: ['first', '1,000th', '1,968th'],
};

/* ---- Дім: числа з диплома, споживання типове ---- */
const LOAD = [0.5, 0.4, 0.4, 0.4, 0.4, 0.5, 1.1, 1.6, 1.2, 0.8, 0.7, 0.7, 0.9, 0.8, 0.7, 0.8, 1.0, 1.4, 2.0, 2.3, 2.2, 1.8, 1.2, 0.7];
const CAP = 10, POWER = 3, EFF = 0.92, SELL = 2, STEP = 0.25, N = CAP / STEP;
const buy = h => h < 7 || h >= 23 ? 2.16 : 4.32;
const sun = (h, clouds) => h > 8 && h < 18 ? 3.5 * Math.sin(Math.PI * (h - 8) / 10) * (1 - 0.8 * clouds) : 0;
const START = 5 / STEP;

/* Динамічне програмування: для кожної години й заряду найдешевше продовження доби */
function plan(off, clouds) {
  const next = Array.from({ length: 25 }, () => new Float64Array(N + 1)), move = Array.from({ length: 24 }, () => new Int8Array(N + 1));
  for (let s = 0; s <= N; s++) next[24][s] = s < START ? (START - s) * 5 : 0;             /* завтра теж буде день */
  const hour = (h, s, d) => {
    const bus = d > 0 ? d * STEP / EFF : d * STEP * EFF;
    if (Math.abs(bus) > POWER) return null;
    const need = LOAD[h] - sun(h, clouds) + bus;
    if (off[h]) return { bus, dark: need > 0.01 ? 1 : 0, cost: d > 0 && need > 0.01 ? 1e6 : 0 };
    return { bus, dark: 0, cost: need > 0 ? need * buy(h) : need * SELL };
  };
  for (let h = 23; h >= 0; h--) for (let s = 0; s <= N; s++) {
    let best = Infinity;
    for (let d = -12; d <= 11; d++) {
      const to = s + d;
      if (to < 0 || to > N) continue;
      const r = hour(h, s, d);
      if (!r) continue;
      const v = r.cost + r.dark * 1000 + Math.abs(d) * 0.012 + (to < N * 0.2 && !off[h] ? 0.4 : 0) + next[h + 1][to];
      if (v < best - 1e-9) { best = v; move[h][s] = d; }
    }
    next[h][s] = best;
  }
  let s = START, cost = 0, dark = 0;
  const rows = [];
  for (let h = 0; h < 24; h++) {
    const d = move[h][s], r = hour(h, s, d);
    s += d; cost += r.cost; dark += r.dark;
    rows.push({ pv: sun(h, clouds), bus: r.bus, soc: s * STEP / CAP, dark: r.dark });
  }
  let plain = 0, plainDark = 0;
  for (let h = 0; h < 24; h++) { const need = LOAD[h] - sun(h, clouds); if (off[h]) plainDark += need > 0.01; else plain += need > 0 ? need * buy(h) : need * SELL; }
  return { rows, cost, dark, plain, plainDark };
}

const box = document.getElementById('hems-try');
if (box) {
  const off = Array(24).fill(false), kw = v => (Math.round(v * 10) / 10).toFixed(1).replace('.', uk ? ',' : '.');
  [18, 19, 20].forEach(h => off[h] = true);
  let clouds = 0.2, result, shown = -1, paint = null;
  const hours = off.map((_, h) => { const b = button('', null, { className: 'hour' }); b.append(el('span', { className: 'up' }, el('i', { className: 'sun' }), el('i', { className: 'use' })), el('span', { className: 'low' }, el('i', { className: 'soc' }))); b.dataset.h = h; return b; });
  const strip = el('div', { className: 'strip', role: 'group', ariaLabel: T.day }, ...hours);
  const detail = el('p', { className: 'detail' }), verdict = status(), bill = el('p', { className: 'bill' });
  const range = el('input', { type: 'range', min: 0, max: 100, value: clouds * 100, oninput: () => { clouds = range.value / 100; update(); } });
  const key = (cls, t) => el('span', {}, el('i', { className: cls }), t);
  box.replaceChildren(
    el('div', { className: 'head' }, el('h3', { textContent: T.title }), el('div', { className: 'legend' }, key('k-sun', T.sun), key('k-use', T.load), key('k-soc', T.soc), key('k-off', T.out))),
    strip, el('div', { className: 'clock-axis', ariaHidden: 'true' }, ...['0:00', '6:00', '12:00', '18:00', '24:00'].map(t => el('span', { textContent: t }))),
    detail, el('div', { className: 'answer' }, verdict, bill),
    el('div', { className: 'keys' }, el('label', { className: 'range' }, T.clouds, range), button(T.random, () => { off.fill(false); for (let i = 0; i < 3; i++) { const h = Math.random() * 24 | 0; off[h] = off[(h + 1) % 24] = true; } update(); }), button(T.none, () => { off.fill(false); update(); })),
    el('p', { className: 'note', textContent: T.model }));
  function describe(h) {
    if (h < 0) { detail.textContent = T.hint; return; }
    const r = result.rows[h];
    detail.textContent = T.hour(h, off[h], { pv: kw(r.pv), load: kw(LOAD[h]), soc: Math.round(r.soc * 100), bat: r.bus > 0.05 ? T.charge(kw(r.bus)) : r.bus < -0.05 ? T.give(kw(-r.bus)) : T.rest });
  }
  function update(first) {
    result = plan(off, clouds);
    hours.forEach((b, h) => {
      const r = result.rows[h];
      b.classList.toggle('dark', !!r.dark); b.setAttribute('aria-pressed', off[h]);
      b.setAttribute('aria-label', T.hour(h, off[h], { pv: kw(r.pv), load: kw(LOAD[h]), soc: Math.round(r.soc * 100), bat: r.bus > 0.05 ? T.charge(kw(r.bus)) : r.bus < -0.05 ? T.give(kw(-r.bus)) : T.rest }));
      b.style.setProperty('--sun', r.pv / 3.6); b.style.setProperty('--use', LOAD[h] / 3.6); b.style.setProperty('--soc', r.soc);
    });
    say(verdict, result.dark ? T.dark(result.dark, result.plainDark) : T.fine(0, result.plainDark));
    bill.textContent = T.cost(T.money(Math.round(result.cost)), T.money(Math.round(result.plain)), result.plainDark);
    describe(shown);
    if (!first) seen('plan');
  }
  const over = e => document.elementFromPoint(e.clientX, e.clientY)?.closest('.hour');
  /* Мишка вимикає годину одразу. Палець спершу чекає: якщо сторінку гортають, нічого не міняємо. */
  let finger = -1;
  const set = (h, v) => { off[h] = v; shown = h; update(); };
  strip.onpointerdown = e => { const b = over(e); if (!b || e.button) return; const h = +b.dataset.h; if (e.pointerType === 'touch') { finger = h; return; } paint = !off[h]; set(h, paint); };
  strip.onpointermove = e => {
    const b = over(e);
    if (!b) return;
    const h = +b.dataset.h;
    if (finger >= 0 && h !== finger) { paint = !off[finger]; set(finger, paint); finger = -1; }
    if (paint !== null && off[h] !== paint) set(h, paint); else if (shown !== h) describe(shown = h);
  };
  strip.onpointerup = () => { if (finger >= 0) set(finger, !off[finger]); finger = -1; };
  strip.onpointercancel = () => { finger = -1; };
  addEventListener('pointerup', () => { paint = null; }); addEventListener('pointercancel', () => { paint = null; });
  strip.onpointerleave = () => describe(shown = -1);
  strip.onclick = e => { const b = e.target.closest('.hour'); if (b && !e.detail) { off[b.dataset.h] = !off[b.dataset.h]; update(); } };           /* клавіатура */
  strip.onfocusin = e => { const b = e.target.closest('.hour'); if (b?.matches(':focus-visible')) describe(shown = +b.dataset.h); };
  strip.onkeydown = e => { const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key], b = e.target.closest('.hour'); if (d && b) { e.preventDefault(); hours[(+b.dataset.h + d + 24) % 24].focus(); } };
  update(true);
}

const week = document.getElementById('hems-soc'), learn = document.getElementById('hems-learn');
if (week) lineChart(week, { points: SOC.map((v, h) => [h, v]), y: [0, 50], ticks: [[50, '50%'], [25, '25%'], [0, '0%']], bands: [[24.5, 25.5], [33.5, 34.5]], labels: T.days, tip: T.soc1, label: T.socLabel });
if (learn) lineChart(learn, { points: LEARN.map((v, i) => [(i + 1) * 24, v]), y: [-45, -10], ticks: [[-10, '−10'], [-25, '−25'], [-40, '−40']], labels: T.runs, tip: (n, v) => T.learn(n, v).replace('-', '−'), label: T.learnLabel });
