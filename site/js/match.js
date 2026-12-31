/* Перевірка вакансії. Сторінка звертається до того самого MCP-сервера, що й ШІ-помічники: код у mcp/server.py. */
import { uk, el, button, seen, status, say } from './kit.js';

const T = uk ? {
  label: 'Текст вакансії', hint: 'Python, FastAPI, Docker, PostgreSQL, досвід від 1 року…', go: 'Перевірити', busy: 'Перевіряю…', sample: 'Вставити приклад', keep: 'Текст не зберігається.',
  sum: (a, b) => `Є в проєктах: ${a} з ${b}`, lack: 'У проєктах ще не було', none: 'У тексті не знайшлося відомих технологій. Встав вимоги повністю.', empty: 'Спершу встав текст вакансії.',
  fail: 'Не вийшло перевірити. Спробуй ще раз за хвилину.', raw: 'Що пішло на сервер і що повернулося', ask: 'Запит', reply: 'Відповідь', copy: 'Скопіювати адресу', copied: 'Скопійовано', code: 'Для Claude Code',
  text: 'Junior Python Developer\n\nВимоги:\n- Python, FastAPI, SQL\n- Docker, Linux, Git\n- досвід із PostgreSQL та Redis\n- розуміння асинхронного програмування\n- автотести, CI/CD\nБуде плюсом: RabbitMQ, Kubernetes, робота з LLM.\nДосвід від 1 року, англійська B2.',
} : {
  label: 'Vacancy text', hint: 'Python, FastAPI, Docker, PostgreSQL, 1+ year of experience…', go: 'Check', busy: 'Checking…', sample: 'Use an example', keep: 'The text is not stored.',
  sum: (a, b) => `Found in projects: ${a} of ${b}`, lack: 'Not in the projects yet', none: 'No known technologies in this text. Please paste the full requirements.', empty: 'Paste the vacancy text first.',
  fail: 'The check did not work. Please try again in a minute.', raw: 'What went to the server and what came back', ask: 'Request', reply: 'Response', copy: 'Copy the address', copied: 'Copied', code: 'For Claude Code',
  text: 'Junior Python Developer\n\nRequirements:\n- Python, FastAPI, SQL\n- Docker, Linux, Git\n- experience with PostgreSQL and Redis\n- asynchronous programming\n- unit tests, CI/CD\nNice to have: RabbitMQ, Kubernetes, LLMs.\n1+ year of experience, English B2.',
};
const VERSION = '2026-07-28';
let id = 0;

async function call(name, args) {
  const body = { jsonrpc: '2.0', id: ++id, method: 'tools/call', params: { name, arguments: args, _meta: {
    'io.modelcontextprotocol/protocolVersion': VERSION, 'io.modelcontextprotocol/clientInfo': { name: 'edler.pp.ua', version: '1.0.0' }, 'io.modelcontextprotocol/clientCapabilities': {} } } };
  const r = await fetch('/mcp', { method: 'POST', body: JSON.stringify(body), signal: AbortSignal.timeout(12000),
    headers: { 'Content-Type': 'application/json', Accept: 'application/json, text/event-stream', 'MCP-Protocol-Version': VERSION, 'Mcp-Method': 'tools/call', 'Mcp-Name': name } });
  const reply = await r.json();
  if (reply.error || reply.result.isError) throw new Error(reply.error?.message);
  return { body, reply };
}

const box = document.getElementById('match-live');
const text = el('textarea', { id: 'vacancy', rows: 7, maxLength: 12000, placeholder: T.hint, spellcheck: false });
const label = el('label', { textContent: T.label, htmlFor: 'vacancy' }), told = status(), out = el('div', { className: 'result' });
const go = button(T.go, check, { className: 'main' });
box.replaceChildren(label, text, el('div', { className: 'keys' }, go, button(T.sample, () => { text.value = T.text; check(); }), el('span', { className: 'note', textContent: T.keep })), told, out);
text.onkeydown = e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) check(); };

async function check() {
  if (go.disabled) return;
  if (!text.value.trim()) { say(told, T.empty); text.focus(); return; }
  go.disabled = true; say(told, T.busy);
  try {
    const { body, reply } = await call('match_vacancy', { text: text.value, language: uk ? 'uk' : 'en' });
    show(reply.result.structuredContent, body, reply);
    seen('match');
  } catch { out.replaceChildren(); say(told, T.fail); }
  go.disabled = false;
}

function show({ found, missing, notes, known }, body, reply) {
  if (!known) { say(told, T.none); out.replaceChildren(); return; }
  say(told, T.sum(found.length, known));
  const json = v => el('pre', { tabIndex: 0, textContent: JSON.stringify(v, null, 2) });
  const list = el('dl', { className: 'skills' }, ...found.map(f => el('div', {}, el('dt', { textContent: f.skill }),
    el('dd', {}, ...f.proof.flatMap((p, i) => [i ? ', ' : '', el('a', { href: new URL(p.page).hash || new URL(p.page).pathname, textContent: p.name })])))));
  out.replaceChildren(...(found.length ? [list] : []),
    ...(missing.length ? [el('p', { className: 'lack' }, el('b', { textContent: T.lack + ': ' }), missing.join(', '))] : []),
    ...notes.map(n => el('p', { className: 'note', textContent: n })),
    el('details', {}, el('summary', { textContent: T.raw }), el('h4', { textContent: T.ask }), json(body), el('h4', { textContent: T.reply }), json(reply.result.structuredContent)));
}

const address = document.getElementById('mcp-address'), copy = button(T.copy, async () => {
  try { await navigator.clipboard.writeText(address.textContent); copy.textContent = T.copied; setTimeout(() => { copy.textContent = T.copy; }, 2000); }
  catch { getSelection().selectAllChildren(address); }                 /* немає дозволу: хоч виділимо */
  seen('mcp');
});
address.parentNode.append(el('span', { className: 'keys' }, copy));
address.parentNode.after(el('p', { className: 'endpoint small' }, T.code + ': ', el('code', { textContent: `claude mcp add --transport http edler ${address.textContent}` })));
