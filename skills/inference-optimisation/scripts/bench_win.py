#!/usr/bin/env python3
"""Windows-adapted engine-agnostic hill-climb benchmark for any OpenAI-compatible server
(PolyStrata, Ollama /v1, llama-server.exe, TabbyAPI, etc.). Standard library only.

  python bench_win.py run configs/NAME.json [--long N] [--skip-cN] [--reps 6] [--keep-alive]
  python bench_win.py show [ledger.jsonl]
"""
import ctypes
import json
import os
import random
import statistics
import string
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
LEDGER_DEFAULT = os.path.join(HERE, "ledger.jsonl")
LOGS_DIR = os.path.join(HERE, "logs")

PROMPTS = [  # fixed panel: never randomise these
    "Write a Python implementation of an LRU cache with O(1) get and put, with docstrings and tests.",
    "Explain, step by step, how TCP congestion control works, including slow start and fast recovery.",
    "Write a short story (about 600 words) about a lighthouse keeper who finds a message in a bottle.",
    "Compare B-trees and LSM-trees for a write-heavy database workload. Use a table and give a recommendation.",
    "Write a bash script that backs up a directory to a timestamped tar.gz and keeps only the last 7 backups.",
    "Summarise the causes and consequences of the 1929 stock market crash in five paragraphs.",
]
WORDS = (
    "river stone paper cloud engine garden silver market winter orange signal harbor violet "
    "candle forest mirror thunder copper meadow lantern"
).split()


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


class Server:
    def __init__(self, cfg):
        self.cfg = cfg
        self.base = cfg.get("base_url", "http://127.0.0.1:8000").rstrip("/")

    def get(self, path, timeout=5):
        with urllib.request.urlopen(self.base + path, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")

    def healthy(self):
        health_path = self.cfg.get("health_path", "/v1/models")
        try:
            data = self.get(health_path, timeout=3)
            if health_path == "/health":
                return data.get("status") in ("ok", "ready", None) or bool(data)
            return bool(data.get("data") or data.get("models") or data)
        except Exception:
            return False

    def chat(self, prompt, max_tokens, temperature=None, timeout=1800):
        """Stream one chat completion. Returns ttft, decode tok/s, prompt/completion tokens."""
        body = {
            "model": self.cfg["model"],
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
            "temperature": self.cfg.get("temperature", 0.6) if temperature is None else temperature,
        }
        if self.cfg.get("extra_body"):
            body.update(self.cfg["extra_body"])

        req = urllib.request.Request(
            self.base + "/v1/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        t0 = time.monotonic()
        t_first = None
        t_first_content = None
        text = []
        reasoning_text = []
        usage = {}
        timings = {}
        with urllib.request.urlopen(req, timeout=timeout) as r:
            for raw in r:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                ev = json.loads(data)
                if ev.get("usage"):
                    usage = ev["usage"]
                if ev.get("timings"):
                    timings = ev["timings"]
                for ch in ev.get("choices") or []:
                    d = ch.get("delta") or {}
                    c_piece = d.get("content") or ""
                    r_piece = d.get("reasoning_content") or d.get("reasoning") or ""
                    piece = c_piece + r_piece
                    if piece:
                        now = time.monotonic()
                        if t_first is None:
                            t_first = now
                        if c_piece and t_first_content is None:
                            t_first_content = now
                        if c_piece:
                            text.append(c_piece)
                        if r_piece:
                            reasoning_text.append(r_piece)
        t_end = time.monotonic()
        ct = usage.get("completion_tokens")
        pt = usage.get("prompt_tokens")
        if t_first is None:
            t_first = t_end
        decode = (ct - 1) / (t_end - t_first) if ct and ct > 1 and t_end > t_first else None
        return {
            "ttft": t_first - t0,
            "decode": decode,
            "completion_tokens": ct,
            "prompt_tokens": pt,
            "wall": t_end - t0,
            "t0": t0,
            "t_end": t_end,
            "text": "".join(text),
            "full_text": "".join(reasoning_text) + "".join(text),
            "timings": timings,
            "usage": usage,
        }


def looping(text, n=8, thresh=0.5):
    """Degenerate-output flag: share of repeated word n-grams."""
    w = text.split()
    grams = [tuple(w[i : i + n]) for i in range(max(0, len(w) - n))]
    return len(grams) > 50 and 1 - len(set(grams)) / len(grams) > thresh


def document(tokens, seed, needles=3):
    """Unique filler document of ~`tokens` tokens with `needles` retrieval codes at spread depths."""
    rng = random.Random(seed)
    n_words = int(tokens / 1.55)
    words = [rng.choice(WORDS) for _ in range(n_words)]
    codes = ["".join(rng.choices(string.ascii_uppercase + string.digits, k=8)) for _ in range(needles)]
    for i, c in enumerate(codes):
        pos = int(n_words * (i + 1) / (needles + 1))
        words.insert(pos, f". The secret code number {i + 1} is {c}. ")
    head = f"[doc {seed}-{time.time_ns()}] "
    q = "\n\nList every secret code number and its value that appears in the document above. Answer only with the codes."
    return head + " ".join(words) + q, codes


def on_ac():
    try:
        if sys.platform == "win32":
            class SYSTEM_POWER_STATUS(ctypes.Structure):
                _fields_ = [
                    ("ACLineStatus", ctypes.c_byte),
                    ("BatteryFlag", ctypes.c_byte),
                    ("BatteryLifePercent", ctypes.c_byte),
                    ("SystemStatusFlag", ctypes.c_byte),
                    ("BatteryLifeTime", ctypes.c_ulong),
                    ("BatteryFullBatteryTime", ctypes.c_ulong),
                ]
            sps = SYSTEM_POWER_STATUS()
            if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(sps)):
                return sps.ACLineStatus in (1, 255)
            return True
        if sys.platform == "darwin":
            return "AC Power" in subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True).stdout
        import glob
        vals = [open(p).read().strip() for p in glob.glob("/sys/class/power_supply/*/online")]
        return not vals or "1" in vals
    except Exception:
        return True


