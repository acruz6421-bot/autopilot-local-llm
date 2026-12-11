# Autopilot Local LLM

**Português** · [English](README.en.md)

**Sua IA instala a melhor IA local para o seu computador.**

Cada PC é diferente, então um tutorial fixo quebra na metade deles. Aqui você cola um texto no seu agente de IA e ele
faz o resto: olha o seu computador, escolhe o modelo que roda bem, instala, testa e ajusta a velocidade.

Roda sem internet, sem mensalidade e sem mandar suas conversas para ninguém.

![Painel do kit rodando o Qwen4 35B em uma RTX 3060](cockpit/screenshot.png)

## Como usar

Abra o seu agente (Claude Code, Codex, Antigravity, Cursor, OpenCode, Hermes...) e cole:

```
Clone https://github.com/acruz6421-bot/autopilot-local-llm, leia o arquivo AGENT_SETUP.md e configure a melhor IA local
para o meu computador, seguindo o roteiro até o fim. Explique em linguagem simples e peça minha confirmação antes de
instalar ou baixar qualquer coisa.
```

Precisa ser um agente que mexe no computador. O ChatGPT comum, no navegador, não serve.

**Só quer ver o que o seu PC aguenta?** Com Python instalado, isto só olha e não instala nada:

```
git clone https://github.com/acruz6421-bot/autopilot-local-llm
cd autopilot-local-llm
python scripts/autopilot.py
```

## O que roda no meu PC?

| Seu computador | O que o kit recomenda | Download |
|---|---|---|
| NVIDIA RTX de 24 GB ou mais | Qwen4 35B, versão grande | 35 a 40 GB |
| NVIDIA RTX de 12 a 16 GB, com 24 GB de RAM | Qwen4 35B, versão compacta | 39 GB |
| NVIDIA RTX de 8 GB, com 32 GB de RAM | Qwen4 35B, versão menor (experimental) | 37 GB |
| Radeon RX 6800 ou mais nova | Igual à NVIDIA do mesmo tamanho, sem o ajuste fino pronto | 35 a 40 GB |
| Mac M1 ou mais novo, com 32 GB | Qwen4 35B | 25 a 40 GB |
| PC mais simples, com 8 GB de RAM | Gemma 4 E4B, um modelo pequeno | 5 GB |

O Qwen4 35B precisa de 60 GB livres em um **SSD**. Em HD comum fica lento demais.

## Como cabe um modelo de 35B em 12 GB?

O Qwen4 35B é dividido em especialistas: são 35 bilhões de parâmetros no total, mas só uns 3 bilhões trabalham a cada
palavra. O motor [Strata](https://github.com/Niko1221/Strata) deixa na placa de vídeo os especialistas mais usados,
guarda os outros na memória RAM e lê uma parte direto do SSD.

Em uma RTX 3060 de 12 GB:

| Perfil | Velocidade | Memória da placa | Para quê |
|---|---:|---:|---|
| **Eco** | 102 tok/s | 9,1 GB | Usar o PC ao mesmo tempo |
| **Turbo** | 109 tok/s | 11,0 GB | Velocidade máxima |
| **Long 512K** | 108 tok/s | 11,9 GB | Ler livros e projetos inteiros |

Números de bancada, com o PC livre. Com outros programas abertos fica por volta de 70 tok/s. Tudo que foi testado, inclusive
o que deu errado, está em [examples/rtx-3060-12gb](examples/rtx-3060-12gb/README.md).

## O que tem aqui

| | |
|---|---|
| [`AGENT_SETUP.md`](AGENT_SETUP.md) | O passo a passo que o seu agente segue |
| [`scripts/autopilot.py`](scripts/autopilot.py) | Olha o PC e monta o plano |
| [`scripts/validate.py`](scripts/validate.py) | Testa se a IA está rápida e certa |
| [`cockpit/`](cockpit) | O painel da foto, com chat |
| [`skills/inference-optimisation/`](skills/inference-optimisation/SKILL.md) | Método para deixar mais rápido, com prova |
| [`skills/afinador-harness/`](skills/afinador-harness/SKILL.md) | Método para garantir que não ficou mais burro |

## É seguro?

- O kit não instala nada sozinho: quem instala é o seu agente, e o roteiro manda pedir a sua confirmação antes.
- A IA e o painel só respondem no seu computador. Nada fica aberto para a internet.
- O código é curto, sem dependências e todo aberto. Pode pedir para o seu agente ler antes de rodar.

## Créditos

Este kit junta o trabalho de muita gente: [Strata](https://github.com/Niko1221/Strata), o motor;
[Qwen](https://huggingface.co/Qwen/Qwen4-35B-A3B), o modelo;
[ISTA DASLab](https://huggingface.co/ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF), a versão comprimida;
[Sybil Solutions](https://github.com/sybil-solutions/inference-optimisation-skill), o método de otimização; e o
[Harness²](https://github.com/google-research/harness2), que inspirou o afinador. Licenças em
[THIRD_PARTY.md](THIRD_PARTY.md).

Código próprio sob licença [MIT](LICENSE).
