/* Receptgyűjtemény — service worker.
   Ettől indul el az oldal internet nélkül is, miután egyszer megnyitottad.

   Stratégia:
   - maga az oldal (index.html): előbb a hálózat, offline a gyorsítótár
     (így a tárhelyre feltöltött új változat azonnal látszik, ha van net),
   - saját fájlok (ikon, manifest): előbb a gyorsítótár, háttérben frissül,
   - távoli receptfotók: ami egyszer megjelent, utána offline is látszik.

   A VERSION emelésével minden régi gyorsítótár eldobható. */
const VERSION = 'v1';
const SHELL = 'receptek-shell-' + VERSION;
const IMAGES = 'receptek-kepek-' + VERSION;
const MAX_IMAGES = 150;

const SHELL_FILES = [
  './',
  './index.html',
  './manifest.json',
  './icons/icon-192.png',
  './icons/icon-512.png',
  './icons/icon-512-maskable.png',
  './icons/apple-touch-icon.png'
];

self.addEventListener('install', event => {
  event.waitUntil((async () => {
    const cache = await caches.open(SHELL);
    // allSettled: egyetlen hiányzó fájl ne akassza meg a telepítést
    await Promise.allSettled(SHELL_FILES.map(f => cache.add(new Request(f, { cache: 'reload' }))));
    await self.skipWaiting();
  })());
});

self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(
      keys.filter(k => k.startsWith('receptek-') && k !== SHELL && k !== IMAGES)
          .map(k => caches.delete(k))
    );
    await self.clients.claim();
  })());
});

self.addEventListener('fetch', event => {
  const req = event.request;
  if (req.method !== 'GET') return;
  let url;
  try { url = new URL(req.url); } catch (e) { return; }
  if (url.protocol !== 'http:' && url.protocol !== 'https:') return;

  if (req.mode === 'navigate') {
    event.respondWith(oldalHalozatElsokent(req));
  } else if (url.origin === self.location.origin) {
    event.respondWith(sajatFajl(req));
  } else if (req.destination === 'image') {
    event.respondWith(tavoliKep(req));
  }
});

async function oldalHalozatElsokent(req) {
  const cache = await caches.open(SHELL);
  try {
    const fresh = await fetch(req);
    if (fresh && fresh.ok) cache.put('./index.html', fresh.clone());
    return fresh;
  } catch (e) {
    return (await cache.match(req)) ||
           (await cache.match('./index.html')) ||
           new Response('<h1>Nincs internet, és még nincs letöltött példány.</h1>',
                        { status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8' } });
  }
}

async function sajatFajl(req) {
  const cache = await caches.open(SHELL);
  const hit = await cache.match(req);
  if (hit) {
    fetch(req).then(r => { if (r && r.ok) cache.put(req, r); }).catch(() => {});
    return hit;
  }
  try {
    const fresh = await fetch(req);
    if (fresh && fresh.ok) cache.put(req, fresh.clone());
    return fresh;
  } catch (e) {
    return new Response('', { status: 504 });
  }
}

async function tavoliKep(req) {
  const cache = await caches.open(IMAGES);
  const hit = await cache.match(req);
  const halozat = fetch(req).then(async r => {
    // opaque válasz (más domainről jövő kép) is eltehető
    if (r && (r.ok || r.type === 'opaque')) {
      await cache.put(req, r.clone());
      nyesd(cache, MAX_IMAGES);
    }
    return r;
  }).catch(() => null);
  return hit || (await halozat) || new Response('', { status: 504 });
}

async function nyesd(cache, max) {
  const keys = await cache.keys();
  if (keys.length <= max) return;
  for (const k of keys.slice(0, keys.length - max)) await cache.delete(k);
}
