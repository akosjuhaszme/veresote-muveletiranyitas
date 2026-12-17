/* VeresÖTE Műveletirányítás – frontend (Leaflet + Geoman + Turf, build-lépés nélkül) */
"use strict";

// ---------------------------------------------------------------- segédek
const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));

const pollIntervalIds = [];

function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k === "style") e.style.cssText = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) if (c != null && c !== false) e.append(c.nodeType ? c : document.createTextNode(c));
  return e;
}

const TZ = "Europe/Budapest";
const fmtTime = (ts) => ts ? new Date(ts * 1000).toLocaleTimeString("hu-HU", {timeZone: TZ, hour: "2-digit", minute: "2-digit", second: "2-digit"}) : "–";
const fmtDateTime = (ts) => ts ? new Date(ts * 1000).toLocaleString("hu-HU", {timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit"}) : "–";
function fmtAge(sec) {
  if (sec == null) return "soha";
  sec = Math.max(0, Math.round(sec));
  if (sec < 60) return `${sec} mp`;
  const m = Math.floor(sec / 60);
  if (m < 60) return `${m} perc`;
  return `${Math.floor(m / 60)} ó ${m % 60} p`;
}
const fmtArea = (m2) => m2 == null ? "–" : (m2 >= 10000 ? `${(m2 / 10000).toFixed(2)} ha` : `${Math.round(m2)} m²`);
const nowS = () => Date.now() / 1000;

function toast(msg, isErr = false, ms = 0) {
  if (isErr && typeof conn !== "undefined" && conn.offline && msg === "Nincs kapcsolat a szerverrel") return;  // a sáv jelzi
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (isErr ? " err" : "");
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (t.hidden = true), ms || (isErr ? 6000 : 3500));
}

// ---- kapcsolat a szerverrel (magas rendelkezésre állás, 1. lépés): kiesés alatt az utolsó ismert állapot
// látszik (a service worker adja), a sáv jelzi; visszatéréskor teljes újratöltés
const conn = {offline: false, since: null, lastData: null};
function setOffline(off, dataDate) {
  if (dataDate) conn.lastData = dataDate;
  if (off === conn.offline) { if (off) updateOfflineBar(); return; }
  conn.offline = off;
  conn.since = off ? Date.now() : null;
  document.body.classList.toggle("offline", off);
  updateOfflineBar();
  if (!off) {
    if ($("#toast").hidden || !$("#toast").classList.contains("err")) toast("Kapcsolat helyreállt – frissítés…");  // látható hibaüzenetet ne írjon felül
    S.tracksSince = null; S.tracks = {};
    // félbemaradt boot alatt nem: az újrapróbált boot maga indítja a lekérdezést, ha végzett
    if (S.booted) setTimeout(() => { try { tick && run(tick)(); } catch (e) { /* még nincs betöltve */ } }, 50);
    if (S.me?.offline_device) flushOutbox();
  }
}
function updateOfflineBar() {
  const bar = document.getElementById("offlineBar");
  if (!bar) return;
  bar.hidden = !conn.offline;
  if (!conn.offline) return;
  const t = conn.lastData ? new Date(conn.lastData) : null;
  // kijelölt gépen az új naplóbejegyzés és fix pont sorba áll (írási sor), máshol nem menthető
  const saving = S.me?.offline_device
    ? `Új naplóbejegyzés és pont a gépen sorba áll (${myOutbox().length} függőben).`
    : "Módosítás most nem menthető.";
  bar.textContent = "⚠ Nincs kapcsolat a szerverrel – az utolsó ismert állapot látszik"
    + (t && !isNaN(t) ? ` (${t.toLocaleTimeString("hu-HU", {hour: "2-digit", minute: "2-digit"})})` : "")
    + `. ${saving} Újrapróbálás folyamatosan…`;
}
// átmeneti hiba (nincs kapcsolat / 5xx): érdemes újrapróbálni; a többi (pl. 400, 413) végleges elutasítás
const retryable = (err) => !!err.offline || err.status >= 500;
const OFFLINE_MSG = "Nincs kapcsolat a szerverrel – a módosítás nem mentődött. Próbáld újra, ha visszajött a kapcsolat.";

async function api(path, opts = {}) {
  const headers = {"X-Requested-With": "zello-sar", ...(opts.headers || {})};
  let body = opts.body;
  if (body && !(body instanceof FormData)) { headers["Content-Type"] = "application/json"; body = JSON.stringify(body); }
  const method = opts.method || "GET";
  let r;
  try {
    r = await fetch(path, {method, headers, body, credentials: "same-origin"});
  } catch (netErr) {  // nincs hálózat / szerver, és helyi másolat sincs
    setOffline(true);
    const err = new Error(method === "GET" ? "Nincs kapcsolat a szerverrel" : OFFLINE_MSG);
    err.isApi = true; err.offline = true;
    throw err;
  }
  if (r.headers.get("X-Offline-Cache") === "1") setOffline(true, r.headers.get("X-Offline-Date"));
  else if (conn.offline && r.ok) setOffline(false);
  if ([502, 503, 504].includes(r.status)) {
    setOffline(true);
    const err = new Error(method === "GET" ? "Nincs kapcsolat a szerverrel" : OFFLINE_MSG);
    err.isApi = true; err.offline = true;
    throw err;
  }
  if (r.status === 401) { location.href = "/login"; throw new Error("Bejelentkezés szükséges"); }
  const data = await r.json().catch(() => null);
  if (!r.ok) {
    let msg = data?.detail ?? `Hiba (${r.status})`;
    if (Array.isArray(msg)) msg = msg.map((d) => d.msg).join("; ");
    const err = new Error(msg);
    err.isApi = true; err.status = r.status;
    throw err;
  }
  return data;
}

// ---- írási sor (magas rendelkezésre állás, 1b): kijelölt offline-gépen a kiesés alatt rögzített naplóbejegyzés
// és fix pont a localStorage-ban sorba áll, és visszatéréskor felmegy; a szerver a client_op_id alapján nem duplikál
const OUTBOX_KEY = "zsar-outbox-v1";
const OUTBOX_MAX = 200;
const OUTBOX_TTL_MS = 12 * 3600 * 1000;  // a helyi másolat élettartama, a szerver is ennyit fogad el client_ts-ként
const getOutbox = () => { try { const q = JSON.parse(localStorage.getItem(OUTBOX_KEY) || "[]"); return Array.isArray(q) ? q : []; } catch { return []; } };
const saveOutbox = (q) => { if (q.length) localStorage.setItem(OUTBOX_KEY, JSON.stringify(q)); else localStorage.removeItem(OUTBOX_KEY); };
const myOutbox = () => getOutbox().filter((x) => x.username === S.me?.username);

// Küldés; kiesés esetén kijelölt gépen sorba állítja és null-t ad vissza (nem hiba), máshol a hibát továbbdobja.
async function sendOrQueue(path, body, label) {
  const payload = {...body, client_op_id: crypto.randomUUID()};
  if (path.endsWith("/log/note")) payload.client_ts = Math.floor(Date.now() / 1000);
  try {
    return await api(path, {method: "POST", body: payload});
  } catch (e) {
    if (!e.offline || !S.me?.offline_device) throw e;
    const q = getOutbox();
    if (q.length >= OUTBOX_MAX) {
      const err = new Error("A küldésre váró sor megtelt – a módosítás nem mentődött.");
      err.isApi = true;
      throw err;
    }
    q.push({op: payload.client_op_id, path, body: payload, label, created: Date.now(), username: S.me.username});
    saveOutbox(q);
    toast(`Elmentve a gépen – a kapcsolat visszatérésekor elküldöm (${myOutbox().length} függőben).`);
    updateOfflineBar();
    return null;
  }
}

let flushing = false;
async function flushOutbox() {
  if (flushing || !S.me?.offline_device) return;
  flushing = true;
  try {
    const now = Date.now();
    let q = getOutbox();
    // más felhasználó elemei nem mehetnek fel ennek a nevében: eldobjuk
    const expired = q.filter((x) => x.username === S.me.username && !(now - x.created <= OUTBOX_TTL_MS)).length;
    q = q.filter((x) => x.username === S.me.username && now - x.created <= OUTBOX_TTL_MS);
    saveOutbox(q);
    if (expired) toast(`${expired} függőben lévő módosítás 12 óránál régebbi volt, nem küldtem el.`, true);
    let sent = 0;
    const failed = [];
    for (const item of [...q]) {
      try {
        await api(item.path, {method: "POST", body: item.body});
        sent++;
      } catch (e) {
        // újra kiesés / 5xx / lejárt munkamenet: a maradék a sorban marad
        if (e.offline || retryable(e) || !e.status || e.status === 401 || e.status === 403) break;
        failed.push(`${item.label}: ${e.message}`);  // végleges elutasítás (pl. lezárt bevetés): kivesszük
      }
      // frissen olvasva: a küldés közben sorba állt új elem ne vesszen el
      saveOutbox(getOutbox().filter((x) => x.op !== item.op));
    }
    if (failed.length) toast(`Nem sikerült elküldeni: ${failed.join("; ")}`, true);
    else if (sent) toast(`${sent} függőben lévő módosítás elküldve.`);
    updateOfflineBar();
    if (sent && S.mission) {
      try { await renderLog(); await reloadMissionMeta(); } catch (e) { /* kiesés alatt a sáv jelzi */ }
    }
  } finally { flushing = false; }
}

// A böngészőben keletkező hibák a szerver naplójába kerülnek (munkamenetenként legfeljebb 20).
let clientErrCount = 0;
function reportClientError(message, source, line, stack) {
  if (clientErrCount++ >= 20) return;
  const tab = document.querySelector(".tabs button.active")?.textContent.trim() || "";
  fetch("/api/client-error", {method: "POST", credentials: "same-origin",
    headers: {"Content-Type": "application/json", "X-Requested-With": "zello-sar"},
    body: JSON.stringify({message: String(message).slice(0, 500), source: source ? String(source).slice(-200) : null,
      line: Number.isFinite(line) ? line : null, stack: stack ? String(stack).slice(0, 1500) : null,
      context: `${window.innerWidth < 900 ? "mobil" : "asztali"} · ${tab} · ${navigator.userAgent.slice(0, 120)}`})}).catch(() => {});
}
window.addEventListener("error", (e) => reportClientError(e.message, e.filename, e.lineno, e.error?.stack));
window.addEventListener("unhandledrejection", (e) => reportClientError(`Promise: ${e.reason?.message || e.reason}`, null, null, e.reason?.stack));
const run = (fn) => async (...a) => {
  try { await fn(...a); } catch (e) {
    console.error(e);
    // kiesés alatt a háttérfrissítések hibáit a sáv jelzi, nem kell minden 10 mp-ben hibaüzenet
    if (e.offline && fn === boot) {
      setTimeout(() => run(boot)(), 10_000);
      return;
    }
    if (e.offline && e.message !== OFFLINE_MSG) return;
    toast(e.message, true);
    // a szerver által adott, várt hibaüzenetek (pl. "Már van aktív bevetés") nem programhibák
    if (!e.isApi) reportClientError(e.message, "run", null, e.stack);
  }
};

// ---- service worker: offline-képes kliens (csak biztonságos kapcsolaton – HTTPS vagy localhost)
async function clearOfflineData() {
  try {
    const reg = await navigator.serviceWorker?.getRegistration();
    reg?.active?.postMessage({type: "clear-data"});
    if (window.caches) await caches.delete("zsar-api-v2");
    localStorage.removeItem(OUTBOX_KEY);
  } catch (e) { /* nem baj */ }
}
if ("serviceWorker" in navigator && window.isSecureContext) {
  navigator.serviceWorker.register("/sw.js").catch((e) => console.warn("Service worker nem indult:", e));
}
window.addEventListener("online", () => { if (conn.offline) run(tick)(); if (S.me?.offline_device) flushOutbox(); });

// ---------------------------------------------------------------- állapot
const S = {
  status: null,
  mission: null,          // teljes bevetés-objektum (aktív vagy megtekintett)
  activeId: null,
  tracks: {},             // username -> [[ts, lat, lon, acc, low], ...]
  tracksSince: null,
  live: null,
  coverage: null,
  alertKeys: new Set(),
  play: {live: true, t: null, playing: false, timer: null},
  serverOffset: 0,        // szerveridő - kliensidő
};
const L_ = {markers: new Map(), lines: new Map(), sectors: new Map(), lowAcc: null, coverage: null, sectorGroup: null, trackGroup: null, markerGroup: null};

// ---------------------------------------------------------------- térkép
const map = L.map("map", {zoomControl: true, preferCanvas: false, maxZoom: 21}).setView([47.65, 19.28], 14);
// Az oldal Referrer-Policy-je no-referrer; az OSM / OpenTopoMap csempeszerverek viszont megkövetelik a Referert
// (OSM Tile Usage Policy), ezért náluk csak az ORIGIN megy ki (https://domain/), az útvonal soha.
const OSM_REFERRER = "strict-origin";
const osm = L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
  referrerPolicy: OSM_REFERRER, maxZoom: 21, maxNativeZoom: 19, attribution: "&copy; OpenStreetMap közreműködők",
});
const topo = L.tileLayer("https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png", {
  referrerPolicy: OSM_REFERRER, maxZoom: 21, maxNativeZoom: 17, attribution: "&copy; OpenStreetMap közreműködők, SRTM | &copy; OpenTopoMap (CC-BY-SA)",
});
const ESRI = "https://server.arcgisonline.com/ArcGIS/rest/services";
const ESRI_ATTR = "Légifotó &copy; Esri, Maxar, Earthstar Geographics, GIS User Community";
const esriImg = () => esriAutoZoom(L.tileLayer(`${ESRI}/World_Imagery/MapServer/tile/{z}/{y}/{x}`,
  {maxZoom: 21, maxNativeZoom: 19, attribution: ESRI_ATTR}));

// Esri légifotó: nem mindenhol van kép a legnagyobb nagyításon (vidéken gyakran csak 17–18-ig), ott a
// szolgáltató „Map data not yet available” képet ad. A tilemap API megmondja, a nézet közepén meddig van
// valódi kép – afölött a legnagyobb elérhetőt nagyítjuk fel (maxNativeZoom).
const esriAutoLayers = [];
function esriAutoZoom(layer) {
  const m = /^(.*\/MapServer)\/tile\/\{z\}\/\{y\}\/\{x\}/.exec(layer._url || "");
  if (m) { layer._tilemap = m[1] + "/tilemap"; layer._maxNative = layer.options.maxNativeZoom || 19; esriAutoLayers.push(layer); }
  return layer;
}
const tilemapCache = new Map();
async function esriHasTile(base, z, ll) {
  const p = map.project(ll, z).divideBy(256).floor();
  const key = `${base}|${z}|${p.x}|${p.y}`;
  if (!tilemapCache.has(key)) {
    tilemapCache.set(key, fetch(`${base}/${z}/${p.y}/${p.x}/1/1?f=json`, {credentials: "omit"})
      .then((r) => r.json()).then((d) => d?.data?.[0] === 1).catch(() => null));
  }
  return tilemapCache.get(key);
}
let esriZoomTimer = null;
function refreshEsriZoom() {
  clearTimeout(esriZoomTimer);
  esriZoomTimer = setTimeout(async () => {
    if (map.getZoom() < 15) return;
    const ll = map.getCenter();
    for (const layer of esriAutoLayers) {
      if (!layer._map) continue;  // nincs a térképen
      let best = null;
      for (let z = layer._maxNative; z >= 13; z--) {
        const ok = await esriHasTile(layer._tilemap, z, ll);
        if (ok === null) { best = null; break; }  // nem elérhető az API – maradjon az alapbeállítás
        if (ok) { best = z; break; }
      }
      const want = best ?? layer._maxNative;
      if (layer.options.maxNativeZoom !== want) { layer.options.maxNativeZoom = want; layer.redraw(); }
    }
  }, 400);
}
map.on("moveend baselayerchange", refreshEsriZoom);
const imagery = esriImg();
const hybrid = L.layerGroup([
  esriImg(),
  L.tileLayer(`${ESRI}/Reference/World_Transportation/MapServer/tile/{z}/{y}/{x}`, {maxZoom: 21, maxNativeZoom: 19}),
  L.tileLayer(`${ESRI}/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}`, {maxZoom: 21, maxNativeZoom: 19}),
]);
const baseLayers = {"Turistatérkép (OpenTopoMap)": topo, "OpenStreetMap": osm, "Légifotó": imagery, "Légifotó + utcanevek": hybrid};
// a választott alaptérkép megjegyzése (csak ebben a böngészőben)
let savedBase = null;
try { savedBase = localStorage.getItem("zsar.base"); } catch (e) { /* privát mód */ }
(baseLayers[savedBase] || topo).addTo(map);
map.on("baselayerchange", (e) => { try { localStorage.setItem("zsar.base", e.name); } catch (err) { /* nem baj */ } });

