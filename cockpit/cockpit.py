#!/usr/bin/env python3
"""Cockpit: painel web para a sua IA local. Abre em http://127.0.0.1:18089

    python cockpit/cockpit.py                  só o painel
    python cockpit/cockpit.py --autostart      sobe também o motor, no perfil padrão
    python cockpit/cockpit.py --config outro.json

Lê cockpit/cockpit.config.json (gere com: python scripts/autopilot.py --write-cockpit).
Só biblioteca padrão. Só atende este computador. Chave do motor, se houver, na variável LLM_API_KEY.
"""
import argparse
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
IS_WIN = sys.platform == "win32"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
START_TIMEOUT_S = 900  # a primeira subida pode preparar arquivos do modelo
MAX_BODY = 32 * 1024 * 1024


class Cockpit:
    def __init__(self, cfg):
        self.cfg = cfg
        self.base = cfg["engine_base"].rstrip("/")
        self.profile = cfg["default_profile"]
        self.lock = threading.Lock()
        self.proc = None
        self.starting = False
        self.error = ""

    # ---- motor
    def request(self, path, body=None, timeout=3):
        headers = {"Content-Type": "application/json"}
        if os.environ.get("LLM_API_KEY"):
            headers["Authorization"] = "Bearer " + os.environ["LLM_API_KEY"]
        data = json.dumps(body).encode() if body is not None else None
        return urllib.request.urlopen(urllib.request.Request(self.base + path, data, headers), timeout=timeout)

    def get(self, path):
        try:
            with self.request(path) as r:
                return json.load(r)
        except Exception:
            return None

    def status(self):
        """(no ar?, modelo carregado?, dados do /v1/status se for o Strata)."""
        st = self.get("/v1/status")
        if isinstance(st, dict) and "loaded" in st:
            return True, bool(st["loaded"]), st
        models = self.get("/v1/models")
        return bool(models), bool(models), {}

    @staticmethod
    def command(cmd):
        exe = shutil.which(cmd[0])
        if not exe:
            raise FileNotFoundError(f"não achei o programa '{cmd[0]}'. Ele está instalado e no PATH?")
        return [exe] + list(cmd[1:])

    def start(self, profile):
        if profile not in self.cfg["profiles"]:
            raise ValueError("perfil desconhecido")
        with self.lock:
            if self.starting:
                return
            previous, self.profile = self.profile, profile
            self.starting, self.error = True, ""
        threading.Thread(target=self._start, args=(profile, previous), daemon=True).start()

    def _start(self, profile, previous):
        try:
            cmd = self.command(self.cfg["profiles"][profile]["start"])
            self._kill_child()
            log_path = HERE / "cockpit-engine.log"
            with open(log_path, "w", encoding="utf-8") as log:
                proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                        creationflags=NO_WINDOW)
            self.proc = proc
            end = time.monotonic() + START_TIMEOUT_S
            # 'strata launch' termina quando o modelo está no ar; 'llama-server' fica rodando. Serve para os dois.
            while time.monotonic() < end:
                rc = proc.poll()
                if rc not in (None, 0):
                    raise RuntimeError(f"o motor fechou com código {rc}; veja {log_path}")
                launcher_busy = rc is None and self.cfg.get("stop")
                if not launcher_busy and self.status()[1]:
                    return
                time.sleep(1)
            raise RuntimeError(f"o motor não respondeu em {START_TIMEOUT_S // 60} minutos; veja {log_path}")
        except Exception as e:
            self.error, self.profile = str(e), previous
        finally:
            self.starting = False

    def _kill_child(self):
        p, self.proc = self.proc, None
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()

    def stop(self):
        self.error = ""
        if self.cfg.get("stop"):
            p = subprocess.run(self.command(self.cfg["stop"]), stdin=subprocess.DEVNULL, capture_output=True,
                               timeout=60, creationflags=NO_WINDOW)
            if p.returncode != 0:
                self.error = (p.stderr or p.stdout).decode("utf-8", "replace").strip()[-300:]
        self._kill_child()

    # ---- telemetria
    @staticmethod
    def gpu():
        q = "name,memory.used,memory.total,temperature.gpu,power.draw,utilization.gpu,clocks.gr"
        try:
            out = subprocess.run(["nvidia-smi", f"--query-gpu={q}", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=4, creationflags=NO_WINDOW).stdout
            p = [x.strip() for x in out.strip().splitlines()[0].split(",")]
        except Exception:
            return None

        def num(i):
            try:
                return round(float(p[i]), 1)
            except (IndexError, ValueError):
                return None
        return {"name": p[0], "vram_used_mib": num(1), "vram_total_mib": num(2), "temp_c": num(3), "power_w": num(4),
                "util_pct": num(5), "clock_mhz": num(6)}

    def engine_ram_mib(self):
        names = {n.lower() for n in self.cfg.get("process_names") or []}
        total = 0
        try:
            if IS_WIN:
                out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=5,
                                     encoding="cp850", errors="replace", creationflags=NO_WINDOW).stdout
                for f in (re.findall(r'"([^"]*)"', ln) for ln in out.splitlines()):
                    if len(f) >= 5 and f[0].lower().removesuffix(".exe") in names:
                        total += int(re.sub(r"\D", "", f[4]) or 0)
            else:
                out = subprocess.run(["ps", "-axo", "rss=,comm="], capture_output=True, text=True, timeout=5).stdout
                for ln in out.splitlines():
                    rss, _, comm = ln.strip().partition(" ")
                    if os.path.basename(comm.strip()).lower() in names:
                        total += int(rss)
        except Exception:
            return None
        return round(total / 1024) or None

    def experts(self):
        """Acerto do cache de experts, se a configuração apontar o log do motor (opcional)."""
        try:
            with open(self.cfg["engine_log"], "rb") as f:
                f.seek(max(0, os.path.getsize(self.cfg["engine_log"]) - 32768))
                tail = f.read().decode("utf-8", "replace")
            hits = re.findall(r"expert cache ([0-9.]+)% hit", tail)
            return {"hit_pct": float(hits[-1])} if hits else {}
        except Exception:
            return {}

    def live(self):
        up, loaded, st = self.status()
        t = st.get("last_timings") or {}
        busy = int((st.get("activity") or {}).get("in_flight") or 0)
        state = ("LOADING" if self.starting else "WRITING" if loaded and busy else "READY" if loaded
                 else "UNLOADED" if up else "OFFLINE")
        dn = t.get("draft_n") or 0
        return {
            "state": state, "error": self.error, "profile": self.profile, "title": self.cfg["title"],
            "profiles": {k: {"label": v["label"], "desc": v["desc"]} for k, v in self.cfg["profiles"].items()},
            "engine_name": self.cfg["engine_name"], "engine_version": st.get("engine"),
            "context_max": (st.get("context") or {}).get("max_positions"),
            "vram_elastic": (st.get("vram") or {}).get("elastic"),
            "gpu": self.gpu(), "ram_mib": self.engine_ram_mib(), "experts": self.experts(),
            "timings": {
                "read_tps": t.get("prompt_per_second"), "prompt_n": t.get("prompt_n"), "cache_n": t.get("cache_n"),
                "prompt_s": round(t["prompt_ms"] / 1000, 2) if t.get("prompt_ms") else None,
                "write_tps": t.get("predicted_per_second"),
                "mtp_pct": round(100 * (t.get("draft_n_accepted") or 0) / dn, 1) if dn else None,
            },
        }


