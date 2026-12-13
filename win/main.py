"""ARASH VPN for Windows.

A small desktop app around the Aether core (CluvexStudio/Aether, AGPL-3.0).
It starts aether.exe with the chosen exit country, sets the Windows system proxy
to it, and shows a Persian interface. No admin rights are needed.
"""
import atexit
import ctypes
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

IS_WIN = os.name == "nt"
SOCKS_PORT = 1819
HTTP_PORT = 1820
LOCK_PORT = 47819
COUNTRIES = [("DE", "آلمان"), ("FR", "فرانسه"), ("NL", "هلند"),
             ("GB", "بریتانیا"), ("SE", "سوئد"), ("FI", "فنلاند")]
STEPS = ["آماده‌سازی هسته", "اتصال به سرور", "بررسی تونل", "تنظیم پروکسی", "وصل شد"]
CORE_MARK = ".ok-v1"


def resource(*parts):
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base.joinpath(*parts)


def data_dir():
    root = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    d = Path(root) / "ARASH VPN"
    d.mkdir(parents=True, exist_ok=True)
    return d


DATA = data_dir()
LOG = DATA / "core.log"


# --------------------------------------------------------------------------- system proxy
class SysProxy:
    """Sets the per-user Windows proxy and always restores what was there before."""
    KEY = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
    BACKUP = DATA / "proxy_backup.json"
    flag = False  # used where there is no Windows registry (tests)

    @classmethod
    def is_set(cls):
        if not IS_WIN:
            return cls.flag
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cls.KEY) as k:
                on = winreg.QueryValueEx(k, "ProxyEnable")[0]
                srv = str(winreg.QueryValueEx(k, "ProxyServer")[0])
            return bool(on) and (f"127.0.0.1:{HTTP_PORT}" in srv or f"127.0.0.1:{SOCKS_PORT}" in srv)
        except OSError:
            return False

    @classmethod
    def clear(cls):
        """Removes the system proxy: puts the user's old values back, or just switches it off."""
        cls.flag = False
        if not IS_WIN:
            return
        if cls.BACKUP.exists():
            cls.restore()
            return
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cls.KEY, 0, winreg.KEY_WRITE) as k:
                winreg.SetValueEx(k, "ProxyEnable", 0, winreg.REG_DWORD, 0)
        except OSError:
            pass
        cls._refresh()

    @classmethod
    def _refresh(cls):
        try:
            w = ctypes.windll.wininet
            w.InternetSetOptionW(0, 39, 0, 0)  # settings changed
            w.InternetSetOptionW(0, 37, 0, 0)  # refresh
        except Exception:
            pass

    @classmethod
    def set(cls, server):
        cls.flag = True
        if not IS_WIN:
            return
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cls.KEY, 0,
                            winreg.KEY_READ | winreg.KEY_WRITE) as k:
            if not cls.BACKUP.exists():  # keep the very first (user's own) values
                old = {}
                for name in ("ProxyEnable", "ProxyServer", "ProxyOverride"):
                    try:
                        old[name] = list(winreg.QueryValueEx(k, name))
                    except OSError:
                        old[name] = None
                cls.BACKUP.write_text(json.dumps(old), encoding="utf-8")
            winreg.SetValueEx(k, "ProxyServer", 0, winreg.REG_SZ, server)
            winreg.SetValueEx(k, "ProxyOverride", 0, winreg.REG_SZ,
                              "<local>;localhost;127.*;10.*;192.168.*")
            winreg.SetValueEx(k, "ProxyEnable", 0, winreg.REG_DWORD, 1)
        cls._refresh()

    @classmethod
    def restore(cls):
        cls.flag = False
        if not IS_WIN or not cls.BACKUP.exists():
            return
        import winreg
        try:
            old = json.loads(cls.BACKUP.read_text(encoding="utf-8"))
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cls.KEY, 0, winreg.KEY_WRITE) as k:
                for name, v in old.items():
                    if v is None:
                        try:
                            winreg.DeleteValue(k, name)
                        except OSError:
                            pass
                    else:
                        winreg.SetValueEx(k, name, 0, v[1], v[0])
            cls.BACKUP.unlink()
        except Exception:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cls.KEY, 0, winreg.KEY_WRITE) as k:
                    winreg.SetValueEx(k, "ProxyEnable", 0, winreg.REG_DWORD, 0)
                cls.BACKUP.unlink()
            except Exception:
                pass
        cls._refresh()