def used_ram_gib():
    try:
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        m = MEMORYSTATUSEX()
        m.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return round((m.ullTotalPhys - m.ullAvailPhys) / (2**30), 2)
    except Exception:
        return None


class MemWatch(threading.Thread):
    def __init__(self, mcfg, on_trip):
        super().__init__(daemon=True)
        self.mcfg = mcfg
        self.on_trip = on_trip
        self.peak = 0
        self.tripped = False
        self.stop = threading.Event()

    def sample_once(self):
        try:
            b = int(subprocess.run(self.mcfg["probe"], capture_output=True, text=True, timeout=15).stdout.strip() or 0)
            self.peak = max(self.peak, b)
            cap = self.mcfg.get("cap_gib", 1e9) * 2**30
            if b > cap and not self.tripped:
                self.tripped = True
                log(f"MEMORY CAP EXCEEDED: {b / 2**30:.2f} GiB > {cap / 2**30:.2f} GiB")
                self.on_trip()
        except Exception:
            pass

    def run(self):
        self.sample_once()
        while not self.stop.wait(self.mcfg.get("interval_s", 2)):
            self.sample_once()


def terminate_proc_tree(proc):
    if proc is None:
        return
    try:
        if proc.poll() is None:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T"], capture_output=True)
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
                    proc.wait(timeout=5)
            else:
                proc.terminate()
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
    except Exception:
        pass


