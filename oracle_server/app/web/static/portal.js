/* Студія лампи. Без залежностей: стан → малюнок, дії → команда на сервер. */
'use strict';

const $ = (id) => document.getElementById(id);
const all = (sel, root = document) => [...root.querySelectorAll(sel)];
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const TAU = Math.PI * 2;
const calm = window.matchMedia('(prefers-reduced-motion: reduce)');
const wide = window.matchMedia('(min-width: 960px)');

const store = {
  get(key, fallback = null) { try { return JSON.parse(localStorage.getItem('lamp.' + key)) ?? fallback; } catch { return fallback; } },
  set(key, value) { try { localStorage.setItem('lamp.' + key, JSON.stringify(value)); } catch { /* приватний режим */ } },
};

/* ═════ Стан ═════ */

const OFF = 10, SPOTIFY = 11, CUSTOM = 12;
const MODES = [
  { id: 0, name: 'Теплий затишок' },
  { id: 1, name: 'Жива свічка', moving: true },
  { id: 2, name: 'Бурштинова свічка', moving: true },
  { id: 3, name: 'Камін з іскрами', moving: true },
  { id: 4, name: 'Захід сонця', moving: true },
  { id: 5, name: 'Сакура неон', moving: true },
  { id: 6, name: 'Північне сяйво', moving: true },
  { id: 7, name: 'Океанський бриз', moving: true },
  { id: 8, name: 'Кібер-комета', moving: true },
  { id: 9, name: 'Веселка', moving: true },
  { id: SPOTIFY, name: 'Кольори музики', moving: true },
  { id: CUSTOM, name: 'Свій колір' },
];
const modeById = (id) => MODES.find((m) => m.id === id);

const S = {
  role: null,
  online: null,          // null: ще не знаємо
  lastSeen: null,
  mode: 0,
  lastLit: store.get('lit', 0),
  brt: 65,
  speed: store.get('speed', 50),
  rgbw: store.get('rgbw', [255, 152, 51, 0]),
  screen: 0,
  tele: {},
  spotify: { linked: false },
  spotifyAt: 0,
  media: [],
  saver: '',
  calLinked: false,
  next: null,
  events: [],
  alarm: { enabled: false, time: '07:30', days: [0, 1, 2, 3, 4] },
  quiet: { enabled: false, start: '23:00', end: '08:00' },
  timer: { active: false },
  timerEnd: 0,
  spView: 0,             // музика на екрані лампи: 0 платівка, 1 обкладинка
  lamp: store.get('lampId', ''),
  lamps: [],
  dnd: false,
  nightDim: false,
  muted: false,
  beep: true,
  climate: [],
  hours: 24,
  metric: 't',
  bottom: 36,
  back: 24,
};

/* Поки людина щось крутить, відповіді лампи не смикають це саме назад */
const holds = new Map();
const hold = (key, ms = 2500) => holds.set(key, Date.now() + ms);
const held = (key) => (holds.get(key) || 0) > Date.now();
const busy = (el) => document.activeElement === el;

/* ═════ Дрібниці інтерфейсу ═════ */

let toastTimer = 0;
function toast(text) {
  const el = $('toast');
  el.textContent = text;
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 2200 + text.length * 35);
}

const press = (el, on) => el.setAttribute('aria-pressed', String(Boolean(on)));
const check = (el, on) => el.setAttribute('aria-checked', String(Boolean(on)));
const isChecked = (el) => el.getAttribute('aria-checked') === 'true';
const icon = (useEl, name) => useEl.setAttribute('href', '#i-' + name);
const text = (id, value) => { const el = $(id); if (el.textContent !== value) el.textContent = value; };

function paintRange(el) {
  const min = +el.min || 0, max = +el.max || 100;
  const pct = ((el.value - min) / (max - min || 1)) * 100;
  el.style.setProperty('--v', pct.toFixed(1) + '%');
  el.closest('.fill')?.classList.toggle('low', pct < 14);
}
function setRange(id, value) {
  const el = $(id);
  if (+el.value !== +value) el.value = value;
  paintRange(el);
}

function make(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === 'on') for (const [ev, fn] of Object.entries(v)) el.addEventListener(ev, fn);
    else if (k in el && k !== 'style') el[k] = v;
    else el.setAttribute(k, v);
  }
  el.append(...children.filter((c) => c != null));
  return el;
}
function svgIcon(name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
  use.setAttribute('href', '#i-' + name);
  svg.append(use);
  return svg;
}

/* Питання замість системних confirm/prompt. Повертає true/false або введений рядок. */
function ask({ title, text: body = '', yes = 'Гаразд', no = 'Скасувати', danger = false, input = null, type = 'url', value = '', max = 500 }) {
  const box = $('askModal');
  $('askTitle').textContent = title;
  $('askText').textContent = body;
  $('askText').hidden = !body;
  $('askYes').textContent = yes;
  $('askYes').classList.toggle('danger', danger);
  $('askYes').classList.toggle('primary', !danger);
  $('askNo').textContent = no || '';
  $('askNo').hidden = !no;
  const field = $('askInput');
  field.hidden = input === null;
  field.required = input !== null;
  field.type = type;
  field.maxLength = max;
  field.value = value;
  field.placeholder = input || '';
  field.setAttribute('aria-label', input || title);
  box.returnValue = 'no';
  box.showModal();
  (input !== null ? field : $('askYes')).focus();
  return new Promise((done) => {
    box.addEventListener('close', () => {
      const ok = box.returnValue === 'yes';
      done(input !== null ? (ok ? field.value.trim() : '') : ok);
    }, { once: true });
  });
}

function plural(n, one, few, many) {
  const d = n % 10, h = n % 100;
  if (d === 1 && h !== 11) return one;
  return d >= 2 && d <= 4 && (h < 12 || h > 14) ? few : many;
}
const pad = (n) => String(n).padStart(2, '0');
const mmss = (sec) => `${Math.floor(sec / 60)}:${pad(Math.floor(sec % 60))}`;
const num = (v, digits = 0) => Number(v).toFixed(digits).replace('-', '−').replace('.', ',');
const hhmm = (d) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
const isoDay = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

/* ═════ Зв'язок із сервером ═════ */

const tg = () => window.Telegram?.WebApp;
const inTelegram = /tgWebApp/.test(location.hash) || Boolean(window.TelegramWebviewProxy)
  || (() => { try { return Boolean(sessionStorage.getItem('__telegram__initParams')); } catch { return false; } })();

let signedIn = false;
let ws = null, wsOpening = false, wsDelay = 1500, wsTimer = 0;

async function api(path, { method = 'GET', body, form } = {}) {
  let res;
  try {
    res = await fetch(path, {
      method,
      headers: { ...(body && { 'Content-Type': 'application/json' }), ...(S.lamp && { 'X-Lamp': S.lamp }) },
      body: form || (body ? JSON.stringify(body) : undefined),
    });
  } catch {
    throw new Error('Немає зв\'язку із сервером');
  }
  if (res.status === 401) {
    needLogin();
    throw new Error('Потрібно увійти');
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok || data.ok === false) {
    const why = data.detail || data.error || data.message;
    const err = new Error(typeof why === 'string' && why ? why : 'Не вийшло. Спробуй ще раз.');
    err.status = res.status;
    throw err;
  }
  return data;
}

/* Дія з кнопки: блокує кнопку, показує помилку, не губить її мовчки */
async function act(button, job) {
  if (button) button.disabled = true;
  try {
    return await job();
  } catch (err) {
    if (err.message !== 'Потрібно увійти') toast(err.message);
    return null;
  } finally {
    if (button) button.disabled = false;
  }
}

/* Людина увійшла, але лампи в неї ще немає */
function noLamp(on) {
  if (S.noLamp === on) return;
  S.noLamp = on;
  document.body.classList.toggle('without-lamp', on);
  $('noLamp').hidden = !on;
  if (!on) return;
  showLamps.key = '';                    // назву повернемо разом із лампою
  $('lampName').hidden = false;
  $('lampPick').hidden = true;
  text('lampName', 'Студія лампи');
  setLink('Чекаю на твою лампу', '');
}

const wsReady = () => ws && ws.readyState === WebSocket.OPEN;
const wsSend = (msg) => ws.send(JSON.stringify(msg));

let offlineToldAt = 0;
function cmd(payload, done) {
  const tell = () => {
    if (S.online === false) {
      if (Date.now() - offlineToldAt > 8000) toast('Лампа не на зв\'язку. Передам, щойно вона з\'явиться.');
      offlineToldAt = Date.now();
    } else if (done) toast(done);
  };
  if (wsReady()) { wsSend({ action: 'cmd', payload }); tell(); return; }
  api('/api/v5/command', { method: 'POST', body: payload }).then(tell).catch((e) => toast(e.message));
}

/* Повзунки: шлемо не частіше, ніж раз на 140 мс, і завжди останнє значення */
const throttles = new Map();
function throttled(key, fn, ms = 140) {
  const t = throttles.get(key) || { last: 0, timer: 0 };
  throttles.set(key, t);
  clearTimeout(t.timer);
  const wait = Math.max(0, t.last + ms - Date.now());
  t.timer = setTimeout(() => { t.last = Date.now(); fn(); }, wait);
}
const later = new Map();
function debounced(key, fn, ms = 700) {
  clearTimeout(later.get(key));
  later.set(key, setTimeout(fn, ms));
}

function needLogin() {
  signedIn = false;
  setLink('Потрібно увійти', '');
  if (inTelegram && tg()?.initData) return;
  const box = $('loginModal');
  if (!box.open) { box.showModal(); $('loginPwd').focus(); }
}

function setLink(label, cls) {
  text('statusText', label);
  $('statusDot').className = 'dot ' + cls;
}

function showLink() {
  if (!signedIn && S.online === null) return;
  $('lamp').classList.toggle('asleep', S.online === false);
  if (S.online) { setLink('На зв\'язку', 'on'); return; }
  if (S.online === null) { setLink('Шукаю лампу…', ''); return; }
  let since = '';
  if (S.lastSeen) {
    const seen = new Date(S.lastSeen);
    since = isoDay(seen) === isoDay(new Date()) ? ` з ${hhmm(seen)}` : ` з ${seen.getDate()}.${pad(seen.getMonth() + 1)}`;
  }
  setLink('Немає зв\'язку' + since, 'off');
}

