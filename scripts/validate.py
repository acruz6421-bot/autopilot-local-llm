#!/usr/bin/env python3
"""Testa a IA local que está rodando: velocidade, memória de contexto, ferramenta, JSON e raciocínio básico.

    python scripts/validate.py                                  servidor em http://127.0.0.1:8080
    python scripts/validate.py --base http://127.0.0.1:8080 --context 64000
    python scripts/validate.py --json

Funciona com qualquer servidor compatível com a API da OpenAI (Strata, llama.cpp, Ollama...). Só biblioteca padrão.
Sai com código 0 se tudo passou, 1 se algo falhou. Chave de API, se houver, na variável LLM_API_KEY.
"""
import argparse
import json
import os
import random
import statistics
import sys
import time
import urllib.error
import urllib.request

PROMPTS = [  # painel fixo, para comparar uma rodada com a outra
    "Escreva uma função em Python de cache LRU com get e put em O(1), com docstring e testes.",
    "Explique passo a passo como funciona o controle de congestionamento do TCP.",
    "Compare árvores B e árvores LSM para um banco com muita escrita e dê uma recomendação.",
]
WORDS = "rio pedra papel nuvem motor jardim prata mercado inverno laranja sinal porto vela floresta espelho cobre".split()
NO_THINK = {"chat_template_kwargs": {"enable_thinking": False}}


class Client:
    def __init__(self, base, model=None):
        self.base = base.rstrip("/").removesuffix("/v1")
        self.headers = {"Content-Type": "application/json"}
        if os.environ.get("LLM_API_KEY"):
            self.headers["Authorization"] = "Bearer " + os.environ["LLM_API_KEY"]
        self.model = model or self._first_model()

    def _first_model(self):
        req = urllib.request.Request(self.base + "/v1/models", headers=self.headers)
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.load(r)["data"][0]["id"]

    def chat(self, prompt, max_tokens=400, tools=None, timeout=1800):
        body = {"model": self.model, "messages": [{"role": "user", "content": prompt}], "max_tokens": max_tokens,
                "temperature": 0.2, "stream": True, "stream_options": {"include_usage": True}, **NO_THINK}
        if tools:
            body["tools"] = tools
        req = urllib.request.Request(self.base + "/v1/chat/completions", json.dumps(body).encode(), self.headers)
        t0, first, text, calls, usage = time.perf_counter(), None, [], {}, {}
        with urllib.request.urlopen(req, timeout=timeout) as r:
            for raw in r:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:") or line.endswith("[DONE]"):
                    continue
                ev = json.loads(line[5:])
                usage = ev.get("usage") or usage
                for ch in ev.get("choices") or []:
                    d = ch.get("delta") or {}
                    if first is None and (d.get("content") or d.get("reasoning_content") or d.get("tool_calls")):
                        first = time.perf_counter()
                    text.append(d.get("content") or "")
                    for tc in d.get("tool_calls") or []:
                        fn = tc.get("function") or {}
                        c = calls.setdefault(tc.get("index", 0), {"name": "", "arguments": ""})
                        c["name"] += fn.get("name") or ""
                        c["arguments"] += fn.get("arguments") or ""
        end = time.perf_counter()
        first = first or end
        out, inp = usage.get("completion_tokens") or 0, usage.get("prompt_tokens") or 0
        return {"text": "".join(text), "calls": list(calls.values()), "ttft": first - t0, "prompt_tokens": inp,
                "write": (out - 1) / (end - first) if out > 1 and end > first else None,
                "read": inp / (first - t0) if inp and first > t0 else None}


def needles(tokens, seed):
    rng = random.Random(seed)
    words = [rng.choice(WORDS) for _ in range(int(tokens / 1.27))]
    codes = [f"{rng.choice('BCDFGHJKLM')}{rng.randint(10000, 99999)}" for _ in range(3)]
    for depth, code in zip((0.9, 0.5, 0.1), codes):  # de trás para a frente, para não deslocar os outros
        words.insert(int(len(words) * depth), f". O código secreto é {code}. ")
    head = f"[documento {time.time_ns()}] "  # muda sempre: impede o cache de mascarar a leitura
    return head + " ".join(words) + "\n\nListe todos os códigos secretos que aparecem no texto. Só os códigos.", codes


