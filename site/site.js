/* Рахує відвідування без cookies. Що саме зберігається, видно в stats/stats.py.
 * ?v=назва   мітка в посиланні для вакансії
 * ?me        цей пристрій більше не рахувати, ?me=0 знову рахувати */
'use strict';
(() => {
  /* Живі блоки вантажимо, лише коли до них майже догортали. data-js="назва" бере /js/назва.js */
  const load = (box, n = 0) => import(`/js/${box.dataset.js}.js${n ? '?' + n : ''}`).catch(() => n < 3 && setTimeout(load, 2000 * (n + 1), box, n + 1));
  const near = new IntersectionObserver(list => list.forEach(x => {
    if (!x.isIntersecting) return;
    near.unobserve(x.target);
    load(x.target);
  }), { rootMargin: '600px' });
  document.querySelectorAll('[data-js]').forEach(x => near.observe(x));

  const q = new URLSearchParams(location.search), uk = document.documentElement.lang === 'uk';
  try {
    if (q.get('me') === '0') localStorage.removeItem('me');
    else if (q.has('me')) {
      localStorage.setItem('me', '1');
      document.querySelector('footer p').textContent = uk ? 'Готово: цей пристрій більше не рахується.' : 'Done: this device is no longer counted.';
      document.querySelector('footer').scrollIntoView();
    }
    if (localStorage.getItem('me')) return;
  } catch { /* сховище вимкнено, тоді просто рахуємо */ }

  const v = q.get('v') || '';
  if (v) {                                             /* далі адресу можна пересилати вже без мітки */
    q.delete('v');
    history.replaceState(null, '', location.pathname + (String(q) ? '?' + q : '') + location.hash);
    for (const a of document.querySelectorAll('a[href^="/"]:not([download])')) a.href = a.getAttribute('href') + '?v=' + encodeURIComponent(v);
  }
  let from = '';
  try { from = new URL(document.referrer).hostname; } catch { /* зайшли напряму */ }
  if (from === location.hostname) from = '';

  const sent = new Set();
  const seen = e => {
    if (e !== 'bye' && sent.has(e)) return;
    sent.add(e);
    navigator.sendBeacon('/seen', JSON.stringify({ e, p: location.pathname, r: from, v }));
  };
  seen('open');
  addEventListener('seen', e => seen(e.detail));
  addEventListener('visibilitychange', () => { if (document.hidden) seen('bye'); });
  addEventListener('click', e => {
    const a = e.target.closest?.('a[href]');
    if (!a) return;
    if (a.hasAttribute('download')) seen('pdf');
    else if (a.hostname === 'github.com') seen('github');
    else if (a.hostname.endsWith('linkedin.com')) seen('linkedin');
  });

  /* Проєкт «подивилися», якщо він дві секунди був посередині екрана */
  const timers = new Map();
  const eye = new IntersectionObserver(list => list.forEach(({ target, isIntersecting }) => {
    clearTimeout(timers.get(target));
    if (isIntersecting) timers.set(target, setTimeout(() => { eye.unobserve(target); seen(target.id); }, 2000));
  }), { rootMargin: '-50% 0px -50% 0px' });
  document.querySelectorAll('.project[id]').forEach(p => eye.observe(p));
})();