async function openSocket() {
  if (!signedIn || document.hidden || wsOpening || (ws && ws.readyState <= WebSocket.OPEN)) return;
  wsOpening = true;
  let url = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/dashboard`;
  try {
    const { ticket } = await api('/api/v5/auth/ws-ticket', { method: 'POST' });
    if (ticket) url += `?ticket=${encodeURIComponent(ticket)}&lamp=${encodeURIComponent(S.lamp)}`;
  } catch (err) {
    wsOpening = false;
    if (err.status === 403) noLamp(true);
    if (signedIn) reconnect();
    return;
  }
  wsOpening = false;
  const sock = ws = new WebSocket(url);
  sock.onopen = () => { wsDelay = 1500; };
  sock.onmessage = (ev) => {
    if (ws !== sock) return;
    let msg;
    try { msg = JSON.parse(ev.data); } catch { return; }
    onMessage(msg);
  };
  sock.onclose = (ev) => {
    if (ws === sock) ws = null;
    if (ev.code === 1008) needLogin();
    else reconnect();
  };
}
function reconnect() {
  clearTimeout(wsTimer);
  if (document.hidden) return;
  wsTimer = setTimeout(openSocket, wsDelay + Math.random() * 400);
  wsDelay = Math.min(wsDelay * 2, 15000);
}

function onMessage(msg) {
  switch (msg.type) {
    case 'init':
    case 'state': applyState(msg.state || msg); break;
    case 'telemetry':
      S.online = true;
      S.lastSeen = Date.now();
      applyTelemetry(msg.telemetry);
      showLink();
      break;
    case 'spotify': applySpotify(msg.spotify); break;
    case 'spotify_ack':
      if (!msg.ok) { holds.delete('spotify'); toast(msg.error || 'Spotify не відповів'); refresh(); }
      break;
    case 'dnd_ack': S.dnd = Boolean(msg.dnd); showDnd(); break;
    case 'command_queued': showQueue(msg.pending_commands); break;
    case 'ota_progress': showOta(msg.active !== false, msg.percent ?? msg.ota_pct); break;
    case 'blackout':
      S.online = !msg.in_blackout;
      if (msg.in_blackout) { S.lastSeen = S.lastSeen || Date.now(); toast('Лампа зникла з мережі. Можливо, вимкнули світло.'); }
      showLink();
      break;
    case 'error': if (msg.error) toast('Лампа не прийняла команду'); console.warn('studio:', msg.error); break;
    default:
  }
}

/* Повний стан через HTTP: перше відкриття, графік, оновлення списку гіфок */
async function refresh(full = false) {
  try {
    const data = await api(full ? `/api/v5/state?hours=${S.hours}` : '/api/v5/state?fast=true');
    applyState(data);
    return true;
  } catch (err) {
    if (err.status === 403) noLamp(true);
    return false;
  }
}

/* ═════ Прийом стану ═════ */

function applyState(d) {
  if (!d) return;
  if (d.lamps) {
    // Відповідь про лампу, з якої вже перемкнулися, запізнилась: вона не потрібна
    if (S.lamp && d.lamp !== S.lamp) {
      if (d.lamps.some((l) => l.id === S.lamp)) return;
      clearLamp();                       // цю лампу забрали: показуємо ту, що лишилась
      setTimeout(refresh, 0, true);
    }
    noLamp(false);
    S.lamp = d.lamp;
    S.lamps = d.lamps;
    showLamps();
  }
  if (d.spotify_view !== undefined && !held('spView')) { S.spView = d.spotify_view; showSpView(); }
  if (d.user_role) { S.role = d.user_role; document.body.dataset.role = d.user_role; }
  if (d.is_online !== undefined) S.online = d.is_online;
  if (d.seconds_since_last_ping != null) S.lastSeen = Date.now() - d.seconds_since_last_ping * 1000;
  if (d.telemetry && d.telemetry.t !== undefined) applyTelemetry(d.telemetry);
  if (d.spotify) applySpotify(d.spotify);
  if (d.pending_commands !== undefined) showQueue(d.pending_commands);
  if (d.active_saver !== undefined) S.saver = d.active_saver;
  if (d.custom_media) S.media = d.custom_media.filter((m) => m.media_type !== 'sound' && m.media_type !== 'voice' && !m.name.startsWith('voice_'));
  if (d.voice_presets) showPresets(d.voice_presets);
  if (d.ai_persona && !busy($('aiName')) && !busy($('aiPrompt')) && !held('persona')) {
    $('aiName').value = d.ai_persona.name || '';
    $('aiPrompt').value = d.ai_persona.prompt || '';
  }
  if (d.tts_config && !held('voice')) {
    const p = d.tts_config.provider;
    $('ttsProvider').value = ['elevenlabs', 'fish_audio'].includes(p) ? p : 'edge';
    if ([...$('edgeVoice').options].some((o) => o.value === d.tts_config.edge_voice)) $('edgeVoice').value = d.tts_config.edge_voice;
    $('cloneId').value = d.tts_config.clone_voice_id || '';
    showVoiceFields();
  }
  if (d.alarm && !held('alarm')) { S.alarm = { ...S.alarm, ...d.alarm }; showAlarm(); }
  if (d.quiet_hours && !held('quiet')) { S.quiet = { ...S.quiet, ...d.quiet_hours }; showQuiet(); }
  if (d.setup) showSetup(d.setup);
  if (d.timer) applyTimer(d.timer);
  if (d.google_calendar_linked !== undefined) { S.calLinked = d.google_calendar_linked; showCalendarLink(); }
  if (d.next_calendar_event !== undefined) S.next = d.next_calendar_event;
  if (d.climate_history) { S.climate = d.climate_history; showChart(); }
  if (d.custom_media || d.active_saver !== undefined) showGallery();
  showLink();
  showScreenChoice();
  paintScreen();
  const { user_role, telemetry, spotify, alarm, quiet_hours, timer, lamp, lamps, spotify_view, google_calendar_linked, next_calendar_event, active_saver } = d;
  if (telemetry && spotify) {
    store.set('state', { user_role, telemetry, spotify, alarm, quiet_hours, timer, lamp, lamps, spotify_view, google_calendar_linked, next_calendar_event, active_saver });
  }
}

function applyTelemetry(t) {
  if (!t) return;
  S.tele = t;
  if (t.rgbw && t.rgbw.length === 4 && !held('rgbw')) { S.rgbw = t.rgbw; showColor(); }
  if (t.spd && !held('speed')) { S.speed = t.spd; setRange('speed', t.spd); }
  if (t.m !== undefined && !held('mode')) S.mode = t.m;
  if (S.mode !== OFF) S.lastLit = S.mode;
  if (t.b_pct !== undefined && !held('brt') && t.b_pct > 0) S.brt = t.b_pct;
  if (t.scr !== undefined && !held('screen')) S.screen = t.scr;
  if (t.vol !== undefined && !held('vol')) { setRange('vol', t.vol); text('volOut', String(t.vol)); }
  if (t.muted !== undefined && !held('muted')) S.muted = t.muted;
  if (t.t_beep !== undefined && !held('beep')) S.beep = t.t_beep;
  if (t.dnd !== undefined && !held('dnd')) S.dnd = t.dnd;
  if (t.n_dim !== undefined && !held('nightDim')) { S.nightDim = t.n_dim; showNightDim(); }
  if (t.scr_ang != null && !held('angle')) { setRange('angle', t.scr_ang); text('angleOut', t.scr_ang + '°'); }
  if (t.ota !== undefined) showOta(Boolean(t.ota), t.ota_pct);
  if (!held('led')) {
    S.bottom = t.led_bot || 36; S.back = t.led_bak ?? 24;
    $('ledBottom').value = S.bottom; $('ledBack').value = S.back; $('ledOffset').value = t.led_off || 0;
    setRange('ledMa', t.led_ma || 2000); text('ledMaOut', String(t.led_ma || 2000));
    check($('ledReverse'), t.led_rev);
  }
  if (t.tmr !== undefined && S.online !== false) applyTimer({ active: t.tmr, paused: t.tmr_p, remaining_sec: t.tmr_s, minutes: t.tmr_m });
  text('mT', ''); $('mT').append(num(t.t, 1), make('small', {}, '°'));
  text('mH', ''); $('mH').append(num(t.h), make('small', {}, '%'));
  const known = t.p > 0;
  text('mP', known ? num(t.p) : '--');
  const drift = Math.abs(t.p_diff) < 0.6 ? 'рівно' : t.p_diff > 0 ? 'росте' : 'падає';
  text('mPNote', known ? `Тиск, мм, ${drift}` : 'Тиск');
  showLight();
  showScreenChoice();
  showSleep();
  showSound();
  showDnd();
  showFacts();
  paintScreen();
}

/* ═════ Світло: ті самі формули, що й у прошивці (LedEffects.h) ═════ */

const { sin, floor, abs } = Math;
const hsv = (h, s, v) => {
  h = ((h % 1) + 1) % 1;
  const f = (n) => { const k = (n + h * 6) % 6; return (v - v * s * Math.max(0, Math.min(k, 4 - k, 1))) * 255; };
  return [f(5), f(3), f(1)];
};
const vivid = (rgb, min = 0.8) => {
  const [r, g, b] = rgb.map((v) => v / 255);
  const max = Math.max(r, g, b), d = max - Math.min(r, g, b);
  if (d < 0.02) return [255, 214, 170];
  let h = max === r ? ((g - b) / d) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return hsv(h / 6, Math.max(min, d / max), 1);
};
const blend = (a, b, k) => a.map((v, i) => v + (b[i] - v) * k);

/* Колір одного світлодіода [r, g, b, w] у момент t */
function pixel(mode, i, t, total, bottom) {
  switch (mode) {
    case 0: return [90, 32, 0, 255];
    case 1: {
      const f = (sin(t * 1.5 + i * 0.38) + sin(t * 3.1 - i * 0.22 + sin(t * 0.45) * 0.35) + sin(t * 5.4 + i * 0.52) * 0.35) / 2.35;
      const n = (f + 1) / 2;
      return [210 + n * 45, 65 + n * 40, 0, 110 + n * 140];
    }
    case 2: { const b = (sin(t * 0.75 + i * 0.18) + 1) / 2; return [230 + b * 25, 75 + b * 45, 0, 35 + b * 75]; }
    case 3: {
      if (i < bottom) { const h = (sin(t * 2.1 + i * 0.32) + sin(t * 1.2 - i * 0.45) + 2) / 4; return [190 + h * 65, 25 + h * 45, 0, h * 20]; }
      const k = i - bottom, n = total - bottom;
      const d = abs((n > 1 ? k / (n - 1) : 0.5) - 0.5) * 2, s = Math.max(0, sin(t * 3.8 + k * 0.65)) ** 6;
      return [160 + (1 - d) * 80 + s * 40, 20 + (1 - d) * 45 + s * 80, 0, s * 75];
    }
    case 4: { const n = (sin(t * 0.65 + (i / total) * TAU) + 1) / 2; return [240 + n * 15, 40 + n * 135, (1 - n) * 110, 0]; }
    case 5: { const a = (sin(t * 0.9 + i * 0.28) + 1) / 2, b = (sin(t * 1.4 - i * 0.19) + 1) / 2; return [220 + a * 35, 20 + b * 50, 70 + b * 185, 0]; }
    case 6: { const p = (sin(t * 0.75 + i * 0.22) + sin(t * 1.15 - i * 0.34) + sin(t * 0.45 + i * 0.52) + 3) / 6; return [p * 25, 90 + p * 165, 80 + (1 - p) * 175, 0]; }
    case 7: { const s = (sin(t * 0.85 + i * 0.24) + 1) / 2; return [s * 15, s * 175, 90 + s * 165, 0]; }
    case 8: {
      const head = (t * 11.5) % total, back = (head - i + total) % total;
      const q = back <= 18 ? (1 - back / 18) ** 2 : 0;
      return [q * 190, q * 50 + 2, q * 255 + 14, 0];
    }
    case 9: return [...hsv(t * 0.35 + i / total, 1, 1), 0];
    case SPOTIFY: {
      const [a, b, c] = musicColors();
      const beat = S.spotify.playing ? 0.72 + 0.28 * Math.max(0, sin(t * 3.2)) ** 4 : 0.8;
      const x = (sin((i / total) * TAU + t * 0.4) + 1) / 2;
      const rgb = i < bottom ? blend(a, b, x) : blend(b, c, x);
      return [...rgb.map((v) => v * beat), 0];
    }
    case CUSTOM: return S.rgbw;
    default: return [0, 0, 0, 0];
  }
}
/* Білий діод теплий (3000 K); яскравіше за 255 притискаємо, зберігаючи відтінок */
function seen([r, g, b, w]) {
  let c = [r + w, g + w * 0.73, b + w * 0.46];
  const top = Math.max(...c);
  if (top > 255) c = c.map((v) => (v * 255) / top);
  return c;
}
const css = (c, a = 1) => `rgb(${c.map((v) => Math.round(v)).join(' ')} / ${a})`;
const musicColors = () => ['ambi_rgb', 'ambi2_rgb', 'ambi3_rgb'].map((k, i) => vivid(S.spotify[k] || [[236, 136, 104], [146, 202, 220], [250, 184, 84]][i]));

function averageLight(mode) {
  const sum = [0, 0, 0];
  for (let s = 0; s < 4; s++) for (let i = 0; i < 60; i += 3) seen(pixel(mode, i, s * 1.7, 60, 36)).forEach((v, k) => { sum[k] += v; });
  return sum.map((v) => v / 80);
}
/* sRGB → OKLCH: звідси вся сторінка бере відтінок */
function toOklch(rgb) {
  const [r, g, b] = rgb.map((v) => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  const A = 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s;
  const B = 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s;
  return { c: Math.hypot(A, B), h: (Math.atan2(B, A) * 180) / Math.PI };
}
let hueNow = 62;
function tint() {
  const off = S.mode === OFF;
  const { c, h } = toOklch(averageLight(off ? S.lastLit : S.mode));
  const k = off ? 0.25 : S.mode === 9 ? 0.35 : clamp(c / 0.11, 0.2, 1);
  hueNow += ((h - hueNow + 540) % 360) - 180;       // найкоротшим шляхом по колу
  const root = document.documentElement.style;
  root.setProperty('--h', hueNow.toFixed(1));
  root.setProperty('--k', k.toFixed(2));
  root.setProperty('--lit', (off ? 0 : 0.35 + S.brt / 155).toFixed(2));
}

const ring = $('ledRingCanvas');
let ringLayout = [], ringKey = '';
let probe = -1, probeUntil = 0;
function layoutRing() {
  const key = S.bottom + '/' + S.back;
  if (key === ringKey) return;
  ringKey = key;
  ringLayout = [];
  for (let i = 0; i < S.bottom; i++) {
    const a = (i / S.bottom) * TAU + Math.PI / 2;
    ringLayout.push({ x: Math.cos(a) * 0.345, y: Math.sin(a) * 0.345 });
  }
  for (let k = 0; k < S.back; k++) {
    const a = Math.PI * 1.35 - (S.back > 1 ? k / (S.back - 1) : 0.5) * Math.PI * 1.7;
    ringLayout.push({ x: Math.cos(a) * 0.445, y: -Math.sin(a) * 0.445, back: true });
  }
}

function sizeCanvas(cv) {
  const box = cv.getBoundingClientRect();
  if (!box.width) return 0;
  const px = Math.round(box.width * Math.min(devicePixelRatio || 1, 2));
  if (cv.width !== px) { cv.width = px; cv.height = px; }
  return px;
}

const halo = $('halo');
/* Сяйво: маленьке полотно з плямами, яке розмиває відеокарта. Діоди поверх нього чіткі. */
function drawRing(time) {
  const px = sizeCanvas(ring);
  if (!px) return;
  layoutRing();
  const place = (cv, size) => {
    const ctx = cv.getContext('2d'), unit = size / 1.38;       // полотно на 38 % ширше за лампу
    ctx.setTransform(unit, 0, 0, unit, size / 2, size / 2);
    ctx.clearRect(-1, -1, 2, 2);
    return ctx;
  };
  const leds = place(ring, px), glow = place(halo, halo.width);
  const total = ringLayout.length, off = S.mode === OFF || S.online === false;
  const t = time * 0.00225 * clamp(S.speed / 50, 0.1, 2.5);
  const power = 0.3 + (S.brt / 100) * 0.7;
  const probing = probeUntil > Date.now();
  const spot = (ctx, p, r) => { ctx.beginPath(); ctx.arc(p.x, p.y, r, 0, TAU); ctx.fill(); };
  ringLayout.forEach((p, i) => {
    let lit = !off, c = off ? [74, 67, 60] : seen(pixel(S.mode, i, t, total, S.bottom));
    if (probing) { lit = i === probe; c = lit ? [146, 230, 220] : [74, 67, 60]; }
    if (lit) {
      glow.fillStyle = css(c, power * (p.back ? 0.95 : 0.8));
      spot(glow, p, p.back ? 0.062 : 0.045);
    }
    leds.fillStyle = css(lit ? c.map((v) => v + (255 - v) * 0.62 * (Math.max(...c) / 255)) : c, lit ? 0.35 + 0.65 * power : 1);
    spot(leds, p, p.back ? 0.0078 : 0.0066);
  });
}
ring.addEventListener('pointerdown', (ev) => {
  if (!$('ledFold').open || S.role !== 'admin') return;
  const box = ring.getBoundingClientRect();
  const x = ((ev.clientX - box.left) / box.width - 0.5) * 1.38, y = ((ev.clientY - box.top) / box.height - 0.5) * 1.38;
  let best = -1, near = 0.05;
  ringLayout.forEach((p, i) => { const d = Math.hypot(p.x - x, p.y - y); if (d < near) { near = d; best = i; } });
  if (best < 0) return;
  probe = best;
  probeUntil = Date.now() + 4200;
  cmd({ led_cal_px: best }, `Світиться діод ${best}`);
});

/* ═════ Екран лампи: малюємо те саме, що й прошивка, у координатах 240×240 ═════ */

const screenCanvas = $('screenCanvas');
const INK = '#faf4ea', DIM = '#b0a598', WARM = '#ec8868', COOL = '#92cadc', OK = '#86c898', AMBER = '#fab854';

function put(ctx, str, x, y, size, color, weight = 500, align = 'center', maxW = 0) {
  ctx.font = `${weight} ${size}px Onest, system-ui, sans-serif`;
  ctx.fillStyle = color;
  ctx.textAlign = align;
  ctx.textBaseline = 'middle';
  let s = String(str);
  if (maxW && ctx.measureText(s).width > maxW) {
    while (s.length > 1 && ctx.measureText(s + '…').width > maxW) s = s.slice(0, -1);
    s = s.trimEnd() + '…';
  }
  ctx.fillText(s, x, y);
}
/* Два рядки з переносом по словах, як на лампі */
function putLines(ctx, str, x, y, size, color, maxW, gap = size * 1.3) {
  ctx.font = `500 ${size}px Onest, system-ui, sans-serif`;
  const words = String(str).split(/\s+/);
  let first = '';
  while (words.length && ctx.measureText((first + ' ' + words[0]).trim()).width <= maxW) first = (first + ' ' + words.shift()).trim();
  if (!first) first = words.shift();
  put(ctx, first, x, y, size, color, 500, 'center', maxW);
  if (words.length) put(ctx, words.join(' '), x, y + gap, size, color, 500, 'center', maxW * 0.8);
}
function ticks(ctx) {
  ctx.lineCap = 'round';
  for (let i = 0; i < 60; i++) {
    const a = (i / 60) * TAU, major = i % 5 === 0, r = major ? 108 : 112;
    ctx.strokeStyle = major ? '#a89d90' : '#4c443d';
    ctx.lineWidth = major ? 2 : 1;
    ctx.beginPath();
    ctx.moveTo(120 + sin(a) * r, 120 - Math.cos(a) * r);
    ctx.lineTo(120 + sin(a) * 116, 120 - Math.cos(a) * 116);
    ctx.stroke();
  }
}
const DAYS_LONG = ['неділя', 'понеділок', 'вівторок', 'середа', 'четвер', 'п\'ятниця', 'субота'];
const MONTHS = ['січня', 'лютого', 'березня', 'квітня', 'травня', 'червня', 'липня', 'серпня', 'вересня', 'жовтня', 'листопада', 'грудня'];

function screenClock(ctx, now) {
  const t = S.tele;
  ticks(ctx);
  put(ctx, `${DAYS_LONG[now.getDay()]}, ${now.getDate()} ${MONTHS[now.getMonth()]}`, 120, 47, 14, AMBER);
  put(ctx, hhmm(now), 120, 91, 66, INK, 600);
  const ev = S.next && S.next.summary && S.next.is_today !== false ? S.next : null;
  if (ev) {
    put(ctx, ev.time || '', 120, 142, 22, AMBER, 600);
    putLines(ctx, ev.summary, 120, 171, 16, INK, 178);
    return;
  }
  if (t.t !== undefined) {
    [[52, num(t.t, 1) + '°', 'вдома', INK], [126, num(t.h) + '%', 'вологість', COOL], [198, t.p > 0 ? num(t.p) : '--', 'мм', OK]]
      .forEach(([x, v, label, c]) => { put(ctx, v, x, 142, 23, c, 600); put(ctx, label, x, 164, 14, DIM); });
  }
  put(ctx, S.mode === OFF ? 'Світло вимкнено' : modeById(S.mode)?.name || '', 120, 194, 16, INK);
}
function screenHands(ctx, now) {
  ticks(ctx);
  const s = now.getSeconds() + (calm.matches ? 0 : now.getMilliseconds() / 1000), m = now.getMinutes() + s / 60, h = (now.getHours() % 12) + m / 60;
  const hand = (turn, len, w, c, tail = 0) => {
    const a = turn * TAU;
    ctx.strokeStyle = c; ctx.lineWidth = w; ctx.lineCap = 'round';
    ctx.beginPath();
    ctx.moveTo(120 - sin(a) * tail, 120 + Math.cos(a) * tail);
    ctx.lineTo(120 + sin(a) * len, 120 - Math.cos(a) * len);
    ctx.stroke();
  };
  hand(h / 12, 54, 6, INK); hand(m / 60, 84, 5, INK); hand(s / 60, 92, 2, WARM, 18);
  ctx.fillStyle = WARM; ctx.beginPath(); ctx.arc(120, 120, 6, 0, TAU); ctx.fill();
}
function screenTimer(ctx) {
  const p = S.timer, left = timerLeft(), long = left >= 6000;
  ctx.lineWidth = 7; ctx.lineCap = 'round';
  ctx.strokeStyle = '#26221e'; ctx.beginPath(); ctx.arc(120, 120, 111, 0, TAU); ctx.stroke();
  ctx.strokeStyle = WARM; ctx.beginPath(); ctx.arc(120, 120, 111, -Math.PI / 2, -Math.PI / 2 + TAU * clamp(p.active ? left / ((p.minutes || 25) * 60) : 1, 0, 1)); ctx.stroke();
  put(ctx, p.paused ? 'Пауза' : long ? 'Таймер, год:хв' : 'Таймер', 120, 57, 17, p.active ? WARM : DIM);
  put(ctx, long ? `${floor(left / 3600)}:${pad(floor(left / 60) % 60)}` : `${pad(floor(left / 60))}:${pad(left % 60)}`, 120, 104, 66, INK, 600);
  ctx.fillStyle = WARM; ctx.beginPath(); ctx.roundRect(88, 138, 64, 28, 14); ctx.fill();
  put(ctx, !p.active ? 'Старт' : p.paused ? 'Далі' : 'Пауза', 120, 152.5, 14, '#22140e');
  put(ctx, p.active ? '−1 хв' : '−5 хв', 59, 152, 14, DIM); put(ctx, p.active ? '+1 хв' : '+5 хв', 181, 152, 14, DIM);
}

/* Платівка Spotify: одна функція для екрана лампи й великого програвача */
const cover = { url: '', img: null };
const deck = { angle: 0, arm: 0, slide: 0, introUntil: 0 };   // slide: 0 платівка, 1 обкладинка на весь екран
function vinyl(ctx, cx, cy, R, time, big) {
  const sp = S.spotify, playing = sp.playing && sp.title;
  const [c1, c2] = musicColors();
  const frac = sp.duration_ms ? clamp(spotifyPos() / sp.duration_ms, 0, 1) : 0;

  // Еквалайзер по орбіті
  const bars = big ? 84 : 60, energy = 0.45 + (sp.energy || 60) / 180, beat = ((sp.bpm || 120) / 60) * Math.PI;
  ctx.lineCap = 'round';
  ctx.lineWidth = Math.max(1, R * 0.022);
  for (let i = 0; i < bars; i++) {
    const a = (i / bars) * TAU, s = time / 1000;
    let amp = 0.12;
    if (playing) {
      amp = calm.matches ? 0.35 : Math.max(0.08, (0.42 + 0.3 * sin(i * 0.9 + s * 2.3) + 0.28 * sin(i * 2.31 - s * 3.7)) * (0.62 + 0.38 * abs(sin(s * beat / 2))) * energy);
    }
    const r0 = R * 1.17, r1 = r0 + R * 0.19 * amp;
    ctx.strokeStyle = css(blend(c1, c2, (sin(a) + 1) / 2), playing ? 0.9 : 0.35);
    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(a) * r0, cy + sin(a) * r0);
    ctx.lineTo(cx + Math.cos(a) * r1, cy + sin(a) * r1);
    ctx.stroke();
  }

  // Диск із канавками
  const shade = ctx.createRadialGradient(cx, cy + R * 0.06, R * 0.9, cx, cy + R * 0.06, R * 1.12);
  shade.addColorStop(0, 'rgb(0 0 0 / 0.55)'); shade.addColorStop(1, 'rgb(0 0 0 / 0)');
  ctx.fillStyle = shade; ctx.beginPath(); ctx.arc(cx, cy, R * 1.12, 0, TAU); ctx.fill();
  ctx.fillStyle = '#0c0a09'; ctx.beginPath(); ctx.arc(cx, cy, R, 0, TAU); ctx.fill();
  ctx.lineWidth = Math.max(0.5, R * 0.006);
  for (let i = 0; i < 9; i++) {
    ctx.strokeStyle = `rgb(255 244 230 / ${i % 3 ? 0.06 : 0.12})`;
    ctx.beginPath(); ctx.arc(cx, cy, R * (0.69 + i * 0.034), 0, TAU); ctx.stroke();
  }
  if (ctx.createConicGradient) {
    const g = ctx.createConicGradient(0.6, cx, cy);
    [0, 0.5].forEach((o) => { g.addColorStop(o, 'rgb(255 255 255 / 0)'); g.addColorStop(o + 0.08, 'rgb(255 255 255 / 0.13)'); g.addColorStop(o + 0.16, 'rgb(255 255 255 / 0)'); });
    ctx.fillStyle = g; ctx.beginPath(); ctx.arc(cx, cy, R, 0, TAU); ctx.arc(cx, cy, R * 0.66, 0, TAU, true); ctx.fill();
  }

  // Обкладинка обертається разом із диском
  const rc = R * (big ? 0.65 : 0.79);
  ctx.save();
  ctx.translate(cx, cy); ctx.rotate(deck.angle);
  ctx.beginPath(); ctx.arc(0, 0, rc, 0, TAU); ctx.clip();
  if (cover.img && cover.img.complete && cover.img.naturalWidth) ctx.drawImage(cover.img, -rc, -rc, rc * 2, rc * 2);
  else {
    ctx.fillStyle = css(c1.map((v) => v * 0.75)); ctx.fillRect(-rc, -rc, rc * 2, rc * 2);
    ctx.fillStyle = css(c2.map((v) => v * 0.8)); ctx.beginPath(); ctx.arc(rc * 0.45, rc * 0.3, rc * 0.42, 0, TAU); ctx.fill();
  }
  ctx.restore();
  ctx.fillStyle = '#0c0a09'; ctx.beginPath(); ctx.arc(cx, cy, R * 0.055, 0, TAU); ctx.fill();

  // Дуга часу
  ctx.lineWidth = Math.max(2, R * 0.034);
  ctx.strokeStyle = 'rgb(255 255 255 / 0.12)'; ctx.beginPath(); ctx.arc(cx, cy, R * 1.075, 0, TAU); ctx.stroke();
  if (frac > 0) {
    const a = -Math.PI / 2 + TAU * frac;
    ctx.strokeStyle = css(c1); ctx.beginPath(); ctx.arc(cx, cy, R * 1.075, -Math.PI / 2, a); ctx.stroke();
    ctx.fillStyle = '#fff'; ctx.beginPath(); ctx.arc(cx + Math.cos(a) * R * 1.075, cy + sin(a) * R * 1.075, R * 0.045, 0, TAU); ctx.fill();
  }

  // Тонарм: лежить на канавці, а на паузі відходить убік
  const px = cx + R * 1.17, py = cy - R * 0.86;
  const rest = [cx + R * 1.24, cy + R * 0.42], start = [cx + R * 0.86, cy + R * 0.38], end = [cx + R * 0.64, cy + R * 0.27];
  const on = [start[0] + (end[0] - start[0]) * frac, start[1] + (end[1] - start[1]) * frac];
  const hx = rest[0] + (on[0] - rest[0]) * deck.arm, hy = rest[1] + (on[1] - rest[1]) * deck.arm;
  ctx.shadowColor = 'rgb(0 0 0 / 0.5)'; ctx.shadowBlur = R * 0.05; ctx.shadowOffsetY = R * 0.02;
  ctx.strokeStyle = '#d9d2c8'; ctx.lineWidth = R * 0.04; ctx.lineCap = 'round';
  ctx.beginPath(); ctx.moveTo(px, py); ctx.lineTo(hx, hy); ctx.stroke();
  const dx = hx - px, dy = hy - py, len = Math.hypot(dx, dy);
  ctx.strokeStyle = css(c1); ctx.lineWidth = R * 0.095;
  ctx.beginPath(); ctx.moveTo(hx, hy); ctx.lineTo(hx + (dx / len) * R * 0.11, hy + (dy / len) * R * 0.11); ctx.stroke();
  ctx.fillStyle = '#1a1614'; ctx.beginPath(); ctx.arc(px, py, R * 0.125, 0, TAU); ctx.fill();
  ctx.shadowColor = 'transparent'; ctx.shadowBlur = 0; ctx.shadowOffsetY = 0;
  ctx.strokeStyle = '#d9d2c8'; ctx.lineWidth = R * 0.03; ctx.stroke();
  ctx.fillStyle = '#d9d2c8'; ctx.beginPath(); ctx.arc(px, py, R * 0.045, 0, TAU); ctx.fill();
}
const coverReady = () => Boolean(S.spotify.title && cover.img?.complete && cover.img.naturalWidth);
function screenMusic(ctx, time) {
  const sp = S.spotify;
  if (!sp.linked || !sp.title) {
    ticks(ctx);
    put(ctx, sp.linked ? 'Музика мовчить' : 'Spotify', 120, 108, 21, INK, 600);
    put(ctx, sp.linked ? 'Увімкни трек у Spotify' : 'не підключено', 120, 136, 15, DIM);
    return;
  }
  const [a, b] = musicColors();
  const t = deck.slide, open = t < 0.5 ? 4 * t ** 3 : 1 - (2 - 2 * t) ** 3 / 2;
  if (open < 1) {
    const g = ctx.createLinearGradient(20, 20, 220, 160);
    g.addColorStop(0, css(a.map((v) => v * 0.52))); g.addColorStop(1, css(b.map((v) => v * 0.36)));
    ctx.fillStyle = g; ctx.fillRect(0, 0, 240, 240);
    const dark = ctx.createLinearGradient(0, 130, 0, 200);
    dark.addColorStop(0, 'rgb(12 9 7 / 0)'); dark.addColorStop(1, 'rgb(12 9 7 / 0.86)');
    ctx.fillStyle = dark; ctx.fillRect(0, 0, 240, 240);
    vinyl(ctx, 119.5, 82, 67, time, false);
  }
  if (open > 0) {
    // Обкладинка виростає з наклейки на платівці, підпис лишається на місці
    const r = 53 + 67 * open, cy = 82 + 38 * open;
    ctx.save();
    ctx.beginPath(); ctx.arc(120, cy, r, 0, TAU); ctx.clip();
    ctx.drawImage(cover.img, 120 - r, cy - r, r * 2, r * 2);
    ctx.restore();
    const shade = ctx.createLinearGradient(0, 92, 0, 170), tint = css(a.map((v) => v * 0.15), 0.88 * open);
    shade.addColorStop(0, css(a.map((v) => v * 0.15), 0)); shade.addColorStop(0.5, css(a.map((v) => v * 0.15), 0.44 * open)); shade.addColorStop(1, tint);
    ctx.fillStyle = shade; ctx.fillRect(0, 92, 240, 148);
    if (open === 1) {
      if (!sp.playing) { ctx.fillStyle = 'rgb(0 0 0 / 0.45)'; ctx.fillRect(0, 0, 240, 240); }
      ctx.lineWidth = 3.4; ctx.lineCap = 'round';
      ctx.strokeStyle = 'rgb(12 9 7 / 0.43)'; ctx.beginPath(); ctx.arc(120, 120, 117, 0, TAU); ctx.stroke();
      ctx.strokeStyle = css(a); ctx.beginPath(); ctx.arc(120, 120, 117, -Math.PI / 2, -Math.PI / 2 + TAU * clamp(spotifyPos() / (sp.duration_ms || 1), 0, 1)); ctx.stroke();
    }
  }
  if (!sp.playing) {
    ctx.fillStyle = 'rgb(12 9 7 / 0.7)'; ctx.beginPath(); ctx.arc(120, 82, 21, 0, TAU); ctx.fill();
    ctx.fillStyle = INK; ctx.fillRect(111, 73, 6, 19); ctx.fillRect(123, 73, 6, 19);
  }
  put(ctx, sp.title, 120, 173, 20, INK, 600, 'center', 190);
  put(ctx, sp.artist || '', 120, 194, 14.5, css(a.map((v) => v + (255 - v) * 0.45)), 500, 'center', 170);
  put(ctx, `${mmss(spotifyPos() / 1000)} / ${mmss((sp.duration_ms || 0) / 1000)}`, 120, 211, 14, DIM);
}

const visible = () => !document.hidden && (wide.matches || document.body.dataset.tab === 'lamp');
function currentGif() {
  if (S.screen !== 1) return '';
  return S.saver && S.media.some((m) => m.name === S.saver) ? S.saver : '';
}
function paintScreen(time = performance.now()) {
  const px = visible() ? sizeCanvas(screenCanvas) : 0;
  const gif = $('screenGif'), name = currentGif();
  gif.hidden = !name;
  if (name && gif.dataset.name !== name) { gif.dataset.name = name; gif.src = previewUrl(name); }
  if (!px || name) return;
  const ctx = screenCanvas.getContext('2d'), now = new Date();
  ctx.setTransform(px / 240, 0, 0, px / 240, 0, 0);
  ctx.fillStyle = '#050403'; ctx.fillRect(0, 0, 240, 240);
  if (S.screen === 3) screenTimer(ctx);
  else if (S.screen === 2) screenMusic(ctx, time);
  else if (S.screen === 1) screenHands(ctx, now);
  else screenClock(ctx, now);
}

/* Один цикл анімації на всю сторінку; спить, коли малювати нічого */
const vinylCanvas = $('vinyl');
let lastFrame = 0, lastSecond = 0;
function frame(time) {
  requestAnimationFrame(frame);
  if (document.hidden || time - lastFrame < 32) return;
  const dt = Math.min(0.1, (time - lastFrame) / 1000);
  lastFrame = time;
  const playing = Boolean(S.spotify.playing && S.spotify.title);
  const covered = coverReady() && (S.spView === 1 || (playing && time < deck.introUntil)), sliding = deck.slide !== (covered ? 1 : 0);
  if (sliding) deck.slide = calm.matches ? +covered : clamp(deck.slide + (covered ? dt / 0.56 : -dt / 0.82), 0, 1);
  const goal = playing && (deck.slide === 0 || document.body.dataset.tab === 'music') ? 1 : 0, swinging = abs(goal - deck.arm) > 0.004;
  deck.arm = swinging && !calm.matches ? deck.arm + (goal - deck.arm) * Math.min(1, dt * 5) : goal;
  if (playing && !calm.matches) deck.angle = (deck.angle + dt * 1.15) % TAU;
  const second = time - lastSecond > 1000;
  if (second) { lastSecond = time; everySecond(); }

  if (visible()) {
    const moving = !calm.matches && S.online !== false && modeById(S.mode)?.moving;
    if (moving || second || probeUntil > Date.now() || ringStale) { ringStale = false; drawRing(calm.matches ? 4000 : time); }
    if (second || (S.screen === 2 && (sliding || ((playing || swinging) && !calm.matches))) || (S.screen === 1 && !calm.matches)) paintScreen(time);
  }
  if (document.body.dataset.tab === 'music' && (second || swinging || (playing && !calm.matches))) {
    const px = sizeCanvas(vinylCanvas);
    if (px) {
      const ctx = vinylCanvas.getContext('2d');
      ctx.setTransform(px / 200, 0, 0, px / 200, 0, 0);
      ctx.clearRect(0, 0, 200, 200);
      vinyl(ctx, 96, 102, 70, time, true);
    }
  }
}
let ringStale = true;

function everySecond() {
  showSeek();
  showTimer();
}

/* ═════ Показ світла та екрана ═════ */

function showLight() {
  const off = S.mode === OFF, mode = modeById(S.mode);
  text('modeName', off ? 'Світло вимкнено' : mode?.name || 'Світло');
  const notes = [];
  if (S.tele.sleep_m > 0 && !off) notes.push(`вимкнеться через ${S.tele.sleep_m} хв`);
  if (S.tele.t !== undefined) notes.push(`у кімнаті ${num(S.tele.t, 1)}°`);
  const note = notes.join(', ');
  text('modeNote', note.charAt(0).toUpperCase() + note.slice(1));
  press($('powerBtn'), !off);
  $('powerBtn').setAttribute('aria-label', off ? 'Увімкнути світло' : 'Вимкнути світло');
  if (!held('brt')) { setRange('brt', S.brt); text('brtOut', S.brt + '%'); }
  all('#modeGrid button').forEach((b) => press(b, +b.dataset.mode === S.mode));
  $('colorPanel').hidden = S.mode !== CUSTOM;
  $('speedPanel').hidden = !mode?.moving || S.mode === SPOTIFY;
  press($('spLight'), S.mode === SPOTIFY);
  ringStale = true;
  tint();
}

function setMode(id) {
  if (id !== OFF) { S.lastLit = id; store.set('lit', id); }
  S.mode = id;
  hold('mode', 3000);
  showLight();
  paintScreen();
  tg()?.HapticFeedback?.selectionChanged?.();
  if (id === CUSTOM) sendColor();
  else cmd({ set_mode: id });
}

function ringPreview(id) {
  const stops = [];
  const comet = id === 8;                              // хвіст комети розтягуємо на все коло
  for (let i = 0; i <= 12; i++) stops.push(css(seen(comet ? pixel(id, i * 1.5, 18 / 11.5, 19, 19) : pixel(id, (i % 12) * 3, 2, 36, 36))));
  return `conic-gradient(${stops.join(',')})`;
}
function buildModes() {
  $('modeGrid').replaceChildren(...MODES.map((m) => {
    const disc = make('i');
    disc.style.setProperty('--ring', ringPreview(m.id));
    const b = make('button', { type: 'button', on: { click: () => setMode(m.id) } }, disc, m.name);
    b.dataset.mode = m.id;
    press(b, false);
    return b;
  }));
}
function repaintMode(id) {
  $('modeGrid').querySelector(`[data-mode="${id}"] i`)?.style.setProperty('--ring', ringPreview(id));
}

/* Свій колір: відтінок + насиченість + теплий білий діод */
const SWATCHES = [
  ['Бурштин', [255, 140, 20, 40]], ['Персик', [255, 120, 70, 30]], ['Рожевий', [255, 70, 150, 0]], ['Бузковий', [170, 90, 255, 0]],
  ['Небо', [60, 160, 255, 20]], ['Мʼята', [40, 230, 150, 20]], ['Лайм', [160, 255, 40, 0]], ['Тепле біле', [0, 0, 0, 255]],
];
function buildSwatches() {
  $('swatches').replaceChildren(...SWATCHES.map(([name, rgbw]) => {
    const b = make('button', { type: 'button', title: name, 'aria-label': name, on: { click: () => { S.rgbw = [...rgbw]; showColor(); sendColor(); } } });
    b.style.setProperty('--c', css(seen(rgbw)));
    return b;
  }));
}
function showColor() {
  const [r, g, b, w] = S.rgbw;
  const max = Math.max(r, g, b), d = max - Math.min(r, g, b);
  if (max > 0) {
    if (d > 0) {
      const h = max === r ? ((g - b) / d + 6) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
      setRange('hue', Math.round(h * 60) % 360);
    }
    setRange('sat', Math.round((d / max) * 100));
  }
  setRange('white', w);
  $('sat').style.setProperty('--pure', css(hsv($('hue').value / 360, 1, 1)));
  repaintMode(CUSTOM);
  if (S.mode === CUSTOM) { ringStale = true; tint(); }
}
function sendColor() {
  hold('rgbw'); hold('mode', 3000);
  S.mode = CUSTOM;
  store.set('rgbw', S.rgbw);
  const [custom_r, custom_g, custom_b, custom_w] = S.rgbw.map(Math.round);
  throttled('rgbw', () => cmd({ custom_r, custom_g, custom_b, custom_w }));
}
function onColor(ev) {
  const white = +$('white').value;
  let rgb = hsv($('hue').value / 360, $('sat').value / 100, 1);
  // Рухають біле на «чистому білому» діоді: кольорові діоди лишаються вимкненими
  if (ev.target.id === 'white' && !S.rgbw[0] && !S.rgbw[1] && !S.rgbw[2] && white > 0) rgb = [0, 0, 0];
  S.rgbw = [...rgb, white];
  paintRange(ev.target);
  $('sat').style.setProperty('--pure', css(hsv($('hue').value / 360, 1, 1)));
  repaintMode(CUSTOM);
  ringStale = true;
  tint();
  sendColor();
}

function showScreenChoice() {
  all('#screenSeg button').forEach((b) => press(b, +b.dataset.screen === S.screen));
}
function setScreen(id) {
  S.screen = id;
  hold('screen', 3000);
  showScreenChoice();
  paintScreen();
  cmd({ set_screen: id });
  if (id === 1 && !S.saver) toast('Гіфки ще немає, тож лампа показує годинник зі стрілками');
}

function showSleep() {
  const left = S.tele.sleep_m || 0;
  if (!held('sleep')) all('#sleepChips button').forEach((b) => press(b, left ? false : b.dataset.sleep === '0'));
  $('sleepNote').hidden = !left;
  if (left) text('sleepNote', `Світло згасне через ${left} ${plural(left, 'хвилину', 'хвилини', 'хвилин')}.`);
}
function showDnd() {
  press($('dndBtn'), S.dnd);
  $('dndBtn').title = S.dnd ? 'Не турбувати: увімкнено' : 'Не турбувати';
}
function showSound() {
  press($('muteBtn'), S.muted);
  $('muteBtn').setAttribute('aria-label', S.muted ? 'Увімкнути звук' : 'Вимкнути звук');
  icon($('muteIcon'), S.muted ? 'mute' : 'volume');
  check($('beepSwitch'), S.beep);
}
function showQueue(count) {
  const n = +count || 0;
  $('queueBanner').hidden = n === 0 || S.online !== false;
  text('queueCount', String(n));
}
function showOta(active, pct) {
  const p = clamp(+pct || 0, 0, 100);
  $('otaBanner').hidden = !active || p >= 100;
  text('otaPct', p + '%');
  $('otaBar').value = p;
}

/* ═════ Spotify ═════ */

const spotifyPos = () => {
  const sp = S.spotify, base = sp.progress_ms || 0;
  const now = sp.playing ? base + Date.now() - S.spotifyAt : base;
  return clamp(now, 0, sp.duration_ms || now);
};
let endAsked = '';

function applySpotify(sp) {
  if (!sp) return;
  if (held('spotify') && sp.title === S.spotify.title) sp = { ...sp, playing: S.spotify.playing };
  if (held('seek')) sp = { ...sp, progress_ms: spotifyPos() };
  S.spotify = sp;
  S.spotifyAt = Date.now();
  const url = /^https?:\/\//i.test(sp.cover_url || '') ? sp.cover_url : '';
  if (url !== cover.url) {
    const next = Boolean(cover.url);      // не перша пісня після відкриття сторінки
    cover.url = url;
    // Попередня обкладинка лишається на платівці, доки не прийде нова: диск ніколи не порожніє
    const show = (img) => {
      if (cover.url !== url) return;
      cover.img = img;
      $('aura').style.backgroundImage = img ? `url("${url.replace(/["\\\n]/g, '')}")` : 'none';
      if (img && next) deck.introUntil = performance.now() + 4300;
      ringStale = true;
      paintScreen();
      lastSecond = 0;
    };
    if (url) {
      const img = new Image();
      img.onload = () => show(img);
      img.onerror = () => show(null);
      img.src = url;
    } else show(null);
  }
  showSpotify();
  if (S.mode === SPOTIFY) { ringStale = true; tint(); }
  repaintMode(SPOTIFY);
}
function showSpotify() {
  const sp = S.spotify, state = !sp.linked ? 'off' : !sp.title ? 'idle' : sp.playing ? 'play' : 'pause';
  $('player').dataset.state = state;
  text('spTitle', state === 'off' ? 'Spotify не підключено' : state === 'idle' ? 'Музика мовчить' : sp.title);
  text('spArtist', state === 'off' ? 'Підключи свій акаунт, і на лампі закрутиться платівка з обкладинкою того, що грає.'
    : state === 'idle' ? 'Увімкни щось у Spotify на телефоні чи комп\'ютері, і платівка оживе.' : sp.artist || '');
  icon($('spPlayIcon'), state === 'play' ? 'pause' : 'play');
  $('spPlay').setAttribute('aria-label', state === 'play' ? 'Пауза' : 'Грати');
  text('setSpotify', sp.linked ? 'Підключено' : 'Не підключено');
  text('setSpotifyBtn', sp.linked ? 'Відключити' : 'Підключити');
  showSeek();
  if (S.screen === 2) paintScreen();
}
function showSpView() {
  all('#viewSeg button').forEach((b) => press(b, +b.dataset.viewStyle === S.spView));
  text('viewHint', S.spView === 1 ? 'Обкладинка лишається на весь екран, по краю йде час пісні.' : 'Нова пісня показує обкладинку на весь екран, а за мить вона лягає на платівку.');
  if (S.screen === 2) paintScreen();
}
function showSeek() {
  const sp = S.spotify, dur = sp.duration_ms || 0;
  if (!sp.title) return;
  const el = $('seek'), pos = spotifyPos();
  if (!held('seeking')) {
    el.max = dur || 1000;
    setRange('seek', Math.round(pos));
    text('spPos', mmss(pos / 1000));
  }
  text('spDur', mmss(dur / 1000));
  el.setAttribute('aria-valuetext', `${mmss(pos / 1000)} із ${mmss(dur / 1000)}`);
  // Трек дограв: один раз питаємо сервер, що далі
  if (sp.playing && dur && pos >= dur && endAsked !== sp.track_id) { endAsked = sp.track_id; setTimeout(refresh, 900); }
  else if (pos < dur) endAsked = '';
}
async function spotifyDo(name) {
  const sp = S.spotify;
  if (name === 'toggle') name = sp.playing ? 'pause' : 'play';
  if (name === 'play' || name === 'pause') {
    sp.progress_ms = spotifyPos();
    S.spotifyAt = Date.now();
    sp.playing = name === 'play';
    hold('spotify', 2500);
    showSpotify();
  }
  if (wsReady()) { wsSend({ action: 'spotify', action_name: name }); return; }
  try {
    const d = await api('/api/v5/spotify/action', { method: 'POST', body: { action: name } });
    applySpotify(d.state);
  } catch (err) { holds.delete('spotify'); toast(err.message); refresh(); }
}
function openExternal(url) {
  if (tg()?.initData && tg().openLink) tg().openLink(url);
  else location.href = url;
}
const connectSpotify = (btn) => act(btn, async () => {
  const d = await api('/api/v5/spotify/login');
  if (!d.auth_url && !d.url) throw new Error('На сервері ще не вказано ключі Spotify');
  openExternal(d.auth_url || d.url);
});
async function toggleSpotifyLink(btn) {
  if (!S.spotify.linked) { connectSpotify(btn); return; }
  if (!await ask({ title: 'Відключити Spotify?', text: 'Платівка зникне з лампи. Підключити знову можна будь-коли.', yes: 'Відключити', danger: true })) return;
  act(btn, async () => { await api('/api/v5/spotify/disconnect', { method: 'POST' }); applySpotify({ linked: false }); toast('Spotify відключено'); });
}

