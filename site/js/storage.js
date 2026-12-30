/* Розподілене сховище, яке можна зламати. Правила ті самі, що в CTS-KPI: кільце з SHA-256 і 100 віртуальних вузлів
 * на частину, запис лише через головний вузол, W = 2, R = 2 з трьох копій, журнал для наздоганяння. */
import { uk, el, button, seen, status, say, still } from './kit.js';

const T = uk ? {
  key: 'Ключ', write: 'Записати', read: 'Прочитати', grow: 'Додати частину', shrink: 'Прибрати частину', heal: 'Полагодити все', coord: 'Координатор', where: 'вирішує, де живе кожен ключ', shard: n => `Частина ${n}`, lead: 'Головний', copy: 'Копія', down: 'Не працює', keys: n => `${n} ${n % 10 === 1 && n % 100 !== 11 ? 'ключ' : n % 10 > 1 && n % 10 < 5 && (n % 100 < 10 || n % 100 > 20) ? 'ключі' : 'ключів'}`,
  start: 'Натисни на будь-який вузол, щоб він упав, і спробуй записати чи прочитати.', stop: (n, s) => `${n} у частині ${s} не працює.`, back: (n, s, k) => `${n} у частині ${s} знову працює` + (k ? ` і наздоганяє журнал, пропущено записів: ${k}.` : '.'),
  wrote: (k, s, n, v) => `«${k}» живе в частині ${s}. Версію ${v} мають ${n} з 3 копій, запис зараховано.`, noLead: s => `Головний вузол частини ${s} не працює: запис чекає на нього, а читати можна далі.`, fewW: s => `У частині ${s} лишилася одна копія, а для запису треба дві. Записати не можна.`,
  got: (k, s, v) => `«${k}» прочитано з частини ${s}: спитали дві копії й узяли найновішу, версію ${v}.`, miss: (k, s) => `Частина ${s} не знає ключа «${k}». Спершу запиши його.`, fewR: s => `У частині ${s} замало живих копій: для читання треба дві.`,
  moved: (a, all, b) => `Переїхало ${a} з ${all} ключів, це ${Math.round(a / all * 100)}%. Зі звичайним поділом за залишком було б ${Math.round(b / all * 100)}%.`, gone: 'Знову дві частини, ключі повернулися.', name: (s, n, st) => `Частина ${s}, ${n}: ${st}`, works: 'працює',
} : {
  key: 'Key', write: 'Write', read: 'Read', grow: 'Add a shard', shrink: 'Remove the shard', heal: 'Fix everything', coord: 'Coordinator', where: 'decides where each key lives', shard: n => `Shard ${n}`, lead: 'Leader', copy: 'Copy', down: 'Down', keys: n => `${n} key${n === 1 ? '' : 's'}`,
  start: 'Press any node to take it down, then try to write or read.', stop: (n, s) => `${n} in shard ${s} is down.`, back: (n, s, k) => `${n} in shard ${s} works again` + (k ? ` and catches up from the log, missed writes: ${k}.` : '.'),
  wrote: (k, s, n, v) => `“${k}” lives in shard ${s}. ${n} of 3 copies have version ${v}, so the write counts.`, noLead: s => `The leader of shard ${s} is down: writes wait for it, reads still work.`, fewW: s => `Shard ${s} has one copy left and a write needs two. It is refused.`,
  got: (k, s, v) => `“${k}” was read from shard ${s}: two copies were asked and the newest one won, version ${v}.`, miss: (k, s) => `Shard ${s} does not know the key “${k}”. Write it first.`, fewR: s => `Shard ${s} has too few copies alive: a read needs two.`,
  moved: (a, all, b) => `${a} of ${all} keys moved, that is ${Math.round(a / all * 100)}%. With a plain remainder it would be ${Math.round(b / all * 100)}%.`, gone: 'Two shards again, the keys went back.', name: (s, n, st) => `Shard ${s}, ${n}: ${st}`, works: 'works',
};

const box = document.getElementById('storage-live');
const enc = new TextEncoder();
const hash = async s => [...new Uint8Array(await crypto.subtle.digest('SHA-256', enc.encode(s)))].slice(0, 8).map(b => b.toString(16).padStart(2, '0')).join('');
let ring = [], shards = [], cursor = 0;
const place = (h, r = ring) => { let a = 0, b = r.length; while (a < b) { const m = a + b >> 1; r[m][0] <= h ? a = m + 1 : b = m; } return r[a === r.length ? 0 : a][1]; };
const vnodes = async n => Promise.all(Array.from({ length: 100 }, async (_, i) => [await hash(`shard-${n}#vnode-${i}`), n]));
const sort = r => r.sort((a, b) => a[0] < b[0] ? -1 : 1);
const hashes = new Map();
const hashOf = async k => { if (!hashes.has(k)) hashes.set(k, await hash(k)); return hashes.get(k); };

const input = el('input', { type: 'text', value: 'user-42', maxLength: 40, autocomplete: 'off', spellcheck: false });
const grid = el('div', { className: 'shards' }), info = status(), coord = el('div', { className: 'coord' }, el('b', { textContent: T.coord }), T.where);
const grow = button(T.grow, resize), heal = button(T.heal, () => { shards.forEach(s => s.nodes.forEach(n => { if (!n.up) toggle(s, n); })); say(info, T.start); }, { hidden: true });

