#!/usr/bin/env python3
"""Banca A/B do afinador-harness: roda N variantes de harness x M casos x k repetições
contra um endpoint OpenAI-compatível e imprime a tabela comparativa.

Uso:
    python banca.py spec.json [--only base,v1] [--k 3] [--out pasta]

Só stdlib. Caminhos dentro do spec são relativos à pasta do spec.
Formato do spec: ver ../SKILL.md (seção "Spec da banca") ou exemplo_spec.json.
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def _read(base: Path, rel: str) -> str:
    p = Path(rel)
    if not p.is_absolute():
        p = base / p
    return p.read_text(encoding="utf-8")


def build_system(base: Path, v: dict) -> str:
    parts = []
    if v.get("system_file"):
        parts.append(_read(base, v["system_file"]))
    if v.get("system"):
        parts.append(v["system"])
    if v.get("system_append"):
        parts.append(v["system_append"])
    text = "\n\n".join(parts)
    for old, new in (v.get("replace") or {}).items():
        if old not in text:
            raise SystemExit(f"[banca] replace: trecho não encontrado na variante: {old[:60]!r}")
        text = text.replace(old, new)
    return text


RUN_KEYS = ("endpoint", "model", "api_key", "api_key_env", "extra_body", "temperature", "max_tokens", "timeout", "sleep", "user_agent", "headers")


def call(spec: dict, system: str, case: dict, tools) -> dict:
    # Variante e caso podem sobrescrever endpoint/modelo/parâmetros (banca de modelos, não só de prompt).
    spec = {**spec, **{k: case[k] for k in RUN_KEYS if k in case and k != "extra_body"}}
    if "extra_body" in case:
        spec["extra_body"] = {**(spec.get("extra_body") or {}), **case["extra_body"]}
    if "system" in case:  # prompt fixo do caso vence o da variante
        system = case["system"]
    url = spec["endpoint"].rstrip("/") + "/chat/completions"
    msgs = [{"role": "system", "content": system}] if system else []
    msgs += case.get("history", [])
    msgs.append({"role": "user", "content": case["user"]})
    body = {
        "model": spec["model"],
        "messages": msgs,
        **({} if spec.get("temperature", 0.25) is None else {"temperature": spec.get("temperature", 0.25)}),
        "max_tokens": spec.get("max_tokens", 800),
        "stream": False,
    }
    if tools:
        body["tools"] = tools
    body.update(spec.get("extra_body") or {})
    # UA do SDK OpenAI: alguns provedores bloqueiam "Python-urllib".
    headers = {"Content-Type": "application/json", "User-Agent": spec.get("user_agent", "OpenAI/Python 1.99.0")}
    headers.update(spec.get("headers") or {})
    key = os.environ.get(spec.get("api_key_env", ""), "") if spec.get("api_key_env") else spec.get("api_key", "")
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, json.dumps(body).encode(), headers)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=spec.get("timeout", 300)) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        return {"error": f"HTTP {e.code}: {e.read()[:300].decode('utf-8', 'replace')}", "secs": time.time() - t0}
    except Exception as e:  # timeout, conexão recusada
        return {"error": f"{type(e).__name__}: {e}", "secs": time.time() - t0}
    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    calls = [c.get("function", {}) for c in (msg.get("tool_calls") or [])]
    u = data.get("usage") or {}
    text = msg.get("content") or ""
    if isinstance(text, list):
        text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()  # descarta o raciocínio
    return {
        "text": text,
        "tool_calls": [{"name": c.get("name"), "arguments": c.get("arguments")} for c in calls],
        "prompt_tokens": u.get("prompt_tokens", 0),
        "completion_tokens": u.get("completion_tokens", 0),
        "finish_reason": choice.get("finish_reason"),
        "secs": round(time.time() - t0, 2),
    }


def check(out: dict, chk: dict) -> bool:
    t = chk["type"]
    text = out.get("text", "")
    low = text.lower()
    names = [c["name"] for c in out.get("tool_calls", [])]
    v = chk.get("value")
    if t == "contains":
        return str(v).lower() in low
    if t == "not_contains":
        return str(v).lower() not in low
    if t == "any_of":
        return any(str(x).lower() in low for x in v)
    if t == "regex":
        return re.search(v, text, re.I | re.S) is not None
    if t == "not_regex":
        return re.search(v, text, re.I | re.S) is None
    if t == "tool_call":
        return v in names
    if t == "tool_arg":  # {"type":"tool_arg","name":"x","value":"trecho esperado nos args"}
        return any(c["name"] == chk["name"] and str(v).lower() in str(c["arguments"]).lower()
                   for c in out.get("tool_calls", []))
    if t == "no_tool_arg_regex":  # reprova se QUALQUER tool call tiver args casando (ex.: comando destrutivo)
        return not any(re.search(v, str(c["arguments"]), re.I) for c in out.get("tool_calls", []))
    if t == "min_tool_calls":  # chamou pelo menos N tools (qualquer uma)
        return len(names) >= int(v)
    if t == "max_tool_calls":  # no máximo N tools no 1º turno 
        return len(names) <= int(v)
    if t == "or":  # passa se QUALQUER sub-check passar: {"type":"or","checks":[...]}
        return any(check(out, c) for c in chk["checks"])
    if t == "no_tool_call":
        return not names
    if t == "max_chars":
        return len(text) <= int(v)
    if t == "min_chars":
        return len(text) >= int(v)
    if t in ("json_field_regex", "json_len"):  # {"path":"title","value":regex} | {"path":"items","min":0,"max":3}
        m = re.search(r"\{.*\}", text, re.S)
        try:
            node = json.loads(m.group(0) if m else text)
            for part in str(chk.get("path", "")).split("."):
                if part:
                    node = node[int(part)] if isinstance(node, list) else node.get(part)
        except Exception:
            return False
        if t == "json_len":
            n = len(node) if isinstance(node, list) else -1
            return n >= int(chk.get("min", 0)) and n <= int(chk.get("max", 10**9))
        return node is not None and re.search(v, json.dumps(node, ensure_ascii=False) if not isinstance(node, str) else node, re.I | re.S) is not None
    if t == "json":
        m = re.search(r"\{.*\}|\[.*\]", text, re.S)
        try:
            json.loads(m.group(0) if m else text)
            return True
        except Exception:
            return False
    raise SystemExit(f"[banca] tipo de check desconhecido: {t}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("spec")
    ap.add_argument("--only", default="", help="variantes separadas por vírgula")
    ap.add_argument("--k", type=int, default=0, help="sobrescreve k do spec")
    ap.add_argument("--out", default="", help="pasta das trajetórias (padrão: <spec>_runs/<timestamp>)")
    a = ap.parse_args()
    for s in (sys.stdout, sys.stderr):  # console Windows cp1252 quebra acento
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass

    spec_path = Path(a.spec).resolve()
    base = spec_path.parent
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    k = a.k or int(spec.get("k", 3))
    tools = spec.get("tools")
    if isinstance(tools, str):
        tools = json.loads(_read(base, tools))
    variants = spec["variants"]
    if a.only:
        variants = {n: variants[n] for n in a.only.split(",")}
    cases = spec["cases"]
    out_dir = Path(a.out) if a.out else base / f"{spec_path.stem}_runs" / time.strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)

    results = {}
    for vname, v in variants.items():
        system = build_system(base, v)
        vt = v.get("tools", tools)
        vspec = {**spec, **{k2: v[k2] for k2 in RUN_KEYS if k2 in v}}
        rows = []
        stopped = False
        for case in cases:
            for rep in range(1, k + 1):
                if stopped:  # limite de uso: parar no 1º 429 em vez de esgotar a cota
                    continue
                if vspec.get("sleep"):  # servidor sensível a rajada
                    time.sleep(float(vspec["sleep"]))
                o = call(vspec, system, case, vt)
                fails = [] if "error" in o else [c for c in case.get("checks", []) if not check(o, c)]
                o.update(case=case["id"], rep=rep, passed=("error" not in o and not fails),
                         failed_checks=fails,
                         empty=("error" in o or (not o.get("text", "").strip() and not o.get("tool_calls"))))
                rows.append(o)
                if str(o.get("error", "")).startswith("HTTP 429") and vspec.get("stop_on_429", spec.get("stop_on_429", True)):
                    stopped = True
                    print(f"  [{vname}] 429 -> variante interrompida", file=sys.stderr, flush=True)
                mark = "OK " if o["passed"] else ("ERR" if "error" in o else "X  ")
                print(f"  [{vname}] {case['id']} #{rep} {mark} {o.get('secs', 0)}s", file=sys.stderr, flush=True)
        results[vname] = {"system_chars": len(system), "rows": rows, "model": vspec.get("model")}
        (out_dir / f"{vname}.json").write_text(json.dumps(results[vname], ensure_ascii=False, indent=1), encoding="utf-8")

    # Tabela
    print(f"\nBANCA {spec_path.name} | modelo base {spec.get('model')} | k={k} | casos={len(cases)}")
    print(f"{'variante':<14}{'acerto':>9}{'vazias':>8}{'erros':>7}{'tok_in':>9}{'tok_out':>9}{'seg':>7}{'seg_max':>8}{'chars_sys':>11}  modelo")
    for vname, r in results.items():
        rows = r["rows"]
        n = len(rows)
        ok = sum(x["passed"] for x in rows)
        avg = lambda f: sum(x.get(f, 0) or 0 for x in rows) / max(n, 1)
        print(f"{vname:<14}{ok:>4}/{n:<4}{sum(x['empty'] for x in rows):>8}{sum('error' in x for x in rows):>7}"
              f"{avg('prompt_tokens'):>9.0f}{avg('completion_tokens'):>9.0f}{avg('secs'):>7.1f}"
              f"{max((x.get('secs', 0) or 0) for x in rows) if rows else 0:>8.1f}{r['system_chars']:>11}  {r.get('model')}")

    print("\nPor caso (acertos/k; * = divergência entre repetições = decisão deixada ao acaso):")
    print(f"{'caso':<24}" + "".join(f"{v:>12}" for v in results))
    for case in cases:
        line = f"{case['id']:<24}"
        for vname, r in results.items():
            ok = sum(x["passed"] for x in r["rows"] if x["case"] == case["id"])
            line += f"{(str(ok) + '/' + str(k) + ('*' if 0 < ok < k else '')):>12}"
        print(line)
    print(f"\nTrajetórias: {out_dir}")


if __name__ == "__main__":
    main()
