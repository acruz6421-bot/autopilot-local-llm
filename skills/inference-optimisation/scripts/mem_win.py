#!/usr/bin/env python3
"""Windows GPU VRAM memory probe for bench_win.py.
Prints total GPU memory.used in bytes to stdout (compatible with bench.py MemWatch probe).
"""
import subprocess
import sys


def get_vram_used_bytes() -> int:
    out = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
        text=True,
        timeout=10,
    ).strip()
    total_mib = sum(int(line.strip()) for line in out.splitlines() if line.strip())
    return total_mib * 1024 * 1024


if __name__ == "__main__":
    try:
        print(get_vram_used_bytes())
    except Exception as e:
        sys.stderr.write(f"mem_win error: {e}\n")
        print(0)
        sys.exit(1)
