/* QuantCore: результат демо-рахунку. Дані щогодини збирає stats/quant_export.py на торговому сервері, лише відсотки. */
import { uk, el, button, lineChart } from './kit.js';

const T = uk ? {
  all: 'За весь час', week: '7 днів', since: 'Від початку', low: 'Найглибше просідання', orders: 'Виконаних заявок', fresh: d => `Оновлено ${d}, далі щогодини.`, none: 'Дані зараз недоступні. Спробуй пізніше.', label: 'Результат демо-рахунку у відсотках', view: 'Період',
} : {
  all: 'All time', week: '7 days', since: 'Since the start', low: 'Deepest drop', orders: 'Orders filled', fresh: d => `Updated ${d}, then every hour.`, none: 'The data is not available right now. Please try later.', label: 'Demo account result in percent', view: 'Period',
};
const lang = uk ? 'uk' : 'en-GB';
const pct = v => (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v).toFixed(1).replace('.', uk ? ',' : '.') + '%';
const date = (t, o) => new Date(t * 1000).toLocaleString(lang, o);

const box = document.getElementById('quant-live');
let days = 0, data = null;
const plot = el('div', { className: 'plot' }), facts = el('dl', { className: 'numbers' }), note = el('p', { className: 'note' });
const pick = [[0, T.all], [7, T.week]].map(([d, t]) => button(t, () => { days = d; draw(); }, { className: 'tab' }));
box.append(facts, el('div', { className: 'keys', role: 'group', ariaLabel: T.view }, ...pick), plot, note);

function draw() {
  pick.forEach((b, i) => b.setAttribute('aria-pressed', !!i === !!days));
  const last = data.points.at(-1)[0], pts = data.points.filter(p => !days || p[0] >= last - days * 86400);
  const v = pts.map(p => p[1]), lo = Math.floor(Math.min(0, ...v)), hi = Math.ceil(Math.max(1, ...v)), step = hi - lo > 6 ? 5 : hi - lo > 3 ? 2 : 1, ticks = [];
  for (let t = Math.ceil(lo / step) * step; t <= hi; t += step) ticks.push([t, t ? pct(t).replace(/[.,]0/, '') : '0%']);
  const o = { day: 'numeric', month: 'short' }, a = pts[0][0], b = pts.at(-1)[0];
  lineChart(plot, { points: pts, y: [lo, hi], ticks, zero: 0, label: T.label, labels: [a, (a + b) / 2, b].map(t => date(t, o)), tip: (t, y) => `${date(t, { ...o, hour: '2-digit', minute: '2-digit' })}: ${pct(y)}` });
}
async function load() {
  try {
    const r = await fetch('/quant.json');
    if (!r.ok) throw r.status;
    data = await r.json();
  } catch { if (!data) { note.textContent = T.none; facts.hidden = plot.hidden = true; pick.forEach(b => b.hidden = true); } return; }
  facts.replaceChildren(...[[T.since, pct(data.points.at(-1)[1])], [T.low, pct(Math.min(...data.points.map(p => p[1])))], [T.orders, data.orders]].map(([t, v]) => el('div', {}, el('dt', { textContent: t }), el('dd', { textContent: v }))));
  note.textContent = T.fresh(date(data.points.at(-1)[0], { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' }));
  draw();
}
load();
setInterval(() => { if (!document.hidden) load(); }, 15 * 60000);