/* ═════ Гіфки ═════ */

const previewUrl = (name) => {
  const m = S.media.find((x) => x.name === name);
  return `/api/v5/media/preview/${encodeURIComponent(name)}?c=${m?.crc32_hex || ''}`;
};
let galleryKey = '';
function showGallery() {
  $('gifStop').hidden = !S.saver && !(S.tele.media_m > 0);
  $('galleryEmpty').hidden = S.media.length > 0;
  const key = JSON.stringify([S.saver, S.media.map((m) => [m.name, m.crc32_hex, m.title])]);
  if (key === galleryKey) return;
  galleryKey = key;
  $('gallery').replaceChildren(...S.media.map((m) => {
    const title = m.title || m.name, on = m.name === S.saver;
    const img = make('img', { src: previewUrl(m.name), alt: '', loading: 'lazy', decoding: 'async' });
    img.addEventListener('error', () => { img.hidden = true; });
    const disc = make('div', { className: 'disc' + (on ? ' on' : '') }, img);
    disc.style.setProperty('--ambi', css([m.ambi_r || 0, m.ambi_g || 0, m.ambi_b || 0], 0.45));
    const del = make('button', { type: 'button', className: 'round', title: 'Видалити', 'aria-label': `Видалити «${title}»`, on: { click: () => deleteGif(m, title, del) } }, svgIcon('trash'));
    const show = make('button', { type: 'button', className: 'btn', disabled: on, on: { click: () => showGif(m, show) } }, on ? 'На екрані' : 'Показати');
    return make('article', {}, disc, make('b', { title }, title), make('div', { className: 'actions' }, show, del));
  }));
}
const showGif = (m, btn) => act(btn, async () => {
  await api(`/api/v5/media/trigger/${encodeURIComponent(m.name)}?saver=true`, { method: 'POST' });
  S.saver = m.name;
  toast('Гіфка вже летить на лампу');
  setTimeout(() => setScreen(1), 0);
  galleryKey = '';
  showGallery();
});
async function deleteGif(m, title, btn) {
  if (!await ask({ title: `Видалити «${title}»?`, text: 'Повернути її не вийде, тільки завантажити знову.', yes: 'Видалити', danger: true })) return;
  act(btn, async () => {
    await api(`/api/v5/media/${encodeURIComponent(m.name)}`, { method: 'DELETE' });
    S.media = S.media.filter((x) => x.name !== m.name);
    if (S.saver === m.name) S.saver = '';
    showGallery();
    paintScreen();
  });
}

