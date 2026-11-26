"use strict";
    document.getElementById("login").addEventListener("submit", async (e) => {
      e.preventDefault();
      const f = new FormData(e.target);
      const err = document.getElementById("err");
      err.hidden = true;
      const r = await fetch("/api/auth/login", {
        method: "POST",
        headers: {"Content-Type": "application/json", "X-Requested-With": "zello-sar"},
        body: JSON.stringify({username: f.get("username"), password: f.get("password")}),
      });
      if (r.ok) { location.href = "/"; return; }
      const d = await r.json().catch(() => ({}));
      err.textContent = d.detail || "Sikertelen bejelentkezés";
      err.hidden = false;
    });

fetch("/healthz", {credentials: "omit"}).then((r) => r.json()).then((d) => {
  if (d && d.label) document.getElementById("appVersion").textContent = `Verzió: v${d.label}`;
}).catch(() => {});
