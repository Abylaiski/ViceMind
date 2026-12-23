<p align="center">
  <img src="docs/assets/vicemind-banner.png" alt="ViceMind - Local AI Mod Engine for VISE (Voice Commander, Live NPCs & AI Director)" width="100%" />
</p>

<p align="center">
  <a href="https://github.com/letilav0/VISE"><img src="https://img.shields.io/badge/VISE-v0.9.8-FF5E3A?style=flat-square" alt="VISE v0.9.8" /></a>
  <img src="https://img.shields.io/badge/Engine-RAGE%209-00E5FF?style=flat-square" alt="RAGE 9" />
  <img src="https://img.shields.io/badge/Bridge-Rust%20ASI-DEA584?style=flat-square" alt="Rust ASI" />
  <img src="https://img.shields.io/badge/Scripts-Luau%20Hot--Reload-00A2FF?style=flat-square" alt="Luau" />
  <img src="https://img.shields.io/badge/Languages-RU%20%2B%20EN-2EA043?style=flat-square" alt="RU + EN" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue?style=flat-square" alt="MIT License" /></a>
</p>

# ViceMind - Local AI Mod Engine for VISE (RAGE 9)

**ViceMind** is a local-first AI agent and voice orchestration suite built for **[VISE v0.9.8](https://github.com/letilav0/VISE)** (`RAGE 9`) in **Rust**, **Luau**, and **Python**. Command a 4-man armed bodyguard squad (with radar blips, formation follow, and auto-vehicle boarding), receive real in-game phone SMS and incoming calls (`PhoneComms`) plus native HUD hint cards (`GameUI`), execute 62 verified voice actions (BuckMe bank/stash transfers, balance readout, AI autopilot, tactical airstrike, skydive launch, bullet-time, visual filters, EMP blast, street riot), run playable AI Director contracts with cash payouts, and talk to uncensored NPCs using local [Ollama](https://ollama.com) + [XTTS-v2](https://huggingface.co/coqui/XTTS-v2) zero-shot voice cloning.

> **Русский (кратко):** **ViceMind** - локальный RU+EN AI-модпак на базе [VISE v0.9.8](https://github.com/letilav0/VISE) (`RAGE 9`). Отряд телохранителей до 4 бойцов, реальные контакты, SMS и входящие звонки в телефоне персонажа (`PhoneComms`), нативные хинт-карточки (`GameUI`), 62 голосовые команды (BuckMe/тайник/баланс, автопилот, авиаудар, скайдайв, bullet-time, фильтры, ЭМ-импульс, бунт), контракты с наградами, рация VCPD и клонирование голосов ([XTTS-v2](https://huggingface.co/coqui/XTTS-v2)).

---

## Architecture

A zero-dependency Rust `.asi` plugin bridges VISE's deferred event bus to a local Python orchestrator over loopback HTTP (`127.0.0.1:9966`). The game thread never blocks on network I/O or inference.

```mermaid
flowchart LR
    Game["RAGE 9 Runtime"] <-->|"250ms Hot-Reload"| Luau["vicemind_world.luau\n(VISE v0.9.8)"]
    Luau <-->|"ai.state / ai.action\n(try_lock, zero stall)"| Rust["vicemind_bridge.asi\n(Rust HTTP :9966)"]
    Rust <-->|"JSON / HTTP"| Py["Python AI Engine\n(FastAPI :8787 + PTT)"]
    Py -->|"Pooled HTTP"| LLM["Local Ollama (:11434)\nFallback: Groq / OpenRouter"]
    Py -->|"Cached Latents"| TTS["XTTS-v2 Server (:11435)\nFallback: Edge-TTS + Radio DSP"]
```

## Core Modules

| Module | What it does | In-game hook |
|---|---|---|
| **Voice Commander** | 0ms deterministic parser + LLM router for 62 verified RAGE 9 actions (BuckMe bank/wallet/stash + balance readout, airstrike, skydive, bullet-time, visual filters, autopilot, EMP, hijack, riot, weapons/jerrycan) | `vicemind_world.luau` + `ALLOWED_ACTIONS` allowlist |
| **In-Game Phone & Native HUD** | Live AI contacts (`Carlos`, `Rico`, `VCPD`) delivering real in-game phone SMS, incoming calls, and native corner hint boxes on contract start/payout | `PhoneComms` + `GameUI.hint` (`VISE v0.9.8`) |
| **Bodyguard Squad & Live NPCs** | Up to 4 armed bodyguards with blue radar blips, auto-follow formation, auto passenger-seat boarding, combat/hold/summon orders, and per-NPC memory isolation | `PED::GET_CLOSEST_PED` + `TASK_FOLLOW` + `NpcDirector` |
| **VCPD Police Scanner** | Context-aware radio dispatches reacting to wanted level, speed, vehicle state, and cardinal heading with bandpass radio DSP (350-2800 Hz + squelch) | `ai.state` telemetry + `scipy.signal.butter` |
| **AI Director Contracts & Radio** | Spawns playable hostile ambushes with yellow GPS routes, red enemy blips, live kill counter, automatic cash payout (`+$20k-$100k`), and sarcastic Leonida News Radio | `WorldNav.BlipTracker` + `NpcDirector` + `VISE::_ADD_CASH` |
| **Zero-Shot Voice Cloning** | Captures 8s of clean in-game NPC dialogue via Windows WASAPI loopback and caches XTTS-v2 speaker latents on a local 12GB GPU | `gpu_tts_server/server.py` (`:11435`) |

## How It Compares

| Feature | **ViceMind** | [leonida-voices](https://github.com/ssyst3mfr/leonida-voices) | [ai-npcs](https://github.com/AvixWinner/ai-npcs) |
|---|---|---|---|
| Mod loader | **[VISE v0.9.8](https://github.com/letilav0/VISE)** (Rust ASI + Luau hot-reload) | [ViceHook](https://github.com/0x000NULL/vicehook) C++ | [VISE](https://github.com/letilav0/VISE) Luau |
| Russian + English | **Yes (RU + EN)** | EN / FR / TR | EN only |
| Local LLM ([Ollama](https://ollama.com)) | **Yes** (+ [Groq](https://console.groq.com) / [OpenRouter](https://openrouter.ai) fallback) | Yes | No (Gemini cloud) |
| Zero-shot NPC voice cloning | **Yes ([XTTS-v2](https://huggingface.co/coqui/XTTS-v2) + latent cache)** | No (Qwen3-TTS presets) | No (ElevenLabs cloud) |
| Voice Commander | **Yes (62 actions, 0ms parser + LLM)** | Yes (177 actions) | Basic |
| Squad AI + Contracts + Autopilot + Police DSP | **Yes** | No | No |

---

## Quick Start

### Prerequisites
- **[VISE `v0.9.8+`](https://github.com/letilav0/VISE)** installed in your VISE runtime folder.
- **Python 3.11+** and **Rust toolchain** (only needed if rebuilding `vicemind_bridge.asi` from source).
- **[Ollama](https://ollama.com)** (local or LAN GPU node) and/or a **[Groq](https://console.groq.com) API key** (for Whisper STT and cloud LLM fallback).

### 1. Build the Rust ASI Bridge & Install into VISE

```powershell
cd bridge
cargo build --release
Copy-Item target\release\vicemind_bridge.dll vicemind_bridge.asi -Force
cd ..
.\Install_To_VISE.ps1 -ViseDir "C:\path\to\VISE"
```

### 2. Configure Environment & Dependencies

```powershell
Copy-Item .env.example .env
# Edit .env with your OLLAMA_URL / GROQ_API_KEY / VICEMIND_TTS_URL
pip install -r requirements.txt
```

### 3. Run ViceMind (and Optional XTTS-v2 Server)

```powershell
# Optional: start local XTTS-v2 voice cloning server on port 11435
.\gpu_tts_server\start_xtts.bat

# Start ViceMind + Live Dashboard (http://127.0.0.1:8787)
.\Start_ViceMind.bat
```

Hold **`T`** (configurable via `VICEMIND_PTT_KEY` or the dashboard) while in-game to issue voice commands or talk to nearby NPCs.

<details>
<summary><b>Voice Command Cheat Sheet (62 verified RAGE 9 actions)</b></summary>

- **In-Game Phone & HUD:** check live Cash / BuckMe / Stash balance (`покажи баланс`), trigger incoming call from fixer (`позвони мне`), send in-game SMS (`пришли смс`)
- **Tactical Powers & Cinema:** 5-shell airstrike on waypoint/enemies (`авиаудар`), +180m skydive launch (`скайдайв`), bullet-time 0.28x + heal (`буллет тайм`), visual filters (`фильтр неон`, `фильтр нуар`, `фильтр ретро`, `убери фильтр`)

- **Wanted & Money (Wallet / BuckMe Bank / Stash):** clear wanted (`снять розыск`), set wanted 1-6 (`дай 3 звезды`), add/remove cash (`добавь 2 миллиона`, `добавь 5 миллионов на buckme`, `добавь миллион в тайник`, `убери 500 тысяч`)
- **Bodyguard Squad & AI Contracts:** recruit up to 4 armed bodyguards with blue radar blips (`пришли телохранителя`), summon squad (`охрана ко мне`), hold position (`охрана стой`), attack enemies (`охрана в атаку`), start playable contract with GPS + cash reward (`дай контракт`, `сделай засаду`), Leonida News Radio (`включи новости`), clear AI NPCs (`отпусти охрану`)
- **Autopilot & Vehicle:** drive to waypoint (`автопилот на метку`), free cruise (`автопилот`), stop autopilot (`стоп автопилот`), instant street hijack (`ближайшую машину`), EMP blast (`эм импульс`), repair, clean & flip, refuel 100%, fill nitro, speed boost, invincible vehicle, lights, lock, explode vehicle, shoot down police helicopter (`сбей вертолёт`)
- **Weapons, Player & World:** specific weapons (`дай канистру с бензином`, `дай гранату`, `дай молотов`, `дай автомат`, `дай снайперку`, `дай рпг`), refill all 33 ammo types, infinite/explosive/fire ammo, one-shot damage, heal + armor, clean blood/dirt, god mode, invisibility, super run, no gravity, open parachute, teleport to waypoint, street riot (`уличный бунт`), weather, time, freeze clock, slow-mo, tsunami, ghost town / chaos traffic

</details>

---

## Testing

Verify Python-to-Luau action contract parity, parser safety, LLM tier routing, and repository hygiene:

```powershell
python -m unittest discover -s tests -v
```

## Legal, DMCA & Third-Party Licenses

- **Zero copyrighted game assets:** This repository contains **only original Rust, Luau, and Python source code**. It does not include, host, or link to any copyrighted game binaries, decryption keys, models, or audio files.
- **Code License:** All code in this repository is licensed under the [MIT License](LICENSE).
- **Optional XTTS-v2 Server:** `gpu_tts_server/server.py` integrates with [Coqui XTTS-v2](https://huggingface.co/coqui/XTTS-v2) ([coqui-ai-TTS](https://github.com/idiap/coqui-ai-TTS)), whose model weights are governed by the **Coqui Public Model License (CPML, non-commercial)** unless licensed separately. The main engine works without XTTS-v2 via [Edge-TTS](https://github.com/rany2/edge-tts) or any custom HTTP TTS endpoint.