# --------------------------------------------------------------------------- Aether core
class Core:
    proc = None
    exe = None

    @classmethod
    def prepare(cls):
        """Copies the bundled core to a writable folder once (Aether keeps its identity next to it)."""
        override = os.environ.get("ARASH_AETHER_DIR")
        dst = Path(override) if override else DATA / "aether"
        if not override:
            if not (dst / CORE_MARK).exists():
                if dst.exists():
                    shutil.rmtree(dst, ignore_errors=True)
                shutil.copytree(resource("aether"), dst)
                (dst / CORE_MARK).write_text("1")
        name = "aether.exe" if IS_WIN else "aether"
        exe = dst / name
        if not exe.exists():
            raise RuntimeError("فایل هسته پیدا نشد")
        if not IS_WIN:
            exe.chmod(0o755)
        cls.exe = exe
        return exe

    @classmethod
    def start(cls, code):
        cls.stop()
        exe = cls.exe or cls.prepare()
        cfg = DATA / "aether-config"
        cfg.mkdir(exist_ok=True)
        cmd = [str(exe), "--h3", "--handshake-via", code,
               "--bind", f"127.0.0.1:{SOCKS_PORT}",
               "--http-proxy", f"127.0.0.1:{HTTP_PORT}",
               "--config", str(cfg)]
        logf = open(LOG, "wb")
        flags = 0x08000000 if IS_WIN else 0  # CREATE_NO_WINDOW
        cls.proc = subprocess.Popen(cmd, cwd=str(exe.parent), stdin=subprocess.DEVNULL,
                                    stdout=logf, stderr=subprocess.STDOUT, creationflags=flags)

    @classmethod
    def alive(cls):
        return cls.proc is not None and cls.proc.poll() is None

    @classmethod
    def stop(cls):
        p, cls.proc = cls.proc, None
        if p is not None and p.poll() is None:
            p.terminate()
            try:
                p.wait(3)
            except Exception:
                p.kill()

    @classmethod
    def tail(cls):
        try:
            lines = LOG.read_text(encoding="utf-8", errors="replace").strip().splitlines()
            return " ".join(lines[-2:])[-220:]
        except Exception:
            return ""


def port_open(port, timeout=0.4):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def wait_ready(timeout, cancelled=lambda: False):
    end = time.time() + timeout
    while time.time() < end and Core.alive() and not cancelled():
        if port_open(SOCKS_PORT):
            return True
        time.sleep(0.4)
    return False


def _recv_exact(s, n):
    buf = b""
    while len(buf) < n:
        part = s.recv(n - len(buf))
        if not part:
            raise OSError("closed")
        buf += part
    return buf


