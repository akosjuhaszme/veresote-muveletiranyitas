/* VeresÖTE Műveletirányítás – service worker.
 *
 * A felület és a térképcsempék minden eszközön gyorsítótárazhatók. Személyes bevetési API-adatot
 * csak adminisztrátor által kijelölt irányítógép tárolhat, és csak a szerver által adott,
 * legfeljebb 12 órás engedély lejártáig. Módosító kérést (POST/PATCH/DELETE) nem tárol.
 * Kijelentkezéskor, a belépési oldalon és az engedély visszavonásakor az API-másolat törlődik.
 */
"use strict";

const SHELL = "zsar-shell-v1";
const API = "zsar-api-v2";
const TILES = "zsar-tiles-v1";
const META = "zsar-meta-v1";
const MAX_TILES = 3000;
const API_BLOCKED_KEY = "/__sw/api-blocked-until";

// csak ezek az olvasó végpontok kerülnek a helyi másolatba (a többi mindig a hálózatról jön)
const API_CACHEABLE = [
  /^\/api\/auth\/me$/,
  /^\/api\/status$/,
  /^\/api\/missions$/,
  /^\/api\/missions\/\d+$/,
  /^\/api\/missions\/\d+\/(live|tracks|coverage|alerts|log)$/,
  /^\/api\/drone\/streams$/,
  /^\/api\/w3w\/status$/,
];
const TILE_HOSTS = /(^|\.)(tile\.openstreetmap\.org|tile\.opentopomap\.org|arcgisonline\.com|arcgis\.com|maps\.eox\.at|lechnerkozpont\.hu)$/;
const CDN_HOSTS = /^(unpkg\.com|cdn\.jsdelivr\.net)$/;
let apiStoreBlockedUntil = 0;
const corsFailedHosts = new Set();

async function readApiStoreBlock() {
  if (apiStoreBlockedUntil !== 0) return apiStoreBlockedUntil;
  try {
    const meta = await caches.open(META);
    const marker = await meta.match(API_BLOCKED_KEY);
    if (marker) {
      const timestamp = Number(await marker.text());
      if (Number.isFinite(timestamp) && timestamp > 0) apiStoreBlockedUntil = timestamp;
    }
  } catch (err) {
    console.warn("API-gyorsítótár blokkolásának olvasása sikertelen:", err);
  }
  return apiStoreBlockedUntil;
}

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => {
  e.waitUntil((async () => {
    const keep = new Set([SHELL, API, TILES, META]);
    for (const k of await caches.keys()) if (!keep.has(k)) await caches.delete(k);
    await self.clients.claim();
  })());
});

self.addEventListener("message", (e) => {
  // kijelentkezés / belépési oldal: a helyi adatmásolat törlése
  if (e.data && e.data.type === "clear-data") {
    apiStoreBlockedUntil = Date.now() + 15000;
    e.waitUntil((async () => {
      const meta = await caches.open(META);
      await Promise.all([
        caches.delete(API),
        meta.put(API_BLOCKED_KEY, new Response(String(apiStoreBlockedUntil), {
          headers: {"Content-Type": "text/plain"}
        })),
      ]);
    })());
  }
});

async function networkFirst(req, cacheName, {mark = false, store = true} = {}) {
  const cache = await caches.open(cacheName);
  let hit = await cache.match(req, {ignoreVary: true});
  if (mark) {
    if (hit && !(Number(hit.headers.get("X-Offline-Allow")) > Date.now() / 1000)) {
      await cache.delete(req);
      hit = null;
    }
  }

  let timeout;
  let res;
  if (hit) {
    try {
      // időkorlát Promise.race-szel: navigációs kérést (mode "navigate") nem szabad RequestInit-tel újraépíteni
      res = await Promise.race([fetch(req), new Promise((_, reject) => {
        timeout = setTimeout(() => reject(new Error("Időtúllépés (8 s)")), 8000);
      })]);
    } catch (err) {
      clearTimeout(timeout);
      if (mark) return markedOfflineHit(hit);
      return hit;
    }
  } else {
    res = await fetch(req);
  }
  clearTimeout(timeout);

  if (!mark) {
    if ([502, 503, 504].includes(res.status)) {
      const hit = await cache.match(req, {ignoreVary: true});
      if (hit) return hit;
    }
    if (store && res.ok) {
      try { await cache.put(req, res.clone()); } catch (err) { console.warn("Shell-cache mentése sikertelen:", err); }
    }
    return res;
  }

  if (res.status === 401 || res.status === 403) {
    await caches.delete(API);
    return res;
  }
  if (res.status === 200) {
    const allow = res.headers.get("X-Offline-Allow");
    const expires = Number(allow);
    if (allow === null) {
      await caches.delete(API);
    } else if (Number.isFinite(expires) && expires > Date.now() / 1000) {
      if (Date.now() >= await readApiStoreBlock()) {
        try { await cache.put(req, res.clone()); } catch (err) { console.warn("API-gyorsítótár mentése sikertelen:", err); }
      }
    } else {
      await cache.delete(req);
    }
    return res;
  }
  if ([502, 503, 504].includes(res.status)) {
    const hit = await cache.match(req, {ignoreVary: true});
    if (hit && Number(hit.headers.get("X-Offline-Allow")) > Date.now() / 1000) {
      return markedOfflineHit(hit);
    }
    if (hit) await cache.delete(req);
  }
  return res;
}