function shard(id) {
  const s = { id, log: [], nodes: [] };
  s.nodes = [T.lead, T.copy + ' 1', T.copy + ' 2'].map((name, i) => {
    const n = { name, up: true, seen: 0, data: new Map(), b: button('', () => { toggle(s, n); seen('cluster'); }, { className: i ? 'node' : 'node lead' }) };
    return n;
  });
  s.box = el('div', { className: 'shard' }, el('b', { textContent: T.shard(id) }), ...s.nodes.map(n => n.b));
  return s;
}
/* Копія застосовує з журналу все, чого ще не бачила */
function follow(s, n) { const from = n.seen; for (; n.seen < s.log.length; n.seen++) { const [k, v] = s.log[n.seen]; v === null ? n.data.delete(k) : n.data.set(k, v); } return n.seen - from; }
function put(s, k, v) { s.log.push([k, v]); s.nodes.forEach(n => n.up && follow(s, n)); }
function paint() {
  for (const s of shards) for (const n of s.nodes) {
    n.b.classList.toggle('down', !n.up);
    n.b.replaceChildren(el('strong', { textContent: n.name }), el('span', { textContent: n.up ? T.keys(n.data.size) : T.down }));
    n.b.setAttribute('aria-pressed', !n.up);
    n.b.setAttribute('aria-label', T.name(s.id, n.name, n.up ? T.works : T.down));
  }
  heal.hidden = shards.every(s => s.nodes.every(n => n.up));
}
function toggle(s, n) {
  n.up = !n.up;
  const missed = n.up ? follow(s, n) : 0;
  say(info, n.up ? T.back(n.name, s.id, missed) : T.stop(n.name, s.id));
  paint();
}
/* Запит біжить від координатора до вузлів */
function pulse(nodes, bad) {
  const mark = (e, c, wait) => { e.classList.remove(c); setTimeout(() => { e.classList.add(c); setTimeout(() => e.classList.remove(c), 700); }, wait); };
  if (still) return;
  mark(coord, 'hit', 0);
  nodes.forEach((n, i) => mark(n.b, bad ? 'refused' : 'hit', 180 + i * 140));
}
async function target() { const k = input.value.trim() || input.defaultValue || 'user-42'; input.value = k; const h = await hashOf(k); return [k, shards.find(s => s.id === place(h))]; }
async function write() {
  seen('cluster');
  const [k, s] = await target(), alive = s.nodes.filter(n => n.up);
  if (!s.nodes[0].up) { pulse([s.nodes[0]], true); return say(info, T.noLead(s.id)); }
  if (alive.length < 2) { pulse(alive, true); return say(info, T.fewW(s.id)); }
  const v = (s.nodes[0].data.get(k) || 0) + 1;
  put(s, k, v); paint(); pulse(alive);
  say(info, T.wrote(k, s.id, alive.length, v));
}
async function read() {
  seen('cluster');
  const [k, s] = await target(), alive = s.nodes.filter(n => n.up);
  if (alive.length < 2) { pulse(alive, true); return say(info, T.fewR(s.id)); }
  const two = [0, 1].map(i => alive[(cursor + i) % alive.length]);
  cursor++;
  pulse(two);
  const v = Math.max(...two.map(n => n.data.get(k) || 0));
  say(info, v ? T.got(k, s.id, v) : T.miss(k, s.id));
}
async function resize() {
  seen('cluster');
  shards.forEach(s => s.nodes.forEach(n => { n.up = true; follow(s, n); }));            /* для переїзду потрібні всі вузли */
  const all = new Map(shards.flatMap(s => [...s.nodes[0].data].map(([k, v]) => [k, [v, s]])));
  if (shards.length === 2) {
    const third = shard(3);
    ring = sort([...ring, ...await vnodes(3)]); shards.push(third); grid.append(third.box);
    let moved = 0, plain = 0;
    for (const [k, [v, from]] of all) {
      const h = hashes.get(k), to = shards.find(s => s.id === place(h)), n = BigInt('0x' + h);
      if (n % 2n !== n % 3n) plain++;
      if (to !== from) { moved++; put(to, k, v); put(from, k, null); }
    }
    say(info, T.moved(moved, all.size, plain));
  } else {
    ring = ring.filter(p => p[1] !== 3);
    const gone = shards.pop(); gone.box.remove();
    for (const [k, [v, from]] of all) if (from === gone) put(shards.find(s => s.id === place(hashes.get(k))), k, v);
    say(info, T.gone);
  }
  grow.textContent = shards.length === 2 ? T.grow : T.shrink;
  paint();
}

(async () => {
  ring = sort((await Promise.all([1, 2].map(vnodes))).flat());
  shards = [shard(1), shard(2)];
  for (let i = 1; i <= 200; i++) { const k = `user-${i}`; put(shards[place(await hashOf(k)) - 1], k, 1); }
  grid.append(...shards.map(s => s.box));
  paint(); say(info, T.start);
  input.onkeydown = e => { if (e.key === 'Enter') write(); };
  box.replaceChildren(
    el('div', { className: 'keys' }, el('label', { className: 'field-in' }, T.key, input), button(T.write, write, { className: 'main' }), button(T.read, read), grow, heal),
    info, el('div', { className: 'nodes' }, coord, grid));
})();
