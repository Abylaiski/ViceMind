"""Async LLM Router: Local Ollama (GPU-NODE) primary -> Groq -> OpenRouter fallback."""
from __future__ import annotations

import json
import re
from typing import Any

import httpx

from config import EngineConfig


def _extract_json(text: str) -> dict[str, Any]:
    text = text.strip()
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.DOTALL).strip()
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                pass
    cleaned = re.sub(r'[{}"\[\]]', " ", text)
    m_sp = re.search(r'speech["\s:]+([^"}\n]+)', text)
    if m_sp:
        return {"speech": m_sp.group(1).strip()[:240], "action": ""}
    return {"speech": cleaned.strip()[:220], "action": ""}


class LLMRouter:
    def __init__(self, cfg: EngineConfig) -> None:
        self.cfg = cfg
        self.active_ollama_url: str | None = None
        self.active_backend: str = "probing"
        self.available_models: list[str] = []
        self._local_client = httpx.AsyncClient(timeout=20.0, trust_env=False)
        self._cloud_client = httpx.AsyncClient(timeout=18.0)

    def _select_ollama_model(self, tier: str) -> str:
        preferred = {
            "fast": self.cfg.model_game_fast,
            "deep": self.cfg.model_game_deep,
            "heavy": self.cfg.model_heavy_abliterated,
        }.get(tier, self.cfg.model_game_fast)

        if not self.available_models:
            return preferred
        if preferred in self.available_models:
            return preferred
        if self.cfg.model_game_fast in self.available_models:
            return self.cfg.model_game_fast
        return self.available_models[0]

    async def probe(self) -> dict[str, Any]:
        for url in self.cfg.ollama_urls:
            try:
                r = await self._local_client.get(f"{url}/api/tags", timeout=2.0)
                if r.status_code == 200:
                    data = r.json()
                    self.available_models = [m["name"] for m in data.get("models", [])]
                    self.active_ollama_url = url
                    self.active_backend = f"Local Ollama ({url})"
                    return {
                        "backend": self.active_backend,
                        "ollama_online": True,
                        "models": self.available_models,
                    }
            except Exception:
                continue

        self.active_ollama_url = None
        if self.cfg.groq_api_key:
            self.active_backend = f"Groq Cloud ({self.cfg.groq_llm_model})"
        elif self.cfg.openrouter_api_key:
            self.active_backend = "OpenRouter Cloud"
        else:
            self.active_backend = "OFFLINE"

        return {
            "backend": self.active_backend,
            "ollama_online": False,
            "models": [],
        }

    async def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        tier: str = "fast",
        history: list[dict[str, str]] | None = None,
        temperature: float = 0.75,
    ) -> dict[str, Any]:
        messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
        if history:
            messages.extend(history[-6:])
        messages.append({"role": "user", "content": user_prompt})

        # 1. Primary: local Ollama (pooled HTTP connection)
        if not self.active_ollama_url:
            await self.probe()
        if self.active_ollama_url:
            model = self._select_ollama_model(tier)
            try:
                r = await self._local_client.post(
                    f"{self.active_ollama_url}/api/chat",
                    json={
                        "model": model,
                        "messages": messages,
                        "stream": False,
                        "think": False,
                        "format": "json",
                        "keep_alive": "30m",
                        "options": {"temperature": temperature, "num_predict": 220},
                    },
                )
                if r.status_code == 200:
                    self.active_backend = f"Ollama ({model})"
                    content = r.json().get("message", {}).get("content", "")
                    return _extract_json(content)
            except Exception as e:
                print(f"[LLMRouter] Ollama error: {e}")

        # 2. Fallback: Groq (low-latency cloud)
        if self.cfg.groq_api_key:
            try:
                r = await self._cloud_client.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {self.cfg.groq_api_key}"},
                    json={
                        "model": self.cfg.groq_llm_model,
                        "messages": messages,
                        "temperature": temperature,
                        "max_tokens": 260,
                        "response_format": {"type": "json_object"},
                    },
                )
                if r.status_code == 200:
                    self.active_backend = f"Groq Cloud ({self.cfg.groq_llm_model})"
                    content = r.json()["choices"][0]["message"]["content"]
                    return _extract_json(content)
            except Exception as e:
                print(f"[LLMRouter] Groq error: {e}")

        # 3. Fallback: OpenRouter
        if self.cfg.openrouter_api_key:
            try:
                r = await self._cloud_client.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={"Authorization": f"Bearer {self.cfg.openrouter_api_key}"},
                    json={
                        "model": "meta-llama/llama-3.3-70b-instruct",
                        "messages": messages,
                        "temperature": temperature,
                        "max_tokens": 260,
                    },
                )
                if r.status_code == 200:
                    self.active_backend = "OpenRouter Cloud"
                    content = r.json()["choices"][0]["message"]["content"]
                    return _extract_json(content)
            except Exception as e:
                print(f"[LLMRouter] OpenRouter error: {e}")

        return {"speech": "Связь с нейросетью временно недоступна.", "action": ""}
