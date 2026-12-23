"""FastAPI Server + Global Push-to-Talk (F8) + ViceMind Live Dashboard."""
from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from pynput import keyboard

from config import EngineConfig
from game_bridge import GameBridge
from llm_router import LLMRouter
from modules import ViceMindEngine
from voice_io import VoiceEngine

cfg = EngineConfig.load()
llm = LLMRouter(cfg)
voice = VoiceEngine(cfg)
bridge = GameBridge(cfg.bridge_url)
engine = ViceMindEngine(cfg, llm, voice, bridge)

_main_loop: asyncio.AbstractEventLoop | None = None
_ptt_down = False
_ptt_started_ts = 0.0
_ptt_key_name = cfg.ptt_key if cfg.ptt_key in ("t", "f3", "b", "f8") else "t"

PTT_KEYS = {
    "t": (0x54, None),
    "f3": (None, keyboard.Key.f3),
    "b": (0x42, None),
    "f8": (None, keyboard.Key.f8),
}


def _matches_ptt(key) -> bool:
    vk, special = PTT_KEYS.get(_ptt_key_name, (0x54, None))
    if special is not None:
        return key == special
    return getattr(key, "vk", None) == vk


def _handle_ptt_press() -> None:
    global _ptt_down, _ptt_started_ts
    if _ptt_down:
        return
    _ptt_down = True
    _ptt_started_ts = time.monotonic()
    voice.play_ptt_beep(start=True)
    voice.start_recording()
    print(f"[PTT] Recording ({_ptt_key_name.upper()} held)...")
    if _main_loop:
        _main_loop.create_task(
            bridge.send_action("subtitle", {}, subtitle="[МИКРОФОН] Слушаю...", duration_ms=4000)
        )


def _handle_ptt_release() -> None:
    global _ptt_down, _ptt_started_ts
    if not _ptt_down:
        return
    _ptt_down = False
    _ptt_started_ts = 0.0
    voice.play_ptt_beep(start=False)
    wav, dur_ms = voice.stop_recording_wav()
    if wav and _main_loop:
        print(f"[PTT] Captured {len(wav)} bytes ({dur_ms} ms) -> Whisper STT...")
        _main_loop.create_task(_process_ptt(wav))
    else:
        print(f"[PTT] Ignored short tap ({dur_ms} ms)")


def _start_ptt_listener() -> keyboard.Listener:
    """Zero-blocking WH_KEYBOARD_LL hook: offloads everything to asyncio loop in <0.05ms."""
    def on_press(key):
        if _matches_ptt(key) and not _ptt_down and _main_loop:
            _main_loop.call_soon_threadsafe(_handle_ptt_press)

    def on_release(key):
        if _matches_ptt(key) and _ptt_down and _main_loop:
            _main_loop.call_soon_threadsafe(_handle_ptt_release)

    listener = keyboard.Listener(on_press=on_press, on_release=on_release)
    listener.daemon = True
    listener.start()
    return listener


async def _process_ptt(wav: bytes) -> None:
    try:
        text = await voice.transcribe(wav)
        if text:
            print(f"[STT] Recognized: {text}")
            await engine.handle_user_utterance(text)
        else:
            print("[STT] Empty transcription (silence or noise)")
    except Exception as e:
        print(f"[PTT] Processing error: {e}")


async def _bg_loop() -> None:
    tick = 0
    while True:
        try:
            if _ptt_down and _ptt_started_ts > 0 and (time.monotonic() - _ptt_started_ts) > 12.0:
                print("[PTT] Auto-releasing stuck PTT after 12s")
                _handle_ptt_release()
            if tick % 7 == 0:
                await voice.get_cloned_voices()
            await engine.background_tick()
            tick += 1
        except Exception as e:
            print(f"[BG Loop] error: {e}")
        await asyncio.sleep(1.5)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _main_loop
    _main_loop = asyncio.get_running_loop()
    probe = await llm.probe()
    await voice.get_cloned_voices()
    print(f"[AI Engine] Backend: {probe['backend']}")
    print(f"[AI Engine] Dashboard: http://{cfg.dashboard_host}:{cfg.dashboard_port}")
    print(f"[AI Engine] Push-to-Talk: HOLD {_ptt_key_name.upper()} (or Е) to speak to NPCs / Voice Commander")
    listener = _start_ptt_listener()
    bg = asyncio.create_task(_bg_loop())
    try:
        yield
    finally:
        bg.cancel()
        listener.stop()


