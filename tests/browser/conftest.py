"""Böngészőtesztek (Playwright + Chromium): valódi uvicorn-szerver mock módban, saját ideiglenes adatbázissal.

Futtatás: `pytest -m browser` (előtte egyszer: `python -m playwright install chromium`).
A localhost biztonságos környezet, így a service worker is regisztrál.
"""

from __future__ import annotations

import http.client
import http.server
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Iterator
from email.message import Message
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import pytest

ROOT = Path(__file__).resolve().parents[2]
ADMIN = ("admin", "admin-jelszo")
H = {"Content-Type": "application/json", "X-Requested-With": "zello-sar"}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FaultProxy:
    """Szálbiztos, hibát injektáló HTTP-proxy a böngészőtesztekhez."""

    def __init__(self, upstream: str) -> None:
        self.upstream = urlsplit(upstream)
        self.base = ""
        self._lock = threading.Lock()
        self._faults: list[dict[str, Any]] = []
        self._blocked: list[tuple[str, str]] = []
        proxy = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def handle(self) -> None:
                try:
                    super().handle()
                except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                    pass

            def log_message(self, _format: str, *args: object) -> None:
                pass

            @staticmethod
            def _hop_headers(headers: Message) -> set[str]:
                names = {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade"}
                for value in headers.get_all("Connection", []):
                    names.update(part.strip().lower() for part in value.split(","))
                return names

            def _send(self) -> None:
                if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
                    chunks = []
                    while True:
                        size = int(self.rfile.readline().split(b";", 1)[0].strip(), 16)
                        if not size:
                            while self.rfile.readline().strip():
                                pass
                            break
                        chunks.append(self.rfile.read(size))
                        self.rfile.read(2)
                    body = b"".join(chunks)
                else:
                    length = int(self.headers.get("Content-Length", "0"))
                    body = self.rfile.read(length) if length else b""
                path = urlsplit(self.path).path
                method = self.command
                status = proxy._blocked_status(path, method)
                if status is not None:
                    text = f"{status} {http.client.responses.get(status, 'Error')}".encode()
                    self.send_response_only(status)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Content-Length", str(len(text)))
                    self.end_headers()
                    if method != "HEAD":
                        self.wfile.write(text)
                    return

                conn = http.client.HTTPConnection(proxy.upstream.hostname, proxy.upstream.port)
                try:
                    hop = self._hop_headers(self.headers)
                    request_headers = []
                    for name, value in self.headers.raw_items():
                        lower = name.lower()
                        if lower in hop or lower.startswith("proxy-") or lower in {"host", "content-length"}:
                            continue
                        request_headers.append((name, value))
                    conn.putrequest(method, self.path, skip_host=True, skip_accept_encoding=True)
                    for name, value in request_headers:
                        conn.putheader(name, value)
                    conn.putheader("Host", proxy.upstream.netloc)
                    conn.putheader("Content-Length", str(len(body)))
                    conn.endheaders(body if body else None)
                    response = conn.getresponse()
                    response_body = response.read()
                    response_headers = response.getheaders()
                    self.send_response_only(response.status)
                    response_hop = self._hop_headers(response.headers)
                    proxy_origin = proxy.base
                    for name, value in response_headers:
                        lower = name.lower()
                        if lower in response_hop or lower.startswith("proxy-") or lower == "content-length":
                            continue
                        if lower == "location":
                            location = urlsplit(value)
                            if (location.scheme == proxy.upstream.scheme
                                    and location.netloc.lower() == proxy.upstream.netloc.lower()):
                                value = urlunsplit((proxy.upstream.scheme, urlsplit(proxy_origin).netloc,
                                                    location.path, location.query, location.fragment))
                        self.send_header(name, value)
                    if response.status not in {204, 304}:
                        original_length = response.headers.get("Content-Length")
                        self.send_header("Content-Length", original_length if method == "HEAD" and original_length
                                         else str(len(response_body)))
                    self.end_headers()
                    if method != "HEAD" and response.status not in {204, 304}:
                        self.wfile.write(response_body)
                except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                    pass
                except (OSError, http.client.HTTPException):
                    text = b"502 Bad Gateway"
                    self.send_response_only(502)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Content-Length", str(len(text)))
                    self.end_headers()
                    if method != "HEAD":
                        self.wfile.write(text)
                finally:
                    conn.close()

            do_GET = _send
            do_POST = _send
            do_PUT = _send
            do_PATCH = _send
            do_DELETE = _send
            do_HEAD = _send

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.base = f"http://localhost:{self.server.server_address[1]}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def fail(self, path_regex: str, *, method: str | None = None, status: int = 502,
             times: int | None = None) -> None:
        if times is not None and times < 1:
            raise ValueError("A times értéke legalább 1 legyen")
        with self._lock:
            self._faults.append({"regex": re.compile(path_regex), "method": method.upper() if method else None,
                                 "status": status, "remaining": times})

    def _blocked_status(self, path: str, method: str) -> int | None:
        with self._lock:
            for fault in self._faults:
                if fault["regex"].search(path) and (fault["method"] is None or fault["method"] == method):
                    if fault["remaining"] is None or fault["remaining"] > 0:
                        if fault["remaining"] is not None:
                            fault["remaining"] -= 1
                        self._blocked.append((path, method))
                        return fault["status"]
        return None

    def clear(self) -> None:
        with self._lock:
            self._faults.clear()
            self._blocked.clear()

    def hits(self, path_regex: str, method: str | None = None) -> int:
        pattern = re.compile(path_regex)
        verb = method.upper() if method else None
        with self._lock:
            return sum(1 for path, hit_method in self._blocked
                       if pattern.search(path) and (verb is None or hit_method == verb))

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join()