def make_handler(ck, port):
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        streaming = False

        def log_message(self, *a):
            pass

        def send(self, code, body, ctype="application/json; charset=utf-8"):
            raw = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(raw)

        def allowed(self):
            """Só este painel: barra site malicioso aberto no mesmo navegador (DNS rebinding e CSRF)."""
            origin = self.headers.get("Origin")
            ok = self.headers.get("Host") in hosts and (
                origin is None or origin in {f"http://{h}" for h in hosts})
            if self.command == "POST":
                ok = ok and (self.headers.get("Content-Type") or "").startswith("application/json")
            if not ok:
                self.close_connection = True
                self.send(403, {"error": "acesso negado"})
            return ok

        def do_GET(self):
            if not self.allowed():
                return
            if self.path in ("/", "/index.html"):
                self.send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif self.path == "/api/live":
                self.send(200, ck.live())
            else:
                self.send(404, {"error": "não existe"})

        def do_POST(self):
            if not self.allowed():
                return
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if not 0 <= n <= MAX_BODY:
                    self.close_connection = True
                    return self.send(413, {"error": "pedido grande demais"})
                body = json.loads(self.rfile.read(n) or b"{}")
                if self.path == "/api/engine/start":
                    ck.start(body.get("profile") or ck.profile)
                    self.send(200, {"ok": True})
                elif self.path == "/api/engine/stop":
                    ck.stop()
                    self.send(200, {"ok": not ck.error, "error": ck.error})
                elif self.path == "/api/chat":
                    self.chat(body)
                else:
                    self.send(404, {"error": "não existe"})
            except (BrokenPipeError, ConnectionError):
                self.close_connection = True
            except urllib.error.HTTPError as e:
                self.send(e.code, {"error": e.read()[:300].decode("utf-8", "replace")})
            except Exception as e:
                self.close_connection = True
                if not self.streaming:
                    self.send(500, {"error": str(e)})

        def chat(self, body):
            if not body.get("model"):
                data = (ck.get("/v1/models") or {}).get("data") or [{}]
                body["model"] = data[0].get("id", "local")
            body["stream"] = True
            body.setdefault("stream_options", {"include_usage": True})
            with ck.request("/v1/chat/completions", body, timeout=900) as up:
                self.streaming = self.close_connection = True
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                for line in up:
                    self.wfile.write(line)
                    self.wfile.flush()

    return Handler


def main():
    ap = argparse.ArgumentParser(description="Painel da IA local")
    ap.add_argument("--config", default=str(HERE / "cockpit.config.json"))
    ap.add_argument("--autostart", action="store_true", help="sobe o motor se ele não estiver no ar")
    a = ap.parse_args()
    if not Path(a.config).exists():
        sys.exit(f"Falta {a.config}. Gere com: python scripts/autopilot.py --write-cockpit")
    cfg = json.loads(Path(a.config).read_text(encoding="utf-8"))
    ck, port = Cockpit(cfg), int(cfg.get("port", 18089))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), make_handler(ck, port))
    srv.daemon_threads = True
    if a.autostart and not ck.status()[0]:
        ck.start(ck.profile)
    print(f"Cockpit em http://127.0.0.1:{port}  (motor em {ck.base}). Ctrl+C fecha o painel.", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        ck._kill_child()


if __name__ == "__main__":
    main()