let gifObjectUrl = '';
function pickGif(file) {
  if (file && !/^image\/(gif|webp|png|jpe?g)$/.test(file.type)) { toast('Підійде GIF, WebP, PNG або JPG'); file = null; }
  if (file && file.size > 10 * 1024 * 1024) { toast('Файл більший за 10 МБ. Спробуй стиснути або обрізати.'); file = null; }
  if (gifObjectUrl) URL.revokeObjectURL(gifObjectUrl);
  gifObjectUrl = file ? URL.createObjectURL(file) : '';
  pickGif.file = file || null;
  $('gifPreview').hidden = !file;
  $('gifEmpty').hidden = Boolean(file);
  $('gifOptions').hidden = !file;
  if (file) {
    $('gifPreview').src = gifObjectUrl;
    $('gifName').value = file.name.replace(/\.[^.]+$/, '').slice(0, 28);
  } else {
    $('gifFile').value = '';
    $('gifPreview').removeAttribute('src');
  }
}
async function sendGif() {
  const file = pickGif.file;
  if (!file) return;
  const keep = $('gifTime').value === 'keep';
  const q = new URLSearchParams({ save_name: $('gifName').value.trim() || 'gif', set_as_saver: String(keep) });
  if (!keep) q.set('timer_min', $('gifTime').value);
  const form = new FormData();
  form.append('file', file);
  const btn = $('gifSend'), label = btn.textContent;
  btn.textContent = 'Готую кадри…';
  const done = await act(btn, () => api('/api/v5/media/upload?' + q, { method: 'POST', form }));
  btn.textContent = label;
  if (!done) return;
  pickGif(null);
  if (keep) setScreen(1);
  toast(S.online === false ? 'Збережено. Лампа покаже гіфку, коли з\'явиться на зв\'язку.' : 'Гіфка вже летить на лампу');
  refresh(true);
}

