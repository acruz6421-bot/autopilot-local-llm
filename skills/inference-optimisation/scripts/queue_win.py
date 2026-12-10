#!/usr/bin/env python3
"""Serialized Windows GPU run queue (equivalent to queue.sh).
Uses msvcrt file lock to prevent two benchmark runs touching the GPU simultaneously.

Usage:
  python queue_win.py ctl cand ctl [--long 6500] [--reps 6] [--skip-cN]
"""
import msvcrt
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LOCK_FILE = os.path.join(HERE, ".gpu.lock")
LOGS_DIR = os.path.join(HERE, "logs")
BENCH = os.path.join(HERE, "bench_win.py")


def main():
    args = sys.argv[1:]
    if not args:
        sys.exit(__doc__)

    configs = []
    extra = []
    i = 0
    while i < len(args):
        if args[i].startswith("--"):
            extra.append(args[i])
            if i + 1 < len(args) and not args[i + 1].startswith("--") and args[i] != "--skip-cN":
                extra.append(args[i + 1])
                i += 2
                continue
        else:
            configs.append(args[i])
        i += 1

    os.makedirs(LOGS_DIR, exist_ok=True)
    with open(LOCK_FILE, "w") as lf:
        msvcrt.locking(lf.fileno(), msvcrt.LK_LOCK, 1)
        try:
            for idx, name in enumerate(configs):
                cfg_path = name if name.endswith(".json") and os.path.exists(name) else os.path.join(HERE, "configs", f"{name}.json")
                log_path = os.path.join(LOGS_DIR, f"runs-{os.path.basename(name).replace('.json','')}.log")
                cmd = [sys.executable, BENCH, "run", cfg_path, *extra]
                print(f"[{time.strftime('%H:%M:%S')}] >>> Running {name} ...", flush=True)
                with open(log_path, "w", encoding="utf-8") as logf:
                    p = subprocess.run(cmd, cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
                    logf.write(p.stdout)
                tail = " | ".join(l.strip() for l in p.stdout.splitlines()[-10:] if l.strip())
                print(f"[{time.strftime('%H:%M:%S')}] <<< Done {name} (rc={p.returncode}): {tail[:240]}", flush=True)
                if idx < len(configs) - 1:
                    time.sleep(3)
        finally:
            try:
                msvcrt.locking(lf.fileno(), msvcrt.LK_UNLCK, 1)
            except Exception:
                pass
    print("QUEUE_DONE", " ".join(configs))


if __name__ == "__main__":
    main()
