# Autopilot Local LLM

[Português](README.md) · **English**

**Your AI agent installs the best local AI for your computer.**

Every PC is different, so a fixed tutorial breaks on half of them. Here you paste one prompt into your coding agent and
it does the rest: checks your hardware, picks a model that runs well on it, installs, tests and tunes the speed.

No cloud, no subscription, and your chats stay on your machine.

![The kit's dashboard running Qwen4 35B on an RTX 3060](cockpit/screenshot.png)

## How to use

Open your agent (Claude Code, Codex, Antigravity, Cursor, OpenCode, Hermes...) and paste:

```
Clone https://github.com/acruz6421-bot/autopilot-local-llm, read AGENT_SETUP.md and set up the best local AI for my
computer, following the guide to the end. The guide is in Portuguese: talk to me in English. Use plain language and ask
for my confirmation before installing or downloading anything.
```

It has to be an agent that can run commands on your computer. Regular ChatGPT in the browser won't work.

**Just want to see what your PC can handle?** With Python installed, this only looks and installs nothing:

```
git clone https://github.com/acruz6421-bot/autopilot-local-llm
cd autopilot-local-llm
python scripts/autopilot.py
```

> The agent guide, the script output and the dashboard are still in Portuguese. Agents read them fine.

## What runs on my PC?

| Your computer | What the kit recommends | Download |
|---|---|---|
| NVIDIA RTX, 24 GB or more | Qwen4 35B, large version | 35 to 40 GB |
| NVIDIA RTX, 12 to 16 GB, with 24 GB of RAM | Qwen4 35B, compact version | 39 GB |
| NVIDIA RTX, 8 GB, with 32 GB of RAM | Qwen4 35B, smaller version (experimental) | 37 GB |
| Radeon RX 6800 or newer | Same as an NVIDIA card of that size, without the ready-made tuning | 35 to 40 GB |
| Mac M1 or newer, with 32 GB | Qwen4 35B | 25 to 40 GB |
| Simpler PC, with 8 GB of RAM | Gemma 4 E4B, a small model | 5 GB |

Qwen4 35B needs 60 GB free on an **SSD**. On a hard drive it is too slow.

Only the RTX 3060 12 GB row has been measured by me. If you run it on something else, please open an issue with your
numbers.

## How does a 35B model fit in 12 GB?

Qwen4 35B is a mixture of experts: 35 billion parameters in total, but only about 3 billion work on each token. The
[Strata](https://github.com/Niko1221/Strata) engine keeps the most used experts on the GPU, the others in RAM, and reads
part of the model straight from the SSD.

On an RTX 3060 12 GB (Ryzen 5 5600X, 64 GB DDR4, NVMe, Windows 11):

| Profile | Writing speed | VRAM peak | For |
|---|---:|---:|---|
| **Eco** | 102 tok/s | 9.1 GB | Using the PC at the same time |
| **Turbo** | 109 tok/s | 11.0 GB | Top speed |
| **Long 512K** | 108 tok/s | 11.9 GB | Reading whole books and projects |

These are bench numbers on an idle PC. With a browser and other programs open, expect around 70 tok/s.

They were measured on a community-tuned variant of the same model with the same quantization (GSQ-RCO IQ3_XXS). The kit
installs the official one from ISTA DASLab: same size and architecture, so speed should be close, but I haven't measured it.

### What I tried, including what didn't work

| Change | Result | Kept? |
|---|---|---|
| Baseline | 108 tok/s, 17.7 GB of RAM | |
| `spec 3` + `spec-min-p 0.5` + `mtp-q4 proj` + `kv-grow` + 512 MB conversation cache | 109 tok/s | ✅ |
| Dropping `kv-resident` | 2.1 GB less RAM | ✅ Turbo |
| `vram-reserve-mib 3072` + `vram-elastic` | 1.8 GB less VRAM, 102 tok/s | ✅ Eco |
| `vram-elastic` without `kv-resident` | loses 1,093 experts from the GPU | ❌ |
| `ram-experts-gb 4` | 5.2 GB less RAM, 90 tok/s | ⚪ if you are short on RAM |
| `spec 4` | 105 tok/s | ❌ |
| `kv k8v4` | reading 16% slower | ❌ |
| `mmap-experts` | 91 tok/s, code 33% slower | ❌ |
| `ssd-experts` | 56 tok/s, reading 70% slower | ❌ |

The most useful finding: by default the engine reserved **8.7 GB of RAM** to keep past conversations. Cutting that to
512 MB did not change the speed.

**Did it get dumber?** Not in a way I could measure. Eco scored **103 out of 105** on 35 tasks repeated 3 times (tool
calls, JSON, risky requests, math). The baseline scored 105. Both misses were answers cut off by the length limit.

## What's in here

| | |
|---|---|
| [`AGENT_SETUP.md`](AGENT_SETUP.md) | The step-by-step guide your agent follows |
| [`scripts/autopilot.py`](scripts/autopilot.py) | Checks the PC and writes the plan |
| [`scripts/validate.py`](scripts/validate.py) | Tests whether the model is fast and correct |
| [`cockpit/`](cockpit) | The dashboard in the picture, with chat |
| [`skills/inference-optimisation/`](skills/inference-optimisation/SKILL.md) | Method for making it faster, with proof |
| [`skills/afinador-harness/`](skills/afinador-harness/SKILL.md) | Method for making sure it didn't get dumber |

## Is it safe?

- The kit installs nothing by itself: your agent does, and the guide tells it to ask for your confirmation first.
- The model and the dashboard only listen on your computer. Nothing is exposed to the internet.
- The code is short, has no dependencies and is fully open. You can ask your agent to read it before running.

## Credits

This kit builds on other people's work: [Strata](https://github.com/Niko1221/Strata), the engine;
[Qwen](https://huggingface.co/Qwen/Qwen4-35B-A3B), the model;
[ISTA DASLab](https://huggingface.co/ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF), the compressed version;
[Sybil Solutions](https://github.com/sybil-solutions/inference-optimisation-skill), the optimisation method; and
[Harness²](https://github.com/google-research/harness2), which inspired the quality check. Licenses in
[THIRD_PARTY.md](THIRD_PARTY.md).

Own code under the [MIT](LICENSE) license.