/* ═════ День: кімната ═════ */

const METRICS = {
  t: { name: 'Температура', unit: '°', digits: 1, step: [0.5, 1, 2, 5, 10] },
  h: { name: 'Вологість', unit: '%', digits: 0, step: [2, 5, 10, 20] },
  p: { name: 'Тиск', unit: ' мм', digits: 0, step: [1, 2, 5, 10, 20] },
};
const NS = 'http://www.w3.org/2000/svg';
const S_ = (tag, attrs, str) => {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  if (str !== undefined) el.textContent = str;
  return el;
};
function thin(points, limit = 260) {
  if (points.length <= limit) return points;
  const size = points.length / limit, out = [];
  for (let i = 0; i < limit; i++) {
    const part = points.slice(floor(i * size), Math.max(floor(i * size) + 1, floor((i + 1) * size)));
    const mean = (k) => part.reduce((s, p) => s + p[k], 0) / part.length;
    out.push({ ts: mean('ts'), t: mean('t'), h: mean('h'), p: mean('p') });
  }
  return out;
}
const DAYS_SHORT = ['нд', 'пн', 'вт', 'ср', 'чт', 'пт', 'сб'];
const when = (ts) => { const d = new Date(ts * 1000); return S.hours > 24 ? `${DAYS_SHORT[d.getDay()]} ${hhmm(d)}` : hhmm(d); };

function showChart() {
  const box = $('chart'), meta = METRICS[S.metric], key = S.metric;
  const pts = thin(S.climate.filter((p) => p && Number.isFinite(p[key])));
  all('#metrics button').forEach((b) => press(b, b.dataset.metric === key));
  box.replaceChildren();
  $('chartTable').hidden = pts.length < 2;
  if (pts.length < 2) { text('chartNote', 'Історія з\'явиться, коли лампа попрацює кілька хвилин.'); return; }
  const W = box.clientWidth || box.parentElement.clientWidth, H = 210;
  if (!W) return;
  const vals = pts.map((p) => p[key]);
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const step = meta.step.find((s) => (Math.max(hi - lo, s) / s) <= 4) || meta.step.at(-1);
  let y0 = floor(lo / step) * step, y1 = Math.ceil(hi / step) * step;
  if (y1 - y0 < step * 2) { y0 -= step; y1 += step; }
  const L = 4, R = 44, T = 14, B = 28, t0 = pts[0].ts, t1 = pts.at(-1).ts;
  const X = (ts) => L + ((ts - t0) / Math.max(1, t1 - t0)) * (W - L - R);
  const Y = (v) => T + (1 - (v - y0) / (y1 - y0)) * (H - T - B);

  const svg = S_('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', tabindex: '0', 'aria-label': `${meta.name}: від ${num(lo, meta.digits)} до ${num(hi, meta.digits)}${meta.unit}` });
  for (let v = y0; v <= y1 + 1e-6; v += step) {
    svg.append(S_('line', { class: 'grid', x1: L, x2: W - R + 4, y1: Y(v), y2: Y(v) }));
    svg.append(S_('text', { x: W, y: Y(v) + 4.5, 'text-anchor': 'end' }, num(v, step < 1 ? 1 : 0)));
  }
  // Підписи часу: рівні години або дні, з кроком під ширину
  const unit = S.hours > 24 ? 86400 : 3600;
  const every = Math.max(1, Math.ceil((t1 - t0) / unit / Math.max(2, floor((W - R) / 70)))) * unit;
  const zone = new Date().getTimezoneOffset() * 60;
  for (let ts = Math.ceil((t0 - zone) / every) * every + zone; ts <= t1; ts += every) {
    const x = X(ts);
    if (x < 18 || x > W - R - 6) continue;
    const d = new Date(ts * 1000);
    svg.append(S_('text', { x, y: H - 6, 'text-anchor': 'middle' }, S.hours > 24 ? `${DAYS_SHORT[d.getDay()]} ${d.getDate()}` : hhmm(d)));
  }
  // Лінія рветься там, де лампа була вимкнена
  const gap = Math.max(1800, ((t1 - t0) / pts.length) * 3);
  const runs = [[]];
  pts.forEach((p, i) => { if (i && p.ts - pts[i - 1].ts > gap) runs.push([]); runs.at(-1).push(p); });
  for (const run of runs) {
    const line = run.map((p, i) => `${i ? 'L' : 'M'}${X(p.ts).toFixed(1)} ${Y(p[key]).toFixed(1)}`).join('');
    if (run.length > 1) svg.append(S_('path', { class: 'area', d: `${line}L${X(run.at(-1).ts)} ${H - B}L${X(run[0].ts)} ${H - B}Z` }));
    svg.append(S_('path', { class: 'curve', d: run.length > 1 ? line : `${line}h.01`, 'stroke-linejoin': 'round' }));
  }
  const cross = S_('line', { class: 'cross', y1: T, y2: H - B, visibility: 'hidden' });
  const dot = S_('circle', { class: 'pt', r: 5, visibility: 'hidden' });
  svg.append(cross, dot);
  const tip = make('div', { className: 'tip', hidden: true });
  box.append(svg, tip);

  let at = pts.length - 1;
  const point = (i) => {
    at = clamp(i, 0, pts.length - 1);
    const p = pts[at], x = X(p.ts);
    cross.setAttribute('x1', x); cross.setAttribute('x2', x);
    dot.setAttribute('cx', x); dot.setAttribute('cy', Y(p[key]));
    [cross, dot].forEach((el) => el.setAttribute('visibility', 'visible'));
    tip.hidden = false;
    tip.textContent = `${num(p[key], meta.digits)}${meta.unit}, ${when(p.ts)}`;
    const half = tip.offsetWidth / 2;
    tip.style.left = clamp(x, half, W - half) + 'px';
  };
  const hide = () => { tip.hidden = true; [cross, dot].forEach((el) => el.setAttribute('visibility', 'hidden')); };
  const follow = (ev) => {
    const ts = t0 + ((ev.clientX - box.getBoundingClientRect().left - L) / (W - L - R)) * (t1 - t0);
    let best = 0;
    pts.forEach((p, i) => { if (abs(p.ts - ts) < abs(pts[best].ts - ts)) best = i; });
    point(best);
  };
  svg.addEventListener('pointermove', follow);
  svg.addEventListener('pointerdown', follow);
  svg.addEventListener('pointerleave', hide);
  svg.addEventListener('focus', () => { if (svg.matches(':focus-visible')) point(at); });
  svg.addEventListener('blur', hide);
  svg.addEventListener('keydown', (ev) => {
    const by = { ArrowLeft: -1, ArrowRight: 1, PageUp: -12, PageDown: 12 }[ev.key];
    if (by) { ev.preventDefault(); point(at + by); }
  });

  const low = pts[vals.indexOf(lo)], high = pts[vals.indexOf(hi)];
  text('chartNote', `Найменше ${num(lo, meta.digits)}${meta.unit} (${when(low.ts)}), найбільше ${num(hi, meta.digits)}${meta.unit} (${when(high.ts)}).`);
  if ($('chartTable').open) showTable();
}
function showTable() {
  const every = S.hours > 24 ? 6 * 3600 : 3600, rows = [];
  let last = -Infinity;
  for (const p of S.climate) if (p.ts - last >= every) { rows.push(p); last = p.ts; }
  const cell = (tag, s) => make(tag, {}, s);
  $('chartTable').querySelector('.table').replaceChildren(make('table', {},
    make('thead', {}, make('tr', {}, ...['Час', 'Темп.', 'Волог.', 'Тиск'].map((s) => cell('th', s)))),
    make('tbody', {}, ...rows.reverse().map((p) => make('tr', {}, cell('td', when(p.ts)), cell('td', num(p.t, 1) + '°'), cell('td', num(p.h) + '%'), cell('td', num(p.p)))))));
}

