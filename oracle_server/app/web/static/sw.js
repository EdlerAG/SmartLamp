// Студія лампи: офлайн-оболонка та сповіщення. Версію й відбиток файлів підставляє сервер.
const APP_VERSION = '{{APP_VERSION}}';
const CACHE_NAME = 'lamp-{{ASSET_VERSION}}';
const SHELL = [
  '/',
  '/static/portal.css?v={{ASSET_VERSION}}',
  '/static/portal.js?v={{ASSET_VERSION}}',
  '/static/fonts/onest.woff2',
  '/manifest.json',
  '/static/icon-192.png',
  '/static/icon-192.svg',
];

self.addEventListener('install', (evt) => {
  evt.waitUntil(caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (evt) => {
  evt.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((key) => key !== CACHE_NAME).map((key) => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (evt) => {
  const url = new URL(evt.request.url);
  if (evt.request.method !== 'GET' || url.origin !== location.origin) return;

  // Файли з відбитком у адресі не змінюються: спершу кеш
  if (url.pathname.startsWith('/static/') || url.pathname === '/manifest.json') {
    evt.respondWith(caches.match(evt.request).then((hit) => hit || fetch(evt.request)));
    return;
  }

  // Головна сторінка: спершу мережа, без неї остання збережена
  if (evt.request.mode === 'navigate' && url.pathname === '/') {
    evt.respondWith(fetch(evt.request).catch(async () => (await caches.match('/')) || Response.error()));
  }
});

self.addEventListener('push', (evt) => {
  let data = {};
  try { data = evt.data ? evt.data.json() : {}; } catch (_) { data = { body: evt.data.text() }; }
  evt.waitUntil(self.registration.showNotification(data.title || 'Лампа', {
    body: data.body || '',
    icon: '/static/icon-192.png',
    badge: '/static/icon-192.png',
    data: data.url || '/',
    tag: data.tag || 'lamp',
    renotify: true,
  }));
});

self.addEventListener('notificationclick', (evt) => {
  evt.notification.close();
  evt.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((open) => {
      const page = open.find((client) => 'focus' in client);
      return page ? page.focus() : self.clients.openWindow(evt.notification.data || '/');
    })
  );
});
