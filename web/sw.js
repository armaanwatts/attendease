/* Application-shell caching only. API data is never cached by the service worker. */
const VERSION = 'attendease-shell-v13-teacher-invitations-selfie-review';
const ASSETS = ['/', '/static/styles.css', '/static/simple.css', '/static/app.js', '/manifest.json', '/static/logo-mark.webp', '/static/icon-192.png', '/static/icon-512.png'];
self.addEventListener('install', event => {
  event.waitUntil(caches.open(VERSION).then(cache=>cache.addAll(ASSETS)).then(()=>self.skipWaiting()));
});
self.addEventListener('activate', event => {
  event.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(k=>k!==VERSION).map(k=>caches.delete(k)))).then(()=>self.clients.claim()));
});
self.addEventListener('fetch', event => {
  const req=event.request;
  if (req.method!=='GET') return;
  const url=new URL(req.url);
  if (url.origin!==self.location.origin || url.pathname.startsWith('/api/')) return;
  if (url.pathname==='/' || url.pathname==='/index.html') {
    event.respondWith(fetch(req).catch(()=>caches.match('/')));
  } else if (ASSETS.includes(url.pathname)) {
    event.respondWith(fetch(req).then(response=>{
      if(response.ok){const clone=response.clone();event.waitUntil(caches.open(VERSION).then(cache=>cache.put(req,clone)));}
      return response;
    }).catch(()=>caches.match(req)));
  }
});
