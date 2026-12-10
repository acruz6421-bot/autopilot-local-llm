#!/usr/bin/env python3
"""Autopilot Local LLM: olha o seu PC e diz qual IA local rodar, com quais comandos.

    python scripts/autopilot.py                  diagnóstico + plano, em texto
    python scripts/autopilot.py --json           o mesmo, em JSON (para o agente de IA)
    python scripts/autopilot.py --write-cockpit  grava também cockpit/cockpit.config.json

Só biblioteca padrão. NÃO instala, NÃO baixa e NÃO muda nada no sistema: só lê e recomenda.
"""
import argparse
import itertools
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
GIB = 1024 ** 3
IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# ------------------------------------------------------------------ diagnóstico

def run(cmd, timeout=25):
    """Saída de um comando, ou '' se ele não existe ou falhou."""
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=NO_WINDOW)
        return p.stdout.decode("utf-8", "replace").strip() if p.returncode == 0 else ""
    except Exception:
        return ""


def powershell(script):
    return run(["powershell", "-NoProfile", "-Command",
                "[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + script], timeout=40)


def as_list(text):
    try:
        data = json.loads(text)
    except ValueError:
        return []
    return data if isinstance(data, list) else [data]


def to_float(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return 0.0


def parse_nvidia_smi(text):
    gpus = []
    for line in text.splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) < 4:
            continue
        gpus.append({"vendor": "nvidia", "name": p[0], "vram_gib": round(to_float(p[1]) / 1024, 1),
                     "vram_free_gib": round(to_float(p[2]) / 1024, 1), "driver": p[3]})
    return gpus


def gpu_vendor(name):
    low = name.lower()
    if "nvidia" in low or "geforce" in low:
        return "nvidia"
    if "radeon" in low or "amd" in low:
        return "amd"
    if "intel" in low:
        return "intel"
    return "outro"


def detect_gpus():
    gpus = parse_nvidia_smi(run(["nvidia-smi", "--query-gpu=name,memory.total,memory.free,driver_version",
                                 "--format=csv,noheader,nounits"]))
    if IS_WIN:
        # AdapterRAM trava em 4 GB; o valor de 64 bits fica no registro.
        key = r"HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}\0*"
        rows = as_list(powershell(
            f"Get-ItemProperty '{key}' -ErrorAction SilentlyContinue | Select-Object DriverDesc,"
            "@{n='Mem';e={[string]$_.'HardwareInformation.qwMemorySize'}} | ConvertTo-Json -Compress"))
        for r in rows:
            name = (r or {}).get("DriverDesc") or ""
            vendor = gpu_vendor(name)
            if vendor in ("amd", "intel") and name not in [g["name"] for g in gpus]:
                gpus.append({"vendor": vendor, "name": name, "vram_gib": round(to_float(r.get("Mem")) / GIB, 1),
                             "vram_free_gib": None, "driver": ""})
    elif not IS_MAC:
        seen = {g["vendor"] for g in gpus}
        for card in sorted(Path("/sys/class/drm").glob("card[0-9]")):
            try:
                vendor = {"0x1002": "amd", "0x8086": "intel"}.get((card / "device/vendor").read_text().strip())
            except OSError:
                continue
            if not vendor or vendor in seen:
                continue
            try:
                vram = round(int((card / "device/mem_info_vram_total").read_text()) / GIB, 1)
            except (OSError, ValueError):
                vram = 0.0
            slot = os.path.basename(os.path.realpath(card / "device"))
            desc = run(["lspci", "-s", slot])
            gpus.append({"vendor": vendor, "name": desc.split(": ", 1)[-1] or vendor, "vram_gib": vram,
                         "vram_free_gib": None, "driver": ""})
    return sorted(gpus, key=lambda g: g["vram_gib"], reverse=True)


def detect_ram():
    if IS_WIN:
        import ctypes

        class Mem(ctypes.Structure):
            _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                (n, ctypes.c_ulonglong) for n in ("total", "avail", "a", "b", "c", "d", "e")]
        m = Mem()
        m.len = ctypes.sizeof(Mem)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return round(m.total / GIB, 1), round(m.avail / GIB, 1)
    if IS_MAC:
        return round(to_float(run(["sysctl", "-n", "hw.memsize"])) / GIB, 1), None
    info = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        k, v = line.split(":", 1)
        info[k] = int(v.split()[0]) * 1024
    return round(info["MemTotal"] / GIB, 1), round(info.get("MemAvailable", 0) / GIB, 1)


def detect_cpu():
    if IS_WIN:
        name = powershell("(Get-CimInstance Win32_Processor | Select-Object -First 1).Name")
    elif IS_MAC:
        name = run(["sysctl", "-n", "machdep.cpu.brand_string"])
    else:
        m = re.search(r"model name\s*:\s*(.+)", Path("/proc/cpuinfo").read_text())
        name = m.group(1) if m else ""
    return (name or platform.processor()).strip()


def detect_disks():
    """Lugares onde dá para guardar o modelo: caminho, espaço livre e tipo (nvme, ssd, hdd ou desconhecido)."""
    disks = []
    if IS_WIN:
        rows = as_list(powershell(
            "$pd=Get-PhysicalDisk -ErrorAction SilentlyContinue; Get-Partition -ErrorAction SilentlyContinue |"
            " Where-Object DriveLetter | ForEach-Object { $n=$_.DiskNumber; $d=$pd | Where-Object DeviceId -eq $n;"
            " [pscustomobject]@{L=[string]$_.DriveLetter;B=[string]$d.BusType;M=[string]$d.MediaType} } |"
            " ConvertTo-Json -Compress"))
        for r in rows:
            bus, media = (r.get("B") or "").lower(), (r.get("M") or "").lower()
            kind = ("usb" if bus == "usb" else "nvme" if bus == "nvme" else "ssd" if media == "ssd"
                    else "hdd" if media == "hdd" else "desconhecido")
            disks.append({"path": r["L"] + ":\\", "kind": kind})
    elif IS_MAC:
        disks.append({"path": str(Path.home()), "kind": "nvme"})
    else:
        src = run(["findmnt", "-no", "SOURCE", "-T", str(Path.home())])
        kind = "desconhecido"
        if src:
            rota = run(["lsblk", "-sndo", "ROTA", src]).split()
            base = run(["lsblk", "-snro", "NAME", src])
            kind = "nvme" if "nvme" in base else "hdd" if rota[:1] == ["1"] else "ssd" if rota else kind
        disks.append({"path": str(Path.home()), "kind": kind})
    out = []
    for d in disks:
        try:
            d["free_gb"] = round(shutil.disk_usage(d["path"]).free / 1e9)
        except OSError:
            continue
        out.append(d)
    rank = {"nvme": 0, "ssd": 1, "desconhecido": 2, "usb": 3, "hdd": 4}
    return sorted(out, key=lambda d: (rank[d["kind"]], -d["free_gb"]))


def detect():
    total, free = detect_ram()
    return {
        "os": "windows" if IS_WIN else "macos" if IS_MAC else "linux",
        "os_version": platform.mac_ver()[0] if IS_MAC else platform.version(),
        "arch": platform.machine().lower(),
        "cpu": detect_cpu(),
        "cores": os.cpu_count(),
        "ram_gib": total,
        "ram_free_gib": free,
        "gpus": detect_gpus(),
        "disks": detect_disks(),
        "tools": {t: bool(shutil.which(t)) for t in ("strata", "llama-server", "ollama", "git", "winget", "brew")},
    }


# ------------------------------------------------------------------ recomendação

FAMILY = "qwen4-35b-a3b"
# Espaço livre pedido (GB) = download + o que a instalação grava a mais + folga.
PACKS = {
    "gsq-rco-iq3_xxs": {"title": "Qwen4-35B-A3B GSQ-RCO IQ3_XXS", "download_gb": 39, "disk_gb": 60},
    "gsq-rco-iq2_s": {"title": "Qwen4-35B-A3B GSQ-RCO IQ2_S", "download_gb": 37, "disk_gb": 56},
    "compact": {"title": "Qwen4-35B-A3B Compact", "download_gb": 25, "disk_gb": 35},
    "balanced": {"title": "Qwen4-35B-A3B Balanced", "download_gb": 35, "disk_gb": 45},
    "ultra": {"title": "Qwen4-35B-A3B Ultra", "download_gb": 40, "disk_gb": 52},
}
GEMMA_DISK_GB = 8
# Ajustes medidos na RTX 3060 12 GB (examples/rtx-3060-12gb). Só entram em placa NVIDIA.
BASE_SET = {"ple-io": "direct", "conversation-cache-mib": "512", "spec": "3", "spec-min-p": "0.5",
            "mtp-q4": "proj", "kv-grow": "on"}
ELASTIC = {"kv-resident": "16384", "vram-elastic": "on"}  # os dois juntos: separados, perde cache na placa


def strata_gpu(gpu, os_name, arch):
    """(serve?, status) para o Strata, pela lista de hardware do projeto."""
    if arch not in ("amd64", "x86_64"):
        return False, "processador não é x86-64"
    name = gpu["name"].lower()
    if gpu["vendor"] == "nvidia":
        if re.search(r"rtx\s*(pro\s*)?(a?[2-6]\d{3}|[2-5]0\d\d)", name):
            return True, "suportada"
        return False, "o Strata pede GeForce RTX série 20 ou mais nova"
    if gpu["vendor"] == "amd":
        if re.search(r"rx\s*(7[789]\d\d|90[67]\d)|r9700", name):
            return True, "suportada"
        if re.search(r"rx\s*6[89]\d\d", name):
            return True, "experimental"
        return False, "Radeon fora da lista do Strata"
    if gpu["vendor"] == "intel" and "arc" in name and os_name == "linux":
        return True, "experimental"
    return False, "placa fora da lista do Strata"


def pick_disk(disks, need_gb):
    for d in disks:
        if d["kind"] in ("nvme", "ssd", "desconhecido") and d["free_gb"] >= need_gb:
            return d
    return None


def launch_cmd(pack, preset, context, kv=None, sets=None, data_dir=None, mtp=False):
    cmd = ["strata", "launch", "--family", FAMILY, "--model", pack, "--context", context]
    if kv:
        cmd += ["--kv", kv]
    cmd += ["--vision", "off", "--effort", "off"]
    if mtp:
        cmd += ["--mtp", "on"]
    cmd += ["--access", "local", "--port", "8080"]
    for k, v in (sets or {}).items():
        cmd += ["--set", f"{k}={v}"]
    if data_dir:
        cmd += ["--data-dir", data_dir]
    return cmd + ["--save-preset", preset, "--no-tui", "--yes"]


def strata_profiles(pack, gpu, ram, data_dir):
    if gpu is None or gpu["vendor"] != "nvidia":
        return {"padrao": {"label": "Padrão", "desc": "Ajuste automático do Strata",
                           "cmd": launch_cmd(pack, "padrao", "64k", data_dir=data_dir)}}
    if not pack.startswith("gsq"):  # cabe inteiro na placa: pouca coisa para espremer
        return {"padrao": {"label": "Padrão 128K", "desc": "Modelo inteiro na placa",
                           "cmd": launch_cmd(pack, "padrao", "128k", "int8", data_dir=data_dir)}}
    low_ram = {"ram-experts-gb": "4"} if ram < 30 else {}
    reserve = "3072" if gpu["vram_gib"] >= 11.5 else "1024"
    prof = {
        "eco": {"label": "Eco", "desc": "Deixa VRAM livre para outros programas",
                "cmd": launch_cmd(pack, "eco", "128k", "int8",
                                  {**BASE_SET, **ELASTIC, "vram-reserve-mib": reserve, **low_ram}, data_dir, True)},
        "turbo": {"label": "Turbo", "desc": "Velocidade máxima",
                  "cmd": launch_cmd(pack, "turbo", "128k", "int8",
                                    {**BASE_SET, "vram-reserve-mib": "512", **low_ram}, data_dir, True)},
    }
    if gpu["vram_gib"] >= 11.5 and ram >= 30:
        prof["long"] = {"label": "Long 512K", "desc": "Documentos enormes, leitura mais lenta",
                        "cmd": launch_cmd(pack, "long", "512k", "q4_0",
                                          {**BASE_SET, **ELASTIC, "prefill": "512", "vram-reserve-mib": "768"},
                                          data_dir, True)}
    return prof


def choose_pack(hw):
    """(pacote do Qwen4 35B ou None, placa, motivos)."""
    ram, why = hw["ram_gib"], []
    if hw["os"] == "macos":
        if hw["arch"] != "arm64":
            return None, None, ["Mac com processador Intel: o Strata só roda em Apple Silicon."]
        if to_float(hw["os_version"].split(".")[0]) < 15:
            return None, None, ["O Strata pede macOS 15 ou mais novo."]
        for need, pack in ((56, "ultra"), (48, "balanced"), (32, "compact")):
            if ram >= need:
                return pack, None, [f"Apple Silicon com {ram:.0f} GB de memória unificada."]
        return None, None, [f"{ram:.0f} GB de memória unificada é pouco para o 35B com folga."]
    for gpu in hw["gpus"]:
        ok, status = strata_gpu(gpu, hw["os"], hw["arch"])
        vram = gpu["vram_gib"]
        if not ok:
            why.append(f"{gpu['name']}: {status}.")
            continue
        note = f"{gpu['name']} com {vram:g} GB de VRAM e {ram:g} GB de RAM ({status})."
        if vram >= 30 and ram >= 22:
            return "ultra", gpu, [note]
        if vram >= 22 and ram >= 22:
            return "balanced", gpu, [note]
        if vram >= 11.5 and ram >= 22:
            extra = ["Com menos de 32 GB de RAM, parte do modelo fica no SSD (cerca de 16% mais lento)."]
            return "gsq-rco-iq3_xxs", gpu, [note] + (extra if ram < 30 else [])
        if vram >= 7.5 and ram >= 30:
            return "gsq-rco-iq2_s", gpu, [note, "Placa de 8 a 11 GB: não medimos, trate como experimental."]
        why.append(f"{gpu['name']}: {vram:g} GB de VRAM com {ram:g} GB de RAM fica abaixo do que o 35B pede.")
    return None, None, why or ["Nenhuma placa de vídeo compatível encontrada."]


def install_cmds(engine, os_name):
    if engine == "strata":
        if os_name == "windows":
            return ["irm -TimeoutSec 120 https://github.com/Niko1221/Strata/releases/latest/download/install.ps1 | iex"]
        return ["curl -fsSL --connect-timeout 15 --max-time 120 "
                "https://github.com/Niko1221/Strata/releases/latest/download/install.sh -o install.sh && sh install.sh"]
    if os_name == "windows":
        return ["winget install ggml.llamacpp"]
    if os_name == "linux":
        return ["curl -LsSf https://llama.app/install.sh | sh", 'export PATH="$HOME/.local/bin:$PATH"']
    return ["brew install llama.cpp"]


def llama_server(os_name):
    """O instalador oficial do Linux traz um programa só, 'llama'; winget e brew trazem o 'llama-server'."""
    return ["llama", "serve"] if os_name == "linux" else ["llama-server"]


def gemma_plan(hw, why):
    best = max((g["vram_gib"] for g in hw["gpus"]), default=0)
    gpu_ok = hw["os"] == "macos" or best >= 6
    if hw["ram_gib"] < 7.5 and not gpu_ok:
        return {"fit": False, "engine": None, "model": None,
                "why": why + ["Menos de 8 GB de RAM e sem placa de vídeo boa: uma IA local ia sofrer aqui. "
                              "Melhor usar um modelo na nuvem."]}
    disk = pick_disk(hw["disks"], GEMMA_DISK_GB) or next(
        (d for d in hw["disks"] if d["free_gb"] >= GEMMA_DISK_GB), None)
    if not disk:
        return {"fit": False, "engine": None, "model": None,
                "why": why + [f"Libere uns {GEMMA_DISK_GB} GB de disco e rode de novo."]}
    ctx = "16384" if gpu_ok or hw["ram_gib"] >= 15 else "8192"
    cmd = [*llama_server(hw["os"]), "--hf-repo", "google/gemma-4-E4B-it-qat-q4_0-gguf",
           "--hf-file", "gemma-4-E4B_q4_0-it.gguf", "-c", ctx, "-ngl", "99" if gpu_ok else "0",
           "--host", "127.0.0.1", "--port", "8080"]
    return {"fit": True, "engine": "llama.cpp", "model": "Gemma 4 E4B (QAT q4_0)", "download_gb": 5.2,
            "disk": disk, "why": why + ["Plano leve: modelo pequeno, roda até em PC modesto."],
            "install": install_cmds("llama.cpp", hw["os"]), "plan_check": None,
            "profiles": {"padrao": {"label": "Padrão", "desc": "Gemma 4 E4B", "cmd": cmd}}, "default": "padrao"}


def plan(hw):
    """Função pura: hardware -> plano. Nada aqui toca o sistema."""
    pack, gpu, why = choose_pack(hw)
    if not pack:
        return gemma_plan(hw, why)
    info = PACKS[pack]
    disk = pick_disk(hw["disks"], info["disk_gb"])
    if not disk and pack.startswith("gsq") and gpu["vram_gib"] >= 15:
        pack, info = "compact", PACKS["compact"]
        disk = pick_disk(hw["disks"], info["disk_gb"])
        why.append("Pouco espaço em disco: troquei para o pacote menor.")
    if not disk:
        return gemma_plan(hw, why + [f"Faltou SSD com {info['disk_gb']} GB livres para o {info['title']} "
                                     "(HD mecânico e disco USB não servem)."])
    data_dir = None
    if hw["os"] == "windows" and not disk["path"].upper().startswith("C"):
        data_dir = disk["path"] + "strata-models"
    profiles = strata_profiles(pack, gpu, hw["ram_gib"], data_dir)
    default = next(iter(profiles))
    return {"fit": True, "engine": "strata", "model": info["title"], "download_gb": info["download_gb"],
            "disk": disk, "why": why, "install": install_cmds("strata", hw["os"]),
            "plan_check": profiles[default]["cmd"][:-4] + ["--plan", "--no-tui"],
            "profiles": profiles, "default": default}


def cockpit_config(p):
    strata = p["engine"] == "strata"
    profiles = {}
    for key, v in p["profiles"].items():
        cmd = ["strata", "launch", "--preset", key, "--restart", "--no-tui", "--yes"] if strata else v["cmd"]
        profiles[key] = {"label": v["label"], "desc": v["desc"], "start": cmd}
    return {"title": p["model"], "engine_name": p["engine"], "engine_base": "http://127.0.0.1:8080",
            "port": 18089, "stop": ["strata", "launch", "--stop"] if strata else None,
            "process_names": ["strata", "strata-q4-lite"] if strata else ["llama-server", "llama"],
            "engine_log": None, "default_profile": p["default"], "profiles": profiles}


# ------------------------------------------------------------------ saída

def shell_join(cmd):
    return " ".join(f'"{c}"' if " " in c else c for c in cmd)


def print_text(hw, p):
    print("SEU PC")
    print(f"  Sistema : {hw['os']} ({hw['arch']})")
    print(f"  CPU     : {hw['cpu']} ({hw['cores']} threads)")
    print(f"  RAM     : {hw['ram_gib']:g} GB" + (f" ({hw['ram_free_gib']:g} GB livres)" if hw["ram_free_gib"] else ""))
    for g in hw["gpus"] or [{"name": "nenhuma encontrada", "vram_gib": 0}]:
        free = f", {g['vram_free_gib']:g} GB livres" if g.get("vram_free_gib") is not None else ""
        print(f"  Placa   : {g['name']} ({g['vram_gib']:g} GB{free})")
    for d in hw["disks"]:
        print(f"  Disco   : {d['path']} {d['kind']}, {d['free_gb']} GB livres")
    print("\nRECOMENDAÇÃO")
    for w in p["why"]:
        print(f"  - {w}")
    if not p["fit"]:
        return
    print(f"  Modelo   : {p['model']}")
    print(f"  Motor    : {p['engine']}")
    print(f"  Download : cerca de {p['download_gb']:g} GB, em {p['disk']['path']} ({p['disk']['kind']})")
    passos = itertools.count(1)
    print(f"\n{next(passos)}) INSTALAR O MOTOR")
    for c in p["install"]:
        print("  " + c)
    if p["plan_check"]:
        print(f"\n{next(passos)}) CONFERIR ANTES DE BAIXAR (não muda nada)")
        print("  " + shell_join(p["plan_check"]))
    print(f"\n{next(passos)}) SUBIR")
    for k, v in p["profiles"].items():
        print(f"  [{v['label']}] {v['desc']}{' (comece por este)' if k == p['default'] else ''}")
        print("  " + shell_join(v["cmd"]))
    py = "python" if hw["os"] == "windows" else "python3"
    print(f"\n{next(passos)}) TESTAR\n  {py} scripts/validate.py --base http://127.0.0.1:8080")


def main():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="Diagnóstico do PC e plano de IA local")
    ap.add_argument("--json", action="store_true", help="saída em JSON")
    ap.add_argument("--write-cockpit", action="store_true", help="grava cockpit/cockpit.config.json")
    a = ap.parse_args()
    hw = detect()
    p = plan(hw)
    if a.write_cockpit and p["fit"]:
        path = REPO / "cockpit" / "cockpit.config.json"
        path.write_text(json.dumps(cockpit_config(p), ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Gravado: {path}", file=sys.stderr)
    if a.json:
        print(json.dumps({"hardware": hw, "plan": p}, ensure_ascii=False, indent=2))
    else:
        print_text(hw, p)


if __name__ == "__main__":
    main()