app = FastAPI(title="ViceMind", lifespan=lifespan)


class SayRequest(BaseModel):
    text: str
    module: str = "auto"


class ToggleRequest(BaseModel):
    npc: bool | None = None
    police: bool | None = None
    director: bool | None = None
    commander: bool | None = None


@app.get("/api/status")
async def api_status() -> dict[str, Any]:
    state = await bridge.get_state()
    return {
        "backend": llm.active_backend,
        "ollama_online": llm.active_ollama_url is not None,
        "live_game": bridge.live_connected,
        "ptt_key": _ptt_key_name,
        "tts_backend": voice.last_tts_backend,
        "cloned_voices": voice._cloned_voices_cache,
        "state": state,
        "toggles": {
            "npc": cfg.enable_npc,
            "police": cfg.enable_police,
            "director": cfg.enable_director,
            "commander": cfg.enable_commander,
        },
        "feed": engine.feed[-25:],
    }


@app.post("/api/say")
async def api_say(req: SayRequest) -> dict[str, Any]:
    return await engine.handle_user_utterance(req.text, force_module=req.module)


@app.post("/api/trigger/{kind}")
async def api_trigger(kind: str) -> dict[str, Any]:
    state = await bridge.get_state()
    if kind == "police":
        return await engine.trigger_police_dispatch(state, force=True)
    if kind == "director":
        return await engine.trigger_director_event(state)
    if kind == "companion":
        return await engine.handle_user_utterance("завербуй охранника", force_module="auto")
    if kind == "radio":
        return await engine.trigger_radio_news(state)
    if kind == "reprobe":
        return await llm.probe()
    return {"ok": False, "error": "unknown_trigger"}


@app.post("/api/ptt_key/{key_name}")
async def api_ptt_key(key_name: str) -> dict[str, Any]:
    global _ptt_key_name
    if key_name in PTT_KEYS:
        _ptt_key_name = key_name
        return {"ok": True, "ptt_key": _ptt_key_name}
    return {"ok": False, "error": "unknown_key"}


@app.post("/api/capture_voice/{role}")
async def api_capture_voice(role: str) -> dict[str, Any]:
    try:
        wav_bytes = await asyncio.to_thread(voice.capture_game_audio_wav, 8.0)
        res = await voice.upload_cloned_voice(role, wav_bytes)
        if res.get("ok"):
            engine._push_feed("commander", "XTTS-v2 Клон", f"Голос '{role}' захвачен из игры ({res.get('kb')} KB) и загружен на GPU-NODE!", action=f"voice={role}")
        return res
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.post("/api/toggles")
async def api_toggles(req: ToggleRequest) -> dict[str, Any]:
    if req.npc is not None:
        cfg.enable_npc = req.npc
    if req.police is not None:
        cfg.enable_police = req.police
    if req.director is not None:
        cfg.enable_director = req.director
    if req.commander is not None:
        cfg.enable_commander = req.commander
    return {"ok": True}


