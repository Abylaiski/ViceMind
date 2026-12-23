"""Local XTTS-v2 Neural Voice Cloning Server (127.0.0.1:11435) with Speaker Latent Caching.
Drop any 6-15s .wav sample into ./voices/{npc,npc_female,police,director,commander}.wav
to clone that exact voice in real time on a 12GB GPU.
"""
from __future__ import annotations

import io
import os
import threading
import time
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
MODELS_DIR = Path(os.environ.get("TTS_HOME", str(BASE_DIR / "models")))
VOICES_DIR = Path(os.environ.get("TTS_VOICES_DIR", str(BASE_DIR / "voices")))
API_TOKEN = os.environ.get("VICEMIND_TTS_API_TOKEN", "").strip()

os.environ["COQUI_TOS_AGREED"] = "1"
os.environ["TTS_HOME"] = str(MODELS_DIR)
os.environ["XDG_DATA_HOME"] = str(MODELS_DIR)
os.environ["LOCALAPPDATA"] = str(MODELS_DIR)
MODELS_DIR.mkdir(parents=True, exist_ok=True)
VOICES_DIR.mkdir(parents=True, exist_ok=True)

import soundfile as sf
import torch
import uvicorn
from fastapi import FastAPI, Request, Response
from pydantic import BaseModel
from TTS.api import TTS

DEFAULT_SPEAKERS = {
    "npc": "Damien Black",
    "npc_female": "Tammie Ema",
    "police": "Claribel Dervla",
    "director": "Viktor Eka",
    "commander": "Craig Gutsy",
}

app = FastAPI(title="ViceMind XTTS-v2 Server")
_tts: TTS | None = None
_lock = threading.Lock()
# Cache computed (gpt_cond_latent, speaker_embedding) keyed by role -> (mtime, gpt_latent, spk_emb)
_latent_cache: dict[str, tuple[float, Any, Any]] = {}


def get_tts() -> TTS:
    global _tts
    if _tts is None:
        t0 = time.perf_counter()
        device = "cuda" if torch.cuda.is_available() else "cpu"
        print(f"[XTTS] Loading xtts_v2 on {device}...")
        _tts = TTS("tts_models/multilingual/multi-dataset/xtts_v2").to(device)
        print(f"[XTTS] Loaded in {time.perf_counter() - t0:.1f}s")
    return _tts


def _get_cached_latents(tts: TTS, role: str, wav_path: Path) -> tuple[Any, Any] | None:
    """Compute and cache speaker conditioning latents so XTTS-v2 skips audio encoding per call."""
    try:
        mtime = wav_path.stat().st_mtime
        cached = _latent_cache.get(role)
        if cached and cached[0] == mtime:
            return cached[1], cached[2]
        model = tts.synthesizer.tts_model
        gpt_cond_latent, speaker_embedding = model.get_conditioning_latents(audio_path=[str(wav_path)])
        _latent_cache[role] = (mtime, gpt_cond_latent, speaker_embedding)
        print(f"[XTTS] Cached speaker latents for role='{role}'")
        return gpt_cond_latent, speaker_embedding
    except Exception as e:
        print(f"[XTTS] Latent cache fallback for '{role}': {e}")
        return None


class TTSRequest(BaseModel):
    text: str
    role: str = "npc"
    language: str = "ru"


@app.on_event("startup")
def _startup() -> None:
    get_tts()


@app.get("/health")
def health():
    custom = [p.stem for p in VOICES_DIR.glob("*.wav")]
    vram_mb = int(torch.cuda.memory_allocated() / 1024 / 1024) if torch.cuda.is_available() else 0
    return {
        "ok": True,
        "model": "xtts_v2",
        "cuda": torch.cuda.is_available(),
        "vram_allocated_mb": vram_mb,
        "custom_voices": custom,
        "cached_latents": list(_latent_cache.keys()),
    }


@app.post("/upload_voice/{role}")
async def upload_voice(role: str, request: Request):
    if API_TOKEN:
        auth = request.headers.get("Authorization", "")
        if auth != f"Bearer {API_TOKEN}":
            return Response(status_code=401, content="unauthorized")
    allowed = {"npc", "npc_female", "police", "director", "commander"}
    if role not in allowed:
        return Response(status_code=400, content="invalid role")
    data = await request.body()
    if len(data) < 4000 or len(data) > 15_000_000:
        return Response(status_code=400, content="invalid wav size")
    if not (data[:4] == b"RIFF" and data[8:12] == b"WAVE"):
        return Response(status_code=400, content="invalid WAV header")
    out_path = VOICES_DIR / f"{role}.wav"
    out_path.write_bytes(data)
    _latent_cache.pop(role, None)
    print(f"[XTTS] Saved cloned voice reference: {out_path} ({len(data)//1024} KB)")
    return {"ok": True, "role": role, "kb": round(len(data) / 1024, 1)}


@app.post("/tts")
def synthesize(req: TTSRequest):
    text = req.text.strip()
    if not text:
        return Response(status_code=400)
    tts = get_tts()
    custom_wav = VOICES_DIR / f"{req.role}.wav"

    with _lock:
        if custom_wav.exists():
            latents = _get_cached_latents(tts, req.role, custom_wav)
            if latents is not None:
                gpt_cond_latent, speaker_embedding = latents
                out = tts.synthesizer.tts_model.inference(
                    text=text,
                    language=req.language,
                    gpt_cond_latent=gpt_cond_latent,
                    speaker_embedding=speaker_embedding,
                )
                wav = out["wav"]
            else:
                wav = tts.tts(text=text, speaker_wav=str(custom_wav), language=req.language)
        else:
            speaker = DEFAULT_SPEAKERS.get(req.role, DEFAULT_SPEAKERS["npc"])
            wav = tts.tts(text=text, speaker=speaker, language=req.language)

    buf = io.BytesIO()
    sf.write(buf, wav, 24000, format="WAV", subtype="PCM_16")
    return Response(content=buf.getvalue(), media_type="audio/wav")


if __name__ == "__main__":
    host = os.environ.get("VICEMIND_TTS_HOST", "127.0.0.1")
    port = int(os.environ.get("VICEMIND_TTS_PORT", "11435"))
    uvicorn.run(app, host=host, port=port, log_level="warning")