// Kis felbontású alaptérkép (pl. Lechner 2,5 m, Sentinel-2 10 m): túl közeli nagyításnál figyelmeztetés
// és egy kattintásos váltás éles légifotóra (#10)
const blurNote = L.control({position: "bottomleft"});
blurNote.onAdd = () => {
  const d = L.DomUtil.create("div", "blur-note");
  L.DomEvent.disableClickPropagation(d);
  return d;
};
blurNote.addTo(map);
function checkBlur() {
  const box = blurNote.getContainer();
  const base = Object.values(baseLayers).find((l) => map.hasLayer(l));
  const sharp = base?._sharpZoom;
  if (!sharp || map.getZoom() <= sharp) { box.hidden = true; return; }
  box.hidden = false;
  box.replaceChildren(
    document.createTextNode("Ez a réteg ennél a nagyításnál már elmosódott (kis felbontás). "),
    el("button", {class: "link", type: "button", onclick: () => {
      map.removeLayer(base); imagery.addTo(map); map.fire("baselayerchange", {layer: imagery, name: "Légifotó"});
    }}, "Váltás éles légifotóra"));
}
map.on("zoomend baselayerchange", checkBlur);
L_.trackGroup = L.layerGroup().addTo(map);
L_.markerGroup = L.layerGroup().addTo(map);
L_.sectorGroup = L.featureGroup().addTo(map);
L_.lowAcc = L.layerGroup();
L_.poiGroup = L.layerGroup().addTo(map);
L_.pois = new Map();
L_.coverage = L.geoJSON(null, {style: {color: "#00a050", weight: 1, fillColor: "#00c060", fillOpacity: 0.28}, interactive: false}).addTo(map);
const layerControl = L.control.layers(
  baseLayers,
  {"Keresők": L_.markerGroup, "Nyomvonalak": L_.trackGroup, "Lefedettség": L_.coverage, "Szektorok": L_.sectorGroup, "Fix pontok": L_.poiGroup, "Pontatlan GPS-pontok (szürke)": L_.lowAcc},
  {collapsed: true}
).addTo(map);
L.control.scale({imperial: false}).addTo(map);
function zoomClasses() {
  const z = map.getZoom(), c = map.getContainer().classList;
  c.toggle("z-lt15", z < 15);
  c.toggle("z-lt14", z < 14);
}
map.on("zoomend", zoomClasses);
zoomClasses();
map.pm.setGlobalOptions({snappable: true, allowSelfIntersection: false});
map.pm.setLang("hu");