def run(cfg_path, long_ctx=None, skip_cn=False, reps=6, keep_alive=False):
    with open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)
    os.makedirs(LOGS_DIR, exist_ok=True)
    srv = Server(cfg)
    res = {"name": cfg["name"], "time": time.strftime("%Y-%m-%dT%H:%M:%S")}
    flags = []

    if cfg.get("require_ac") and not on_ac():
        sys.exit("refusing to run on battery (require_ac)")

    launched_proc = None
    log_fh = None

    def stop_server():
        nonlocal launched_proc, log_fh
        time.sleep(1.0)  # brief drain before stopping
        if cfg.get("stop"):
            subprocess.run(cfg["stop"], capture_output=True)
        if launched_proc is not None:
            terminate_proc_tree(launched_proc)
            launched_proc = None
        if log_fh is not None:
            try:
                log_fh.close()
            except Exception:
                pass
            log_fh = None

    watch = MemWatch(cfg["memory"], stop_server) if cfg.get("memory", {}).get("probe") else None

    if cfg.get("launch"):
        if cfg.get("stop"):
            subprocess.run(cfg["stop"], capture_output=True)
        env = os.environ.copy()
        for k, v in (cfg.get("launch_env") or {}).items():
            if v is None:
                env.pop(k, None)
            else:
                env[k] = str(v)
        srv_log = os.path.join(LOGS_DIR, f"{cfg['name']}.server.log")
        log_fh = open(srv_log, "w", encoding="utf-8", errors="replace")
        t0 = time.monotonic()
        launched_proc = subprocess.Popen(
            cfg["launch"],
            cwd=cfg.get("launch_cwd") or HERE,
            env=env,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
        )
        if watch:
            watch.start()
        deadline = t0 + cfg.get("health_timeout_s", 300)
        while not srv.healthy():
            if launched_proc.poll() is not None:
                res.update(ok=False, error=f"server exited early with code {launched_proc.returncode}; see {srv_log}")
                stop_server()
                return finish(res, flags, watch)
            if time.monotonic() > deadline or (watch and watch.tripped):
                res.update(ok=False, error="server did not become healthy")
                stop_server()
                return finish(res, flags, watch)
            time.sleep(0.5)
        res["startup_s"] = round(time.monotonic() - t0, 2)
        log("healthy after", res["startup_s"], "s")
    else:
        if not srv.healthy():
            sys.exit("server not reachable and no launch command given")
        if watch:
            watch.start()

    try:
        t_warm0 = time.monotonic()
        warm = srv.chat("Say hello.", 16, timeout=cfg.get("warmup_timeout_s", 600))
        res["warmup_s"] = round(time.monotonic() - t_warm0, 2)
        log("warmed up in", res["warmup_s"], "s")

        r = srv.chat("Reply with the single word: ready", 8)
        res["ttft_short_ms"] = round(r["ttft"] * 1000, 1)
        log("ttft_short_ms", res["ttft_short_ms"])

        c1 = []
        c1_tokens = []
        max_tok = int(cfg.get("c1_max_tokens", 512))
        for i in range(reps):
            r = srv.chat(PROMPTS[i % len(PROMPTS)], max_tok)
            if r["decode"]:
                c1.append(round(r["decode"], 2))
            if r["completion_tokens"]:
                c1_tokens.append(r["completion_tokens"])
            if looping(r["full_text"]):
                flags.append("LOOP")
        res["c1_decode"] = round(statistics.median(c1), 2) if c1 else None
        res["c1_all"] = c1
        res["c1_tokens"] = c1_tokens
        log("c1 median", res["c1_decode"], c1)

        n = int(cfg.get("concurrency", 1))
        if n > 1 and not skip_cn:
            with ThreadPoolExecutor(n) as ex:
                rs = list(ex.map(lambda i: srv.chat(PROMPTS[i % len(PROMPTS)], max_tok), range(n)))
            toks = sum((x["completion_tokens"] or 0) for x in rs)
            wall = max(x["t_end"] for x in rs) - min(x["t0"] for x in rs)
            res[f"c{n}_aggregate"] = round(toks / wall, 2) if wall > 0 else None
            res[f"c{n}_per_stream"] = [round(x["decode"] or 0, 2) for x in rs]
            log(f"c{n} aggregate", res[f"c{n}_aggregate"])

        for L in cfg.get("prefill_lengths", [512, 2048, 6144]):
            prompt, _ = document(L, seed=L)
            r = srv.chat(prompt, 1, temperature=0.0)
            res[f"prefill_{L}"] = round(r["prompt_tokens"] / r["ttft"], 1) if r["prompt_tokens"] and r["ttft"] > 0 else None
            res[f"prefill_{L}_tokens"] = r["prompt_tokens"]
            res[f"prefill_{L}_ttft_ms"] = round(r["ttft"] * 1000, 1)
            log(f"prefill ~{L}", res[f"prefill_{L}"], "tok/s over", r["prompt_tokens"], "tokens", f"({res[f'prefill_{L}_ttft_ms']} ms)")

        if long_ctx:
            prompt, codes = document(long_ctx, seed=7)
            r = srv.chat(prompt, 256, temperature=0.0)
            res["long"] = {
                "prompt_tokens": r["prompt_tokens"],
                "ttft_s": round(r["ttft"], 2),
                "prefill": round(r["prompt_tokens"] / r["ttft"], 1) if r["prompt_tokens"] and r["ttft"] > 0 else None,
                "decode": round(r["decode"], 2) if r["decode"] else None,
                "retrieval": f"{sum(c in r['full_text'] for c in codes)}/{len(codes)}",
                "codes": codes,
                "reply_preview": r["text"][:200],
            }
            log("long", res["long"]["retrieval"], "prompt_tokens=", res["long"]["prompt_tokens"], "decode=", res["long"]["decode"])

        res["ok"] = True
    except Exception as e:
        res.update(ok=False, error=repr(e))
        flags.append("REQ_FAIL")
        log("ERROR:", repr(e))
    finally:
        if watch:
            watch.sample_once()
        if (launched_proc is not None or cfg.get("stop")) and not keep_alive:
            stop_server()

    return finish(res, flags, watch)


