"""Contract & regression tests for vicemind (Python <-> Luau parity, parser, router, hygiene)."""
from __future__ import annotations

import asyncio
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "engine"))

from config import EngineConfig
from game_bridge import GameBridge
from llm_router import LLMRouter
from modules import ALLOWED_ACTIONS, ViceMindEngine


class DummyVoice:
    last_tts_backend = "test"
    _cloned_voices_cache: list[str] = []

    async def speak(self, *args, **kwargs):
        return None


class TestContractAndRegressions(unittest.TestCase):
    def test_python_luau_action_parity(self) -> None:
        luau = (ROOT / "scripts" / "vicemind_world.luau").read_text(encoding="utf-8")
        luau_actions = set(re.findall(r'act\s*==\s*"([a-z0-9_]+)"', luau))
        missing_in_luau = ALLOWED_ACTIONS - luau_actions
        missing_in_python = luau_actions - ALLOWED_ACTIONS
        self.assertEqual(missing_in_luau, set(), f"Actions in Python missing from Luau: {missing_in_luau}")
        self.assertEqual(missing_in_python, set(), f"Actions in Luau missing from Python: {missing_in_python}")

    def test_fast_parser_commands_and_no_casual_hijack(self) -> None:
        cfg = EngineConfig()
        eng = ViceMindEngine(cfg, LLMRouter(cfg), DummyVoice(), GameBridge("http://127.0.0.1:1"))  # type: ignore[arg-type]

        # Specific weapons (jerrycan / grenade)
        res_can = eng._fast_parse_command("дай канистру с бензином")
        self.assertIsNotNone(res_can)
        self.assertEqual(res_can[0], "give_weapon")
        self.assertEqual(res_can[1]["weapon"], "petrolcan")

        # Negative money
        res_money = eng._fast_parse_command("убери 500 тысяч долларов")
        self.assertIsNotNone(res_money)
        self.assertEqual(res_money[0], "add_money")
        self.assertEqual(res_money[1]["amount"], -500_000)

        # Helicopter & parachute
        self.assertEqual(eng._fast_parse_command("сбей вертолёт")[0], "destroy_heli")
        self.assertEqual(eng._fast_parse_command("открой парашют")[0], "open_parachute")

        # Casual speech MUST NOT be hijacked by time/weapon rules
        self.assertIsNone(eng._fast_parse_command("доброе утро Карлос как дела"))
        self.assertIsNone(eng._fast_parse_command("слушай в этом районе лучше не светить стволом"))

    def test_llm_router_selects_tiers(self) -> None:
        cfg = EngineConfig(
            model_game_fast="fast-9b",
            model_game_deep="deep-12b",
            model_heavy_abliterated="heavy-14b",
        )
        router = LLMRouter(cfg)
        router.available_models = ["fast-9b", "deep-12b", "heavy-14b"]
        self.assertEqual(router._select_ollama_model("fast"), "fast-9b")
        self.assertEqual(router._select_ollama_model("deep"), "deep-12b")
        self.assertEqual(router._select_ollama_model("heavy"), "heavy-14b")

    def test_game_bridge_does_not_mask_offline_errors(self) -> None:
        bridge = GameBridge("http://127.0.0.1:1")
        res = asyncio.run(bridge.send_action("recruit_nearest_npc", {"name": "Rico"}))
        self.assertFalse(res["ok"])
        self.assertFalse(res["live"])
        self.assertEqual(bridge.sim_state["companions"], 1)

    def test_repo_hygiene_no_hardcoded_personal_paths_or_lan_ips(self) -> None:
        tracked = [
            ROOT / "bridge" / "src" / "lib.rs",
            ROOT / "scripts" / "vicemind_world.luau",
            ROOT / "engine" / "config.py",
            ROOT / "engine" / "app.py",
            ROOT / "engine" / "game_bridge.py",
            ROOT / "engine" / "llm_router.py",
            ROOT / "engine" / "modules.py",
            ROOT / "engine" / "voice_io.py",
            ROOT / "gpu_tts_server" / "server.py",
        ]
        forbidden_patterns = (
            re.compile(r"[A-Za-z]:\\Users\\[^\\\s\"']+"),
            re.compile(r"\b172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+\b"),
            re.compile(r"secrets_cli\.py"),
        )
        for path in tracked:
            content = path.read_text(encoding="utf-8")
            for pat in forbidden_patterns:
                m = pat.search(content)
                self.assertIsNone(m, f"Forbidden hardcoded pattern '{pat.pattern}' found in {path.name}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