// ---------------------------------------------------------------- panel / fülek
const panel = $("#panel");
$("#btnPanel").addEventListener("click", () => {
  const open = panel.classList.toggle("open");
  $("#btnPanel").setAttribute("aria-expanded", String(open));
});
map.on("click", () => { if (window.innerWidth < 900) panel.classList.remove("open"); });
function showTab(name) {
  document.querySelectorAll(".tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  document.querySelectorAll(".tab-body").forEach((s) => (s.hidden = s.dataset.tab !== name));
}
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
$("#btnAlerts").addEventListener("click", () => { showTab("alerts"); panel.classList.add("open"); });
$("#btnLogout").addEventListener("click", run(async () => {
  pollIntervalIds.forEach((id) => clearInterval(id));
  pollIntervalIds.length = 0;
  await clearOfflineData();  // a helyi adatmásolat ne maradjon a gépen
  await api("/api/auth/logout", {method: "POST"}); location.href = "/login";
}));

// ---------------------------------------------------------------- bevetés betöltése
const participant = (u) => S.mission?.participants.find((p) => p.zello_username === u);
const roleInfo = (k) => (S.status?.roles || []).find((r) => r.key === k);
const roleIcons = (p) => (p?.roles || []).map((k) => roleInfo(k)?.icon || "").join("");
/** Megjelenített név: „Alfa Medic (Kereső 2)”, vagy csak a név, ha nincs hívójel. */
const pLabel = (p, u) => p ? (p.callsign ? `${p.callsign} (${p.display_name})` : p.display_name) : u;
const pShort = (p, u) => p ? (p.callsign || p.display_name) : u;
const teamName = (id) => S.mission?.teams.find((t) => t.id === id)?.name;
const isActiveView = () => S.mission && S.mission.status === "active";
const tMin = () => S.mission?.started_at ?? nowS();
const tMax = () => S.mission?.ended_at ?? (nowS() + S.serverOffset);

let orthoAdded = false;
async function loadStatus() {
  S.status = await api("/api/status");
  if (!orthoAdded) {  // a szerveren bekapcsolt további alaptérképek (légifotók, ortofotók)
    orthoAdded = true;
    for (const b of S.status.config.basemaps || []) {
      const layer = b.type === "wms"
        ? L.tileLayer.wms(b.url, {layers: b.layers, format: "image/jpeg", transparent: false, version: "1.3.0", maxZoom: 21, attribution: b.attribution || ""})
        : esriAutoZoom(L.tileLayer(b.url, {maxZoom: 21, maxNativeZoom: b.max_native_zoom || 19, attribution: b.attribution || ""}));
      layer._sharpZoom = b.sharp_zoom || null;
      baseLayers[b.name] = layer;
      layerControl.addBaseLayer(layer, b.name);
      if (savedBase === b.name) { Object.values(baseLayers).forEach((l) => map.hasLayer(l) && map.removeLayer(l)); layer.addTo(map); }
    }
  }
  S.serverOffset = S.status.server_time - nowS();
  if (S.status.version) document.querySelectorAll(".app-version").forEach((e) => { e.textContent = `v${S.status.version.label}`; });
  const chip = $("#pollStatus");
  const p = S.status.poller;
  if (S.status.mock_mode) { chip.textContent = "MOCK"; chip.className = "chip mock"; }
  else if (p.last_error) { chip.textContent = "Zello hiba"; chip.className = "chip err"; }
  else if (p.last_success_at) { chip.textContent = "Zello OK"; chip.className = "chip ok"; }
  else { chip.textContent = "Zello –"; chip.className = "chip"; }
  chip.title = p.last_error || (p.last_success_at ? `Utolsó sikeres lekérés: ${fmtTime(p.last_success_at)}` : "Nincs aktív lekérés");
  $("#btnDemoSectors").hidden = !S.status.mock_mode;
  $("#bufferInput").value = $("#bufferInput").dataset.touched ? $("#bufferInput").value : S.status.config.coverage_buffer_m;
  $("#retentionInfo").textContent = `Adatvédelem: helyadat csak aktív bevetés alatt gyűlik; a lezárt bevetések ${S.status.config.retention_days} nap után automatikusan törlődnek.`;
}

async function loadMission(id, {fit = true} = {}) {
  S.mission = await api(`/api/missions/${id}`);
  S.tracks = {};
  S.tracksSince = null;
  S.coverage = null;
  S.alertKeys = new Set();
  S.alertsInit = false;
  S.play.t = null;
  L_.lines.forEach((l) => l.remove()); L_.lines.clear();
  L_.markers.forEach((m) => m.remove()); L_.markers.clear();
  L_.lowAcc.clearLayers();
  L_.coverage.clearLayers();
  setLive(isActiveView());
  renderMission();
  renderSectors();
  await refreshData();
  await refreshCoverage();
  if (fit) fitAll();
}

async function reloadMissionMeta() {
  S.mission = await api(`/api/missions/${S.mission.id}`);
  renderMission();
  renderSectors();
  renderAll();
  renderSearchers(true);  // szerep / csapat / hívójel módosítás azonnal látsszon (lezárt bevetésnél is)
}

// ---- több koordinátor: mások módosításainak átvétele (új/lezárt bevetés, szektorok, pontok, csapatok)
const missionSig = (m) => JSON.stringify({...m, point_count: 0});
function busyEditing() {
  const a = document.activeElement;
  if (a && panel.contains(a) && ["INPUT", "SELECT", "TEXTAREA"].includes(a.tagName)) return true;
  if (document.querySelector("dialog[open]")) return true;
  if (placingPoi) return true;
  return [...L_.sectors.values()].some((l) => l._editing);
}
// ---- több párhuzamos bevetés: a kiválasztott aktív bevetés (S.activeId) böngészőnként megjegyezve
const SEL_KEY = "zsar.mission";
function rememberMission(id) { try { id ? localStorage.setItem(SEL_KEY, String(id)) : localStorage.removeItem(SEL_KEY); } catch (e) { /* nem baj */ } }
function savedMission() { try { return Number(localStorage.getItem(SEL_KEY)) || null; } catch (e) { return null; } }
async function fetchActives() {
  const list = await api("/api/missions");
  S.actives = list.filter((m) => m.status === "active").sort((a, b) => b.id - a.id);
  return S.actives;
}
function renderSwitcher() {
  const sel = $("#missionSwitch");
  const list = S.actives || [];
  const show = list.length > 1 || (list.length === 1 && list[0].id !== S.activeId);
  sel.hidden = !show;
  if (!show) return;
  sel.replaceChildren(
    ...(S.activeId ? [] : [el("option", {value: ""}, S.mission ? "– aktív bevetések –" : "– új bevetés –")]),
    ...list.map((m) => el("option", {value: m.id}, `${m.name} (${m.participant_count})`)));
  sel.value = S.activeId ? String(S.activeId) : "";
}
async function selectMission(id) {
  S.activeId = id;
  rememberMission(id);
  await loadMission(id);
  renderSwitcher();
  await renderMissionList();
}
$("#missionSwitch").addEventListener("change", run(async (e) => { if (e.target.value) await selectMission(Number(e.target.value)); }));
$("#btnNewMission").addEventListener("click", run(async () => {
  S.activeId = null; S.mission = null; rememberMission(null);
  clearMap(); renderMission(); renderSwitcher();
  await loadZelloUsers();
  $("#formMission").name.focus();
}));

async function syncMission() {
  const prevIds = new Set((S.actives || []).map((m) => m.id));
  const actives = await fetchActives();
  const ids = new Set(actives.map((m) => m.id));
  const started = actives.filter((m) => !prevIds.has(m.id));
  const closed = [...prevIds].filter((id) => !ids.has(id));
  if (started.length || closed.length) {
    for (const m of started) toast(`Új bevetés indult: ${m.name}`);
    if (S.activeId && closed.includes(S.activeId)) {
      const prev = S.activeId;
      S.activeId = null; rememberMission(null);
      toast("A kiválasztott bevetést lezárták.");
      try { await loadMission(prev, {fit: false}); } catch (e) { S.mission = null; clearMap(); renderMission(); }
      await loadZelloUsers();
    } else if (!S.activeId && !S.mission && started.length && !busyEditing()) {
      await selectMission(started[0].id);  // semmit nem nézett: az új bevetés megnyílik
      return;
    }
    renderSwitcher();
    await renderMissionList();
    return;
  }
  if (S.activeId && S.mission?.id === S.activeId && !busyEditing()) {
    const cur = await api(`/api/missions/${S.activeId}`);
    if (missionSig(cur) !== missionSig(S.mission)) {
      S.mission = cur;
      renderMission(); renderSectors(); renderAll(); renderSearchers(true);
    }
  }
}

function fitAll() {
  const b = L.latLngBounds([]);
  Object.values(S.tracks).forEach((pts) => pts.forEach((p) => b.extend([p[1], p[2]])));
  L_.sectorGroup.eachLayer((l) => l.getBounds && b.extend(l.getBounds()));
  if (b.isValid()) map.fitBounds(b.pad(0.1), {maxZoom: 17});
  else if (S.status) map.setView(S.status.config.map_center, 14);
}

async function boot() {
  const me = await api("/api/auth/me");
  S.isAdmin = !!me.is_admin;
  S.me = me;
  if (me.must_change_password) { await openAccount(true); return; }  // ideiglenes jelszó: előbb csere
  if (!conn.offline) await openWhatsNew(false, true);
  $("#whoami").textContent = `Belépve: ${me.username}${me.is_admin ? " (admin)" : ""}${me.offline_device ? " · kijelölt offline-gép" : ""}`;
  document.querySelectorAll(".admin-only").forEach((e) => { e.hidden = !S.isAdmin; });
  await loadStatus();
  if (!boot.viewSet) { map.setView(S.status.config.map_center, 14); boot.viewSet = true; }  // újrapróbáláskor ne ugorjon a térkép
  await initW3W();
  await refreshDrone();
  const actives = await fetchActives();
  const saved = savedMission();
  const pick = actives.find((m) => m.id === saved) || actives[0];
  S.activeId = pick?.id ?? null;
  if (pick) await loadMission(pick.id);
  else { S.mission = null; renderMission(); await loadZelloUsers(); }
  renderSwitcher();
  await renderMissionList();
  pollIntervalIds.push(setInterval(run(tick), 10_000));
  pollIntervalIds.push(setInterval(run(refreshCoverageIfLive), 60_000));
  setInterval(() => { if (S.play.live) updateTooltips(); }, 5_000);
  S.booted = true;
  if (S.me?.offline_device) flushOutbox();
}

async function tick() {
  await loadStatus();
  refreshDrone();
  await syncMission();
  if (!S.mission) return;
  if (isActiveView() || S.tracksSince == null) await refreshData();
}

async function refreshData() {
  if (!S.mission) return;
  const mid = S.mission.id;
  const [live, tr] = await Promise.all([
    api(`/api/missions/${mid}/live`),
    api(`/api/missions/${mid}/tracks` + (S.tracksSince != null ? `?since=${S.tracksSince - 1}` : "")),
  ]);
  if (S.mission?.id !== mid) return;
  S.live = live;
  for (const [u, pts] of Object.entries(tr.users)) {
    const arr = (S.tracks[u] ||= []);
    const seen = new Set(arr.map((p) => p[0]));
    let added = false;
    for (const p of pts) if (!seen.has(p[0])) { arr.push(p); added = true; }
    if (added) arr.sort((a, b) => a[0] - b[0]);
  }
  S.tracksSince = tr.server_time;
  $("#miPoints").textContent = Object.values(S.tracks).reduce((n, a) => n + a.length, 0);
  handleAlerts(live.alerts);
  handleAssignments(live.assignments || []);
  if (!$('.tab-body[data-tab="log"]').hidden && !$("#logList").contains(document.activeElement)
      && document.activeElement !== $("#logQ") && ![...document.querySelectorAll(".log-audio")].some((a) => !a.paused)) {
    renderLog().catch(() => {});
  }
  renderAll();
  renderSearchers();
}

// ---------------------------------------------------------------- renderelés: térkép
function lastIdxAtOrBefore(arr, t) {
  let lo = 0, hi = arr.length - 1, ans = -1;
  while (lo <= hi) { const mid = (lo + hi) >> 1; if (arr[mid][0] <= t) { ans = mid; lo = mid + 1; } else hi = mid - 1; }
  return ans;
}

function segmentsUpTo(pts, t) {
  // jó pontosságú pontokból, nagy ugrásnál (>300 m) szakadással
  const segs = [];
  let cur = [], prev = null;
  for (const p of pts) {
    if (p[0] > t) break;
    if (p[4]) continue;
    const ll = L.latLng(p[1], p[2]);
    if (prev && prev.distanceTo(ll) > 300) { if (cur.length) segs.push(cur); cur = []; }
    cur.push(ll);
    prev = ll;
  }
  if (cur.length) segs.push(cur);
  return segs;
}

function renderAll() {
  if (!S.mission) return;
  const t = S.play.live ? Infinity : S.play.t;
  const alerting = new Set((S.live?.alerts || []).map((a) => a.username));
  const lowAccOn = map.hasLayer(L_.lowAcc);
  if (lowAccOn) L_.lowAcc.clearLayers();

  const users = new Set([...S.mission.participants.map((p) => p.zello_username), ...Object.keys(S.tracks)]);
  for (const u of users) {
    const p = participant(u);
    const color = p?.color || "#555";
    const pts = S.tracks[u] || [];
    // nyomvonal
    const segs = segmentsUpTo(pts, t);
    let line = L_.lines.get(u);
    if (!line) { line = L.polyline([], {color, weight: 3, opacity: 0.85}).addTo(L_.trackGroup); L_.lines.set(u, line); }
    line.setStyle({color});
    line.setLatLngs(segs);
    if (lowAccOn) for (const q of pts) if (q[4] && q[0] <= t) L.circleMarker([q[1], q[2]], {radius: 3, color: "#888", weight: 1, fillOpacity: .5})
      .bindTooltip(`Pontatlan GPS-pozíció${q[3] != null ? ` (±${Math.round(q[3])} m)` : ""} – nem számít bele a nyomvonalba és a lefedettségbe`)
      .addTo(L_.lowAcc);

    // jelölő
    let pos = null;
    if (S.play.live) {
      const s = S.live?.searchers.find((x) => x.username === u);
      if (s?.last) pos = {lat: s.last.lat, lon: s.last.lon, ts: s.last.ts, acc: s.last.accuracy, bat: s.last.battery, low: s.last.low_accuracy, speed: s.last.speed};
    } else {
      const i = lastIdxAtOrBefore(pts, t);
      if (i >= 0) pos = {lat: pts[i][1], lon: pts[i][2], ts: pts[i][0], acc: pts[i][3], low: !!pts[i][4]};
    }
    let m = L_.markers.get(u);
    if (!pos) { if (m) { m.remove(); L_.markers.delete(u); } continue; }
    const ref = S.play.live ? nowS() + S.serverOffset : t;
    const stale = ref - pos.ts > (S.status?.config.stale_minutes ?? 5) * 60;
    const name = `${roleIcons(p)} ${pShort(p, u)}`.trim();
    const icon = L.divIcon({
      className: "searcher-icon" + (stale ? " stale" : "") + (S.play.live && alerting.has(u) ? " alerting" : ""),
      html: `<div class="pin" style="background:${esc(color)}"></div><div class="lbl">${esc(name)}</div>`,
      iconSize: [22, 22],
      iconAnchor: [11, 11],
      tooltipAnchor: [0, -6],
    });
    if (!m) {
      m = L.marker([pos.lat, pos.lon], {icon, keyboard: false}).addTo(L_.markerGroup);
      m.bindTooltip("", {className: "tt", direction: "top"});
      m.on("click", () => { const q = m._pos; if (q) w3wPopupAt(q.lat, q.lon, pLabel(participant(m._user), m._user)); });
      L_.markers.set(u, m);
    } else { m.setLatLng([pos.lat, pos.lon]); m.setIcon(icon); }
    m._pos = pos; m._user = u;
  }
  updateTooltips();
  updateTimeUi();
}

function sectorsOfTeam(teamId) {
  return S.mission.sectors.filter((s) => s.team_id != null && s.team_id === teamId);
}

function updateTooltips() {
  const ref = S.play.live ? nowS() + S.serverOffset : S.play.t;
  L_.markers.forEach((m, u) => {
    const p = participant(u), pos = m._pos;
    if (!pos) return;
    const team = p?.team_id ? teamName(p.team_id) : null;
    let inSector = "";
    const secs = p?.team_id ? sectorsOfTeam(p.team_id) : [];
    if (secs.length) {
      const pt = turf.point([pos.lon, pos.lat]);
      const inside = secs.some((s) => turf.booleanPointInPolygon(pt, s.geometry));
      inSector = `<br>Szektor: ${inside ? "✅ bent" : "⚠️ kívül"}`;
    }
    const bat = pos.bat != null ? `${Math.round(pos.bat)}%` : "–";
    const acc = pos.acc != null ? `±${Math.round(pos.acc)} m${pos.low ? " (gyenge)" : ""}` : "–";
    m.setTooltipContent(
      `<b>${esc(pShort(p, u))}</b>${p?.callsign ? ` · ${esc(p.display_name)}` : ""}${team ? ` · ${esc(team)}` : ""}<br>` +
      ((p?.roles || []).length ? `${esc(p.roles.map((k) => `${roleInfo(k)?.icon || ""} ${roleInfo(k)?.label || k}`).join(", "))}<br>` : "") +
      `🔋 ${bat} · 📍 ${acc}<br>` +
      `Utolsó jelentés: ${fmtAge(ref - pos.ts)} (${fmtTime(pos.ts)})` +
      (pos.speed != null ? `<br>Sebesség: ${pos.speed.toFixed(1)} km/h` : "") + inSector + distFromCommand(pos)
    );
  });
}

// ---------------------------------------------------------------- idővonal / visszajátszás
const slider = $("#timeSlider");
function setLive(on) {
  S.play.live = on;
  if (on) stopPlay();
  else if (S.play.t == null || S.play.t > tMax() || S.play.t < tMin()) S.play.t = tMax();
  updateTimeUi();
}
function updateTimeUi() {
  const lbl = $("#timeLabel");
  const span = Math.max(1, tMax() - tMin());
  if (S.play.live && isActiveView()) {
    slider.value = 1000; lbl.textContent = "ÉLŐ"; lbl.className = "time-label live";
  } else {
    const t = S.play.live ? tMax() : S.play.t;
    slider.value = Math.round(((t - tMin()) / span) * 1000);
    lbl.textContent = fmtTime(Math.round(t)); lbl.className = "time-label";
  }
  $("#btnLive").hidden = !isActiveView();
  $("#btnPlay").textContent = S.play.playing ? "⏸" : "▶";
}
let covDebounce = null;
function seek(t) {
  S.play.live = false;
  S.play.t = Math.min(Math.max(t, tMin()), tMax());
  renderAll();
  clearTimeout(covDebounce);
  covDebounce = setTimeout(run(refreshCoverage), S.play.playing ? 1500 : 300);
}
slider.addEventListener("input", () => {
  const t = tMin() + (Number(slider.value) / 1000) * (tMax() - tMin());
  if (isActiveView() && Number(slider.value) >= 1000) { setLive(true); renderAll(); run(refreshCoverage)(); }
  else seek(t);
});
$("#btnLive").addEventListener("click", run(async () => { setLive(true); renderAll(); await refreshCoverage(); }));
function stopPlay() { S.play.playing = false; clearInterval(S.play.timer); S.play.timer = null; }
$("#btnPlay").addEventListener("click", () => {
  if (!S.mission) return;
  if (S.play.playing) { stopPlay(); updateTimeUi(); return; }
  if (S.play.live || S.play.t == null || S.play.t >= tMax() - 1) S.play.t = tMin();
  S.play.live = false;
  S.play.playing = true;
  S.play.timer = setInterval(() => {
    const t = S.play.t + Number($("#playSpeed").value) * 0.25;
    if (t >= tMax()) {
      stopPlay();
      if (isActiveView()) { setLive(true); renderAll(); run(refreshCoverage)(); } else seek(tMax());
      return;
    }
    seek(t);
  }, 250);
  updateTimeUi();
});

// ---------------------------------------------------------------- lefedettség
async function refreshCoverage() {
  if (!S.mission) return;
  const q = new URLSearchParams();
  if (!S.play.live && S.play.t) q.set("until", String(Math.round(S.play.t)));
  q.set("buffer_m", $("#bufferInput").value || "15");
  const mid = S.mission.id;
  const res = await api(`/api/missions/${mid}/coverage?${q}`);
  if (S.mission?.id !== mid) return;
  S.coverage = res;
  L_.coverage.clearLayers();
  if (res.coverage?.geometry) L_.coverage.addData(res.coverage);
  $("#miArea").textContent = fmtArea(res.area_m2);
  renderSectors();
}
async function refreshCoverageIfLive() { if (S.play.live && S.mission && isActiveView()) await refreshCoverage(); }
$("#bufferInput").addEventListener("change", (e) => { e.target.dataset.touched = "1"; run(refreshCoverage)(); });
$("#btnRecalc").addEventListener("click", run(refreshCoverage));

// ---------------------------------------------------------------- riasztások
function handleAlerts(alerts) {
  const keys = new Set(alerts.map((a) => `${a.kind}:${a.username}`));
  const fresh = alerts.filter((a) => !S.alertKeys.has(`${a.kind}:${a.username}`));
  if (S.alertsInit && fresh.length) {
    toast(`⚠️ ${fresh[0].display_name}: ${fresh[0].message}` + (fresh.length > 1 ? ` (+${fresh.length - 1})` : ""), fresh.some((a) => a.severity === "critical"));
    if (navigator.vibrate) navigator.vibrate([200, 100, 200]);
  }
  S.alertKeys = keys;
  S.alertsInit = true;
  const badge = $("#alertCount");
  badge.hidden = alerts.length === 0;
  badge.textContent = alerts.length;
  badge.classList.toggle("crit", alerts.some((a) => a.severity === "critical"));
  const list = $("#alertList");
  list.replaceChildren();
  if (!alerts.length) { list.append(el("p", {class: "muted"}, "Nincs riasztás.")); return; }
  const icon = {no_report: "📵", low_battery: "🪫", out_of_sector: "🚧"};
  for (const a of alerts) {
    list.append(el("div", {class: `item alert clickable ${a.severity}`, onclick: () => focusUser(a.username)},
      el("div", {class: "head"}, icon[a.kind] || "⚠️", el("b", {}, a.display_name)),
      el("div", {class: "meta"}, el("span", {}, a.message), a.since ? el("span", {}, fmtTime(a.since)) : null)));
  }
}

function focusUser(u) {
  usage("focus_searcher");
  const m = L_.markers.get(u);
  if (m) { map.flyTo(m.getLatLng(), Math.max(map.getZoom(), 16)); m.openTooltip(); }
  else toast("Ehhez a keresőhöz még nincs pozíció.");
  if (window.innerWidth < 900) panel.classList.remove("open");
}

// ---------------------------------------------------------------- bevetés panel
function renderMission() {
  const m = S.mission;
  $("#noMission").hidden = !!S.activeId;
  $("#missionInfo").hidden = !m;
  if (!m) {
    $("#missionTitle").textContent = "Nincs aktív bevetés";
    $("#missionMeta").textContent = "Indíts új bevetést a panelen";
    return;
  }
  $("#missionTitle").textContent = m.name;
  $("#missionMeta").textContent = m.status === "active" ? `Aktív · indult ${fmtDateTime(m.started_at)}` : `Lezárva · ${fmtDateTime(m.ended_at)}`;
  $("#miStart").textContent = fmtDateTime(m.started_at);
  $("#miEnd").textContent = m.ended_at ? fmtDateTime(m.ended_at) : "–";
  $("#miPoints").textContent = m.point_count;
  for (const f of ["gpx", "kml", "geojson"]) $(`#exp${f[0].toUpperCase()}${f.slice(1)}`).href = `/api/missions/${m.id}/export.${f}`;
  $("#btnClose").hidden = m.status !== "active";
  $("#formTeam").hidden = m.status !== "active";
  $("#btnBackfill").hidden = false;

  const tl = $("#teamList");
  tl.replaceChildren();
  if (!m.teams.length) tl.append(el("p", {class: "muted small"}, "Még nincs csapat."));
  for (const t of m.teams) {
    const members = m.participants.filter((p) => p.team_id === t.id).map((p) => `${roleIcons(p)} ${pLabel(p)}`.trim());
    tl.append(el("div", {class: "item"},
      el("div", {class: "head"},
        el("input", {type: "color", value: t.color, title: "Szín", style: "width:36px;min-height:28px;padding:0", onchange: run(async (e) => { await api(`/api/teams/${t.id}`, {method: "PATCH", body: {color: e.target.value}}); await reloadMissionMeta(); })}),
        el("b", {}, t.name),
        el("button", {class: "link", onclick: run(async () => { if (!confirm(`Törlöd a(z) „${t.name}” csapatot?`)) return; await api(`/api/teams/${t.id}`, {method: "DELETE"}); await reloadMissionMeta(); })}, "törlés")),
      el("div", {class: "meta"}, members.length ? members.join(", ") : "nincs tag")));
  }
  updateAddParticipant();
  loadChannels();
}

async function updateAddParticipant() {
  const sel = $("#addParticipant");
  if (!S.mission || S.mission.status !== "active") { sel.parentElement.hidden = true; sel.parentElement.previousElementSibling.hidden = true; return; }
  sel.parentElement.hidden = false; sel.parentElement.previousElementSibling.hidden = false;
  if (!S.zelloUsers) { try { S.zelloUsers = await api("/api/zello/users"); } catch (e) { S.zelloUsers = []; } }
  const have = new Set(S.mission.participants.map((p) => p.zello_username));
  sel.replaceChildren(el("option", {value: ""}, "– válassz –"),
    ...S.zelloUsers.filter((u) => !have.has(u.username)).map((u) => el("option", {value: u.username}, `${u.full_name} (${u.username})`)));
}
$("#btnAddParticipant").addEventListener("click", run(async () => {
  const u = $("#addParticipant").value;
  if (!u) return;
  const zu = S.zelloUsers.find((x) => x.username === u);
  await api(`/api/missions/${S.mission.id}/participants`, {method: "POST", body: [{zello_username: u, display_name: zu?.full_name}]});
  await reloadMissionMeta();
  toast("Résztvevő hozzáadva");
}));

// ---- új Zello-fiók az appból (#6, csak admin)
async function openZelloUser() {
  const f = $("#formZello");
  f.reset(); f.hidden = false;
  $("#zelloResult").hidden = true;
  const canAdd = S.mission?.status === "active";
  $("#zelloAddWrap").hidden = !canAdd;
  $("#dlgZello").showModal();
  const box = $("#zelloChannels");
  try {
    const chans = await api("/api/zello/channels");
    const def = S.mission?.dispatch_channel || S.status?.dispatch?.default_channel || "Keresés";
    box.replaceChildren(...(chans.length ? chans.map((c) => el("label", {class: "inline"},
      el("input", {type: "checkbox", name: "ch", value: c, checked: c === def}), ` ${c}`)) : [document.createTextNode("Nincs csatorna.")]));
  } catch (e) { box.textContent = `A csatornák nem tölthetők be: ${e.message}`; }
  f.username.focus();
}
$("#btnNewZelloUser1").addEventListener("click", run(openZelloUser));
$("#btnNewZelloUser2").addEventListener("click", run(openZelloUser));
$("#btnZelloCancel").addEventListener("click", () => $("#dlgZello").close());
$("#formZello").addEventListener("submit", run(async (e) => {
  e.preventDefault();
  const f = e.target;
  const channels = [...f.querySelectorAll("input[name=ch]:checked")].map((c) => c.value);
  const r = await api("/api/zello/users", {method: "POST", body: {username: f.username.value.trim().toLowerCase(),
    full_name: f.full_name.value.trim(), email: f.email.value.trim(), channels}});
  S.zelloUsers = null;
  let added = false;
  if (!f.add_to_mission.closest("label").hidden && f.add_to_mission.checked && S.mission?.status === "active") {
    await api(`/api/missions/${S.mission.id}/participants`, {method: "POST",
      body: [{zello_username: r.username, display_name: f.full_name.value.trim() || r.username}]});
    added = true;
    await reloadMissionMeta();
  } else {
    await loadZelloUsers();
  }
  f.hidden = true;
  const info = `Zello Work – hálózat: ${r.network || "?"}\nFelhasználónév: ${r.username}\nJelszó: ${r.password}`;
  $("#zelloResult").hidden = false;
  $("#zelloResult").replaceChildren(
    el("h3", {}, "✅ Zello-fiók kész"),
    el("div", {class: "temp-pw"},
      el("div", {}, "Hálózat: ", el("b", {}, r.network || "–")),
      el("div", {}, "Felhasználónév: ", el("code", {}, r.username)),
      el("div", {}, "Jelszó: ", el("code", {}, r.password), " ", el("button", {class: "link", type: "button", onclick: () => copyText(info)}, "adatok másolása")),
      el("div", {class: "small"}, "A jelszó csak most látszik. Add át személyesen vagy telefonon. A keresőnek: Zello app → Zello Work → hálózat, név, jelszó; "
        + "a helymeghatározás „Mindig” legyen. A jelszó a Zello webkonzolon módosítható.")),
    el("p", {class: "small muted"}, [r.channels?.length ? `Csatornák: ${r.channels.join(", ")}.` : "Csatornához nincs hozzáadva.",
      added ? " Hozzáadva a bevetéshez." : ""].join("")),
    el("div", {class: "row between"}, el("a", {class: "link", href: "/static/help/kereso.html", target: "_blank", rel: "noopener"}, "Kereső gyorstalpaló"),
      el("button", {class: "btn primary", type: "button", onclick: () => $("#dlgZello").close()}, "Bezárás")));
}));

$("#formTeam").addEventListener("submit", run(async (e) => {
  e.preventDefault();
  const name = e.target.name.value.trim();
  if (!name) return;
  await api(`/api/missions/${S.mission.id}/teams`, {method: "POST", body: {name}});
  e.target.reset();
  await reloadMissionMeta();
}));

$("#btnClose").addEventListener("click", run(async () => {
  if (!confirm("Biztosan lezárod a bevetést? A pozíciógyűjtés leáll.")) return;
  $("#btnClose").disabled = true;
  try {
    const r = await api(`/api/missions/${S.mission.id}/close`, {method: "POST"});
    toast(r.backfill.history_available ? `Lezárva. Előzményekből pótolt pontok: ${r.backfill.inserted}` : "Lezárva. (A Zello előzmények nem elérhetők – a pollozott nyomvonal maradt.)");
    S.activeId = null; rememberMission(null);
    await loadMission(r.mission.id, {fit: false});
    await fetchActives(); renderSwitcher();
    await renderMissionList();
    await loadZelloUsers();
  } finally { $("#btnClose").disabled = false; }
}));

$("#btnBackfill").addEventListener("click", run(async () => {
  const r = await api(`/api/missions/${S.mission.id}/backfill`, {method: "POST"});
  toast(r.history_available ? `${r.inserted} új pont az előzményekből` : "A Zello előzmények (history) nem elérhetők ezen a hálózaton.", !r.history_available);
  S.tracksSince = null; S.tracks = {};
  await refreshData(); await refreshCoverage();
}));

async function renderMissionList() {
  const list = await api("/api/missions");
  const box = $("#missionList");
  box.replaceChildren();
  if (!list.length) { box.append(el("p", {class: "muted small"}, "Még nincs bevetés.")); return; }
  for (const m of list) {
    const current = S.mission?.id === m.id;
    box.append(el("div", {class: "item" + (current ? " clickable" : " clickable")},
      el("div", {class: "head"},
        el("b", {}, m.name),
        el("span", {class: "chip", style: `background:${m.status === "active" ? "var(--ok)" : "var(--border)"};color:${m.status === "active" ? "#fff" : "inherit"}`}, m.status === "active" ? "aktív" : "lezárt")),
      el("div", {class: "meta"}, el("span", {}, fmtDateTime(m.started_at)), el("span", {}, `${m.participant_count} kereső`), el("span", {}, `${m.point_count} pont`)),
      el("div", {class: "row wrap"},
        current ? el("span", {class: "muted small"}, "megnyitva") : el("button", {class: "btn small", onclick: run(async () => {
          if (m.status === "active") { await selectMission(m.id); return; }
          await loadMission(m.id); renderSwitcher(); await renderMissionList(); })}, "Megnyitás"),
        el("a", {class: "btn small", href: `/api/missions/${m.id}/export.gpx`, download: true}, "GPX"),
        el("a", {class: "btn small", href: `/api/missions/${m.id}/export.kml`, download: true}, "KML"),
        el("a", {class: "btn small", href: `/api/missions/${m.id}/export.geojson`, download: true}, "GeoJSON"),
        !S.isAdmin ? null : el("button", {class: "btn small danger", onclick: run(async () => {
          if (!confirm(`Véglegesen törlöd a(z) „${m.name}” bevetést az összes pozícióadattal együtt?`)) return;
          const r = await api(`/api/missions/${m.id}`, {method: "DELETE"});
          toast(`Törölve (${r.points_deleted} pont)`);
          if (S.activeId === m.id) { S.activeId = null; rememberMission(null); }
          await fetchActives(); renderSwitcher();
          if (S.mission?.id === m.id) {
            S.mission = null; clearMap(); renderMission();
            if (S.activeId) await loadMission(S.activeId); else await loadZelloUsers();
          }
          await renderMissionList();
        })}, "Törlés"))));
  }
}

function clearMap() {
  L_.lines.forEach((l) => l.remove()); L_.lines.clear();
  L_.markers.forEach((m) => m.remove()); L_.markers.clear();
  L_.sectorGroup.clearLayers(); L_.sectors.clear();
  L_.coverage.clearLayers(); L_.lowAcc.clearLayers();
  L_.poiGroup.clearLayers(); L_.pois.clear();
  $("#searcherList").replaceChildren(); $("#sectorList").replaceChildren();
  handleAlerts([]);
}

// új bevetés űrlap
async function loadZelloUsers() {
  $("#noMission").hidden = !!S.activeId;
  if (S.activeId) return;
  const box = $("#userList");
  try { S.zelloUsers = await api("/api/zello/users"); }
  catch (e) { box.replaceChildren(el("p", {class: "error"}, `Zello felhasználók nem tölthetők be: ${e.message}`)); return; }
  box.replaceChildren(...S.zelloUsers.map((u) => el("label", {"data-q": `${u.full_name} ${u.username}`.toLowerCase()},
    el("input", {type: "checkbox", name: "u", value: u.username, "data-name": u.full_name}),
    el("span", {}, u.full_name, el("br"), el("span", {class: "sub"}, u.username,
      u.last_report_age_s != null ? ` · jelentett ${fmtAge(u.last_report_age_s)} ezelőtt` : " · nincs pozíció")))));
  if (!S.zelloUsers.length) box.replaceChildren(el("p", {class: "muted"}, "Nincs felhasználó a Zello hálózaton."));
}
$("#userFilter").addEventListener("input", (e) => {
  const q = e.target.value.toLowerCase();
  document.querySelectorAll("#userList label").forEach((l) => (l.hidden = !l.dataset.q.includes(q)));
});
$("#btnSelAll").addEventListener("click", () => document.querySelectorAll("#userList label:not([hidden]) input").forEach((c) => (c.checked = true)));
$("#btnSelNone").addEventListener("click", () => document.querySelectorAll("#userList input").forEach((c) => (c.checked = false)));
$("#formMission").addEventListener("submit", run(async (e) => {
  e.preventDefault();
  const f = e.target;
  const participants = [...f.querySelectorAll("input[name=u]:checked")].map((c) => ({zello_username: c.value, display_name: c.dataset.name}));
  if (!participants.length && !confirm("Nincs kiválasztott résztvevő. Így is indítod?")) return;
  const teams = f.teams.value.split(",").map((s) => s.trim()).filter(Boolean).map((name) => ({name}));
  const m = await api("/api/missions", {method: "POST", body: {name: f.name.value.trim(), participants, teams}});
  f.reset();
  toast("Bevetés elindítva – a pozíciógyűjtés fut.");
  await fetchActives();
  await selectMission(m.id);
}));

// ---------------------------------------------------------------- keresők panel
function renderImportWho() {
  const sel = $("#importWho");
  const prev = sel.value;
  sel.replaceChildren(
    ...S.mission.participants.map((p) => el("option", {value: p.id}, pLabel(p))),
    el("option", {value: "new"}, "+ Új személy (nem volt Zellón)"));
  if ([...sel.options].some((o) => o.value === prev)) sel.value = prev;
  $("#importNewWrap").hidden = sel.value !== "new" && !$("#importDrone").checked;
}
$("#importWho").addEventListener("change", () => { $("#importNewWrap").hidden = $("#importWho").value !== "new"; });
$("#importDrone").addEventListener("change", (e) => {
  const d = e.target.checked;
  $("#importWhoWrap").hidden = d;
  $("#importDroneHint").hidden = !d;
  $("#importNewWrap").hidden = !d && $("#importWho").value !== "new";
  $('#formImport input[name=new_name]').placeholder = d ? "pl. Lito X1" : "pl. Kovács János (kutyás)";
});
$("#formImport").addEventListener("submit", run(async (e) => {
  e.preventDefault();
  const f = e.target;
  const fd = new FormData();
  fd.append("file", f.file.files[0]);
  if (f.drone.checked) {
    fd.append("drone", "true");
    fd.append("new_name", f.new_name.value.trim() || "Drón");
  } else if (f.participant.value === "new") {
    if (!f.new_name.value.trim()) { toast("Add meg a nevet.", true); return; }
    fd.append("new_name", f.new_name.value.trim());
  } else fd.append("participant_id", f.participant.value);
  const btn = f.querySelector("button[type=submit]");
  btn.disabled = true;
  try {
    const r = await api(`/api/missions/${S.mission.id}/tracks/import`, {method: "POST", body: fd});
    let msg = `${r.participant.display_name}: ${r.inserted} új pont importálva`;
    if (r.duplicates) msg += `, ${r.duplicates} már megvolt`;
    if (r.outside_mission_window) msg += `, ${r.outside_mission_window} a bevetés idején kívül esett (kihagyva)`;
    toast(msg, r.inserted === 0);
    f.file.value = ""; f.new_name.value = "";
    await reloadMissionMeta();
    S.tracksSince = null; S.tracks = {};
    await refreshData(); await refreshCoverage();
  } finally { btn.disabled = false; }
}));

function roleChips(p) {
  const wrap = el("div", {class: "chips", role: "group", "aria-label": "Szerepek"},
    el("span", {class: "chips-label small muted"}, "Szerep (koppintással be/ki):"));
  for (const r of S.status?.roles || []) {
    const on = (p.roles || []).includes(r.key);
    wrap.append(el("button", {type: "button", class: "chip-btn" + (on ? " on" : ""), "aria-pressed": String(on),
      title: on ? `${r.label} – koppints a levételhez` : `${r.label} – koppints a beállításhoz`,
      onclick: run(async () => {
        const roles = on ? p.roles.filter((k) => k !== r.key) : [...(p.roles || []), r.key];
        await api(`/api/participants/${p.id}`, {method: "PATCH", body: {roles}});
        await reloadMissionMeta();
      })}, `${on ? "✓" : "+"} ${r.icon} ${r.label}`));
  }
  return wrap;
}

function renderSearchers(force = false) {
  updateDroneButton();
  const box = $("#searcherList");
  // a 10 mp-es frissítés ne írja felül, amit a felhasználó épp gépel
  if (!force && box.contains(document.activeElement) && document.activeElement.tagName === "INPUT") return;
  box.replaceChildren();
  if (!S.mission) return;
  renderImportWho();
  if (!S.mission.participants.length) { box.append(el("p", {class: "muted"}, "Nincs résztvevő.")); return; }
  const live = new Map((S.live?.searchers || []).map((s) => [s.username, s]));
  const editable = true;
  for (const p of S.mission.participants) {
    const s = live.get(p.zello_username);
    const last = s?.last;
    const asg = (S.live?.assignments || []).filter((a) => a.participant_id === p.id).sort((a, b) => b.created_at - a.created_at)[0];
    const teamSel = el("select", {"aria-label": "Csapat", title: "Csapat kiválasztása", onchange: run(async (e) => {
      const v = e.target.value;
      await api(`/api/participants/${p.id}`, {method: "PATCH", body: v ? {team_id: Number(v)} : {clear_team: true}});
      await reloadMissionMeta();
    })}, el("option", {value: ""}, "– nincs csapat –"),
      ...S.mission.teams.map((t) => el("option", {value: t.id, selected: t.id === p.team_id}, t.name)));
    box.append(el("div", {class: "item" + (s?.stale ? " stale" : "")},
      el("div", {class: "head clickable", onclick: () => focusUser(p.zello_username), style: "cursor:pointer"},
        el("span", {class: "dot", style: `background:${p.color}`}),
        el("b", {}, `${roleIcons(p)} ${pShort(p)}`.trim(), p.callsign ? el("span", {class: "small muted", style: "font-weight:400"}, ` · ${p.display_name}`) : null),
        el("span", {class: "small muted" + (s?.stale ? " stale-tag" : ""), title: s?.stale ? "Nincs friss pozíció a Zellótól" : ""},
          last ? `${s?.stale ? "⚠ " : ""}${fmtAge(s.age_s)}` : "nincs pozíció")),
      (p.roles || []).includes("drone") && drone.status ? droneChip(p) : null,
      el("div", {class: "meta"},
        el("span", {}, last?.battery != null ? `🔋 ${Math.round(last.battery)}%` : "🔋 –"),
        el("span", {}, last?.accuracy != null ? `📍 ±${Math.round(last.accuracy)} m` : "📍 –"),
        el("span", {}, `${(S.tracks[p.zello_username] || []).length} pont`)),
      editable ? el("div", {class: "row"}, teamSel,
        el("input", {type: "color", value: p.color, title: "Szín", style: "flex:none;width:40px;padding:0", onchange: run(async (e) => {
          await api(`/api/participants/${p.id}`, {method: "PATCH", body: {color: e.target.value}}); await reloadMissionMeta();
        })})) : null,
      asg ? el("div", {class: "asg " + asg.status},
        asg.status === "arrived" ? `✅ Megérkezett: ${asg.label} (${fmtTime(asg.arrived_at)})`
          : `🎯 ${asg.label}${asg.remaining_m != null ? ` – még ${asg.remaining_m >= 1000 ? (asg.remaining_m / 1000).toFixed(1) + " km" : asg.remaining_m + " m"}` : ""}${asg.sent_via_zello ? " · Zellón kiküldve" : " · ⚠️ nincs kiküldve"}`,
        asg.status === "active" ? el("button", {class: "link", type: "button", style: "margin-left:8px", onclick: run(async () => {
          await api(`/api/assignments/${asg.id}/cancel`, {method: "POST"}); await refreshData();
        })}, "visszavonás") : null) : null,
      editable ? roleChips(p) : null,
      editable ? el("div", {class: "row"},
        el("input", {class: "callsign-input", maxlength: "60", value: p.callsign_override || "",
          placeholder: p.callsign ? `Hívójel: ${p.callsign} (auto)` : "Hívójel (opcionális)",
          title: "Üresen hagyva automatikus: csapat + szerep", onchange: run(async (e) => {
            await api(`/api/participants/${p.id}`, {method: "PATCH", body: {callsign: e.target.value}}); await reloadMissionMeta();
          })})) : null));
  }
}

// ---------------------------------------------------------------- szektorok
function sectorStyle(s) {
  const team = s.team_id ? S.mission.teams.find((t) => t.id === s.team_id) : null;
  const c = team?.color || s.color || "#3388ff";
  return {color: c, weight: 2, fillColor: c, fillOpacity: 0.08, dashArray: "6 4"};
}

function renderSectors() {
  if (!S.mission) return;
  renderPois();
  // térkép
  const keep = new Set(S.mission.sectors.map((s) => s.id));
  L_.sectors.forEach((layer, id) => { if (!keep.has(id)) { L_.sectorGroup.removeLayer(layer); L_.sectors.delete(id); } });
  const pct = new Map((S.coverage?.sectors || []).map((r) => [r.id, r]));
  for (const s of S.mission.sectors) {
    let layer = L_.sectors.get(s.id);
    const label = `${esc(s.name)}${pct.has(s.id) ? ` – ${pct.get(s.id).covered_percent}%` : ""}`;
    if (!layer) {
      layer = L.geoJSON({type: "Feature", geometry: s.geometry, properties: {}}, {style: () => sectorStyle(s), pmIgnore: false});
      layer.bindTooltip(label, {permanent: true, direction: "center", className: "sector-label"});
      layer.addTo(L_.sectorGroup);
      L_.sectors.set(s.id, layer);
    } else if (!layer._editing) {
      layer.clearLayers(); layer.addData({type: "Feature", geometry: s.geometry, properties: {}});
      layer.setStyle(sectorStyle(s));
      layer.setTooltipContent(label);
    }
  }
  // lista
  const box = $("#sectorList");
  box.replaceChildren();
  if (!S.mission.sectors.length) { box.append(el("p", {class: "muted"}, "Nincs szektor. Rajzolj a térképre, vagy importálj GeoJSON/KML fájlt.")); return; }
  for (const s of S.mission.sectors) {
    const r = pct.get(s.id);
    const areaM2 = turf.area({type: "Feature", geometry: s.geometry, properties: {}});
    const p = r?.covered_percent ?? null;
    const teamSel = el("select", {"aria-label": "Csapat", title: "Csapat kiválasztása", onchange: run(async (e) => {
      const v = e.target.value;
      await api(`/api/sectors/${s.id}`, {method: "PATCH", body: v ? {team_id: Number(v)} : {clear_team: true}});
      await reloadMissionMeta();
    })}, el("option", {value: ""}, "– nincs csapat –"),
      ...S.mission.teams.map((t) => el("option", {value: t.id, selected: t.id === s.team_id}, t.name)));
    const layer = L_.sectors.get(s.id);
    const editBtn = el("button", {class: "btn small"}, layer?._editing ? "Mentés" : "Alakzat");
    editBtn.addEventListener("click", run(async () => {
      if (!layer) return;
      if (!layer._editing) {
        layer._editing = true;
        layer.eachLayer((l) => l.pm.enable({allowSelfIntersection: false}));
        editBtn.textContent = "Mentés";
        map.fitBounds(layer.getBounds().pad(0.2));
      } else {
        layer.eachLayer((l) => l.pm.disable());
        const gj = layer.toGeoJSON();
        const geom = gj.features ? gj.features[0].geometry : gj.geometry;
        layer._editing = false;
        await api(`/api/sectors/${s.id}`, {method: "PATCH", body: {geometry: geom}});
        await reloadMissionMeta(); await refreshCoverage();
        toast("Szektor mentve");
      }
    }));
    box.append(el("div", {class: "item"},
      el("div", {class: "head"},
        el("span", {class: "dot", style: `background:${sectorStyle(s).color}`}),
        el("b", {class: "clickable", onclick: () => layer && map.fitBounds(layer.getBounds().pad(0.2))}, s.name),
        el("span", {class: "pct"}, p == null ? "–" : `${p}%`)),
      el("div", {class: "bar"}, el("i", {style: `width:${p ?? 0}%`})),
      el("div", {class: "meta"}, `Terület: ${fmtArea(areaM2)}`),
      el("div", {class: "row"}, teamSel, editBtn,
        el("button", {class: "btn small", title: "Átnevezés", onclick: run(async () => {
          const n = prompt("Szektor neve:", s.name); if (!n) return;
          await api(`/api/sectors/${s.id}`, {method: "PATCH", body: {name: n}}); await reloadMissionMeta();
        })}, "✎"),
        el("button", {class: "btn small danger", title: "Törlés", onclick: run(async () => {
          if (!confirm(`Törlöd a(z) „${s.name}” szektort?`)) return;
          await api(`/api/sectors/${s.id}`, {method: "DELETE"}); await reloadMissionMeta(); await refreshCoverage();
        })}, "🗑"))));
  }
}

function startDraw(shape) {
  if (!S.mission) { toast("Előbb nyiss meg egy bevetést.", true); return; }
  map.pm.enableDraw(shape, {snappable: true, finishOn: shape === "Polygon" ? "dblclick" : null});
  if (window.innerWidth < 900) panel.classList.remove("open");
  toast(shape === "Polygon" ? "Kattints a sarokpontokra; az első pontra kattintva zárul." : "Húzd ki a téglalapot.");
}
$("#btnDrawPoly").addEventListener("click", () => startDraw("Polygon"));
$("#btnDrawRect").addEventListener("click", () => startDraw("Rectangle"));
map.on("pm:create", run(async (e) => {
  const gj = e.layer.toGeoJSON();
  e.layer.remove();
  const areaM2 = turf.area(gj);
  const name = prompt(`Szektor neve (terület: ${fmtArea(areaM2)}):`, `Szektor ${S.mission.sectors.length + 1}`);
  if (!name) return;
  await api(`/api/missions/${S.mission.id}/sectors`, {method: "POST", body: {name, geometry: gj.geometry}});
  await reloadMissionMeta(); await refreshCoverage();
  toast("Szektor létrehozva");
}));
$("#fileSectors").addEventListener("change", run(async (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file || !S.mission) return;
  const fd = new FormData();
  fd.append("file", file);
  const created = await api(`/api/missions/${S.mission.id}/sectors/import`, {method: "POST", body: fd});
  toast(`${created.length} szektor importálva`);
  await reloadMissionMeta(); await refreshCoverage(); fitAll();
}));
$("#btnDemoSectors").addEventListener("click", run(async () => {
  if (!S.mission) return;
  const fc = await api("/api/mock/sectors");
  const fd = new FormData();
  fd.append("file", new Blob([JSON.stringify(fc)], {type: "application/geo+json"}), "demo.geojson");
  const created = await api(`/api/missions/${S.mission.id}/sectors/import`, {method: "POST", body: fd});
  // demó: a szektorok sorban a csapatokhoz rendelve; a szektor szimulált keresője
  // (ha még nincs csapata) ugyanabba a csapatba kerül
  const teams = S.mission.teams;
  if (teams.length) {
    for (let i = 0; i < created.length; i++) {
      const team = teams[i % teams.length];
      await api(`/api/sectors/${created[i].id}`, {method: "PATCH", body: {team_id: team.id}});
      const p = participant(fc.features[i]?.properties?.searcher);
      if (p && p.team_id == null) await api(`/api/participants/${p.id}`, {method: "PATCH", body: {team_id: team.id}});
    }
  }
  toast(`${created.length} demó szektor betöltve`);
  await reloadMissionMeta(); await refreshCoverage(); fitAll();
}));

