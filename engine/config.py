"""Configuration loader for ViceMind (.env + optional local Secrets Hub REST API)."""
from __future__ import annotations

import json
import os
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

_SECRETS_HUB_CACHE: dict[str, str] | None = None


def _load_dotenv() -> None:
    """Load optional .env file from project root without overriding existing env vars."""
    root_env = Path(__file__).resolve().parent.parent / ".env"
    if not root_env.is_file():
        return
    try:
        for raw_line in root_env.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v
    except Exception:
        pass


def _fetch_secrets_hub_key(key: str) -> str:
    """Optionally query local Secrets Hub REST API (127.0.0.1:8765) using a cached 15m lease."""
    global _SECRETS_HUB_CACHE
    hub_url = os.environ.get("SECRETS_HUB_URL", "http://127.0.0.1:8765").rstrip("/")
    token_path = Path(
        os.environ.get("SECRETS_HUB_TOKEN_PATH", str(Path.home() / ".secrets" / "agent_token.txt"))
    )
    if _SECRETS_HUB_CACHE is None:
        _SECRETS_HUB_CACHE = {}
        if token_path.is_file():
            try:
                boot_key = token_path.read_text(encoding="utf-8").strip()
                req = urllib.request.Request(
                    f"{hub_url}/api/agent/lease",
                    data=b'{"client":"vicemind"}',
                    headers={"X-API-Key": boot_key, "Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=1.5) as resp:
                    lease = json.loads(resp.read().decode("utf-8")).get("lease_token", "")
                    if lease:
                        _SECRETS_HUB_CACHE["__lease__"] = lease
            except Exception:
                pass

    lease = _SECRETS_HUB_CACHE.get("__lease__", "")
    if not lease:
        return ""
    if key in _SECRETS_HUB_CACHE:
        return _SECRETS_HUB_CACHE[key]
    try:
        req = urllib.request.Request(
            f"{hub_url}/api/key/{key}",
            headers={"Authorization": f"Bearer {lease}"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            val = str(json.loads(resp.read().decode("utf-8")).get("value", "")).strip()
            _SECRETS_HUB_CACHE[key] = val
            return val
    except Exception:
        _SECRETS_HUB_CACHE[key] = ""
        return ""


def _fetch_vault_file_key(key: str) -> str:
    """Offline fallback: read non-private working key from ~/.secrets/vault.json when Docker is stopped."""
    vault_path = Path(os.environ.get("SECRETS_VAULT_PATH", str(Path.home() / ".secrets" / "vault.json")))
    if not vault_path.is_file():
        return ""
    try:
        data = json.loads(vault_path.read_text(encoding="utf-8"))
        for item in data.get("items", []):
            if isinstance(item, dict) and item.get("key") == key:
                val = str(item.get("value", "")).strip()
                if val:
                    return val
    except Exception:
        pass
    return ""


def _get_secret(key: str, default: str = "") -> str:
    val = os.environ.get(key)
    if val:
        return val.strip()
    hub_val = _fetch_secrets_hub_key(key)
    if hub_val:
        return hub_val
    vault_val = _fetch_vault_file_key(key)
    return vault_val if vault_val else default


@dataclass
class EngineConfig:
    bridge_url: str = "http://127.0.0.1:9966"
    dashboard_host: str = "127.0.0.1"
    dashboard_port: int = 8787
    tts_url: str = "http://127.0.0.1:11435"
    tts_api_token: str = ""

    # Local Ollama (GPU-NODE or localhost)
    ollama_urls: list[str] = field(default_factory=list)
    model_game_fast: str = "huihui_ai/qwen3.5-abliterated:9b"
    model_game_deep: str = "huihui_ai/gemma-4-abliterated:12b"
    model_heavy_abliterated: str = "huihui_ai/qwen3-abliterated:14b"

    # Cloud APIs (STT + automatic LLM fallback when local Ollama is offline)
    groq_api_key: str = ""
    groq_stt_model: str = "whisper-large-v3-turbo"
    groq_llm_model: str = "llama-3.3-70b-versatile"
    openrouter_api_key: str = ""

    # Module toggles
    enable_npc: bool = True
    enable_police: bool = True
    enable_director: bool = True
    enable_commander: bool = True

    # Voice settings
    ptt_key: str = "t"
    director_interval_sec: int = 240
    police_cooldown_sec: int = 18

    @classmethod
    def load(cls) -> "EngineConfig":
        _load_dotenv()
        local_url = _get_secret("OLLAMA_URL", _get_secret("GPU3060_OLLAMA_LOCAL_URL", "http://127.0.0.1:11434")).rstrip("/")
        lan_ip = _get_secret("GPU3060_LAN_IP", "").strip()
        eco_raw = _get_secret("OLLAMA_FALLBACK_URL", _get_secret("ECO_SRV_LOCAL_OPENAI_BASE_URL", "http://127.0.0.1:11436")).strip()
        eco_url = eco_raw.removesuffix("/v1").rstrip("/")
        urls = [local_url]
        if lan_ip:
            lan_url = f"http://{lan_ip}:11434"
            if lan_url not in urls:
                urls.append(lan_url)
        if eco_url and eco_url not in urls:
            urls.append(eco_url)

        return cls(
            bridge_url=_get_secret("VICEMIND_BRIDGE_URL", "http://127.0.0.1:9966").rstrip("/"),
            dashboard_host=_get_secret("VICEMIND_DASHBOARD_HOST", "127.0.0.1"),
            dashboard_port=int(_get_secret("VICEMIND_DASHBOARD_PORT", "8787")),
            tts_url=_get_secret("VICEMIND_TTS_URL", "http://127.0.0.1:11435").rstrip("/"),
            tts_api_token=_get_secret("VICEMIND_TTS_API_TOKEN", ""),
            ollama_urls=urls,
            model_game_fast=_get_secret("GPU3060_MODEL_GAME_FAST", "huihui_ai/qwen3.5-abliterated:9b"),
            model_game_deep=_get_secret("GPU3060_MODEL_GAME_DEEP", "huihui_ai/gemma-4-abliterated:12b"),
            model_heavy_abliterated=_get_secret("GPU3060_MODEL_HEAVY_ABLITERATED", "huihui_ai/qwen3-abliterated:14b"),
            groq_api_key=_get_secret("GROQ_API_KEY", ""),
            openrouter_api_key=_get_secret("OPENROUTER_API_KEY", ""),
            ptt_key=_get_secret("VICEMIND_PTT_KEY", "t").lower(),
        )
