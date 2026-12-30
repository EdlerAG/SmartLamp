/* QuantCore: результат демо-рахунку. Дані щогодини збирає stats/quant_export.py на торговому сервері, лише відсотки.
 * Файл не можна називати quant.js, а дані quant.json: блокувальники реклами ховають їх через однойменний скрипт Quantcast. */
import { uk, el, button, lineChart } from './kit.js';

const T = uk ? {
  all: 'За весь час', week: '7 днів', since: 'Від початку', low: 'Найглибше просідання', orders: 'Виконаних заявок', fresh: d => `Оновлено ${d}, далі щогодини.`, wait: 'Завантажую графік…', again: 'Спробувати ще раз', old: d => `Останні дані за ${d}. Нових поки немає.`, none: 'Дані зараз не завантажилися.', label: 'Результат демо-рахунку у відсотках', view: 'Період',
} : {
  all: 'All time', week: '7 days', since: 'Since the start', low: 'Deepest drop', orders: 'Orders filled', fresh: d => `Updated ${d}, then every hour.`, wait: 'Loading the chart…', again: 'Try again', old: d => `Last data from ${d}. Nothing newer yet.`, none: 'The data did not load.', label: 'Demo account result in percent', view: 'Period',
};
const lang = uk ? 'uk' : 'en-GB';
const pct = v => (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v).toFixed(1).replace('.', uk ? ',' : '.') + '%';
const date = (t, o) => new Date(t * 1000).toLocaleString(lang, o);

const box = document.getElementById('quant-live');
let days = 0, data = null;
const plot = el('div', { className: 'plot' }), facts = el('dl', { className: 'numbers' }), note = el('p', { className: 'note' });
const pick = [[0, T.all], [7, T.week]].map(([d, t]) => button(t, () => { days = d; draw(); }, { className: 'tab' }));
const retry = button(T.again, () => load(), { className: 'main' }), views = el('div', { className: 'keys', role: 'group', ariaLabel: T.view }, ...pick);
box.append(facts, views, plot, note, el('div', { className: 'keys' }, retry));
const ready = on => { facts.hidden = plot.hidden = views.hidden = !on; };

function draw() {
  pick.forEach((b, i) => b.setAttribute('aria-pressed', !!i === !!days));
  const last = data.points.at(-1)[0], pts = data.points.filter(p => !days || p[0] >= last - days * 86400);
  const v = pts.map(p => p[1]), lo = Math.floor(Math.min(0, ...v)), hi = Math.ceil(Math.max(1, ...v)), step = hi - lo > 6 ? 5 : hi - lo > 3 ? 2 : 1, ticks = [];
  for (let t = Math.ceil(lo / step) * step; t <= hi; t += step) ticks.push([t, t ? pct(t).replace(/[.,]0/, '') : '0%']);
  const o = { day: 'numeric', month: 'short' }, a = pts[0][0], b = pts.at(-1)[0];
  lineChart(plot, { points: pts, y: [lo, hi], ticks, zero: 0, label: T.label, labels: [a, (a + b) / 2, b].map(t => date(t, o)), tip: (t, y) => `${date(t, { ...o, hour: '2-digit', minute: '2-digit' })}: ${pct(y)}` });
}
async function load() {
  retry.hidden = true;
  if (!data) { ready(false); note.textContent = T.wait; }
  for (let i = 0; ; i++) {
    try {
      const r = await fetch('/result.json', { signal: AbortSignal.timeout(8000) });
      if (!r.ok) throw r.status;
      const d = await r.json();
      if (!(d.points?.length > 1)) throw 0;
      data = d;
      break;
    } catch {
      if (i < 2) { await new Promise(r => setTimeout(r, 1500 * (i + 1))); continue; }
      if (!data) { note.textContent = T.none; retry.hidden = false; }
      return;
    }
  }
  ready(true);
  facts.replaceChildren(...[[T.since, pct(data.points.at(-1)[1])], [T.low, pct(Math.min(...data.points.map(p => p[1])))], [T.orders, data.orders]].map(([t, v]) => el('div', {}, el('dt', { textContent: t }), el('dd', { textContent: v }))));
  note.textContent = (Date.now() / 1000 - data.points.at(-1)[0] > 3 * 3600 ? T.old : T.fresh)(date(data.points.at(-1)[0], { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' }));
  draw();
}
load();
setInterval(() => { if (!document.hidden) load(); }, 15 * 60000);