/* ═════ День: події ═════ */

const loadEvents = (lamp = S.lamp) => api('/api/v5/calendar/events').then((d) => {
  if (lamp && lamp !== S.lamp) return;                                      // поки чекали, вибрали іншу лампу: у неї свій календар
  S.events = d.events || [];
  S.calLinked = Boolean(d.is_linked);
  if (d.next_event !== undefined) S.next = d.next_event;
  showCalendarLink();
  showEvents();
  paintScreen();
}).catch(() => {});

function showCalendarLink() {
  $('calConnect').hidden = S.calLinked;
  text('setCal', S.calLinked ? 'Підключено' : 'Не підключено');
  text('setCalBtn', S.calLinked ? 'Відключити' : 'Підключити');
}
function dayTitle(d) {
  const today = new Date(), tomorrow = new Date(Date.now() + 864e5);
  if (isoDay(d) === isoDay(today)) return 'Сьогодні';
  if (isoDay(d) === isoDay(tomorrow)) return 'Завтра';
  return `${DAYS_LONG[d.getDay()].replace(/^./, (c) => c.toUpperCase())}, ${d.getDate()} ${MONTHS[d.getMonth()]}`;
}
function showEvents() {
  const list = $('events');
  if (!S.events.length) { list.replaceChildren(make('li', { className: 'none' }, 'Найближчими днями вільно.')); return; }
  const rows = [];
  let day = '';
  for (const ev of S.events) {
    const at = ev.start_ts ? new Date(ev.start_ts * 1000) : null;
    const title = at ? dayTitle(at) : 'Скоро';
    if (title !== day) { rows.push(make('li', { className: 'day' }, title)); day = title; }
    const name = ev.summary || 'Без назви';
    const del = ev.id ? make('button', { type: 'button', className: 'round', title: 'Видалити', 'aria-label': `Видалити «${name}»`, on: { click: () => deleteEvent(ev, del) } }, svgIcon('trash')) : null;
    rows.push(make('li', { className: ev.is_past ? 'past' : '' }, make('time', {}, ev.time || ev.start || ''), make('p', {}, name), del));
  }
  list.replaceChildren(...rows);
}
async function deleteEvent(ev, btn) {
  if (!await ask({ title: 'Видалити подію?', text: ev.summary || '', yes: 'Видалити', danger: true })) return;
  act(btn, async () => { await api(`/api/v5/calendar/events/${encodeURIComponent(ev.id)}`, { method: 'DELETE' }); await loadEvents(); });
}
async function connectCalendar(btn) {
  const d = await act(btn, () => api('/api/v5/calendar/login'));
  if (!d) return;
  if (d.auth_url || d.url) {
    const go = await ask({
      title: 'Вхід через Google',
      text: 'Google попередить, що не перевіряв цей додаток. Так і має бути: це сервер самої лампи, а не чужа програма. Натисни підкреслене «Перейти в додаток», а не кнопку «Повернутися». Якщо його не видно, спершу відкрий «Додатково». Далі дозволь доступ до подій.',
      yes: 'До Google',
    });
    if (go) openExternal(d.auth_url || d.url);
    return;
  }
  const url = await ask({
    title: 'Посилання на календар',
    text: 'Вхід через Google на сервері ще не налаштовано. Натомість можна вставити секретну адресу iCal: Google Календар, налаштування календаря, «Секретна адреса у форматі iCal».',
    yes: 'Підключити', input: 'https://…/basic.ics',
  });
  if (url) act(btn, async () => {
    const r = await api('/api/v5/calendar/ical', { method: 'POST', body: { url } });
    toast(`Календар підключено: ${r.events_count} ${plural(r.events_count, 'подія', 'події', 'подій')}`);
    loadEvents();
  });
}
async function toggleCalendar(btn) {
  if (!S.calLinked) { connectCalendar(btn); return; }
  if (!await ask({ title: 'Відключити календар?', text: 'Події з Google зникнуть з лампи. Додані тут залишаться.', yes: 'Відключити', danger: true })) return;
  act(btn, async () => { await api('/api/v5/calendar/disconnect', { method: 'POST' }); await loadEvents(); });
}

/* ═════ День: сон і таймер ═════ */

const WEEK = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Нд'];
function showAlarm() {
  check($('alarmSwitch'), S.alarm.enabled);
  if (!busy($('alarmTime'))) $('alarmTime').value = S.alarm.time;
  all('#alarmDays button').forEach((b, i) => press(b, S.alarm.days.includes(i)));
}
function showQuiet() {
  check($('quietSwitch'), S.quiet.enabled);
  if (!busy($('quietStart'))) $('quietStart').value = S.quiet.start;
  if (!busy($('quietEnd'))) $('quietEnd').value = S.quiet.end;
}
function showNightDim() { check($('nightDimSwitch'), S.nightDim); }
function saveAlarm(said) {
  hold('alarm', 3000);
  showAlarm();
  debounced('alarm', async () => {
    const d = await act(null, () => api('/api/v5/routine/alarm', { method: 'POST', body: S.alarm }));
    holds.delete('alarm');
    if (!d) { refresh(); return; }
    S.alarm = { enabled: d.enabled, time: d.time, days: d.days };
    showAlarm();
    if (said) toast(d.enabled ? `Розбуджу о ${d.time}` : 'Будильник вимкнено');
  }, 500);
}
function saveQuiet(said) {
  hold('quiet', 3000);
  showQuiet();
  debounced('quiet', async () => {
    const d = await act(null, () => api('/api/v5/routine/quiet-hours', { method: 'POST', body: S.quiet }));
    holds.delete('quiet');
    if (!d) { refresh(); return; }
    S.quiet = { enabled: d.enabled, start: d.start, end: d.end };
    showQuiet();
    if (said) toast(d.enabled ? `Тиша з ${d.start} до ${d.end}` : 'Тихі години вимкнено');
  }, 500);
}

const timerLeft = () => Math.max(0, Math.round(S.timer.paused || !S.timer.active ? S.timer.remaining_sec || 0 : (S.timerEnd - Date.now()) / 1000));
let timerMin = 25;
function applyTimer(t) {
  if (!t || held('timer')) return;
  S.timer = t;
  S.timerEnd = Date.now() + (t.remaining_sec || 0) * 1000;
  if (t.active) $('timerFold').open = true;
  showTimer();
}
function showTimer() {
  const t = S.timer, long = (sec) => (sec >= 3600 ? `${floor(sec / 3600)}:${pad(floor(sec / 60) % 60)}:${pad(floor(sec % 60))}` : mmss(sec));
  text('timerTime', long(t.active ? timerLeft() : timerMin * 60));
  text('timerBtn', t.active ? 'Зупинити' : 'Почати');
  $('timerChips').hidden = Boolean(t.active);
  text('timerNote', !t.active ? 'Для чаю, навчання чи духовки. У кінці лампа подзвонить.' : t.paused ? 'На паузі' : 'Відлік іде на екрані лампи');
}
async function toggleTimer(btn) {
  if (!S.timer.active && S.online === false) { toast('Лампа не на зв\'язку, таймер нікому рахувати'); return; }
  const d = await act(btn, () => api('/api/v5/timer', { method: 'POST', body: { minutes: S.timer.active ? 0 : timerMin } }));
  if (!d) return;
  holds.delete('timer');
  applyTimer(d.timer);
  hold('timer', 4000);
}

/* ═════ Перше налаштування ═════ */

function showSetup(s) {
  const left = [
    !s.telegram && ['Telegram-бот', 'Наведи камеру на код на екрані лампи: повідомлення, гіфки й голосові з телефона.'],
    !s.spotify && ['Spotify', 'Обкладинка пісні на екрані, світло в її кольорах.', connectSpotify],
    !s.calendar && ['Google Календар', 'Найближча справа перед очима.', connectCalendar],
  ].filter(Boolean);
  $('setup').hidden = s.hidden || !left.length || S.role === 'viewer';
  const key = left.map((r) => r[0]).join();
  if (showSetup.key === key) return;
  showSetup.key = key;
  $('setupList').replaceChildren(...left.map(([name, why, go]) => make('div', { className: 'row' },
    make('div', {}, make('b', {}, name), make('span', {}, why)),
    go ? make('button', { type: 'button', className: 'btn', 'aria-label': 'Підключити ' + name, on: { click: (e) => go(e.currentTarget) } }, 'Підключити') : null)));
}
async function hideSetup(btn) {
  if (await act(btn, () => api('/api/v5/setup/step/portal_tour', { method: 'POST', body: { status: 'done' } }))) $('setup').hidden = true;
}

/* ═════ Кілька ламп ═════ */