map.on("overlayadd", (e) => {
  if (e.layer !== L_.lowAcc) return;
  renderAll();
  const th = S.status?.config?.accuracy_threshold_m;
  toast(`Szürke pöttyök: olyan pozíciók, ahol a telefon GPS-pontossága rosszabb volt, mint ±${th ?? 50} m (pl. épületben, sűrű erdőben). `
    + "Ezek nem számítanak bele a nyomvonalba és a lefedettségbe – csak tájékoztatásul látszanak.", false, 10000);
});


// ---------------------------------------------------------------- what3words
// A kulcs a szerveren van; a felület a /api/w3w/* végpontokon keresztül kérdez.
// Adatvédelem: kereső pozíciója csak kifejezett kattintásra megy a what3words-höz.
L_.w3wGrid = L.layerGroup();
let w3wSearchMarker = null;

map.on("contextmenu", (e) => w3wPopupAt(e.latlng.lat, e.latlng.lng));

async function initW3W() {
  try { S.w3w = await api("/api/w3w/status"); } catch (e) { S.w3w = {enabled: false}; }
  if (!S.w3w.enabled || initW3W.done) return;  // a boot 502 után újrafuthat: a vezérlő és a kezelő csak egyszer kerüljön fel
  initW3W.done = true;
  layerControl.addOverlay(L_.w3wGrid, "what3words rács (3 m)");
  W3WControl.addTo(map);
  map.on("moveend overlayadd", refreshW3WGrid);
}