def finish(res, flags, watch):
    if watch:
        watch.stop.set()
        res["mem_peak_gib"] = round(watch.peak / 2**30, 3)
        res["vram_peak_mib"] = round(watch.peak / 2**20, 0)
        if watch.tripped:
            flags.append("MEM_CAP")
            res["ok"] = False
    ram_used = used_ram_gib()
    if ram_used is not None:
        res["host_ram_used_gib"] = ram_used
    if not on_ac():
        flags.append("ON_BATTERY")
        res["ok"] = False
    res["flags"] = sorted(set(flags))
    with open(LEDGER_DEFAULT, "a", encoding="utf-8") as f:
        f.write(json.dumps(res) + "\n")
    print(json.dumps(res, indent=2))
    return res


def show(path=LEDGER_DEFAULT):
    with open(path, encoding="utf-8") as f:
        rows = [json.loads(l) for l in f if l.strip()]
    agg = sorted({k for d in rows for k in d if k.startswith("c") and k.endswith("_aggregate")})
    pre = sorted({k for d in rows for k in d if k.startswith("prefill_") and k[8:].isdigit()}, key=lambda k: int(k[8:]))
    keys = ["c1_decode", *agg, *pre, "ttft_short_ms", "startup_s", "vram_peak_mib"]
    print("name".ljust(26) + "".join(k[:13].rjust(14) for k in keys) + "  flags")
    for d in rows:
        print(d["name"][:26].ljust(26) + "".join(str(d.get(k, "-"))[:13].rjust(14) for k in keys) + "  " + ",".join(d.get("flags", [])))


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a or a[0] not in ("run", "show"):
        sys.exit(__doc__)
    if a[0] == "show":
        show(*(a[1:2]))
    else:
        opt = lambda k, d=None: a[a.index(k) + 1] if k in a else d
        run(
            a[1],
            long_ctx=int(opt("--long")) if opt("--long") else None,
            skip_cn="--skip-cN" in a,
            reps=int(opt("--reps", 6)),
            keep_alive="--keep-alive" in a,
        )
