/*
 * Opens the shots website with no signal. It keeps only the app's own files;
 * the shots are kept, and deleted on signing out, by the page (ui/src/site).
 * build.mjs fills in the two names below.
 */
const VERSION = __VERSION__;
const FILES = __FILES__;
const APP = 'shots-app-';

self.addEventListener('install', (event) => {
  const fresh = FILES.map((file) => new Request(file, { cache: 'reload' }));
  event.waitUntil(
    caches
      .open(APP + VERSION)
      .then((cache) => cache.addAll(fresh))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((names) => names.filter((name) => name.startsWith(APP) && name !== APP + VERSION))
      .then((old) => Promise.all(old.map((name) => caches.delete(name))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const { method, url } = event.request;
  const { origin, pathname } = new URL(url);
  // Everything else, the shots above all, goes to the website as if this were not here.
  if (method !== 'GET' || origin !== self.location.origin || !FILES.includes(pathname)) return;
  event.respondWith(
    caches
      .open(APP + VERSION)
      .then((cache) => cache.match(pathname))
      .then((kept) => kept ?? fetch(event.request))
  );
});
