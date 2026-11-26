"use strict";
const token = location.pathname.split("/").pop();
const $ = (id) => document.getElementById(id);
async function load() {
  let d;
  try {
    const r = await fetch(`/api/pilot/${encodeURIComponent(token)}`, {credentials: "omit", referrerPolicy: "no-referrer"});
    d = await r.json();
    if (!r.ok) throw new Error(d.detail || "Hiba");
  } catch (e) {
    $("err").textContent = e.message || "Nem sikerült betölteni"; $("err").hidden = false; $("ok").hidden = true; return;
  }
  $("err").hidden = true; $("ok").hidden = false;
  $("name").textContent = d.name;
  $("live").textContent = d.live ? "● ÉLŐ" : "nincs adás";
  $("live").style.background = d.live ? "#c62828" : "";
  $("live").style.color = d.live ? "#fff" : "";
  $("noServer").hidden = d.server_set;
  if ($("url").value !== d.rtmp_url) $("url").value = d.rtmp_url;
  $("server").textContent = d.server || "–";
  $("key").textContent = d.stream_name;
}
$("copy").addEventListener("click", async () => {
  const t = $("url").value;
  try { await navigator.clipboard.writeText(t); $("copy").textContent = "Kimásolva ✓"; }
  catch (e) { $("url").select(); document.execCommand("copy"); $("copy").textContent = "Kimásolva ✓"; }
  setTimeout(() => { $("copy").textContent = "Cím másolása"; }, 2000);
});
load();
setInterval(load, 10000);