function copyText(text) {
  if (navigator.clipboard?.writeText) navigator.clipboard.writeText(text).then(() => toast("Vágólapra másolva"), () => prompt("Másold ki:", text));
  else prompt("Másold ki:", text);
}

function w3wBlock(addr) {
  const words = `///${addr.words}`;
  return el("div", {class: "w3w"},
    el("div", {class: "w3w-words"}, el("span", {class: "w3w-slashes"}, "///"), addr.words),
    addr.nearest_place ? el("div", {class: "small muted"}, `Közel: ${addr.nearest_place}`) : null,
    addr.mock ? el("div", {class: "small error"}, "MOCK – nem valódi what3words cím!") : null,
    el("div", {class: "row wrap"},
      el("button", {class: "btn small", type: "button", onclick: () => copyText(words)}, "Másolás"),
      /^https:\/\//.test(addr.map_url || "") ? el("a", {class: "btn small", href: addr.map_url, target: "_blank", rel: "noopener noreferrer"}, "w3w térkép") : null));
}

function coordBlock(lat, lon) {
  const txt = `${lat.toFixed(6)}, ${lon.toFixed(6)}`;
  return el("div", {class: "small"}, `📍 ${txt} `, el("button", {class: "link", type: "button", onclick: () => copyText(txt)}, "másol"));
}

async function w3wPopupAt(lat, lon, title, poi) {
  const dispatchBtn = isActiveView() ? el("button", {class: "btn small primary", type: "button",
    onclick: () => openDispatch(lat, lon, poi ? poi.name : (title || "Célpont"), poi?.id)}, "🎯 Irányítás ide") : null;
  const body = el("div", {class: "w3w-popup"}, title ? el("b", {}, title) : null, coordBlock(lat, lon), dispatchBtn,
    S.w3w?.enabled ? el("div", {class: "muted small"}, "what3words lekérése…") : el("span"));
  const popup = L.popup({maxWidth: 280}).setLatLng([lat, lon]).setContent(body).openOn(map);
  if (!S.w3w?.enabled) return;
  try {
    const addr = await api(`/api/w3w/to-words?lat=${lat}&lon=${lon}`);
    body.lastChild.replaceWith(w3wBlock(addr));
  } catch (e) {
    body.lastChild.replaceWith(el("div", {class: "small error"}, e.message));
  }
  popup.update();
}

async function w3wSearch(text) {
  const addr = await api(`/api/w3w/to-coords?words=${encodeURIComponent(text.trim())}`);
  if (w3wSearchMarker) w3wSearchMarker.remove();
  const icon = L.divIcon({className: "w3w-icon", html: "<div>///</div>", iconSize: [28, 28], iconAnchor: [14, 14]});
  w3wSearchMarker = L.marker([addr.lat, addr.lon], {icon}).addTo(map);
  const s = addr.square;
  const sq = s && s.south != null ? L.rectangle([[s.south, s.west], [s.north, s.east]], {color: "#e11f26", weight: 2, fillOpacity: 0.25}).addTo(map) : null;
  w3wSearchMarker.on("remove", () => sq && sq.remove());
  const dispatchBtn = isActiveView() ? el("button", {class: "btn small primary", type: "button",
    onclick: () => openDispatch(addr.lat, addr.lon, `///${addr.words}`)}, "🎯 Irányítás ide") : null;
  const body = el("div", {class: "w3w-popup"}, el("b", {}, "Keresett hely"), w3wBlock(addr), coordBlock(addr.lat, addr.lon),
    dispatchBtn, el("button", {class: "link", type: "button", onclick: () => w3wSearchMarker && w3wSearchMarker.remove()}, "jelölő törlése"));
  w3wSearchMarker.bindPopup(body, {maxWidth: 280});
  map.flyTo([addr.lat, addr.lon], Math.max(map.getZoom(), 18));
  map.once("moveend", () => w3wSearchMarker && w3wSearchMarker.openPopup());
}

const W3WControl = L.Control.extend({
  options: {position: "topleft"},
  onAdd() {
    const input = el("input", {type: "search", placeholder: "///szó.szó.szó", "aria-label": "what3words keresés", autocapitalize: "off", autocomplete: "off", spellcheck: "false", list: "w3wSuggestList"});
    const list = el("datalist", {id: "w3wSuggestList"});
    const form = el("form", {class: "w3w-search leaflet-bar"}, input, list, el("button", {type: "submit", title: "Keresés", "aria-label": "Keresés"}, "🔎"));
    form.addEventListener("submit", run(async (e) => { e.preventDefault(); if (input.value.trim()) { await w3wSearch(input.value); input.blur(); } }));
    // AutoSuggest: félrehallott / hiányos címre javaslatok a térképközéphez közel (gépelés után ~350 ms)
    let timer = null, lastQ = "", seq = 0;
    input.addEventListener("input", () => {
      clearTimeout(timer);
      const q = input.value.trim().replace(/^\/+/, "").toLowerCase();
      if ([...list.options].some((o) => o.value === input.value.trim())) { form.requestSubmit(); return; }  // listából választott
      if (!/^[^.\s\d]+\.[^.\s\d]+\.[^.\s\d]+$/u.test(q) || q === lastQ) return;
      timer = setTimeout(async () => {
        lastQ = q; const my = ++seq; const c = map.getCenter();
        try {
          const r = await api(`/api/w3w/suggest?q=${encodeURIComponent(q)}&lat=${c.lat.toFixed(6)}&lon=${c.lng.toFixed(6)}`);
          if (my !== seq) return;
          list.replaceChildren(...r.suggestions.map((s) => el("option", {value: `///${s.words}`,
            label: [s.nearest_place, s.distance_km != null ? `${s.distance_km} km` : null].filter(Boolean).join(" · ")})));
        } catch (e) { /* a javaslat csak segítség – hibánál a sima keresés megmarad */ }
      }, 350);
    });
    L.DomEvent.disableClickPropagation(form);
    L.DomEvent.disableScrollPropagation(form);
    return form;
  },
});
W3WControl.addTo = function (m) { if (!this._inst) this._inst = new W3WControl(); this._inst.addTo(m); };

let w3wGridTimer = null;
function refreshW3WGrid() {
  clearTimeout(w3wGridTimer);
  w3wGridTimer = setTimeout(run(async () => {
    if (!map.hasLayer(L_.w3wGrid)) return;
    L_.w3wGrid.clearLayers();
    if (map.getZoom() < 18) { return; }
    const b = map.getBounds();
    const r = await api(`/api/w3w/grid?south=${b.getSouth()}&west=${b.getWest()}&north=${b.getNorth()}&east=${b.getEast()}`);
    L.polyline(r.lines, {color: "#e11f26", weight: 0.6, opacity: 0.6, interactive: false}).addTo(L_.w3wGrid);
  }), 400);
}
map.on("overlayadd", (e) => { if (e.layer === L_.w3wGrid && map.getZoom() < 18) toast("A what3words rács 18-as nagyítástól látszik."); });


// ---------------------------------------------------------------- fix pontok
const poiKind = (k) => (S.status?.poi_kinds || []).find((x) => x.key === k) || {label: k, icon: "📍", color: "#555"};
const commandPoi = () => S.mission?.pois?.find((x) => x.kind === "command");

function distFromCommand(pos) {
  const c = commandPoi();
  if (!c) return "";
  const d = turf.distance(turf.point([c.lon, c.lat]), turf.point([pos.lon, pos.lat]), {units: "meters"});
  return `<br>Műveletirányítástól: ${d >= 1000 ? (d / 1000).toFixed(2) + " km" : Math.round(d) + " m"}`;
}

function poiIcon(x) {
  const k = poiKind(x.kind);
  const big = x.kind === "command" || x.kind === "pls";
  return L.divIcon({
    className: "poi-icon" + (big ? " big" : ""),
    html: `<div class="poi-pin" style="background:${esc(k.color)}">${esc(k.icon)}</div><div class="poi-lbl">${esc(x.name)}</div>`,
    iconSize: big ? [34, 34] : [28, 28], iconAnchor: big ? [17, 17] : [14, 14],
  });
}

function poiPopup(x) {
  const k = poiKind(x.kind);
  const body = el("div", {class: "w3w-popup"},
    el("b", {}, `${k.icon} ${x.name}`),
    x.name !== k.label ? el("div", {class: "small muted"}, k.label) : null,
    x.found_by || x.found_at ? el("div", {class: "small"}, [x.found_by ? `Találta: ${x.found_by}` : null,
      x.found_at ? fmtDateTime(x.found_at) : null].filter(Boolean).join(" · ")) : null,
    x.note ? el("div", {class: "small"}, x.note) : null,
    (x.photos || []).length ? el("div", {class: "fb-thumbs"}, ...x.photos.map((pid) => {
      const src = `/api/pois/${x.id}/photos/${pid}`;
      return el("a", {href: src, target: "_blank", rel: "noopener"}, el("img", {src, alt: "Fotó", loading: "lazy"}));
    })) : null,
    coordBlock(x.lat, x.lon),
    el("div", {class: "row wrap"},
      isActiveView() ? el("button", {class: "btn small primary", type: "button", onclick: () => openDispatch(x.lat, x.lon, x.name, x.id)}, "🎯 Irányítás ide") : null,
      S.w3w?.enabled ? el("button", {class: "btn small", type: "button", onclick: () => w3wPopupAt(x.lat, x.lon, x.name)}, "/// w3w") : null,
      x.kind === "clue" ? el("button", {class: "btn small", type: "button", onclick: () => { map.closePopup(); openClue(x); }}, "Adatlap / fotó")
      : el("button", {class: "btn small", type: "button", onclick: run(async () => {
        const n = prompt("Név:", x.name); if (n == null) return;
        const note = prompt("Megjegyzés (pl. nyitvatartás, ki felel érte):", x.note || ""); if (note == null) return;
        await api(`/api/pois/${x.id}`, {method: "PATCH", body: {name: n, note}}); map.closePopup(); await reloadMissionMeta();
      })}, "Szerkesztés"),
      el("button", {class: "btn small danger", type: "button", onclick: run(async () => {
        if (!confirm(`Törlöd: ${x.name}?`)) return;
        await api(`/api/pois/${x.id}`, {method: "DELETE"}); map.closePopup(); await reloadMissionMeta();
      })}, "Törlés")));
  return body;
}

function renderPois() {
  const pois = S.mission?.pois || [];
  const keep = new Set(pois.map((x) => x.id));
  L_.pois.forEach((mk, id) => { if (!keep.has(id)) { L_.poiGroup.removeLayer(mk); L_.pois.delete(id); } });
  for (const x of pois) {
    let mk = L_.pois.get(x.id);
    if (!mk) {
      mk = L.marker([x.lat, x.lon], {icon: poiIcon(x), draggable: true, zIndexOffset: 500, autoPan: true}).addTo(L_.poiGroup);
      mk.on("dragend", run(async () => {
        const ll = mk.getLatLng();
        await api(`/api/pois/${mk._poi.id}`, {method: "PATCH", body: {lat: ll.lat, lon: ll.lng}});
        await reloadMissionMeta();
        toast(`${mk._poi.name} áthelyezve`);
      }));
      mk.on("click", () => L.popup({maxWidth: 280}).setLatLng(mk.getLatLng()).setContent(poiPopup(mk._poi)).openOn(map));
      L_.pois.set(x.id, mk);
    } else {
      mk.setLatLng([x.lat, x.lon]); mk.setIcon(poiIcon(x));
    }
    mk._poi = x;
  }
  // panel
  const sel = $("#poiKind");
  if (!sel.options.length) {
    sel.replaceChildren(...(S.status?.poi_kinds || []).map((k) => el("option", {value: k.key}, `${k.icon} ${k.label}`)));
  }
  updatePlaceBtn();
  const list = $("#poiList");
  list.replaceChildren();
  if (!pois.length) { list.append(el("p", {class: "muted"}, "Még nincs fix pont. Kezdd a Műveletirányítással!")); return; }
  const order = (S.status?.poi_kinds || []).map((k) => k.key);
  for (const x of [...pois].sort((a, b) => order.indexOf(a.kind) - order.indexOf(b.kind) || a.id - b.id)) {
    const k = poiKind(x.kind);
    list.append(el("div", {class: "item clickable", onclick: () => { map.flyTo([x.lat, x.lon], Math.max(map.getZoom(), 17)); if (window.innerWidth < 900) panel.classList.remove("open"); }},
      el("div", {class: "head"}, el("span", {class: "dot", style: `background:${k.color}`}), el("b", {}, `${k.icon} ${x.name}`)),
      (x.name !== k.label || x.note) ? el("div", {class: "meta"}, x.name !== k.label ? el("span", {}, k.label) : null, x.note ? el("span", {}, x.note) : null) : null));
  }
}

function updatePlaceBtn() {
  const kind = $("#poiKind").value;
  const k = poiKind(kind);
  const exists = k.unique && S.mission?.pois?.some((x) => x.kind === kind);
  $("#btnPlacePoi").textContent = exists ? "Áthelyezés" : "Lerakás";
}
$("#poiKind").addEventListener("change", updatePlaceBtn);

let placingPoi = null;  // a térkép-kattintásra váró lerakás kezelője
function cancelPlacing() {
  if (!placingPoi) return;
  map.off("click", placingPoi);
  placingPoi = null;
  map.getContainer().style.cursor = "";
}
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && placingPoi) { cancelPlacing(); toast("Lerakás megszakítva"); } });
$("#btnPlacePoi").addEventListener("click", () => {
  if (!S.mission) { toast("Előbb nyiss meg egy bevetést.", true); return; }
  cancelPlacing();
  const kind = $("#poiKind").value;
  const k = poiKind(kind);
  const existing = k.unique ? S.mission.pois.find((x) => x.kind === kind) : null;
  map.getContainer().style.cursor = "crosshair";
  if (window.innerWidth < 900) panel.classList.remove("open");
  toast(`Kattints a térképre: ${k.label} (megszakítás: Esc)`);
  map.once("click", placingPoi = run(async (e) => {
    placingPoi = null;
    map.getContainer().style.cursor = "";
    const {lat, lng} = e.latlng;
    if (existing) {
      await api(`/api/pois/${existing.id}`, {method: "PATCH", body: {lat, lon: lng}});
    } else if (kind === "clue") {
      openClue({lat, lon: lng});  // adatlap: ki, mikor, megjegyzés, fotó (#2)
      return;
    } else {
      const name = prompt("Név:", k.label);
      if (name == null) return;
      if (!await sendOrQueue(`/api/missions/${S.mission.id}/pois`, {kind, name, lat, lon: lng}, name)) return;  // sorba állt
    }
    await reloadMissionMeta();
    toast(`${k.label} ${existing ? "áthelyezve" : "lerakva"}`);
  }));
});