DASHBOARD_HTML = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><title>ViceMind</title>
<style>
  body { background:#0c0d12; color:#eef; font-family:Segoe UI,system-ui,sans-serif; margin:0; padding:20px; }
  .wrap { max-width:960px; margin:0 auto; }
  h1 { color:#ff4d94; margin:0 0 6px; letter-spacing:1px; }
  .sub { color:#9aa; margin-bottom:18px; font-size:14px; }
  .grid { display:grid; grid-template-columns:1fr 1fr; gap:14px; margin-bottom:16px; }
  .card { background:#151824; border:1px solid #262b3d; border-radius:12px; padding:14px; }
  .badge { display:inline-block; padding:3px 9px; border-radius:999px; font-size:12px; font-weight:600; }
  .ok { background:#123828; color:#4ade80; } .warn { background:#3a2812; color:#fbbf24; }
  .row { display:flex; gap:8px; flex-wrap:wrap; margin-top:10px; }
  button { background:#ff4d94; color:#fff; border:none; border-radius:8px; padding:8px 13px; cursor:pointer; font-weight:600; }
  button.sec { background:#252b40; color:#dde; }
  button:hover { opacity:0.9; }
  input, select { background:#0e1018; color:#fff; border:1px solid #2c324a; border-radius:8px; padding:9px 11px; }
  input { flex:1; }
  .feed { max-height:360px; overflow-y:auto; display:flex; flex-direction:column; gap:8px; }
  .msg { background:#10131e; border-left:3px solid #ff4d94; padding:8px 11px; border-radius:6px; font-size:14px; }
  .msg.police { border-color:#38bdf8; } .msg.director { border-color:#f59e0b; } .msg.commander { border-color:#4ade80; } .msg.user { border-color:#a78bfa; }
  .meta { font-size:11px; color:#89a; margin-bottom:3px; }
</style></head><body>
<div class="wrap">
  <h1>VISE AI ENGINE · LEONIDA NEURAL SUITE</h1>
  <div class="sub">Push-to-Talk: <b>Зажми T (или Е)</b> (настраивается ниже, со звуковым кликом) · NPC + VCPD Рация + AI-Режиссёр + Leonida News Radio + 23 голосовые команды</div>
  <div class="grid">
    <div class="card">
      <div><b>Нейросеть:</b> <span id="backend" class="badge warn">...</span></div>
      <div style="margin-top:6px"><b>Игра (VISE 9966):</b> <span id="game" class="badge warn">...</span></div>
      <div style="margin-top:8px;font-size:13px;color:#aab" id="telemetry">Телеметрия...</div>
      <div class="row">
        <select id="pttSel" onchange="setPtt(this.value)">
          <option value="t">PTT: T / Е (100% свободна)</option>
          <option value="f3">PTT: F3</option>
          <option value="b">PTT: B / И</option>
          <option value="f8">PTT: F8</option>
        </select>
        <button class="sec" onclick="trig('reprobe')">🔄 GPU-NODE</button>
        <button class="sec" onclick="trig('police')">👮 Рация</button>
        <button class="sec" onclick="trig('radio')">📻 Новости</button>
        <button class="sec" onclick="trig('director')">🎬 Миссия</button>
        <button class="sec" onclick="trig('companion')">🤝 Телохранитель</button>
      </div>
    </div>
    <div class="card">
      <b>Написать / дать команду без микрофона:</b>
      <div class="row" style="margin-top:10px">
        <select id="mod">
          <option value="auto">Авто (Командир/NPC)</option>
          <option value="npc">🎙️ NPC без цензуры</option>
          <option value="director">🧠 AI-Режиссёр</option>
        </select>
        <input id="inp" placeholder="Например: сделай грозу / эй братан, погнали на дело" onkeydown="if(event.key==='Enter')send()">
        <button onclick="send()">Отправить</button>
      </div>
      <div style="margin-top:14px;border-top:1px solid #262b3d;padding-top:10px">
        <b>🎤 Клонировать голос NPC прямо из игры (8 сек):</b>
        <div class="row" style="margin-top:8px">
          <select id="vrole">
            <option value="npc">Мужской NPC / Джейсон (npc)</option>
            <option value="npc_female">Женский NPC / Лусия (npc_female)</option>
            <option value="police">Диспетчер VCPD (police)</option>
            <option value="director">AI-Режиссёр (director)</option>
          </select>
          <button id="capBtn" class="sec" onclick="capVoice()">🔴 Захватить 8 сек из игры</button>
        </div>
        <div id="vlist" style="margin-top:6px;font-size:12px;color:#89a">Клонированные голоса на GPU-NODE: —</div>
      </div>
    </div>
  </div>
  <div class="card">
    <b>Живой эфир:</b>
    <div id="feed" class="feed" style="margin-top:10px"></div>
  </div>
  <div class="card" style="margin-top:14px;font-size:12px;color:#9aa">
    <b>📋 Полная шпаргалка (40 голосовых команд, зажми T):</b><br>
    • <b>Розыск и деньги:</b> «убери копов / розыск», «дай 3 звезды», «добавь 2 миллиона», «убери 500 тысяч»<br>
    • <b>Оружие и бой:</b> «пополни патроны / гранаты», «выдай оружие», «бесконечные патроны», «разрывные / огненные пули», «ваншот / обычный урон»<br>
    • <b>Герой:</b> «вылечи меня», «очисти игрока / одежду», «бессмертие / режим бога», «невидимость», «полиция игнорирует», «быстрый бег», «пьяный режим / протрезветь», «супер-режим», «невесомость / верни гравитацию», «телепортируй на метку»<br>
    • <b>Машина:</b> «почини тачку», «помой / переверни машину», «заправь машину», «дай нитро», «поддай газу», «неуязвимая машина», «включи/выключи фары», «закрой/открой двери», «взорви машину»<br>
    • <b>Мир и AI:</b> «гроза / дождь / солнце / туман / снег / молния / сильный ветер / штиль», «полночь / утро / день / вечер», «заморозь время / замедление», «цунами / верни воду», «пустой город / хаос на дорогах / очисти район», «найми охранником», «дай миссию», «включи новости», «убери всех NPC»
  </div>
</div>
<script>
async function refresh(){
  const r = await fetch('/api/status'); const d = await r.json();
  const b = document.getElementById('backend');
  b.textContent = d.backend; b.className = 'badge ' + (d.ollama_online ? 'ok' : 'warn');
  const g = document.getElementById('game');
  g.textContent = d.live_game ? 'LIVE VISE' : 'СИМУЛЯТОР (игра закрыта)';
  g.className = 'badge ' + (d.live_game ? 'ok' : 'warn');
  const s = d.state;
  const np = s.nearest_npc && s.nearest_npc.found ? ` · Рядом NPC: ${s.nearest_npc.is_male ? 'Муж' : 'Жен'} (${s.nearest_npc.dist}м)` : '';
  document.getElementById('telemetry').textContent =
    `Позиция (${s.x}, ${s.y}) · Скорость ${s.speed_kmh} км/ч (${s.heading}) · Розыск ${s.wanted_level}★ · Время ${String(s.hour).padStart(2,'0')}:00${np}`;
  document.getElementById('vlist').textContent =
    'Клонированные голоса на GPU-NODE: ' + (d.cloned_voices && d.cloned_voices.length ? d.cloned_voices.join(', ') : 'встроенные актёрские');
  const f = document.getElementById('feed');
  f.textContent = '';
  for (const m of d.feed.slice().reverse()) {
    const div = document.createElement('div');
    div.className = 'msg ' + String(m.module || '').replace(/[^a-z0-9_-]/gi, '');
    const meta = document.createElement('div');
    meta.className = 'meta';
    meta.append(document.createTextNode((m.ts || '') + ' · '));
    const b = document.createElement('b');
    b.textContent = m.speaker || '';
    meta.append(b);
    if (m.action) {
      meta.append(document.createTextNode(' · '));
      const code = document.createElement('code');
      code.textContent = m.action;
      meta.append(code);
    }
    div.append(meta, document.createTextNode(m.text || ''));
    f.append(div);
  }
}
async function send(){
  const inp = document.getElementById('inp'); const text = inp.value.trim(); if(!text) return;
  inp.value = '';
  await fetch('/api/say', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({text, module:document.getElementById('mod').value})});
  refresh();
}
async function trig(k){ await fetch('/api/trigger/'+k, {method:'POST'}); refresh(); }
async function setPtt(k){ await fetch('/api/ptt_key/'+k, {method:'POST'}); refresh(); }
async function capVoice(){
  const btn = document.getElementById('capBtn');
  const role = document.getElementById('vrole').value;
  btn.disabled = true; btn.textContent = '⏺️ Запись 8 сек звука игры...';
  try {
    const r = await fetch('/api/capture_voice/'+role, {method:'POST'});
    const d = await r.json();
    btn.textContent = d.ok ? '✅ Склонировано!' : ('❌ ' + (d.error || 'ошибка'));
  } finally {
    setTimeout(() => { btn.disabled = false; btn.textContent = '🔴 Захватить 8 сек из игры'; refresh(); }, 2500);
  }
}
setInterval(refresh, 2000); refresh();
</script></body></html>"""


@app.get("/", response_class=HTMLResponse)
async def index() -> str:
    return DASHBOARD_HTML


if __name__ == "__main__":
    uvicorn.run(app, host=cfg.dashboard_host, port=cfg.dashboard_port, log_level="warning")
