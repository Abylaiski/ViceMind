"""Voice I/O: Groq Whisper STT + XTTS-v2 (with explicit Edge-TTS fallback) + Radio DSP + Pygame."""
from __future__ import annotations

import asyncio
import io
import os
import tempfile
import threading
import uuid
import wave
from pathlib import Path

import edge_tts
import httpx
import numpy as np
import pygame
import sounddevice as sd
from scipy.signal import butter, lfilter

from config import EngineConfig

VOICES = {
    "npc": "ru-RU-DmitryNeural",
    "npc_female": "ru-RU-SvetlanaNeural",
    "police": "ru-RU-SvetlanaNeural",
    "director": "ru-RU-DmitryNeural",
    "commander": "ru-RU-DmitryNeural",
}


class VoiceEngine:
    def __init__(self, cfg: EngineConfig) -> None:
        self.cfg = cfg
        self._play_lock = threading.Lock()
        self._rec_lock = threading.Lock()
        self._recording = False
        self._frames: list[np.ndarray] = []
        self._stream: sd.InputStream | None = None
        self._sample_rate = 16000
        self._beep_start = None
        self._beep_stop = None
        self._cloned_voices_cache: list[str] = []
        self.last_tts_backend: str = "uninitialized"
        self._tts_client = httpx.AsyncClient(timeout=15.0, trust_env=False)
        self._stt_client = httpx.AsyncClient(timeout=12.0)
        self._tmp_dir = Path(tempfile.gettempdir()) / "vicemind_tts"
        self._tmp_dir.mkdir(parents=True, exist_ok=True)
        try:
            pygame.mixer.init(frequency=24000, size=-16, channels=1, buffer=1024)
            self.audio_ready = True
            self._init_beeps()
        except Exception as e:
            print(f"[VoiceEngine] pygame.mixer init warning: {e}")
            self.audio_ready = False
        self._ensure_mic_stream()

    def _init_beeps(self) -> None:
        try:
            sr = 24000
            t = np.linspace(0, 0.05, int(sr * 0.05), endpoint=False)
            env = np.linspace(1.0, 0.1, len(t))
            tone_on = (np.sin(2 * np.pi * 880.0 * t) * 0.16 * env * 32767).astype(np.int16)
            tone_off = (np.sin(2 * np.pi * 620.0 * t) * 0.16 * env * 32767).astype(np.int16)
            self._beep_start = pygame.sndarray.make_sound(tone_on)
            self._beep_stop = pygame.sndarray.make_sound(tone_off)
        except Exception:
            pass

    def _ensure_mic_stream(self) -> None:
        """Keep a single persistent InputStream open (0ms PTT start, zero PortAudio deadlock)."""
        if self._stream is not None and self._stream.active:
            return
        if self._stream is not None:
            try:
                self._stream.close()
            except Exception:
                pass
            self._stream = None

        def _cb(indata, frames, time_info, status):
            if self._recording:
                self._frames.append(indata.copy())

        try:
            self._stream = sd.InputStream(
                samplerate=self._sample_rate,
                channels=1,
                dtype="int16",
                blocksize=1024,
                callback=_cb,
            )
            self._stream.start()
        except Exception as e:
            print(f"[VoiceEngine] Mic stream error: {e}")

    def play_ptt_beep(self, start: bool = True) -> None:
        if not self.audio_ready:
            return
        try:
            snd = self._beep_start if start else self._beep_stop
            if snd is not None:
                snd.play()
        except Exception:
            pass

    def start_recording(self) -> None:
        with self._rec_lock:
            self._ensure_mic_stream()
            self._frames = []
            self._recording = True

    def stop_recording_wav(self) -> tuple[bytes, int]:
        with self._rec_lock:
            if not self._recording:
                return b"", 0
            self._recording = False
            frames = self._frames
            self._frames = []
        if not frames:
            return b"", 0
        pcm = np.concatenate(frames, axis=0)
        dur_ms = int((len(pcm) / self._sample_rate) * 1000)
        if dur_ms < 200:
            return b"", dur_ms
        rms = float(np.sqrt(np.mean(pcm.astype(np.float32) ** 2)))
        if rms < 15.0:
            print(f"[PTT] Ignored dead silence (rms={rms:.0f}, {dur_ms} ms)")
            return b"", 0
        peak = float(np.max(np.abs(pcm)))
        if 40.0 < peak < 14000.0:
            gain = min(18000.0 / peak, 12.0)
            pcm = np.clip(pcm.astype(np.float32) * gain, -32767, 32767).astype(np.int16)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self._sample_rate)
            wf.writeframes(pcm.tobytes())
        return buf.getvalue(), dur_ms

    async def transcribe(self, wav_bytes: bytes) -> str:
        if not wav_bytes or not self.cfg.groq_api_key:
            return ""
        try:
            r = await self._stt_client.post(
                "https://api.groq.com/openai/v1/audio/transcriptions",
                headers={"Authorization": f"Bearer {self.cfg.groq_api_key}"},
                files={"file": ("ptt.wav", wav_bytes, "audio/wav")},
                data={
                    "model": self.cfg.groq_stt_model,
                    "language": "ru",
                    "prompt": "Голосовые команды: сбей вертолёт, дай канистру с бензином, дай гранату, очисти одежду от крови, пополни патроны, выдай оружие, добавь миллион долларов, убери розыск, почини машину, заправь машину, нитро, режим бога, невидимость, быстрый бег, парашют, телепорт на метку, найми охранником, гроза, дождь, солнце, цунами.",
                    "response_format": "json",
                },
            )
            if r.status_code == 200:
                text = r.json().get("text", "").strip()
                low = text.lower()
                hallucinations = (
                    "dimatorzok", "субтитры создавал", "редактор субтитров",
                    "автор субтитров", "продолжение следует", "спасибо за просмотр",
                    "подписывайтесь на канал", "благодарю за внимание",
                )
                if any(h in low for h in hallucinations) or len(low.strip(" .!?,")) < 2:
                    print(f"[STT] Dropped Whisper hallucination: {text!r}")
                    return ""
                return text
        except Exception as e:
            print(f"[VoiceEngine] Whisper STT error: {e}")
        return ""

    def _apply_radio_dsp(self, src_path: Path) -> Path:
        """Apply authentic police/comms radio bandpass (350-2800 Hz) + squelch beep + static."""
        try:
            sr = 24000
            if src_path.suffix.lower() == ".wav":
                with wave.open(str(src_path), "rb") as wf:
                    sr = wf.getframerate()
                    nch = wf.getnchannels()
                    raw = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
                    if nch > 1:
                        raw = raw.reshape(-1, nch).mean(axis=1)
            else:
                sound = pygame.mixer.Sound(str(src_path))
                raw = pygame.sndarray.array(sound)
                if raw.ndim > 1:
                    raw = raw.mean(axis=1)
            samples = raw.astype(np.float32) / 32768.0

            nyq = sr / 2.0
            b, a = butter(4, [min(350.0 / nyq, 0.9), min(2800.0 / nyq, 0.95)], btype="band")
            filtered = lfilter(b, a, samples)
            filtered = np.tanh(filtered * 2.2) * 0.72
            noise = np.random.normal(0, 0.012, size=filtered.shape).astype(np.float32)
            filtered = np.clip(filtered + noise, -0.95, 0.95)

            t = np.linspace(0, 0.07, int(sr * 0.07), endpoint=False)
            beep = (np.sin(2 * np.pi * 1150 * t) * 0.25).astype(np.float32)
            gap = np.zeros(int(sr * 0.05), dtype=np.float32)
            final = np.concatenate([beep, gap, filtered, gap, beep * 0.7])
            pcm16 = (np.clip(final, -1.0, 1.0) * 32767).astype(np.int16)

            out_wav = src_path.with_suffix(".radio.wav")
            with wave.open(str(out_wav), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(pcm16.tobytes())
            return out_wav
        except Exception:
            return src_path

    def capture_game_audio_wav(self, seconds: float = 8.0) -> bytes:
        """Capture clean system/game audio via Windows WASAPI Loopback."""
        import pyaudiowpatch as pyaudio

        p = pyaudio.PyAudio()
        try:
            lb = p.get_default_wasapi_loopback()
            sr = int(lb["defaultSampleRate"])
            ch = int(lb["maxInputChannels"])
            stream = p.open(
                format=pyaudio.paInt16,
                channels=ch,
                rate=sr,
                input=True,
                input_device_index=lb["index"],
                frames_per_buffer=1024,
            )
            chunks = []
            num_reads = int((sr / 1024) * seconds)
            for _ in range(num_reads):
                chunks.append(stream.read(1024, exception_on_overflow=False))
            stream.stop_stream()
            stream.close()
        finally:
            p.terminate()

        raw = np.frombuffer(b"".join(chunks), dtype=np.int16)
        if ch > 1:
            raw = raw.reshape(-1, ch).mean(axis=1).astype(np.int16)
        peak = float(np.max(np.abs(raw))) if len(raw) else 1.0
        if peak > 100:
            raw = np.clip(raw.astype(np.float32) * (28000.0 / peak), -32767, 32767).astype(np.int16)

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(raw.tobytes())
        return buf.getvalue()

    async def upload_cloned_voice(self, role: str, wav_bytes: bytes) -> dict:
        headers = {"Content-Type": "audio/wav"}
        if self.cfg.tts_api_token:
            headers["Authorization"] = f"Bearer {self.cfg.tts_api_token}"
        r = await self._tts_client.post(
            f"{self.cfg.tts_url}/upload_voice/{role}",
            content=wav_bytes,
            headers=headers,
        )
        if r.status_code == 200:
            return r.json()
        return {"ok": False, "error": f"HTTP {r.status_code}: {r.text}"}

    async def get_cloned_voices(self) -> list[str]:
        try:
            r = await self._tts_client.get(f"{self.cfg.tts_url}/health", timeout=1.5)
            if r.status_code == 200:
                self._cloned_voices_cache = r.json().get("custom_voices", [])
        except Exception:
            pass
        return self._cloned_voices_cache

    async def _synth_xtts(self, text: str, role: str, out_wav: Path) -> bool:
        """Primary: local XTTS-v2 server for realistic human voice & zero-shot cloning."""
        try:
            r = await self._tts_client.post(
                f"{self.cfg.tts_url}/tts",
                json={"text": text, "role": role, "language": "ru"},
            )
            if r.status_code == 200 and len(r.content) > 1000:
                out_wav.write_bytes(r.content)
                self.last_tts_backend = "xtts_v2"
                return True
            print(f"[VoiceEngine] XTTS-v2 returned HTTP {r.status_code} -> falling back to Edge-TTS")
        except Exception as e:
            print(f"[VoiceEngine] XTTS-v2 unreachable ({self.cfg.tts_url}): {e} -> falling back to Edge-TTS")
        self.last_tts_backend = "edge_tts_fallback"
        return False

    async def speak(self, text: str, role: str = "npc", radio_fx: bool = False) -> None:
        if not text.strip() or not self.audio_ready:
            return
        self._tmp_dir.mkdir(parents=True, exist_ok=True)
        # Unique UUID per utterance prevents concurrent filename collisions & premature unlink
        tag = f"tts_{os.getpid()}_{uuid.uuid4().hex[:10]}"
        wav_path = self._tmp_dir / f"{tag}.wav"
        mp3_path = self._tmp_dir / f"{tag}.mp3"
        radio_path: Path | None = None
        try:
            used_xtts = await self._synth_xtts(text, role, wav_path)
            if used_xtts:
                src_path = wav_path
            else:
                voice = VOICES.get(role, VOICES["npc"])
                rate = "+12%" if role == "police" else "+4%"
                comm = edge_tts.Communicate(text, voice=voice, rate=rate)
                await comm.save(str(mp3_path))
                src_path = mp3_path

            play_target = src_path
            if radio_fx:
                radio_path = await asyncio.to_thread(self._apply_radio_dsp, src_path)
                play_target = radio_path
            await asyncio.to_thread(self._play_file_sync, play_target)
        except Exception as e:
            print(f"[VoiceEngine] TTS error: {e}")
        finally:
            for p in (wav_path, mp3_path, radio_path):
                if p is not None:
                    try:
                        if p.exists():
                            p.unlink()
                    except OSError:
                        pass

    def _play_file_sync(self, path: Path) -> None:
        with self._play_lock:
            try:
                pygame.mixer.music.load(str(path))
                pygame.mixer.music.play()
                while pygame.mixer.music.get_busy():
                    pygame.time.wait(40)
                pygame.mixer.music.unload()
            except Exception as e:
                print(f"[VoiceEngine] Playback error: {e}")