@pytest.fixture(scope="session")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    port = _free_port()
    db = tmp_path_factory.mktemp("bongeszo") / "teszt.db"
    env = {**os.environ, "MOCK_MODE": "true", "DATABASE_URL": f"sqlite:///{db.as_posix()}",
           "SECRET_KEY": "csak-bongeszoteszthez", "COOKIE_SECURE": "false",
           "ADMIN_USERNAME": ADMIN[0], "ADMIN_PASSWORD": ADMIN[1], "LOG_LEVEL": "WARNING",
           "GITHUB_FEEDBACK_TOKEN": "", "W3W_API_KEY": "", "PYTHONPATH": str(ROOT)}
    workdir = db.parent  # üres mappa: a repó (fejlesztői) .env fájlját a tesztszerver ne olvassa be
    log_path = db.with_suffix(".log")
    # a napló fájlba megy: egy ki nem olvasott pipe megtelne, és megakasztaná a szervert
    with open(log_path, "wb") as log:
        proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory",
                                 "--host", "127.0.0.1", "--port", str(port), "--no-access-log"],
                                cwd=workdir, env=env, stdout=log, stderr=subprocess.STDOUT)
    base = f"http://localhost:{port}"
    try:
        for _ in range(100):
            if proc.poll() is not None:
                break
            try:
                if urllib.request.urlopen(f"{base}/healthz", timeout=1).status == 200:
                    break
            except OSError:
                time.sleep(0.2)
        else:
            raise RuntimeError("A tesztszerver nem indult el időben")
        if proc.poll() is not None:
            raise RuntimeError("A tesztszerver leállt: " + log_path.read_text(errors="replace")[-2000:])
        yield base
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)


@pytest.fixture(scope="session")
def fault_proxy_server(server: str) -> Iterator[FaultProxy]:
    proxy = FaultProxy(server)
    try:
        yield proxy
    finally:
        proxy.close()


@pytest.fixture
def proxy(fault_proxy_server: FaultProxy) -> Iterator[FaultProxy]:
    fault_proxy_server.clear()
    try:
        yield fault_proxy_server
    finally:
        fault_proxy_server.clear()


@pytest.fixture
def browser_context_args(browser_context_args, server):  # type: ignore[no-untyped-def]
    """A pytest-playwright saját `context`-je (friss profil tesztenként; --tracing/--screenshot működik)."""
    return {**browser_context_args, "base_url": server, "service_workers": "allow"}


def login(page, base: str) -> None:  # type: ignore[no-untyped-def]
    page.goto(f"{base}/login")
    page.fill("input[name=username]", ADMIN[0])
    page.fill("input[name=password]", ADMIN[1])
    page.click("button[type=submit]")
    page.wait_for_url(f"{base}/")
    # a „Mi változott?” ablak (#48) ne takarja ki a felületet: a futó verziót már látottnak jelöljük
    page.evaluate("(h) => fetch('/api/auth/whats-new/seen', {method: 'POST', headers: h})", H)
    # a service worker az első betöltéskor települ; utána újratöltve már ő kezeli a kéréseket
    page.evaluate("navigator.serviceWorker.ready.then(() => true)")
    page.reload()
    page.wait_for_function("navigator.serviceWorker.controller !== null", timeout=15000)


def api_cache_paths(page) -> list[str]:  # type: ignore[no-untyped-def]
    return page.evaluate("""async () => {
        if (!(await caches.has('zsar-api-v2'))) return [];
        const c = await caches.open('zsar-api-v2');
        return (await c.keys()).map((r) => new URL(r.url).pathname);
    }""")


def designate_this_device(page, name: str = "Teszt irányítógép") -> None:  # type: ignore[no-untyped-def]
    status = page.evaluate("""async ([name, headers]) => (await fetch('/api/devices', {
        method: 'POST', headers, body: JSON.stringify({name}), credentials: 'same-origin'})).status""", [name, H])
    assert status == 201