def socks_ping(timeout=7.0):
    """Round trip (ms) of a tiny HTTP request through the local SOCKS5 port, or -1."""
    host = "cp.cloudflare.com"
    best = -1
    for _ in range(2):
        try:
            t = time.perf_counter()
            with socket.create_connection(("127.0.0.1", SOCKS_PORT), timeout) as s:
                s.settimeout(timeout)
                s.sendall(b"\x05\x01\x00")
                if _recv_exact(s, 2) != b"\x05\x00":
                    raise OSError("socks")
                h = host.encode()
                s.sendall(b"\x05\x01\x00\x03" + bytes([len(h)]) + h + (80).to_bytes(2, "big"))
                head = _recv_exact(s, 4)
                if head[1] != 0:
                    raise OSError("refused")
                atyp = head[3]
                if atyp == 1:
                    rest = 4 + 2
                elif atyp == 4:
                    rest = 16 + 2
                else:
                    rest = _recv_exact(s, 1)[0] + 2
                _recv_exact(s, rest)
                s.sendall(f"GET /generate_204 HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
                if b" 204" not in s.recv(64)[:16]:
                    raise OSError("bad reply")
                ms = int((time.perf_counter() - t) * 1000)
                best = ms if best < 0 else min(best, ms)
        except Exception:
            pass
    return best


# --------------------------------------------------------------------------- state machine
class App:
    def __init__(self):
        self.lock = threading.Lock()
        self.gen = 0
        self.status = "idle"        # idle | connecting | connected | error
        self.step = 0
        self.code = None
        self.auto = False
        self.t0 = 0.0
        self.connected_at = 0.0
        self.ping = -1
        self.error = ""
        self.results = {}
        self.probing = False
        self.note = ""
        self.best = None

    def snapshot(self):
        with self.lock:
            now = time.time()
            return {
                "status": self.status, "step": self.step, "steps": STEPS,
                "code": self.code, "auto": self.auto, "ping": self.ping,
                "elapsed": int(now - self.t0) if self.status == "connecting" else 0,
                "uptime": int(now - self.connected_at) if self.status == "connected" else 0,
                "error": self.error, "results": self.results, "probing": self.probing,
                "note": self.note, "best": self.best, "proxy": SysProxy.is_set(), "core": Core.alive(),
                "countries": [{"code": c, "name": n} for c, n in COUNTRIES],
            }

    def _set(self, **kw):
        with self.lock:
            for k, v in kw.items():
                setattr(self, k, v)

    # -- connect
    def connect(self, code):
        with self.lock:
            if self.probing or self.status in ("connecting", "connected"):
                return False
            self.gen += 1
            gen = self.gen
            self.status, self.step, self.error = "connecting", 0, ""
            self.auto = code == "AUTO"
            self.code = None if self.auto else code
            self.t0, self.ping = time.time(), -1
        threading.Thread(target=self._connect, args=(code, gen), daemon=True).start()
        return True

    def _fail(self, gen, msg):
        if gen != self.gen:
            return
        Core.stop()
        SysProxy.restore()
        self._set(status="error", error=msg, step=0)

    def _connect(self, code, gen):
        cancelled = lambda: gen != self.gen
        try:
            self._set(step=0)
            Core.prepare()
            if code == "AUTO":
                self._set(step=1)
                code = self._probe_all(gen, quick=True)
                if cancelled():
                    return
                if not code:
                    return self._fail(gen, "هیچ کشوری جواب نداد. اینترنت را بررسی کن و دوباره امتحان کن.")
                self._set(code=code)
            self._set(step=1)
            Core.start(code)
            if not wait_ready(90, cancelled):
                if cancelled():
                    return
                return self._fail(gen, "اتصال برقرار نشد. " + Core.tail())
            self._set(step=2)
            ms = -1
            for _ in range(6):
                if cancelled():
                    return
                ms = socks_ping()
                if ms > 0:
                    break
                if not Core.alive():
                    return self._fail(gen, "هسته بسته شد. " + Core.tail())
            if ms <= 0:
                return self._fail(gen, "تونل باز شد ولی اینترنت جواب نداد. کشور دیگری را امتحان کن.")
            self._set(step=3)
            SysProxy.set(f"127.0.0.1:{HTTP_PORT}" if port_open(HTTP_PORT) else f"socks=127.0.0.1:{SOCKS_PORT}")
            if cancelled():
                return
            with self.lock:
                if gen != self.gen:
                    return
                self.results[code] = ms
                self.ping, self.step = ms, 4
                self.status, self.connected_at = "connected", time.time()
        except Exception as e:  # noqa: BLE001
            self._fail(gen, f"خطا: {e}")

    def disconnect(self):
        with self.lock:
            self.gen += 1
            self.status, self.step, self.error, self.ping = "idle", 0, "", -1
        Core.stop()
        SysProxy.restore()
        return True

    # -- system proxy by hand
    def proxy_set(self):
        if not Core.alive() or not port_open(SOCKS_PORT):
            return False
        SysProxy.set(f"127.0.0.1:{HTTP_PORT}" if port_open(HTTP_PORT) else f"socks=127.0.0.1:{SOCKS_PORT}")
        return True

    def proxy_clear(self):
        SysProxy.clear()
        return True

    # -- probe
    def _probe_all(self, gen=None, quick=False):
        """Tries every country, one by one. Returns the country code with the lowest ping."""
        best, best_ms = None, 10 ** 9
        total = len(COUNTRIES)
        for i, (c, n) in enumerate(COUNTRIES):
            if gen is not None and gen != self.gen:
                return None
            self._set(note=f"تست {n} ({i + 1}/{total})")
            ms = -1
            try:
                Core.start(c)
                if wait_ready(15, (lambda: gen is not None and gen != self.gen)):
                    ms = socks_ping()
            except Exception:  # noqa: BLE001
                pass
            Core.stop()
            with self.lock:
                self.results[c] = ms
            if 0 < ms < best_ms:
                best, best_ms = c, ms
        self._set(note="", best=best)
        return best

    def probe(self):
        with self.lock:
            if self.probing or self.status in ("connecting", "connected"):
                return False
            self.probing = True
            self.results = {}
        def run():
            try:
                Core.prepare()
                self._probe_all()
            except Exception as e:  # noqa: BLE001
                self._set(error=f"خطا: {e}")
            finally:
                self._set(probing=False, note="")
        threading.Thread(target=run, daemon=True).start()
        return True


APP = App()
TOKEN = secrets.token_urlsafe(24)
LAST_SEEN = [time.time() + 30]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _ok_host(self):
        return (self.headers.get("Host") or "").split(":")[0] in ("127.0.0.1", "localhost")

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self._ok_host():
            return self._send(403, "{}")
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            html = resource("ui", "index.html").read_text(encoding="utf-8").replace("__TOKEN__", TOKEN)
            return self._send(200, html, "text/html; charset=utf-8")
        if u.path == "/api/state" and parse_qs(u.query).get("t") == [TOKEN]:
            LAST_SEEN[0] = time.time()
            return self._send(200, json.dumps(APP.snapshot(), ensure_ascii=False))
        self._send(404, "{}")

    def do_POST(self):
        if not self._ok_host() or self.headers.get("X-Token") != TOKEN:
            return self._send(403, "{}")
        u = urlparse(self.path)
        q = parse_qs(u.query)
        ok = False
        if u.path == "/api/connect":
            code = (q.get("code") or [""])[0]
            if code == "AUTO" or code in dict(COUNTRIES):
                ok = APP.connect(code)
        elif u.path == "/api/disconnect":
            ok = APP.disconnect()
        elif u.path == "/api/proxy/set":
            ok = APP.proxy_set()
        elif u.path == "/api/proxy/clear":
            ok = APP.proxy_clear()
        elif u.path == "/api/probe":
            ok = APP.probe()
        elif u.path == "/api/quit":
            self._send(200, '{"ok":true}')
            threading.Thread(target=shutdown, daemon=True).start()
            return
        self._send(200, json.dumps({"ok": ok}))


def shutdown(*_):
    try:
        APP.disconnect()
    finally:
        os._exit(0)


def single_instance():
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", LOCK_PORT))
        s.listen(1)
        return s
    except OSError:
        return None


def main():
    lock = single_instance()
    if lock is None:
        if IS_WIN:
            ctypes.windll.user32.MessageBoxW(0, "ARASH VPN از قبل باز است.", "ARASH VPN", 0x40)
        return
    SysProxy.restore()  # clean up after a crash
    atexit.register(lambda: (Core.stop(), SysProxy.restore()))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{port}/"
    if os.environ.get("ARASH_NO_WINDOW"):
        print(url, TOKEN, flush=True)
        while True:
            time.sleep(1)
    try:
        import webview
        win = webview.create_window("ARASH VPN", url, width=430, height=820,
                                    min_size=(380, 660), background_color="#050b1a")
        win.events.closed += shutdown
        webview.start()
        shutdown()
    except Exception:  # noqa: BLE001  (no WebView2: use the default browser)
        webbrowser.open(url + "?browser=1")
        while time.time() - LAST_SEEN[0] < 25:
            time.sleep(1)
        shutdown()


if __name__ == "__main__":
    main()