function showLamps() {
  const many = S.lamps.length > 1, current = S.lamps.find((l) => l.id === S.lamp) || S.lamps[0], key = JSON.stringify([S.lamp, S.lamps]);
  text('lampsTitle', many ? 'Лампи' : 'Лампа');
  if (showLamps.key === key) return;
  showLamps.key = key;
  $('lampName').hidden = many;
  $('lampPick').hidden = !many;
  text('lampName', current?.name || 'Лампа');
  $('lampPick').replaceChildren(...S.lamps.map((l) => make('option', { value: l.id, selected: l.id === S.lamp }, l.name)));
  $('lampList').replaceChildren(...S.lamps.map((l) => {
    const name = make('button', { type: 'button', className: 'btn', on: { click: () => renameLamp(l, name) } }, 'Назвати');
    const gone = many && l.id !== 'main' ? make('button', { type: 'button', className: 'round admin-only', 'aria-label': `Прибрати «${l.name}»`, title: 'Прибрати', on: { click: () => forgetLamp(l, gone) } }, svgIcon('trash')) : null;
    const whose = make('label', { className: 'row-body admin-only', hidden: true }, 'Чия', make('select', { id: 'whose-' + l.id, 'aria-label': `Чия лампа «${l.name}»`, on: { change: (e) => giveLamp(l, e.target) } }));
    return make('div', { className: 'row' }, make('div', {}, make('b', {}, l.name), make('span', { id: 'lamp-' + l.id }, '')), make('div', { className: 'stepper' }, name, gone), whose);
  }));
  loadLamps();
}
async function loadLamps() {
  const d = await api('/api/v5/lamps').catch(() => null);
  d?.lamps.forEach((l) => {
    const el = $('lamp-' + l.id);
    if (el) el.textContent = l.online ? 'На зв\'язку' : l.seen_ago == null ? 'Ще не з\'являлась' : `Немає зв'язку ${ago(l.seen_ago)}`;
    const whose = $('whose-' + l.id);
    if (!whose || !d.people) return;
    const people = [{ id: 'admin', name: 'Моя' }, ...d.people, { id: '', name: 'Ще нічия' }];
    whose.replaceChildren(...people.map((p) => make('option', { value: p.id, selected: p.id === l.person }, p.name)));
    whose.dataset.was = l.person;
    whose.parentElement.hidden = false;
  });
}
async function giveLamp(lamp, pick) {
  const person = pick.value, who = pick.selectedOptions[0].textContent;
  const d = await act(pick, () => api(`/api/v5/lamps/${lamp.id}/person`, { method: 'POST', body: { person } }));
  if (!d) { pick.value = pick.dataset.was; return; }
  pick.dataset.was = person;
  toast(person === 'admin' ? `«${lamp.name}» твоя` : person ? `«${lamp.name}» тепер для: ${who}` : `«${lamp.name}» ще нічия`);
  // Акаунти, підключені раніше, могли бути чужі: нова людина побачила б їхню музику й справи
  if (!person || person === 'admin' || !d.linked.length) return;
  if (await ask({ title: `Відключити ${d.linked.join(' і ')}?`, text: `«${lamp.name}» досі показує те, що підключили раніше. Якщо це не акаунт нової людини, краще відключити: свій вона підключить сама.`, yes: 'Відключити', no: 'Лишити' })) {
    if (await act(pick, () => api(`/api/v5/lamps/${lamp.id}/unlink`, { method: 'POST' }))) refresh();
  }
}
/* Щоб дані однієї лампи не лишалися на екрані іншої */
function clearLamp() {
  holds.clear();
  Object.assign(S, { online: null, lastSeen: null, tele: {}, climate: [], timer: { active: false }, events: [], next: null, calLinked: false, media: [] });
  applySpotify({ linked: false });
  showEvents();
  showCalendarLink();
  setLink('Шукаю лампу…', '');
  showTimer();
}
function pickLamp(id) {
  if (id === S.lamp) return;
  S.lamp = id;
  store.set('lampId', id);
  clearLamp();
  const old = ws;
  ws = null;
  old?.close();
  refresh(true).then(openSocket);
  loadEvents();
}
async function renameLamp(lamp, btn) {
  const name = await ask({ title: 'Як її назвати?', text: 'Назва допомагає розрізняти лампи в студії та сповіщеннях.', yes: 'Зберегти', input: 'Наприклад, Спальня', type: 'text', value: lamp.name, max: 32 });
  if (name && name !== lamp.name && await act(btn, () => api(`/api/v5/lamps/${lamp.id}/name`, { method: 'POST', body: { name } }))) refresh();
}
async function forgetLamp(lamp, btn) {
  if (!await ask({ title: `Прибрати «${lamp.name}»?`, text: 'Її історія та налаштування зникнуть. Якщо ця лампа знову вийде на зв\'язок, вона додасться як нова.', yes: 'Прибрати', danger: true })) return;
  if (!await act(btn, () => api(`/api/v5/lamps/${lamp.id}`, { method: 'DELETE' }))) return;
  if (S.lamp === lamp.id) pickLamp('main'); else refresh();
}

/* Захист: сервер сам перевіряє, що слабке місце, а що гаразд */
async function loadGuard() {
  if (S.role !== 'admin') return;
  const d = await api('/api/v5/admin/security').catch(() => null);
  $('guard').hidden = !d;
  if (d) $('guardList').replaceChildren(...d.checks.map((c) => make('li', { className: 'row' + (c.ok ? '' : ' bad') }, svgIcon(c.ok ? 'ok' : 'warn'), make('div', {}, make('b', {}, c.text), c.hint ? make('span', {}, c.hint) : null))));
}

/* ═════ Ще ═════ */

function showVoiceFields() {
  const own = $('ttsProvider').value !== 'edge';
  $('edgeRow').hidden = own;
  $('cloneRow').hidden = $('keyRow').hidden = !own;
}
function showPresets(list) {
  $('voicePresets').replaceChildren(...list.map((p) => {
    const name = p.title || p.name;
    const b = make('button', { type: 'button', on: { click: () => act(b, async () => { await api(`/api/v5/audio/preset/${encodeURIComponent(p.name)}/play`, { method: 'POST' }); toast('Лампа зараз це скаже'); }) } }, name);
    return b;
  }));
}
function ago(sec) {
  if (sec < 3600) return `${floor(sec / 60)} хв`;
  if (sec < 86400) return `${floor(sec / 3600)} год`;
  const d = floor(sec / 86400);
  return `${d} ${plural(d, 'день', 'дні', 'днів')}`;
}
/** Кілька запусків поспіль, що не прожили й 20 секунд: лампа каже, чому екран був чорний (BootJournal.h). */
function bootTrouble(boots) {
  const list = (boots || '').match(/[A-Z]\d/g) || [];
  const end = list.findIndex((b, i) => i > 0 && b[1] !== '0');
  const failed = list.slice(1, end < 0 ? list.length : end);
  if (failed.length < 2) return '';
  const times = `${failed.length} ${plural(failed.length, 'раз', 'рази', 'разів')} поспіль`;
  return failed.filter((b) => 'CW'.includes(b[0])).length * 2 > failed.length
    ? `Не могла запуститися ${times}`
    : `Живлення обривалося ${times}. Спробуй інший кабель або блок`;
}
function showFacts() {
  const t = S.tele, facts = [['Прошивка', (t.fw || '').replace(/^v/, '').replace(/-.*/, '') || 'невідомо']];
  if (t.rssi) facts.push(['Сигнал Wi-Fi', `${t.rssi > -60 ? 'сильний' : t.rssi > -72 ? 'добрий' : 'слабкий'} (${num(t.rssi)} дБм)`]);
  if (t.up) facts.push(['Працює без перерви', ago(t.up)]);
  const trouble = bootTrouble(t.boots);
  if (trouble) facts.push(['Останнє ввімкнення', trouble]);
  if (S.role === 'admin') {
    if (t.heap) facts.push(['Вільна пам\'ять', `${Math.round(t.heap / 1024)} КБ і ${num((t.psram_free || 0) / 1048576, 1)} МБ`]);
    if (t.chip_t) facts.push(['Температура чипа', num(t.chip_t) + '°']);
    if (t.rst) facts.push(['Останній перезапуск', t.rst]);
    facts.push(['Обривів зв\'язку', String(t.ws_rec || 0)]);
    if (t.fps) facts.push(['Плавність екрана', `${t.fps} ${plural(t.fps, 'кадр', 'кадри', 'кадрів')} за секунду, ${t.f_gap ? `пауза щонайбільше ${t.f_gap} мс` : `кадр ${num((t.f_ms || 0) + (t.p_ms || 0), 1)} мс`}`]);
    if (t.ota_err) facts.push(['Оновлення не встало', t.ota_err]);
  }
  const key = JSON.stringify(facts);
  if (showFacts.key === key) return;
  showFacts.key = key;
  $('facts').replaceChildren(...facts.map(([k, v]) => make('div', {}, make('dt', {}, k), make('dd', {}, v))));
}

async function togglePush(btn) {
  await act(btn, async () => {
    if (await Notification.requestPermission() !== 'granted') throw new Error('Браузер не дозволив сповіщення');
    const reg = await navigator.serviceWorker.ready;
    const { publicKey } = await api('/api/v5/push/vapid-key');
    if (!publicKey) throw new Error('Сервер ще готує ключ. Спробуй за хвилину.');
    const raw = atob((publicKey + '='.repeat((4 - (publicKey.length % 4)) % 4)).replace(/-/g, '+').replace(/_/g, '/'));
    const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: Uint8Array.from(raw, (c) => c.charCodeAt(0)) });
    await api('/api/v5/push/subscribe', { method: 'POST', body: sub.toJSON() });
    showPush(true);
    toast('Сповіщення увімкнено');
  });
}
function showPush(on) {
  text('setPush', on ? 'Увімкнено на цьому пристрої' : 'Повідомлять, коли зникне зв\'язок із лампою.');
  $('pushBtn').hidden = on;
}

const SYS = {
  reboot: ['Перезапустити лампу?', 'Світло згасне секунд на п\'ятнадцять.', 'Перезапустити'],
  start_ap: ['Увімкнути точку доступу?', 'Лампа відключиться від поточного Wi-Fi і створить свою мережу. Під\'єднайся до неї, щоб вибрати інший Wi-Fi.', 'Увімкнути'],
  clear_cache: ['Очистити картинки в пам\'яті?', 'Лампа завантажить заставку заново. Гіфки в студії залишаться.', 'Очистити'],
  rollback: ['Повернути попередню прошивку?', 'Лампа перезапуститься зі старішою версією.', 'Повернути'],
};
async function systemDo(action, btn) {
  const [title, body, yes] = SYS[action];
  if (!await ask({ title, text: body, yes, danger: action === 'rollback' })) return;
  act(btn, async () => { await api('/api/v5/system/action', { method: 'POST', body: { action } }); toast('Команду передано'); });
}
async function updateServer(btn) {
  const st = await act(btn, () => api('/api/v5/admin/server-update/status'));
  if (!st) return;
  if (!st.update_available) { toast('Уже найновіша версія'); return; }
  if (!await ask({ title: 'Є нова версія', text: st.remote_message || '', yes: 'Оновити' })) return;
  const ok = await act(btn, () => api('/api/v5/admin/server-update/apply', { method: 'POST' }));
  if (ok) { toast('Оновлюю. Сторінка відкриється знову за кілька секунд.'); setTimeout(() => location.reload(), 6000); }
}
function saveLeds(btn) {
  const n = (id, lo, hi) => clamp(parseInt($(id).value, 10) || 0, lo, hi);
  const bottom_count = n('ledBottom', 1, 60), back_count = n('ledBack', 0, 60), front_offset = n('ledOffset', 0, 59), max_ma = n('ledMa', 500, 2500), reversed = isChecked($('ledReverse'));
  S.bottom = bottom_count; S.back = back_count;
  hold('led', 5000);
  ringStale = true;
  act(btn, async () => { cmd({ set_led_topology: true, bottom_count, back_count, front_offset, reversed, max_ma }, 'Збережено в лампі'); });
}

/* ═════ Розділи ═════ */

const TABS = ['lamp', 'music', 'gifs', 'day', 'more'];
function openTab(name, scroll = true) {
  if (!TABS.includes(name)) name = 'lamp';
  document.body.dataset.tab = name;
  store.set('tab', name);
  all('.tabs button').forEach((b) => (b.dataset.tab === name ? b.setAttribute('aria-current', 'page') : b.removeAttribute('aria-current')));
  all('.view').forEach((v) => { v.hidden = v.dataset.view !== name; });
  if (scroll) scrollTo({ top: 0 });
  ringStale = true;
  lastSecond = 0;
  paintScreen();
  if (name === 'more' && signedIn) { loadLamps(); loadGuard(); }
  if (name === 'day') { showChart(); if (signedIn) { refresh(true); loadEvents(); } }
}

/* ═════ Події інтерфейсу ═════ */