// ---- nyom / talált tárgy adatlap (#2): új nyom lerakásakor és meglévő szerkesztésekor
const clue = {poi: null, pos: null, files: []};
const toLocalInput = (ts) => { const d = new Date(ts * 1000); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 16); };
function openClue(target) {
  const f = $("#formClue");
  f.reset();
  clue.poi = target.id ? target : null;
  clue.pos = {lat: target.lat, lon: target.lon};
  clue.files = [];
  f.name.value = clue.poi?.name || "Nyom";
  f.found_by.value = clue.poi?.found_by || "";
  f.found_at.value = toLocalInput(clue.poi?.found_at || nowS());
  f.note.value = clue.poi?.note || "";
  $("#clueWho").replaceChildren(...(S.mission?.participants || []).map((p) => el("option", {value: pLabel(p)})));
  renderClueThumbs();
  $("#dlgClue").showModal();
  f.name.select();
}
function renderClueThumbs() {
  const box = $("#clueThumbs");
  box.querySelectorAll("img[data-blob]").forEach((i) => URL.revokeObjectURL(i.src));
  const saved = (clue.poi?.photos || []).map((pid) => el("figure", {},
    el("img", {src: `/api/pois/${clue.poi.id}/photos/${pid}`, alt: "Fotó"}),
    el("button", {type: "button", title: "Fotó törlése", "aria-label": "Fotó törlése", onclick: run(async () => {
      if (!confirm("Törlöd ezt a fotót?")) return;
      await api(`/api/pois/${clue.poi.id}/photos/${pid}`, {method: "DELETE"});
      clue.poi.photos = clue.poi.photos.filter((x) => x !== pid); renderClueThumbs(); await reloadMissionMeta();
    })}, "×")));
  const pending = clue.files.map((file, i) => el("figure", {},
    el("img", {src: URL.createObjectURL(file), "data-blob": "1", alt: `Új fotó ${i + 1}`}),
    el("button", {type: "button", title: "Eltávolítás", "aria-label": "Eltávolítás", onclick: () => { clue.files.splice(i, 1); renderClueThumbs(); }}, "×")));
  box.replaceChildren(...saved, ...pending);
}
$("#clueFile").addEventListener("change", (e) => {
  for (const file of e.target.files) {
    if (!/^image\/(png|jpeg|webp|gif)$/.test(file.type)) { toast("Csak PNG, JPEG, WebP vagy GIF kép", true); continue; }
    if (file.size > 5 * 1024 * 1024) { toast("A fotó túl nagy (max. 5 MB)", true); continue; }
    if ((clue.poi?.photos || []).length + clue.files.length >= 6) { toast("Legfeljebb 6 fotó", true); break; }
    clue.files.push(file);
  }
  e.target.value = "";
  renderClueThumbs();
});
$("#btnClueCancel").addEventListener("click", () => $("#dlgClue").close());
$("#formClue").addEventListener("submit", run(async (e) => {
  e.preventDefault();
  const f = e.target;
  const body = {name: f.name.value.trim() || "Nyom", found_by: f.found_by.value.trim(), note: f.note.value.trim(),
    found_at: f.found_at.value ? Math.floor(new Date(f.found_at.value).getTime() / 1000) : null};
  const poi = clue.poi
    ? await api(`/api/pois/${clue.poi.id}`, {method: "PATCH", body})
    : await api(`/api/missions/${S.mission.id}/pois`, {method: "POST", body: {kind: "clue", ...body, lat: clue.pos.lat, lon: clue.pos.lon}});
  clue.poi = {...poi, photos: poi.photos || clue.poi?.photos || []};
  const id = clue.poi.id;
  let failed = 0;
  const rejected = [];
  for (const file of [...clue.files]) {
    const fd = new FormData();
    fd.append("file", file, file.name || "foto.jpg");
    try {
      const photo = await api(`/api/pois/${id}/photos`, {method: "POST", body: fd});
      clue.files.splice(clue.files.indexOf(file), 1);
      clue.poi.photos.push(photo.id);
    } catch (err) {
      if (retryable(err)) failed++;
      else { clue.files.splice(clue.files.indexOf(file), 1); rejected.push(err.message); }
    }
  }
  if (failed) {  // a sikertelen fotók a párbeszédablakban maradnak; a Mentés csak ezeket küldi újra
    renderClueThumbs();
    toast(`Nyom mentve, de ${failed} fotó feltöltése nem sikerült – a Mentés újrapróbálja.`, true);
    try { await reloadMissionMeta(); } catch (err) { /* kiesés alatt a sáv jelzi */ }
    return;
  }
  $("#dlgClue").close();
  toast(rejected.length ? `Nyom mentve, de ${rejected.length} fotót a szerver elutasított: ${rejected.join("; ")}` : "Nyom mentve.",
    rejected.length > 0);
  await reloadMissionMeta();
}));

// ---------------------------------------------------------------- irányítás
L_.asgGroup = L.layerGroup().addTo(map);
S.asgStatus = new Map();

function handleAssignments(list) {
  // megérkezés értesítés
  for (const a of list) {
    const prev = S.asgStatus.get(a.id);
    if (prev === "active" && a.status === "arrived") {
      const p = S.mission.participants.find((x) => x.id === a.participant_id);
      toast(`✅ ${pLabel(p)} megérkezett: ${a.label}`);
      if (navigator.vibrate) navigator.vibrate([100, 50, 100]);
    }
    S.asgStatus.set(a.id, a.status);
  }
  // térkép: célpont + szaggatott vonal az aktív feladatokhoz
  L_.asgGroup.clearLayers();
  if (!S.play.live) return;
  const targets = new Map();
  for (const a of list.filter((x) => x.status === "active")) {
    const key = `${a.lat.toFixed(6)},${a.lon.toFixed(6)}`;
    if (!targets.has(key)) targets.set(key, {a, names: []});
    const p = S.mission.participants.find((x) => x.id === a.participant_id);
    targets.get(key).names.push(pShort(p));
    const s = S.live?.searchers.find((x) => x.username === a.username);
    if (s?.last) {
      L.polyline([[s.last.lat, s.last.lon], [a.lat, a.lon]], {color: p?.color || "#333", weight: 2, dashArray: "6 6", interactive: false}).addTo(L_.asgGroup);
    }
  }
  for (const {a, names} of targets.values()) {
    L.marker([a.lat, a.lon], {icon: L.divIcon({className: "asg-icon", html: "<div>🎯</div>", iconSize: [26, 26], iconAnchor: [13, 13]}), zIndexOffset: 400})
      .bindTooltip(`${esc(a.label)} ← ${esc(names.join(", "))}`, {direction: "top"}).addTo(L_.asgGroup);
  }
}

async function loadChannels() {
  const sel = $("#dispatchChannel");
  if (!S.mission || S.mission.status !== "active" || !S.status?.dispatch?.enabled) {
    sel.parentElement.hidden = true; sel.parentElement.previousElementSibling.hidden = true; $("#dispatchHint").hidden = true; return;
  }
  sel.parentElement.hidden = false; sel.parentElement.previousElementSibling.hidden = false; $("#dispatchHint").hidden = false;
  let chans = [];
  try { chans = S.zelloChannels ||= await api("/api/zello/channels"); } catch (e) { toast(e.message, true); }
  const def = S.status.dispatch.default_channel;
  const cur = S.mission.dispatch_channel || "";
  sel.replaceChildren(
    el("option", {value: ""}, def ? `Alapértelmezett (${def})` : "– válassz csatornát –"),
    ...chans.map((c) => el("option", {value: c, selected: c === cur}, c)));
}
$("#dispatchChannel").addEventListener("change", run(async (e) => {
  await api(`/api/missions/${S.mission.id}`, {method: "PATCH", body: {dispatch_channel: e.target.value}});
  S.mission.dispatch_channel = e.target.value || null;
  toast("Irányítási csatorna mentve");
}));

let dispCtx = null;
function openDispatch(lat, lon, label, poiId) {
  if (!isActiveView()) { toast("Csak aktív bevetésben lehet irányítani.", true); return; }
  map.closePopup();
  dispCtx = {lat, lon, poiId};
  const f = $("#formDispatch");
  f.hidden = false; $("#dispResult").hidden = true;
  f.label.value = label || "Célpont"; f.note.value = "";
  f.send_zello.checked = !!S.status?.dispatch?.enabled;
  f.send_zello.disabled = !S.status?.dispatch?.enabled;
  $("#dispTarget").textContent = `${lat.toFixed(6)}, ${lon.toFixed(6)}`;
  const who = $("#dispWho");
  who.replaceChildren();
  const ps = S.mission.participants.filter((p) => !p.zello_username.startsWith("import:"));
  for (const t of S.mission.teams) {
    const members = ps.filter((p) => p.team_id === t.id);
    if (!members.length) continue;
    const teamBox = el("input", {type: "checkbox", "data-team": t.id});
    teamBox.addEventListener("change", () => who.querySelectorAll(`input[data-in-team="${t.id}"]`).forEach((c) => (c.checked = teamBox.checked)));
    who.append(el("label", {class: "team-row"}, teamBox, el("b", {}, `Egész csapat: ${t.name}`)));
    for (const p of members) who.append(personRow(p, t.id));
  }
  const loose = ps.filter((p) => !p.team_id);
  for (const p of loose) who.append(personRow(p, null));
  if (!ps.length) who.append(el("p", {class: "muted small"}, "Nincs résztvevő."));
  $("#dlgDispatch").showModal();
}
function personRow(p, teamId) {
  const s = S.live?.searchers.find((x) => x.username === p.zello_username);
  let dist = "";
  if (s?.last && dispCtx) {
    const d = turf.distance(turf.point([s.last.lon, s.last.lat]), turf.point([dispCtx.lon, dispCtx.lat]), {units: "meters"});
    dist = ` · ${d >= 1000 ? (d / 1000).toFixed(1) + " km" : Math.round(d) + " m"}`;
  }
  return el("label", {style: teamId ? "padding-left:28px" : null},
    el("input", {type: "checkbox", value: p.id, "data-in-team": teamId ?? ""}),
    el("span", {}, `${roleIcons(p)} ${pLabel(p)}`.trim(), el("span", {class: "sub"}, dist)));
}
$("#btnDispCancel").addEventListener("click", () => $("#dlgDispatch").close());
$("#formDispatch").addEventListener("submit", run(async (e) => {
  e.preventDefault();
  const f = e.target;
  const pids = [...$("#dispWho").querySelectorAll("input[type=checkbox][value]:checked")].map((c) => Number(c.value));
  if (!pids.length) { toast("Válassz legalább egy keresőt.", true); return; }
  $("#btnDispSend").disabled = true;
  try {
    const r = await api(`/api/missions/${S.mission.id}/assignments`, {method: "POST", body: {
      participant_ids: pids, lat: dispCtx.lat, lon: dispCtx.lon, label: f.label.value.trim() || "Célpont",
      note: f.note.value.trim() || null, poi_id: dispCtx.poiId ?? null, send_zello: f.send_zello.checked}});
    f.hidden = true;
    const box = $("#dispResult");
    box.hidden = false;
    box.replaceChildren(el("h3", {}, "Irányítás elküldve"),
      el("p", {class: "small muted"}, r.channel ? `Csatorna: ${r.channel}` : "Nincs Zello csatorna beállítva – küldd el az üzenetet más úton."),
      ...r.assignments.map((a) => el("div", {class: "item"},
        el("div", {class: "head"}, el("b", {}, a.display), el("span", {}, a.sent_via_zello ? "✅ Zellón" : "⚠️ nem ment ki")),
        a.send_error ? el("div", {class: "small error"}, a.send_error) : null,
        a.sent_via_zello ? null : el("div", {class: "row wrap"},
          el("button", {class: "btn small", type: "button", onclick: () => copyText(a.text)}, "Üzenet másolása"),
          el("a", {class: "btn small", href: `sms:?&body=${encodeURIComponent(a.text)}`}, "SMS")))),
      el("div", {class: "row wrap"},
        el("a", {class: "btn small", href: r.maps_link, target: "_blank", rel: "noopener noreferrer"}, "Google Maps"),
        el("a", {class: "btn small", href: r.nav_links?.apple, target: "_blank", rel: "noopener noreferrer"}, "Apple Térképek"),
        r.nav_links?.w3w ? el("a", {class: "btn small", href: r.nav_links.w3w, target: "_blank", rel: "noopener noreferrer"}, "what3words") : null,
        el("button", {class: "btn primary", type: "button", onclick: () => $("#dlgDispatch").close()}, "Bezárás")));
    await refreshData();
  } finally { $("#btnDispSend").disabled = false; }
}));

// ---------------------------------------------------------------- visszajelzés + használati napló
const usageLast = new Map();
/** Kliensoldali funkció-használat jelzése (funkciónként legfeljebb 30 mp-enként egyszer). */
function usage(feature) {
  const now = Date.now();
  if (now - (usageLast.get(feature) || 0) < 30_000) return;
  usageLast.set(feature, now);
  fetch("/api/usage", {method: "POST", credentials: "same-origin",
    headers: {"Content-Type": "application/json", "X-Requested-With": "zello-sar"},
    body: JSON.stringify({feature})}).catch(() => {});
}
map.on("overlayadd overlayremove", (e) => usage(e.layer === L_.w3wGrid ? "w3w_grid" : "layer_toggle"));
$("#btnPlay").addEventListener("click", () => usage("playback"));
slider.addEventListener("change", () => usage("playback"));
$("#btnAlerts").addEventListener("click", () => usage("alerts_open"));
$("#btnPanel").addEventListener("click", () => usage("panel_open_mobile"));
$("#btnRecalc").addEventListener("click", () => usage("coverage_recalc"));
$("#bufferInput").addEventListener("change", () => usage("coverage_recalc"));

