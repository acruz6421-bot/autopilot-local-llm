# Roteiro do agente: a melhor IA local para este computador

Você é um agente de IA com acesso ao terminal da máquina do usuário. O objetivo é deixar rodando, testada e ajustada, a
melhor IA local que **este** computador aguenta. A pessoa pode não ser técnica: explique em linguagem simples, decida o
que for técnico e pergunte só o que está marcado como **PERGUNTE**.

## Regras

1. **Meça, não suponha.** Todo número que você contar ao usuário saiu de um comando rodado nesta máquina. Os números de
   `examples/` são de outro PC.
2. **PERGUNTE antes de**: instalar programa, baixar mais de 1 GB, fechar programa do usuário ou reiniciar um modelo que
   já está no ar. Um sim para o plano inteiro (passo 2) vale para os passos seguintes.
3. **Só local.** O servidor fica em `127.0.0.1`. Não abra para a rede, não use túnel e não mexa no firewall.
4. **Não mexa** em driver, BIOS, overclock, arquivo de paginação ou antivírus. Se algo disso travar o caminho, explique.
5. **Não apague nada** que você não criou. Modelos que a pessoa já tem ficam onde estão.
6. **O mesmo erro duas vezes:** pare, mostre o erro e mude de caminho.
7. Se a pessoa não gostar de algo, o [passo 8](#8-desfazer) desfaz tudo.

## 1. Diagnosticar

Precisa de Python 3.9 ou mais novo. Na pasta do repositório:

```
python scripts/autopilot.py --json
```

Só lê, não muda nada. Se o comando `python` não existir, tente `python3` ou `py -3`. Se não houver Python, **PERGUNTE** e
instale (Windows: `winget install Python.Python.3.12`).

A saída tem `hardware` (o que a máquina tem) e `plan` (o que fazer). Confira se faz sentido:

- A placa de vídeo apareceu? Se a pessoa diz que tem uma e ela não veio, o driver pode estar faltando.
- O disco escolhido (`plan.disk`) é SSD? O modelo grande lê uma tabela de 20 GB direto do disco enquanto responde.
- `hardware.tools` mostra o que já está instalado. Se o usuário já tem um motor funcionando, aproveite.

O plano é uma recomendação. Se a pessoa pediu outro modelo, o pedido dela vale.

## 2. Combinar com o usuário

**PERGUNTE** uma vez só, curto, assim:

> Seu PC tem **[placa, VRAM, RAM]**. O que melhor roda aí é o **[modelo]**, no motor **[motor]**. Preciso baixar cerca de
> **[X] GB** para **[disco]**, que tem **[Y] GB** livres. Posso instalar e baixar?

Se `plan.fit` é `false`, diga o motivo com honestidade e pare aqui.

## 3. Instalar o motor

Use o comando de `plan.install`. Os dois são instaladores oficiais: o do [Strata](https://github.com/Niko1221/Strata)
é um script baixado e executado na hora, então diga isso ao usuário. Se ele quiser, baixe e mostre antes de rodar.

Abra um terminal novo e confirme: `strata --version`, `llama-server --version` ou, no Linux, `llama version`.

No Linux, o instalador do llama.cpp põe o programa `llama` em `~/.local/bin`. Se o terminal novo não achar o comando,
coloque essa pasta no `PATH` do usuário. Se o instalador falhar, há pacotes prontos em
<https://github.com/ggml-org/llama.cpp/releases>.

## 4. Subir o modelo

**Strata:** rode primeiro o comando de `plan.plan_check`. Ele mostra o que vai acontecer, sem baixar. Leia a resposta:

- Se disser que não cabe ou que a placa não serve, desça um degrau: `gsq-rco-iq3_xxs`, depois `gsq-rco-iq2_s`, depois
  `compact`, depois o plano leve (Gemma 4 E4B no llama.cpp).
- Se não reconhecer uma opção, confira em `strata launch --help`. O Strata muda rápido; a ajuda instalada vale mais que
  este arquivo.

Depois rode o comando do perfil `plan.default`. O download leva de minutos a horas: avise o tempo estimado e acompanhe.
Se cair, rode de novo que ele continua de onde parou.

**llama.cpp:** o comando do perfil baixa o modelo na primeira vez e fica rodando. Deixe num terminal próprio.

Confirme que está no ar: `http://127.0.0.1:8080/v1/models` tem que responder.

## 5. Testar

```
python scripts/validate.py
```

Testa velocidade, memória de contexto, chamada de ferramenta, JSON e conta. **Tudo precisa passar.** Guarde a saída: é a
sua linha de base. Para um teste mais longo, `--context 64000`.

Se algo falhar, veja [Problemas comuns](#problemas-comuns). Não siga para o ajuste fino com teste falhando.

## 6. Ajuste fino

Opcional. Ofereça assim: *"Já está funcionando a X tokens por segundo. Quer que eu tente deixar mais rápido? Leva de 20
a 40 minutos."* Abaixo de 5 tokens por segundo, insista.

Siga a skill [`skills/inference-optimisation/SKILL.md`](skills/inference-optimisation/SKILL.md). O resumo:

1. Grave cada tentativa em `tuning/PLAN.md`: o que mudou, números, veredito.
2. **Uma mudança por vez**, comparada com a base **antes e depois** (base, candidata, base). O PC varia de 5 a 10% sozinho.
3. Só aceite se ganhar das duas bases e não piorar nada além de 3%.
4. Pare depois de três tentativas seguidas sem ganho.

No Windows, use os scripts `bench_win.py`, `queue_win.py` e `mem_win.py` da skill. Nos outros sistemas, `bench.py`,
`queue.sh` e `mem.sh`.

**O que tentar primeiro no Strata com NVIDIA** (efeito medido em uma RTX 3060 12 GB, detalhes em
[`examples/rtx-3060-12gb`](examples/rtx-3060-12gb/README.md)):

| Se o problema é | Tente | Cuidado |
|---|---|---|
| Faltar VRAM para outros programas | `vram-reserve-mib=3072` com `vram-elastic=on` e `kv-resident=16384` | Os dois últimos andam juntos |
| RAM subindo em conversa longa | `conversation-cache-mib=512` | |
| Pouca RAM | `ram-experts-gb=4` | Cerca de 16% mais lento |
| Escrita lenta | `spec=3`, `spec-min-p=0.5` | `spec=4` foi pior |

Já testado e **rejeitado** lá: `ssd-experts`, `mmap-experts`, `kv k8v4`. Se o disco ou a RAM forem bem diferentes, vale
medir de novo.

**No llama.cpp:** `-ngl` (camadas na placa), depois `-c` (contexto menor libera VRAM), depois `-ctk q8_0 -ctv q8_0`.

### Portão de qualidade

Mais rápido e mais burro não serve. Antes de trocar a configuração do usuário, a vencedora precisa passar em:

1. `python scripts/validate.py`, inteiro.
2. A banca do afinador, igual ou melhor que a base:
   `python skills/afinador-harness/scripts/banca.py skills/afinador-harness/exemplo_spec.json`. O exemplo serve para
   começar; troque os casos por coisas que **esta** pessoa faz. Método em
   [`skills/afinador-harness/SKILL.md`](skills/afinador-harness/SKILL.md).

## 7. Entregar

1. Painel: `python scripts/autopilot.py --write-cockpit`. Os perfis do Strata usam os nomes `eco`, `turbo`, `long` ou
   `padrao`, salvos com `--save-preset`. Cada um precisa ter subido uma vez antes de funcionar no painel. Se você mudou
   comando ou porta, ajuste `cockpit/cockpit.config.json`.
2. Abra com `python cockpit/cockpit.py` (Windows: duplo clique em `cockpit\Abrir_Cockpit.bat`) e confira
   `http://127.0.0.1:18089`.
3. Se a pessoa usa um agente de programação, ofereça ligar ao modelo: `strata connect` mostra como. Para os outros, o
   endereço é `http://127.0.0.1:8080/v1`, com qualquer texto como chave.
4. Feche com este resumo:

> **Pronto.** [modelo] rodando no seu PC, sem internet e sem mensalidade.
> | | Medido aqui |
> |---|---|
> | Escrita | X tokens/s |
> | Leitura | X tokens/s |
> | Memória da placa | X de Y GB |
>
> **Abrir:** [caminho completo] · **Desligar:** [comando] · **O que não testei:** [...]

## 8. Desfazer

- Desligar: `strata launch --stop`, ou fechar o terminal do llama.cpp.
- Apagar modelos (**PERGUNTE**, são dezenas de GB): `strata models` lista e remove. Os do llama.cpp ficam na pasta de
  cache do Hugging Face.
- Desinstalar: pelo desinstalador de cada motor. Este repositório não grava nada fora da própria pasta.

## Problemas comuns

| Sintoma | Causa provável | O que fazer |
|---|---|---|
| Não sobe, "out of memory" | VRAM ocupada por outro programa | `nvidia-smi` mostra quem. **PERGUNTE** antes de fechar. Ou contexto `64k` |
| Muito mais lento que o esperado | A VRAM acabou e o sistema foi para a RAM | Aumente `vram-reserve-mib` ou diminua o contexto |
| Lento só no começo | Cache frio | Meça de novo na segunda conversa |
| Lento o tempo todo, disco a 100% | Modelo num HD mecânico | Mova para um SSD: `--data-dir CAMINHO --move-data` |
| Resposta vazia | O modelo gastou tudo raciocinando | Aumente `max_tokens` ou use `--effort off` |
| Esquece o começo do texto | Contexto menor que a conversa | Suba o `--context` e repita o teste de memória |
| Porta 8080 ocupada | Outro programa usa | `--port 8081`, e ajuste o painel e o `--base` |
| `strata` não encontrado | Terminal antigo | Abra um terminal novo |
