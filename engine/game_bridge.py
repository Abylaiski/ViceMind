"""HTTP bridge client to native vicemind_bridge.asi (127.0.0.1:9966) with Simulator fallback."""
from __future__ import annotations

from typing import Any

import httpx


class GameBridge:
    def __init__(self, url: str = "http://127.0.0.1:9966") -> None:
        self.url = url.rstrip("/")
        self.live_connected: bool = False
        self._client = httpx.AsyncClient(timeout=2.0, trust_env=False)
        self.sim_state: dict[str, Any] = {
            "connected": False,
            "simulated": True,
            "x": 142.5,
            "y": -418.2,
            "z": 14.1,
            "health": 200,
            "wanted_level": 0,
            "in_vehicle": True,
            "speed_kmh": 95,
            "heading": "NE",
            "vehicle_health": 98,
            "hour": 22,
            "minute": 30,
            "companions": 0,
            "hostiles": 0,
            "director_npcs": 0,
            "mission": "",
        }
        self.action_log: list[dict[str, Any]] = []

    async def get_state(self) -> dict[str, Any]:
        try:
            r = await self._client.get(f"{self.url}/state")
            if r.status_code == 200:
                data = r.json()
                if data.get("connected"):
                    self.live_connected = True
                    data["simulated"] = False
                    return data
        except Exception:
            pass
        self.live_connected = False
        return dict(self.sim_state)

    async def send_action(
        self,
        action: str,
        args: dict[str, Any] | None = None,
        subtitle: str = "",
        duration_ms: int = 6000,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "action": action,
            "args": args or {},
            "subtitle": subtitle,
            "duration_ms": duration_ms,
        }
        self.action_log.append(payload)
        self.action_log = self.action_log[-40:]

        # Update simulator state when offline
        if not self.live_connected:
            if action == "clear_wanted":
                self.sim_state["wanted_level"] = 0
            elif action == "set_wanted":
                self.sim_state["wanted_level"] = int((args or {}).get("level", 2))
            elif action == "set_time":
                self.sim_state["hour"] = int((args or {}).get("hour", 12))
            elif action in ("spawn_companion", "recruit_nearest_npc"):
                self.sim_state["companions"] = self.sim_state.get("companions", 0) + 1
            elif action == "spawn_hostiles":
                cnt = int((args or {}).get("count", 2))
                self.sim_state["hostiles"] = self.sim_state.get("hostiles", 0) + cnt
                self.sim_state["director_npcs"] = self.sim_state.get("director_npcs", 0) + cnt
                self.sim_state["mission"] = str((args or {}).get("title", "Event"))
            elif action == "clear_ai_npcs":
                self.sim_state["companions"] = 0
                self.sim_state["hostiles"] = 0
                self.sim_state["director_npcs"] = 0
                self.sim_state["mission"] = ""

        try:
            r = await self._client.post(f"{self.url}/action", json=payload)
            if r.status_code == 200:
                self.live_connected = True
                return {"ok": True, "live": True, "payload": payload}
            self.live_connected = False
            return {"ok": False, "live": False, "error": f"HTTP {r.status_code}", "payload": payload}
        except Exception as e:
            self.live_connected = False
            return {"ok": False, "live": False, "simulated": True, "error": str(e), "payload": payload}