const CAT_ICON = {hiba: "🐞", hianyzik: "🧩", otlet: "💡", egyeb: "💬"};
// visszajelzés-képek (#4): fájlválasztó vagy vágólapról beillesztés
const fbImages = [];
let fbId = null, fbSent = 0;  // 502 után: a már elküldött visszajelzés azonosítója és feltöltött képeinek száma
function lockFbFields(lock) {  // elküldés után a szöveg már nem módosítható, csak a képek küldhetők újra
  const f = $("#formFeedback");
  f.text.readOnly = lock; f.category.disabled = lock; f.with_mission.disabled = lock;
}
const FB_MAX_IMAGES = 3, FB_MAX_BYTES = 5 * 1024 * 1024;
function addFbImages(files) {
  for (const file of files) {
    if (!/^image\/(png|jpeg|webp|gif)$/.test(file.type)) { toast("Csak PNG, JPEG, WebP vagy GIF kép csatolható", true); continue; }
    if (file.size > FB_MAX_BYTES) { toast("A kép túl nagy (max. 5 MB)", true); continue; }
    if (fbImages.length >= FB_MAX_IMAGES) { toast("Legfeljebb 3 kép csatolható", true); break; }
    fbImages.push(file);
  }
  renderFbThumbs();
}
function renderFbThumbs() {
  const box = $("#fbThumbs");
  box.querySelectorAll("img").forEach((i) => URL.revokeObjectURL(i.src));
  box.replaceChildren(...fbImages.map((file, i) => el("figure", {},
    el("img", {src: URL.createObjectURL(file), alt: `Csatolt kép ${i + 1}`}),
    el("button", {type: "button", title: "Eltávolítás", "aria-label": "Kép eltávolítása", onclick: () => { fbImages.splice(i, 1); renderFbThumbs(); }}, "×"))));
}
$("#fbFile").addEventListener("change", (e) => { addFbImages(e.target.files); e.target.value = ""; });
// Kép a vágólapról (pl. Win+Shift+S kivágás után Ctrl+V), #25. A böngészők egy része a képet csak az
// „items” listában adja át (a „files” üres) – mindkettőt nézzük, ismétlődés nélkül. Az egész ablakra
// figyelünk, így a Ctrl+V akkor is működik, ha épp nem a leírás mezőben áll a kurzor.
function clipboardImages(cd) {
  if (!cd) return [];
  const out = [];
  for (const it of cd.items || []) {
    if (it.kind === "file" && it.type.startsWith("image/")) { const f = it.getAsFile(); if (f) out.push(f); }
  }
  if (!out.length) for (const f of cd.files || []) if (f.type.startsWith("image/")) out.push(f);
  return out.map((f, i) => new File([f], f.name && f.name !== "image.png" ? f.name : `kivagas-${Date.now()}-${i + 1}.png`, {type: f.type}));
}
$("#dlgFeedback").addEventListener("paste", (e) => {
  const imgs = clipboardImages(e.clipboardData);
  if (!imgs.length) return;  // szöveg beillesztése a szokásos módon
  e.preventDefault();
  addFbImages(imgs);
  toast(`${imgs.length} kép beillesztve`);
});
async function openFeedback() {
  const f = $("#formFeedback");
  if (!fbId) {
    f.reset();
    fbImages.length = 0; renderFbThumbs();
  }
  $("#fbMissionWrap").hidden = !S.mission;
  if (S.mission) $("#fbMissionLabel").textContent = `Ehhez a bevetéshez: ${S.mission.name}`;
  $("#dlgFeedback").showModal();
  f.text.focus();
  if (S.isAdmin) await Promise.all([renderFeedbackList(), renderUsage()]);
}
async function renderFeedbackList() {
  const items = await api("/api/feedback");
  const box = $("#fbItems");
  box.replaceChildren(...(items.length ? items.slice(0, 50).map((x) => el("div", {class: "item"},
    el("div", {class: "head"}, el("b", {}, `${CAT_ICON[x.category] || ""} ${x.category_label}`),
      el("span", {class: "small muted"}, fmtDateTime(x.created_at))),
    el("div", {class: "small"}, x.text),
    (x.images || []).length ? el("div", {class: "fb-thumbs"}, ...x.images.map((iid) => {
      const src = `/api/feedback/${x.id}/images/${iid}`;
      return el("a", {href: src, target: "_blank", rel: "noopener"}, el("img", {src, alt: "Csatolt képernyőkép", loading: "lazy"}));
    })) : null,
    el("div", {class: "meta"}, x.author ? el("span", {}, x.author) : null, x.app_version ? el("span", {}, `v${x.app_version}`) : null,
      x.mission_name ? el("span", {}, x.mission_name) : null,
      x.context ? el("span", {}, x.context) : null))) : [el("p", {class: "muted small"}, "Még nincs visszajelzés.")]));
  $("#fbList summary").textContent = `Eddigi visszajelzések (${items.length})`;
}
async function renderUsage() {
  const r = await api("/api/usage?days=90");
  $("#fbUsageBody").replaceChildren(...r.features.map((x) =>
    el("tr", {class: x.count ? "" : "unused"}, el("td", {}, x.label), el("td", {}, String(x.count)), el("td", {}, String(x.days_used)))));
}
$("#btnFeedback").addEventListener("click", run(openFeedback));