async function markedOfflineHit(hit) {
  const headers = new Headers(hit.headers);
  headers.set("X-Offline-Cache", "1");
  headers.set("X-Offline-Date", hit.headers.get("date") || "");
  return new Response(await hit.blob(), {status: hit.status, statusText: hit.statusText, headers});
}

async function cacheFirst(req, cacheName) {
  const cache = await caches.open(cacheName);
  const hit = await cache.match(req);
  if (hit) return hit;
  const res = await fetch(req);
  if (res.ok || res.type === "opaque") {
    try {
      await cache.put(req, res.clone());
      const url = new URL(req.url);
      if (url.origin === self.location.origin && url.pathname.startsWith("/static/")) {
        try {
          for (const entry of await cache.keys()) {
            const entryUrl = new URL(entry.url);
            if (entryUrl.origin === url.origin
              && entryUrl.pathname === url.pathname
              && entryUrl.search !== url.search) {
              await cache.delete(entry);
            }
          }
        } catch (err) { console.warn("Shell-cache verzióinak törlése sikertelen:", err); }
      }
    } catch (err) { console.warn("Statikus gyorsítótár mentése sikertelen:", err); }
  }
  return res;
}

let tilePuts = 0;
async function tile(req) {
  const cache = await caches.open(TILES);
  const hostname = new URL(req.url).hostname;
  if (corsFailedHosts.has(hostname)) {
    try {
      return await fetch(req);
    } catch (fallbackErr) {
      const hit = await cache.match(req);
      if (hit) return hit;
      throw fallbackErr;
    }
  }
  try {
    const res = await fetch(new Request(req.url, {
      mode: "cors",
      credentials: "omit",
      referrer: req.referrer,
      referrerPolicy: req.referrerPolicy,
    }));
    if (res.ok && res.type !== "opaque") {
      try {
        await cache.put(req, res.clone());
        if (++tilePuts % 100 === 0) {  // időnként a legrégebbieket kidobjuk
          const keys = await cache.keys();
          for (const k of keys.slice(0, Math.max(0, keys.length - MAX_TILES))) await cache.delete(k);
        }
      } catch (err) {
        console.warn("Térképcsempe gyorsítótárazása sikertelen:", err);
      }
    }
    return res;
  } catch {
    try {
      const res = await fetch(req);
      corsFailedHosts.add(hostname);
      return res;
    } catch (fallbackErr) {
      const hit = await cache.match(req);
      if (hit) return hit;
      throw fallbackErr;
    }
  }
}

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);

  if (url.origin === self.location.origin) {
    if (req.mode === "navigate" && url.pathname === "/") {
      e.respondWith(networkFirst(req, SHELL));
    } else if (url.pathname.startsWith("/static/") && url.searchParams.has("v")) {
      e.respondWith(cacheFirst(req, SHELL));
    } else if (API_CACHEABLE.some((re) => re.test(url.pathname)) && !url.searchParams.has("since")) {
      e.respondWith(networkFirst(req, API, {mark: true}));
    }
    return;  // minden más (belépés, feltöltés, képek, hang, HLS) a megszokott módon, tárolás nélkül
  }
  if (CDN_HOSTS.test(url.hostname)) e.respondWith(cacheFirst(req, SHELL));
  else if (TILE_HOSTS.test(url.hostname)) e.respondWith(tile(req));
});