function bind() {
  const on = (id, ev, fn) => $(id).addEventListener(ev, fn);
  all('.tabs button').forEach((b) => b.addEventListener('click', () => { tg()?.HapticFeedback?.selectionChanged?.(); openTab(b.dataset.tab); }));
  all('input[type="range"]').forEach((el) => { paintRange(el); el.addEventListener('input', () => paintRange(el)); });

  on('powerBtn', 'click', () => setMode(S.mode === OFF ? S.lastLit : OFF));
  on('brt', 'input', (e) => {
    S.brt = +e.target.value;
    hold('brt');
    text('brtOut', S.brt + '%');
    ringStale = true;
    tint();
    throttled('brt', () => cmd({ brt_pct: S.brt }));
  });
  on('speed', 'input', (e) => { S.speed = +e.target.value; hold('speed'); store.set('speed', S.speed); throttled('speed', () => cmd({ speed: S.speed })); });
  ['hue', 'sat', 'white'].forEach((id) => on(id, 'input', onColor));
  all('#screenSeg button').forEach((b) => b.addEventListener('click', () => setScreen(+b.dataset.screen)));
  all('#sleepChips button').forEach((b) => b.addEventListener('click', () => {
    const min = +b.dataset.sleep;
    all('#sleepChips button').forEach((x) => press(x, x === b));
    hold('sleep', 4000);
    cmd({ sleep: min }, min ? `Світло згасне за ${b.textContent}` : 'Таймер скасовано');
  }));
  on('dndBtn', 'click', async () => {
    S.dnd = !S.dnd; hold('dnd'); showDnd();
    const d = await act(null, () => api('/api/v5/dnd/toggle', { method: 'POST', body: { enabled: S.dnd } }));
    if (d) toast(S.dnd ? 'Не турбувати: лампа мовчить' : 'Лампа знову зі звуком');
    else { S.dnd = !S.dnd; showDnd(); }
  });

  on('msgForm', 'submit', (e) => {
    e.preventDefault();
    const msg = $('msgText').value.trim();
    if (!msg) { $('msgText').focus(); return; }
    cmd({ sender: 'Студія', msg }, 'Уже на екрані');
    $('msgText').value = '';
  });
  on('speakBtn', 'click', (e) => {
    const words = $('msgText').value.trim();
    if (!words) { $('msgText').focus(); return; }
    act(e.currentTarget, async () => {
      await api(`/api/v1/audio/tts?text=${encodeURIComponent(words)}`, { method: 'POST' });
      $('msgText').value = '';
      toast('Лампа зараз це скаже');
    });
  });

  all('[data-sp]').forEach((b) => b.addEventListener('click', () => spotifyDo(b.dataset.sp)));
  on('seek', 'input', (e) => { hold('seeking', 1500); text('spPos', mmss(e.target.value / 1000)); });
  on('seek', 'change', (e) => {
    const position_ms = +e.target.value;
    S.spotify.progress_ms = position_ms; S.spotifyAt = Date.now();
    holds.delete('seeking'); hold('seek', 2000);
    act(null, () => api('/api/v5/spotify/seek', { method: 'POST', body: { position_ms } }));
  });
  on('spLight', 'click', () => setMode(S.mode === SPOTIFY ? 0 : SPOTIFY));
  on('spShow', 'click', () => { setScreen(2); toast('Платівка на екрані лампи'); });
  all('#viewSeg button').forEach((b) => b.addEventListener('click', () => {
    S.spView = +b.dataset.viewStyle;
    hold('spView');
    showSpView();
    cmd({ sp_view: S.spView }, S.spView ? 'На лампі буде обкладинка' : 'На лампі буде платівка');
  }));
  on('spConnect', 'click', (e) => connectSpotify(e.currentTarget));
  on('setSpotifyBtn', 'click', (e) => toggleSpotifyLink(e.currentTarget));

  on('vol', 'input', (e) => { const volume = +e.target.value; hold('vol'); text('volOut', String(volume)); throttled('vol', () => cmd({ volume })); });
  on('muteBtn', 'click', () => { S.muted = !S.muted; hold('muted'); showSound(); cmd({ muted: S.muted }); });
  on('beepSwitch', 'click', () => { S.beep = !S.beep; hold('beep'); showSound(); cmd({ touch_beep: S.beep }); });

  on('gifFile', 'change', (e) => pickGif(e.target.files[0]));
  on('gifCancel', 'click', () => { pickGif(null); $('gifFile').click(); });
  on('gifForm', 'submit', (e) => { e.preventDefault(); sendGif(); });
  const drop = $('gifForm');
  ['dragenter', 'dragover'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add('over'); }));
  ['dragleave', 'drop'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove('over'); }));
  drop.addEventListener('drop', (e) => pickGif(e.dataTransfer.files[0]));
  on('gifStop', 'click', () => {
    cmd({ stop_media: true });
    if (S.saver) cmd({ clear_saver: true });
    S.saver = '';
    galleryKey = '';
    showGallery();
    setScreen(0);
  });

  all('#metrics button').forEach((b) => b.addEventListener('click', () => { S.metric = b.dataset.metric; showChart(); }));
  all('#rangeSeg button').forEach((b) => b.addEventListener('click', () => {
    S.hours = +b.dataset.hours;
    all('#rangeSeg button').forEach((x) => press(x, x === b));
    refresh(true);
  }));
  on('chartTable', 'toggle', () => { if ($('chartTable').open) showTable(); });

  $('evDate').value = $('evDate').min = isoDay(new Date());
  on('eventForm', 'submit', (e) => {
    e.preventDefault();
    const summary = $('evTitle').value.trim();
    if (!summary) { $('evTitle').focus(); return; }
    act(e.submitter, async () => {
      await api('/api/v5/calendar/events', { method: 'POST', body: { summary, time_str: $('evTime').value || '12:00', date_str: $('evDate').value || null } });
      $('evTitle').value = '';
      toast('Подію додано');
      await loadEvents();
    });
  });
  on('calConnect', 'click', (e) => connectCalendar(e.currentTarget));
  on('setCalBtn', 'click', (e) => toggleCalendar(e.currentTarget));

  $('alarmDays').replaceChildren(...WEEK.map((name, i) => make('button', { type: 'button', on: { click: () => {
    S.alarm.days = S.alarm.days.includes(i) ? S.alarm.days.filter((d) => d !== i) : [...S.alarm.days, i].sort();
    saveAlarm(false);
  } } }, name)));
  on('alarmSwitch', 'click', () => { S.alarm.enabled = !S.alarm.enabled; saveAlarm(true); });
  on('alarmTime', 'change', (e) => { if (e.target.value) { S.alarm.time = e.target.value; saveAlarm(S.alarm.enabled); } });
  on('nightDimSwitch', 'click', () => {
    S.nightDim = !S.nightDim; hold('nightDim'); showNightDim();
    cmd({ night_dim: S.nightDim }, S.nightDim ? 'Уночі екран тьмянітиме' : 'Екран світитиме на повну');
  });
  on('quietSwitch', 'click', () => { S.quiet.enabled = !S.quiet.enabled; saveQuiet(true); });
  on('quietStart', 'change', (e) => { if (e.target.value) { S.quiet.start = e.target.value; saveQuiet(S.quiet.enabled); } });
  on('quietEnd', 'change', (e) => { if (e.target.value) { S.quiet.end = e.target.value; saveQuiet(S.quiet.enabled); } });
  on('briefBtn', 'click', (e) => act(e.currentTarget, async () => {
    const d = await api('/api/v5/routine/morning-brief', { method: 'POST' });
    $('briefText').textContent = new DOMParser().parseFromString(String(d.brief || ''), 'text/html').body.textContent.trim();
    $('briefText').hidden = false;
  }));
  all('#timerChips button').forEach((b) => b.addEventListener('click', () => {
    timerMin = +b.dataset.min;
    all('#timerChips button').forEach((x) => press(x, x === b));
    showTimer();
  }));
  on('setupHide', 'click', (e) => hideSetup(e.currentTarget));
  on('timerBtn', 'click', (e) => toggleTimer(e.currentTarget));
  on('lampPick', 'change', (e) => pickLamp(e.target.value));

  const turn = (deg) => {
    deg = ((deg % 360) + 360) % 360;
    hold('angle');
    setRange('angle', deg);
    text('angleOut', deg + '°');
    throttled('angle', () => cmd({ screen_angle: deg }));
  };
  on('angle', 'input', (e) => turn(+e.target.value));
  all('[data-turn]').forEach((b) => b.addEventListener('click', () => turn(+$('angle').value + +b.dataset.turn)));

  on('voiceForm', 'input', () => hold('voice', 60000));
  on('ttsProvider', 'change', showVoiceFields);
  on('voiceForm', 'submit', (e) => {
    e.preventDefault();
    act(e.submitter, async () => {
      const provider = $('ttsProvider').value, own = provider !== 'edge';
      await api('/api/v5/audio/voice-config', { method: 'POST', body: {
        provider, voice_name: $('edgeVoice').value, voice_id: own ? $('cloneId').value.trim() : null, api_key: own ? $('cloneKey').value.trim() || null : null,
      } });
      $('cloneKey').value = '';
      holds.delete('voice');
      toast('Голос збережено');
    });
  });
  on('personaForm', 'input', () => hold('persona', 60000));
  on('personaForm', 'submit', (e) => {
    e.preventDefault();
    act(e.submitter, async () => {
      await api('/api/v5/ai/persona', { method: 'POST', body: { persona_name: $('aiName').value.trim() || 'Помічник', system_prompt: $('aiPrompt').value.trim(), temperature: 0.7 } });
      holds.delete('persona');
      toast('Характер збережено');
    });
  });
  on('aiTry', 'click', (e) => act(e.currentTarget, async () => {
    const d = await api('/api/v1/ai/briefing', { method: 'POST', body: { custom_note: '', speak: true } });
    $('aiAnswer').textContent = d.ai_forecast || d.screen_text || d.reply || 'Лампа вже говорить.';
    $('aiAnswer').hidden = false;
  }));
  on('pushBtn', 'click', (e) => togglePush(e.currentTarget));

  // Адміністратор
  on('queueClear', 'click', (e) => act(e.currentTarget, async () => { await api('/api/v5/queue/clear', { method: 'POST' }); showQueue(0); }));
  all('[data-sys]').forEach((b) => b.addEventListener('click', () => systemDo(b.dataset.sys, b)));
  on('srvUpdate', 'click', (e) => updateServer(e.currentTarget));
  on('srvBackup', 'click', (e) => act(e.currentTarget, async () => { await api('/api/v5/admin/backup-telegram', { method: 'POST' }); toast('Копію надіслано в Telegram'); }));
  on('srvHealth', 'click', (e) => act(e.currentTarget, async () => {
    const d = await api('/api/v5/admin/health-report');
    $('healthBox').textContent = typeof d.report === 'string' ? d.report.replace(/<[^>]+>/g, '') : JSON.stringify(d.report, null, 2);
    $('healthBox').hidden = false;
  }));
  on('pushTest', 'click', (e) => act(e.currentTarget, async () => {
    const { delivered_count: n } = await api('/api/v5/push/test', { method: 'POST' });
    toast(n ? `Надіслано на ${n} ${plural(n, 'пристрій', 'пристрої', 'пристроїв')}` : 'Ще ніхто не увімкнув сповіщення');
  }));
  on('ledFold', 'toggle', () => $('stage').classList.toggle('calibrating', $('ledFold').open));
  on('ledFold', 'input', () => hold('led', 60000));
  on('ledMa', 'input', (e) => text('ledMaOut', e.target.value));
  on('ledReverse', 'click', (e) => { hold('led', 60000); check(e.currentTarget, !isChecked(e.currentTarget)); });
  on('ledSave', 'click', (e) => saveLeds(e.currentTarget));
  on('silentForm', 'submit', (e) => {
    e.preventDefault();
    const message = $('silentText').value.trim();
    if (message) act(e.submitter, async () => { await api('/api/v5/admin/routine/silent-push', { method: 'POST', body: { message } }); $('silentText').value = ''; toast('Повідомлення надіслано без звуку'); });
  });
  on('birthdayBtn', 'click', async (e) => {
    const btn = e.currentTarget;
    const name = await ask({ title: 'Кого вітаємо?', text: 'Лампа засяє святково й напише «З днем народження, …!», а в Telegram прийде привітання.', yes: 'Привітати', input: 'Ім\'я, наприклад Оленку', type: 'text', value: store.get('birthday', ''), max: 18 });
    if (name) {
      store.set('birthday', name);
      act(btn, async () => { await api('/api/v5/admin/routine/birthday-celebration', { method: 'POST', body: { name } }); toast('Свято почалося'); });
    }
  });
  on('resetBtn', 'click', async (e) => {
    const btn = e.currentTarget;
    if (await ask({ title: 'Скинути тестові дані?', text: 'Spotify і Google Календар відключаться, а тестові події та історія клімату зникнуть назавжди. Гіфки, звуки й характер помічника залишаться.', yes: 'Скинути', danger: true })) {
      act(btn, async () => { await api('/api/v5/admin/sandbox-reset', { method: 'POST' }); toast('Готово, лампа як нова'); refresh(true); loadEvents(); });
    }
  });

  for (const id of ['logoutBtn', 'noLampOut']) on(id, 'click', () => act(null, async () => {
    await api('/api/v5/auth/logout', { method: 'POST' });
    try { Object.keys(localStorage).filter((k) => k.startsWith('lamp.')).forEach((k) => localStorage.removeItem(k)); } catch { /* немає доступу */ }
    location.reload();
  }));
  $('loginModal').addEventListener('cancel', (e) => e.preventDefault());
  on('loginForm', 'submit', async (e) => {
    e.preventDefault();
    const btn = e.submitter || $('loginForm').querySelector('button');
    btn.disabled = true;
    $('loginError').hidden = true;
    try {
      const res = await fetch('/api/v5/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ password: $('loginPwd').value }) });
      if (!res.ok) throw new Error(res.status === 429 ? 'Забагато спроб. Зачекай кілька хвилин.' : 'Пароль не підійшов');
      $('loginPwd').value = '';
      $('loginModal').close();
      enter();
    } catch (err) {
      $('loginError').textContent = err.message === 'Failed to fetch' ? 'Немає зв\'язку із сервером' : err.message;
      $('loginError').hidden = false;
      $('loginPwd').select();
    } finally { btn.disabled = false; }
  });

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) { clearTimeout(wsTimer); if (ws) { ws.close(); ws = null; } return; }
    ringStale = true;
    lastSecond = 0;
    wsDelay = 1500;
    if (signedIn) { refresh(); openSocket(); }
  });
  addEventListener('resize', () => { ringStale = true; lastSecond = 0; debounced('resize', showChart, 150); });
}

/* ═════ Старт ═════ */

async function enter() {
  signedIn = true;
  if (!await refresh(true)) { if (signedIn) { if (!S.noLamp) setLink('Немає зв\'язку із сервером', 'off'); setTimeout(enter, 5000); } return; }
  openSocket();
  loadEvents();
  loadGuard();
}

function loadTelegram() {
  return new Promise((done) => {
    const s = make('script', { src: 'https://telegram.org/js/telegram-web-app.js', async: true });
    s.onload = s.onerror = () => done();
    document.head.append(s);
  });
}

async function boot() {
  buildModes();
  buildSwatches();
  bind();
  showColor();
  setRange('speed', S.speed);
  const cached = store.get('state');
  if (cached) { applyState(cached); S.online = null; }
  showLight();
  showAlarm(); showQuiet(); showTimer(); showSpView(); showSpotify(); showCalendarLink(); showEvents(); showFacts(); showSound();
  openTab(store.get('tab', 'lamp'), false);
  setLink('Шукаю лампу…', '');
  requestAnimationFrame(frame);
  document.fonts?.ready.then(() => { lastSecond = 0; });

  const canPush = 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window && !inTelegram;
  $('pushRow').hidden = !canPush;
  if ('serviceWorker' in navigator && !inTelegram) {
    navigator.serviceWorker.register('/sw.js').then(async (reg) => { if (canPush) showPush(Boolean(await reg.pushManager.getSubscription())); }).catch(() => {});
  }

  if (inTelegram) {
    await loadTelegram();
    const app = tg();
    if (app?.initData) {
      app.ready(); app.expand();
      app.setHeaderColor?.('#1b1714'); app.setBackgroundColor?.('#1b1714'); app.setBottomBarColor?.('#1b1714');
      app.disableVerticalSwipes?.();
      $('logoutBtn').hidden = $('noLampOut').hidden = true;
      try {
        await api('/api/v5/auth/tg-webapp', { method: 'POST', body: { init_data: app.initData } });
      } catch (err) { setLink(err.message, 'off'); return; }
    }
  }
  enter();
  // Сокет сам приносить зміни; рідке опитування ловить «лампа зникла» і час без сокета
  setInterval(() => {
    if (document.hidden || !signedIn) return;
    if (wsReady()) wsSend({ action: 'get_state' });
    else { refresh(); openSocket(); }
  }, 20000);
  setInterval(() => { if (!document.hidden && signedIn) loadEvents(); }, 120000);
}
boot();