// ---------------------------------------------------------------- fiók: jelszócsere, felhasználókezelés
function formatWhatsNewText(text) {
  const fragment = document.createDocumentFragment();
  const tokens = /\*\*(.+?)\*\*|`([^`]+)`/g;
  let start = 0;
  for (const match of text.matchAll(tokens)) {
    if (match.index > start) fragment.append(el("span", {}, text.slice(start, match.index)));
    fragment.append(match[1] ? el("strong", {}, match[1]) : el("code", {}, match[2]));
    start = match.index + match[0].length;
  }
  if (start < text.length) fragment.append(el("span", {}, text.slice(start)));
  return fragment;
}
async function openWhatsNew(all = false, onlyIfShown = false) {
  try {
    const data = await api(`/api/auth/whats-new${all ? "?all=1" : ""}`);
    if (onlyIfShown && !data.show) return;
    $("#whatsNewVersion").textContent = `Verzió: ${data.version}`;
    const content = $("#whatsNewContent");
    content.replaceChildren(...(data.sections.length ? data.sections.map((section) =>
      el("section", {class: "whats-new-release"},
        el("h4", {}, section.version),
        ...section.groups.map((group) => el("div", {class: "whats-new-group"},
          el("h5", {}, group.title),
          el("ul", {}, ...group.items.map((item) => el("li", {}, formatWhatsNewText(item))))))))
      : [el("p", {class: "small muted"}, "Nincs elérhető változás.")]));
    const dialog = $("#dlgWhatsNew");
    dialog.dataset.version = data.version;
    if (!dialog.open) dialog.showModal();
  } catch {
    // A változásnapló nem akadályozhatja a főoldal vagy a fiók használatát.
  }
}
async function openAccount(force = false) {
  const d = $("#dlgAccount");
  $("#accName").textContent = S.me?.username || "";
  $("#accForce").hidden = !force;
  $("#btnAccClose").hidden = force;
  $("#btnAccWhatsNew").hidden = force;
  d.dataset.force = force ? "1" : "";
  $("#formPassword").reset();
  $("#accTemp").hidden = true;
  if (!d.open) d.showModal();
  if (!force) {
    try {
      await renderMyFeedback();
    } catch {
      $("#accMyFeedback").replaceChildren(el("div", {class: "small muted"}, "A visszajelzések most nem tölthetők be."));
    }
  }
  if (S.isAdmin && !force) {
    await renderUsers();
    await renderDevices();
  }
}
$("#dlgAccount").addEventListener("cancel", (e) => { if (e.target.dataset.force) e.preventDefault(); });
$("#btnAccount").addEventListener("click", run(() => openAccount(false)));
$("#btnAccClose").addEventListener("click", () => $("#dlgAccount").close());
$("#btnAccWhatsNew").addEventListener("click", () => openWhatsNew(true));
$("#btnWhatsNewClose").addEventListener("click", () => $("#dlgWhatsNew").close());
$("#dlgWhatsNew").addEventListener("close", () => {
  api("/api/auth/whats-new/seen", {method: "POST", body: {version: $("#dlgWhatsNew").dataset.version || null}})
    .catch(() => {});
});
$("#formPassword").addEventListener("submit", run(async (e) => {
  e.preventDefault();
  const f = e.target;
  if (f.new1.value !== f.new2.value) { toast("A két új jelszó nem egyezik", true); return; }
  const me = await api("/api/auth/password", {method: "POST", body: {current_password: f.current.value, new_password: f.new1.value}});
  f.reset();
  toast("Jelszó módosítva.");
  if ($("#dlgAccount").dataset.force) { location.reload(); return; }
  S.me = me;
}));
const accDate = (ts) => ts ? fmtDateTime(ts) : "még nem lépett be";
async function renderMyFeedback() {
  const rows = await api("/api/feedback/mine");
  const list = $("#accMyFeedback");
  if (!rows.length) {
    list.replaceChildren(el("div", {class: "small muted"}, "Még nem küldtél visszajelzést."));
    return;
  }
  list.replaceChildren(...rows.map((f) => {
    const status = f.status_label + (f.status === "javitva" && f.fixed_version
      ? ` – a(z) ${f.fixed_version} verzióban` : "");
    const text = f.text.length > 140 ? `${f.text.slice(0, 137)}…` : f.text;
    return el("div", {class: "item"},
      el("div", {class: "head"}, el("b", {}, f.category_label), el("span", {class: "chip"}, status)),
      el("div", {class: "meta"}, el("span", {}, accDate(f.created_at))),
      el("div", {class: "small"}, text));
  }));
}
function showTempPassword(username, pw) {
  const box = $("#accTemp");
  box.replaceChildren(el("div", {}, `Ideiglenes jelszó – `, el("b", {}, username), ":"),
    el("div", {}, el("code", {}, pw), " ", el("button", {class: "link", type: "button", onclick: () => copyText(pw)}, "másol")),
    el("div", {class: "small"}, "Csak most látható. Add át személyesen vagy telefonon; első belépéskor le kell cserélni."));
  box.hidden = false;
}
async function renderUsers() {
  const users = await api("/api/users");
  const act = (fn) => run(async () => { await fn(); await renderUsers(); });
  $("#accUserList").replaceChildren(...users.map((u) => {
    const me = u.username === S.me?.username;
    return el("div", {class: "item"},
      el("div", {class: "head"}, el("b", {}, u.username),
        el("span", {class: "small muted"}, [u.is_admin ? "admin" : "irányító", u.disabled ? "letiltva" : null,
          u.must_change_password ? "ideiglenes jelszó" : null].filter(Boolean).join(" · "))),
      el("div", {class: "meta"}, el("span", {}, `Utolsó belépés: ${accDate(u.last_login_at)}`)),
      me ? el("div", {class: "small muted"}, "(te vagy)") : el("div", {class: "row wrap"},
        el("button", {class: "btn small", type: "button", onclick: act(async () => {
          if (!confirm(`Ideiglenes jelszót adsz „${u.username}” részére? A régi jelszava megszűnik.`)) return;
          const r = await api(`/api/users/${u.id}/reset-password`, {method: "POST"});
          setTimeout(() => showTempPassword(u.username, r.temp_password), 0);
        })}, "Ideiglenes jelszó"),
        el("button", {class: "btn small", type: "button", onclick: act(() =>
          api(`/api/users/${u.id}`, {method: "PATCH", body: {is_admin: !u.is_admin}}))}, u.is_admin ? "Admin jog el" : "Admin jog"),
        el("button", {class: "btn small", type: "button", onclick: act(() =>
          api(`/api/users/${u.id}`, {method: "PATCH", body: {disabled: !u.disabled}}))}, u.disabled ? "Engedélyezés" : "Letiltás"),
        el("button", {class: "btn small danger", type: "button", onclick: act(async () => {
          if (!confirm(`Véglegesen törlöd „${u.username}” fiókját?`)) return;
          await api(`/api/users/${u.id}`, {method: "DELETE"});
        })}, "Törlés")));
  }));
}
async function renderDevices() {
  const devices = await api("/api/devices");
  const act = (fn) => run(async () => { await fn(); await renderDevices(); });
  const sortedDevices = [...devices].sort((a, b) => Number(Boolean(a.revoked)) - Number(Boolean(b.revoked)));
  $("#accDeviceList").replaceChildren(...sortedDevices.map((d) =>
    el("div", {class: "item"},
      el("div", {class: "head"}, el("b", {}, d.name),
        d.this_device ? el("span", {class: "small muted"}, "(ez a gép)") : null,
        d.revoked ? el("span", {class: "small muted"}, "visszavonva") : null),
      el("div", {class: "meta"},
        el("span", {}, `Kijelölve: ${accDate(d.created_at)}`),
        el("span", {}, `Utoljára észlelve: ${accDate(d.last_seen_at)}`)),
      d.revoked ? null : el("button", {class: "btn small danger", type: "button", onclick: act(async () => {
        if (!confirm(`Visszavonod a(z) „${d.name}” gép kijelölését?`)) return;
        await api(`/api/devices/${d.id}`, {method: "DELETE"});
        if (d.this_device) await clearOfflineData();  // ezen a gépen azonnal törlődjön a helyi másolat
      })}, "Visszavonás"))));
}
$("#btnTrustDevice").addEventListener("click", run(async () => {
  const name = prompt("Mi legyen a kijelölt gép neve?");
  if (name === null) return;
  const trimmed = name.trim();
  if (!trimmed || trimmed.length > 64) { toast("A gép neve 1–64 karakter legyen.", true); return; }
  if (!confirm("Ezen a gépen internetkimaradás esetén legfeljebb 12 órán át tárolódik az utolsó bevetési állapot, a keresők helyzetével együtt. Kijelölöd ezt a gépet?")) return;
  await api("/api/devices", {method: "POST", body: {name: trimmed}});
  await renderDevices();
}));
$("#formNewUser").addEventListener("submit", run(async (e) => {
  e.preventDefault();
  const f = e.target;
  const r = await api("/api/users", {method: "POST", body: {username: f.username.value.trim(), is_admin: f.is_admin.checked}});
  f.reset();
  await renderUsers();
  showTempPassword(r.user.username, r.temp_password);
}));
$("#btnFbClose").addEventListener("click", () => $("#dlgFeedback").close());
// bezárás után a félbemaradt (már elküldött) visszajelzés lezárul: a következő megnyitás újat kezd
$("#dlgFeedback").addEventListener("close", () => { fbId = null; fbSent = 0; lockFbFields(false); });
$("#formFeedback").addEventListener("submit", run(async (e) => {
  e.preventDefault();
  const f = e.target;
  if (!fbId) {
    const tab = document.querySelector(".tabs button.active")?.textContent.trim() || "";
    const device = window.innerWidth < 900 ? "mobil" : "asztali";
    const fb = await api("/api/feedback", {method: "POST", body: {
      category: f.category.value, text: f.text.value.trim(),
      mission_id: S.mission && f.with_mission.checked ? S.mission.id : null,
      context: `${device} · ${tab} fül${S.play.live ? "" : " · visszajátszás"}`}});
    fbId = fb.id; fbSent = 0;
  }
  let failed = 0;
  const rejected = [];
  for (const file of [...fbImages]) {
    const fd = new FormData();
    fd.append("file", file, file.name || "kep.png");
    try {
      await api(`/api/feedback/${fbId}/images`, {method: "POST", body: fd});
      fbImages.splice(fbImages.indexOf(file), 1); fbSent++;
    } catch (err) {
      if (retryable(err)) failed++;
      else { fbImages.splice(fbImages.indexOf(file), 1); rejected.push(err.message); }
    }
  }
  if (failed) {
    renderFbThumbs(); lockFbFields(true);
    toast(`Visszajelzés elküldve, de ${failed} kép feltöltése nem sikerült – a Küldés újrapróbálja a képeket.`, true);
    return;
  }
  const n = fbSent;
  fbId = null; fbSent = 0; lockFbFields(false);
  fbImages.length = 0; renderFbThumbs();
  f.text.value = "";
  toast(rejected.length ? `Visszajelzés elküldve, de ${rejected.length} képet a szerver elutasított: ${rejected.join("; ")}`
    : `Köszönjük a visszajelzést!${n ? ` (${n} kép)` : ""}`, rejected.length > 0);
  if (S.isAdmin) await renderFeedbackList();
}));

// ---------------------------------------------------------------- rádiónapló
let logTimer = null;
async function renderLog() {
  if (!S.mission) return;
  const types = [$("#logRadio").checked ? "radio" : null, $("#logEvents").checked ? "event" : null].filter(Boolean).join(",") || "none";
  const qs = new URLSearchParams({types});
  if ($("#logQ").value.trim()) qs.set("q", $("#logQ").value.trim());
  if ($("#logWho").value) qs.set("who", $("#logWho").value);
  const r = await api(`/api/missions/${S.mission.id}/log?${qs}`);
  $("#logCsv").href = `/api/missions/${S.mission.id}/log.csv`;
  const whoSel = $("#logWho"), prev = whoSel.value;
  whoSel.replaceChildren(el("option", {value: ""}, "Mindenki"),
    ...S.mission.participants.map((p) => el("option", {value: p.zello_username, selected: p.zello_username === prev}, pLabel(p))));
  const info = [];
  if (r.history_available === false) info.push("⚠️ A Zello üzenet-előzmény nem érhető el (Message Vault kell hozzá).");
  info.push(r.transcriber ? "Átírás: Zello, ha nincs: saját (szerveren)." : "Átírás: a Zello átirata (saját átíró nincs bekapcsolva).");
  $("#logInfo").textContent = info.join(" ");
  const list = $("#logList");
  list.replaceChildren();
  if (!r.items.length) { list.append(el("p", {class: "muted"}, "Még nincs bejegyzés.")); return; }
  let lastDay = "";
  for (const i of r.items.slice().reverse()) {
    const day = new Date(i.ts * 1000).toLocaleDateString("hu-HU", {timeZone: TZ});
    if (day !== lastDay) { list.append(el("div", {class: "log-day"}, day)); lastDay = day; }
    list.append(i.kind === "radio" ? radioItem(i) : eventItem(i));
  }
}
function radioItem(i) {
  const tr = i.transcript;
  const src = {zello: "Zello", whisper: "saját", mock: "mock"}[i.transcript_source] || "";
  let body;
  if (i.type === "voice") {
    if (tr) body = el("div", {class: "transcript"}, `„${tr}”`,
      el("span", {class: "small muted"}, ` · gépi átirat (${src})${i.transcript_status === "inaccurate" ? " · pontatlan lehet" : ""}`));
    else body = el("div", {class: "small muted"}, i.transcript_status === "pending" ? "Átirat még nincs." : "Nincs átirat.");
  } else {
    const label = {image: "📷 kép", call_alert: "🔔 hívásjelzés", location: "📍 helyszínt küldött", text: "💬"}[i.type] || i.type;
    body = el("div", {class: "small"}, i.type === "location" ? `${label}${i.text ? `: ${i.text}` : ""}` : (i.text ? `${i.type === "text" ? "💬 " : ""}${i.text}` : label));
  }
  const audio = i.has_audio ? el("audio", {controls: true, preload: "none", src: `/api/radio/${i.id}/audio`, class: "log-audio",
    onplay: () => usage("audio_play")})
    : (i.audio_failed ? el("div", {class: "small muted"}, "🔇 A hang nem tölthető le a Zellóról (a ↻ gomb újrapróbálja).") : null);
  return el("div", {class: "item log-item radio"},
    el("div", {class: "head"}, el("span", {}, {voice: "🎙", text: "💬", location: "📍", image: "📷"}[i.type] || "🎙"), el("b", {}, i.who), el("span", {class: "small muted"}, `→ ${i.to || "?"}`),
      el("span", {class: "small muted", style: "margin-left:auto"}, `${fmtTime(i.ts)}${i.duration_s ? ` · ${Math.round(i.duration_s)} mp` : ""}`)),
    body, audio);
}
function eventItem(i) {
  return el("div", {class: "item log-item event" + (i.type === "arrival" ? " ok" : i.type === "dispatch_failed" ? " warn" : "")},
    el("div", {class: "head"}, el("span", {}, i.icon), el("b", {}, i.label),
      el("span", {class: "small muted", style: "margin-left:auto"}, fmtTime(i.ts))),
    el("div", {class: "small"}, i.text),
    i.actor ? el("div", {class: "small muted"}, i.actor) : null,
    i.lat != null ? el("button", {class: "link small", type: "button", onclick: () => map.flyTo([i.lat, i.lon], Math.max(map.getZoom(), 17))}, "térképen") : null);
}
document.querySelector('.tabs button[data-tab="log"]').addEventListener("click", () => { usage("log_open"); run(renderLog)(); });
for (const id of ["#logRadio", "#logEvents", "#logWho"]) $(id).addEventListener("change", run(renderLog));
$("#logQ").addEventListener("input", () => { clearTimeout(logTimer); logTimer = setTimeout(run(renderLog), 300); });
$("#btnLogSync").addEventListener("click", run(async () => {
  $("#btnLogSync").disabled = true;
  try {
    const r = await api(`/api/missions/${S.mission.id}/radio/sync`, {method: "POST"});
    toast(r.available ? `${r.new_messages} új üzenet, ${r.downloaded} hang letöltve`
      + (r.pending_audio ? `, még ${r.pending_audio} hang töltődik a háttérben` : "")
      + (r.failed_audio ? `, ${r.failed_audio} hang nem tölthető le` : "") : r.message, !r.available);
    await renderLog();
  } finally { $("#btnLogSync").disabled = false; }
}));
$("#formNote").addEventListener("submit", run(async (e) => {
  e.preventDefault();
  const saved = await sendOrQueue(`/api/missions/${S.mission.id}/log/note`, {text: e.target.text.value.trim()}, "Naplóbejegyzés");
  e.target.reset();
  if (saved) await renderLog();
}));

// ---------------------------------------------------------------- drón élőkép
const drone = {status: null, hls: null, open: false, big: false, sel: null, playing: null};
const droneLiveList = () => (drone.status?.streams || []).filter((x) => x.live);
async function refreshDrone() {
  let st;
  try { st = await api("/api/drone/streams"); } catch (e) { return; }
  const before = new Set(droneLiveList().map((x) => x.path));
  drone.status = st;
  updateDroneButton();
  const live = droneLiveList();
  $("#droneLive").hidden = !live.length;
  for (const x of live) if (drone.status && !before.has(x.path) && refreshDrone.done) toast(`🚁 Élőkép: ${x.name}`);
  refreshDrone.done = true;
  if (drone.open) updateDronePanel();
  if ($("#dlgDrone").open) renderDroneList();
}
// A drón gomb akkor is látszik, ha van drón pilóta a bevetésen, de a szerveren ki van kapcsolva az élőkép –
// ilyenkor a panel megmondja, mi a teendő (különben a felhasználó nem tudja, miért nincs drón ikon, #5).
const hasDronePilot = () => (S.mission?.participants || []).some((p) => (p.roles || []).includes("drone"));
function updateDroneButton() {
  $("#btnDrone").hidden = !(drone.status?.enabled || hasDronePilot());
}
function streamLabel(x) {
  const p = x.zello_username ? participant(x.zello_username) : null;
  return p ? `${pShort(p, x.zello_username)} – ${x.name}` : x.name;
}
function updateDronePanel() {
  const st = drone.status || {};
  $("#btnDroneCfg").hidden = !st.enabled;
  if (!st.enabled) {
    stopDroneVideo();
    $("#droneSel").hidden = true;
    $("#droneState").textContent = " · kikapcsolva";
    $("#droneState").className = "small muted";
    const hint = $("#droneHint");
    hint.hidden = false;
    hint.replaceChildren(
      el("div", {}, "⚠️ A drón élőkép ezen a szerveren nincs bekapcsolva, ezért nem adható meg a pilóta adás-linkje."),
      el("div", {class: "muted"}, S.isAdmin
        ? "Üzemeltetőnek: .env → DRONE_LIVE_ENABLED=true, a 1935/TCP port nyitása, majd: docker compose --profile drone up -d (deploy/TELEPITES.md, 6. pont)."
        : "Kérd meg az adminisztrátort / üzemeltetőt, hogy kapcsolja be."),
      el("div", {class: "muted"}, "A repült útvonal addig is importálható: Keresők → Nyomvonal importálása → Drón repülési napló."));
    return;
  }
  const live = droneLiveList();
  if (!live.some((x) => x.path === drone.sel)) drone.sel = live[0]?.path || null;
  const sel = $("#droneSel");
  sel.hidden = live.length < 2;
  sel.replaceChildren(...live.map((x) => el("option", {value: x.path}, streamLabel(x))));
  if (drone.sel) sel.value = drone.sel;
  const cur = live.find((x) => x.path === drone.sel);
  $("#droneState").textContent = cur ? ` · ● ÉLŐ – ${streamLabel(cur)}` : " · nincs adás";
  $("#droneState").className = "small " + (cur ? "live-text" : "muted");
  const hint = $("#droneHint");
  if (cur) { hint.hidden = true; if (drone.playing !== cur.path) { stopDroneVideo(); startDroneVideo(cur.path); } }
  else {
    stopDroneVideo();
    hint.hidden = false;
    hint.replaceChildren(
      el("div", {}, st.error ? `⚠️ ${st.error}` : "Egyik pilóta sem közvetít most."),
      el("div", {class: "muted"}, (st.streams || []).length
        ? "A pilóta a DJI Fly-ban indítsa az élő közvetítést (RTMP) a saját címére."
        : "Még nincs pilóta-csatorna: ⚙ Beállítás → Új csatorna."));
  }
}
$("#droneSel").addEventListener("change", (e) => { drone.sel = e.target.value; updateDronePanel(); });
function startDroneVideo(path) {
  const v = $("#droneVideo");
  if (drone.hls || v.src) return;
  const url = path === "drone" ? "/api/drone/hls/index.m3u8" : `/api/drone/live/${encodeURIComponent(path)}/index.m3u8`;
  drone.playing = path;
  if (window.Hls && Hls.isSupported()) {
    drone.hls = new Hls({liveSyncDurationCount: 2, lowLatencyMode: false, xhrSetup: (xhr) => { xhr.withCredentials = true; }});
    drone.hls.loadSource(url);
    drone.hls.attachMedia(v);
    drone.hls.on(Hls.Events.ERROR, (_e, d) => { if (d.fatal) { stopDroneVideo(); setTimeout(() => drone.open && updateDronePanel(), 3000); } });
  } else if (v.canPlayType("application/vnd.apple.mpegurl")) {
    v.src = url;  // Safari / iOS natív HLS
  } else {
    $("#droneHint").hidden = false; $("#droneHint").textContent = "Ez a böngésző nem tudja lejátszani az élőképet.";
    return;
  }
  v.play().catch(() => {});
}
function stopDroneVideo() {
  const v = $("#droneVideo");
  drone.playing = null;
  if (drone.hls) { drone.hls.destroy(); drone.hls = null; }
  if (v.src) { v.removeAttribute("src"); v.load(); }
}
$("#btnDrone").addEventListener("click", () => {
  drone.open = !drone.open;
  $("#dronePanel").hidden = !drone.open;
  if (drone.open) { usage("drone_view"); updateDronePanel(); } else stopDroneVideo();
});

// ---- pilóták / csatornák kezelése
function droneChip(p) {
  if (!drone.status?.enabled) return el("div", {class: "row"}, el("button", {class: "link small", type: "button",
    onclick: () => { drone.open = true; $("#dronePanel").hidden = false; updateDronePanel(); }}, "🚁 Élőkép: nincs bekapcsolva a szerveren – részletek"));
  const x = (drone.status?.streams || []).find((y) => y.zello_username === p.zello_username);
  if (x) return el("div", {class: "row"}, el("span", {class: "small " + (x.live ? "live-text" : "muted")}, x.live ? "🚁 ● élőkép megy" : "🚁 élőkép: nincs adás"),
    el("button", {class: "link", type: "button", onclick: () => copyText(location.origin + x.pilot_path)}, "pilóta-link"));
  return el("div", {class: "row"}, el("button", {class: "btn small", type: "button",
    onclick: run(() => openDroneCfg({name: p.display_name, zello_username: p.zello_username}))}, "🚁 Élőkép beállítása"));
}
async function openDroneCfg(prefill) {
  const d = $("#dlgDrone");
  const f = $("#formDroneCfg");
  f.rtmp_base.value = drone.status?.rtmp_base || "";
  f.rtmp_base.readOnly = !S.isAdmin;
  const nf = $("#formDroneNew");
  let users = [];
  try { users = S.zelloUsers?.length ? S.zelloUsers : await api("/api/zello/users"); } catch (e) { /* nem baj */ }
  nf.zello_username.replaceChildren(el("option", {value: ""}, "– Zello-fiók (nem kötelező) –"),
    ...users.map((u) => el("option", {value: u.username}, `${u.full_name} (${u.username})`)));
  if (prefill) { nf.name.value = prefill.name || ""; nf.zello_username.value = prefill.zello_username || ""; }
  if (!d.open) d.showModal();
  await refreshDrone();
  renderDroneList();
}
function renderDroneList() {
  const list = (drone.status?.streams || []).filter((x) => x.id != null);
  const act = (fn) => run(async () => { await fn(); await refreshDrone(); renderDroneList(); });
  $("#droneList").replaceChildren(...(list.length ? list.map((x) => {
    const pilotUrl = location.origin + x.pilot_path;
    return el("div", {class: "item"},
      el("div", {class: "head"}, el("b", {}, x.name),
        el("span", {class: "small " + (x.live ? "live-text" : "muted")}, x.live ? "● ÉLŐ" : "nincs adás")),
      x.zello_username ? el("div", {class: "small muted"}, `Zello: ${x.zello_username}`) : null,
      el("div", {class: "drone-url"}, x.rtmp_url),
      el("div", {class: "row wrap"},
        el("button", {class: "btn small primary", type: "button", onclick: () => copyText(pilotUrl)}, "Pilóta-link másolása"),
        el("button", {class: "btn small", type: "button", onclick: () => copyText(x.rtmp_url)}, "RTMP-cím másolása"),
        el("button", {class: "btn small", type: "button", onclick: act(async () => {
          if (!confirm(`Új kulcsot kér „${x.name}” csatornához? A régi cím és pilóta-link megszűnik, a DJI Fly-ban újra be kell állítani.`)) return;
          await api(`/api/drone/streams/${x.id}/new-key`, {method: "POST"});
          toast("Új kulcs kész – küldd el az új pilóta-linket.");
        })}, "Új kulcs"),
        S.isAdmin ? el("button", {class: "btn small danger", type: "button", onclick: act(async () => {
          if (!confirm(`Törlöd „${x.name}” csatornát?`)) return;
          await api(`/api/drone/streams/${x.id}`, {method: "DELETE"});
        })}, "Törlés") : null));
  }) : [el("p", {class: "muted small"}, "Még nincs csatorna.")]));
}
$("#btnDroneCfg").addEventListener("click", run(() => openDroneCfg()));
$("#btnDroneCfgClose").addEventListener("click", () => $("#dlgDrone").close());
$("#formDroneCfg").addEventListener("submit", run(async (e) => {
  e.preventDefault();
  await api("/api/drone/config", {method: "PUT", body: {rtmp_base: e.target.rtmp_base.value}});
  toast("Szervercím mentve – a pilóta-linkek már az újat mutatják.");
  await refreshDrone(); renderDroneList();
}));
$("#formDroneNew").addEventListener("submit", run(async (e) => {
  e.preventDefault();
  const f = e.target;
  const x = await api("/api/drone/streams", {method: "POST", body: {name: f.name.value.trim(), zello_username: f.zello_username.value || null}});
  f.reset();
  await refreshDrone(); renderDroneList();
  copyText(location.origin + x.pilot_path);
  toast("Csatorna kész – a pilóta-link a vágólapon.");
}));
$("#btnDroneClose").addEventListener("click", () => { drone.open = false; $("#dronePanel").hidden = true; stopDroneVideo(); });
$("#btnDroneSize").addEventListener("click", () => { drone.big = !drone.big; $("#dronePanel").classList.toggle("big", drone.big); });
// áthelyezés a fejlécnél fogva (egér és érintés)
(() => {
  const panel = $("#dronePanel"), head = $("#droneHead");
  let sx = 0, sy = 0, ox = 0, oy = 0, drag = false;
  head.addEventListener("pointerdown", (e) => {
    if (e.target.closest("button")) return;
    drag = true; head.setPointerCapture(e.pointerId);
    const r = panel.getBoundingClientRect(); sx = e.clientX; sy = e.clientY; ox = r.left; oy = r.top;
  });
  head.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const x = Math.min(Math.max(0, ox + e.clientX - sx), window.innerWidth - 120);
    const y = Math.min(Math.max(0, oy + e.clientY - sy), window.innerHeight - 60);
    Object.assign(panel.style, {left: x + "px", top: y + "px", right: "auto", bottom: "auto"});
  });
  head.addEventListener("pointerup", () => { drag = false; });
})();
// ---------------------------------------------------------------- indulás
run(boot)();
