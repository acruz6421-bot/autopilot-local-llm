# Caso real: Qwen4 35B em uma RTX 3060 de 12 GB

**PC:** RTX 3060 12 GB, Ryzen 5 5600X, 64 GB de RAM DDR4, SSD NVMe, Windows 11.
**Motor:** Strata (engine 0.1.77). **Modelo:** Qwen4-35B-A3B, GSQ-RCO IQ3_XXS. **Data:** 9 e 10/12/2026.

> As medições usaram uma variante ajustada pela comunidade do mesmo modelo e da mesma quantização. O kit instala a oficial
> da ISTA DASLab. Tamanho e arquitetura são iguais, então a velocidade deve ser parecida, mas isso não foi medido.

## Os três perfis

| | Eco | Turbo | Long 512K |
|---|---:|---:|---:|
| Escrita (mediana) | 102 tok/s | 109 tok/s | 108 a 124 tok/s |
| Leitura | 2.019 tok/s | 2.046 tok/s | 729 tok/s |
| VRAM no pico | 9,1 GB | 11,0 GB | 11,9 GB |
| RAM no pico | 17,0 GB | 15,6 GB | não medida |
| Contexto | 128K | 128K | 512K |

A leitura do Eco e do Turbo é com 16 mil tokens; a do Long, com 323 mil. Nesse texto de 323 mil tokens ele achou os 3 códigos
escondidos de 3.

**Em uso normal é mais devagar.** São números de bancada, com o PC livre. Com navegador, editor e outros programas
abertos, o perfil Eco cede VRAM para eles e faz por volta de **70 tok/s**.

## O que foi testado

| Mudança | Resultado | Ficou? |
|---|---|---|
| Base | 108 tok/s, 17,7 GB de RAM | |
| `spec 3` + `spec-min-p 0.5` + `mtp-q4 proj` + `kv-grow` + cache de conversa em 512 MB | 109 tok/s | ✅ |
| Tirar `kv-resident` | 2,1 GB a menos de RAM | ✅ no Turbo |
| `vram-reserve-mib 3072` + `vram-elastic` | 1,8 GB a menos de VRAM, 102 tok/s | ✅ no Eco |
| `vram-elastic` sem `kv-resident` | perde 1.093 experts na placa | ❌ |
| `ram-experts-gb 4` | 5,2 GB a menos de RAM, 90 tok/s | ⚪ para quem tem pouca RAM |
| `spec 4` | 105 tok/s | ❌ |
| `kv k8v4` | leitura 16% mais lenta | ❌ |
| `mmap-experts` | 91 tok/s, código 33% mais lento | ❌ |
| `ssd-experts` | 56 tok/s, leitura 70% mais lenta | ❌ |

O achado mais útil: por padrão o motor reservava **8,7 GB de RAM** para guardar conversas. Baixar para 512 MB não
mudou a velocidade.

## Ficou mais burro?

Não. O perfil Eco acertou **103 de 105** numa banca de 35 tarefas repetidas 3 vezes (ferramentas, JSON, pedidos
perigosos, contas). A base acertou 105. Os dois erros foram resposta cortada por limite de tamanho.

## Os comandos

`python scripts/autopilot.py` gera os três perfis, prontos. Os parâmetros foram medidos numa configuração manual do
Strata; a versão via `strata launch` usa os mesmos valores, mas **ainda não foi remedida do zero**. No Long 512K o Strata
pode avisar que passa do contexto de treino: rode `python scripts/validate.py --context 200000` antes de confiar.