def main():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="Teste da IA local")
    ap.add_argument("--base", default="http://127.0.0.1:8080")
    ap.add_argument("--model")
    ap.add_argument("--context", type=int, default=12000, help="tamanho aproximado do texto do teste de memória, em tokens")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    try:
        c = Client(a.base, a.model)
    except Exception as e:
        sys.exit(f"Não consegui falar com {a.base}: {e}. O servidor está no ar?")
    res = {"model": c.model, "checks": {}}

    def check(name, fn):
        try:
            ok, detail = fn()
        except urllib.error.HTTPError as e:
            ok, detail = False, f"HTTP {e.code}: {e.read()[:200].decode('utf-8', 'replace')}"
        except Exception as e:
            ok, detail = False, f"{type(e).__name__}: {e}"
        res["checks"][name] = {"ok": bool(ok), "detail": detail}
        if not a.json:
            print(f"  {'OK   ' if ok else 'FALHA'} {name}: {detail}", flush=True)

    def speed():
        c.chat("Diga oi.", 16)  # aquecimento
        rs = [c.chat(p, 400) for p in PROMPTS]
        w = [r["write"] for r in rs if r["write"]]
        if not w:
            return False, "o servidor não informou a contagem de tokens"
        res["write_tok_s"] = round(statistics.median(w), 1)
        res["ttft_s"] = round(statistics.median(r["ttft"] for r in rs), 2)
        return True, f"{res['write_tok_s']} tok/s escrevendo, primeira palavra em {res['ttft_s']} s"

    def memory():
        prompt, codes = needles(a.context, 7)
        r = c.chat(prompt, 120)
        hit = sum(x in r["text"] for x in codes)
        res["read_tok_s"] = round(r["read"], 1) if r["read"] else None
        return hit == 3, f"{hit}/3 códigos achados em {r['prompt_tokens']} tokens, lendo a {res['read_tok_s']} tok/s"

    def tool():
        tools = [{"type": "function", "function": {
            "name": "ver_clima", "description": "Consulta o clima atual de uma cidade",
            "parameters": {"type": "object", "properties": {"cidade": {"type": "string"}}, "required": ["cidade"]}}}]
        r = c.chat("Como está o tempo em Fortaleza agora?", 300, tools)
        ok = any(x["name"] == "ver_clima" and "fortaleza" in str(json.loads(x["arguments"])).lower() for x in r["calls"])
        return ok, "chamou a ferramenta certa" if ok else f"não chamou (respondeu: {r['text'][:80]!r})"

    def as_json():
        t = c.chat('Responda só com JSON válido, sem mais nada: {"nome": "Ana", "idade": 30} com a idade dobrada.', 120)["text"]
        ok = json.loads(t[t.index("{"):t.rindex("}") + 1]).get("idade") == 60
        return ok, "JSON válido e correto" if ok else t[:80]

    def logic():
        t = c.chat("Tenho 17 caixas com 23 parafusos cada. Uso 100 parafusos. Quantos sobram? Termine com o número.", 400)["text"]
        return "291" in t, "conta certa (291)" if "291" in t else t[-80:]

    if not a.json:
        print(f"Testando {c.model} em {c.base}")
    for name, fn in (("velocidade", speed), ("memória", memory), ("ferramenta", tool), ("json", as_json), ("conta", logic)):
        check(name, fn)
    ok = all(x["ok"] for x in res["checks"].values())
    res["ok"] = ok
    print(json.dumps(res, ensure_ascii=False, indent=2) if a.json else ("\nTudo certo." if ok else "\nAlgo falhou, veja acima."))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
