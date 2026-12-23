"""All 4 ViceMind AI Modules:
1. UncensoredNPCModule   — Living street NPCs & companions (Voice-to-Action)
2. PoliceDispatchModule  — Live Vice City / Leonida Police Radio Scanner
3. AIDirectorModule      — Dynamic open-world crime event / heist director
4. VoiceCommanderModule  — Natural-language voice-to-native RAGE 9 tool calling
"""
from __future__ import annotations

import asyncio
import re
import time
from typing import Any

from config import EngineConfig
from game_bridge import GameBridge
from llm_router import LLMRouter
from voice_io import VoiceEngine

ALLOWED_ACTIONS: frozenset[str] = frozenset({
    "subtitle", "set_weather", "set_time", "pause_clock", "set_time_scale",
    "trigger_lightning", "wind_speed", "clear_area", "add_money", "give_loadout",
    "give_weapon", "refill_ammo", "infinite_ammo", "explosive_ammo", "fire_ammo",
    "damage_multiplier", "heal_player", "clean_player", "god_mode", "invisible",
    "ignore_player", "run_speed", "drunk_mode", "super_player", "no_gravity",
    "teleport_waypoint", "clear_wanted", "set_wanted", "repair_vehicle",
    "clean_vehicle", "boost_vehicle", "refuel_vehicle", "fill_nitro",
    "vehicle_god", "vehicle_gravity", "vehicle_lights", "vehicle_lock",
    "explode_vehicle", "water_level", "traffic_mode", "open_parachute",
    "destroy_heli", "recruit_nearest_npc", "spawn_companion", "spawn_hostiles",
    "summon_squad", "squad_hold", "autopilot_waypoint", "autopilot_cruise",
    "autopilot_stop", "enter_nearest_vehicle", "emp_blast", "riot_mode",
    "phone_sms", "incoming_call", "check_balance", "airstrike",
    "skydive_launch", "bullet_time", "visual_filter",
    "npc_behavior", "clear_ai_npcs",
})

COMMAND_INTENT_VERBS = (
    "включ", "выключ", "отключ", "став", "постав", "установ", "сделай", "выдай",
    "дай", "добав", "убер", "сним", "снят", "сброс", "очист", "чист", "почин",
    "заправ", "телепорт", "взорв", "сбей", "заспавн", "найм", "заверб", "пришл",
    "позов", "пополн", "вылеч", "переключ", "поменяй", "открой", "закрой",
    "замороз", "размороз", "замедл", "ускор", "спиш",
)

COMMANDER_SYSTEM = """Ты — строгий роутер команд и голосовой AI-командир внутри открытого мира (Vice City / Leonida).
ПРАВИЛА МАРШРУТИЗАЦИИ (проверяй строго по порядку!):
1) Если в реплике игрока есть просьба изменить мир/игру (погода, время, деньги, патроны/оружие/канистра, ремонт/буст тачки, снять/дать копов, сбить вертолёт, парашют, вылечить/броня, заспавнить напарника/охранника, убрать NPC, замедлить время, молния) — верни "route": "commander" и ТОЛЬКО action из списка ниже!
ВАЖНО: НИКОГДА не выдумывай новые action! Если игрок просит чит, которого нет в списке ниже (например, спавн вертолёта, машины или конкретной одежды/маски), верни {"route": "commander", "action": "subtitle", "args": {}, "speech": "Спавн транспорта и одежды пока недоступен в VISE"}. Если фраза похожа на случайный шум или обычный разговор — верни "route": "npc".
2) Если игрок просит миссию, движ, событие, засаду или ограбление — верни {"route": "director", "action": "", "args": {}, "speech": ""}.
3) ТОЛЬКО если это обычный разговор с персонажем без команд управления игрой — верни {"route": "npc", "action": "", "args": {}, "speech": ""}.

Доступные команды (action + args):
- set_weather: {"weather": "sun"|"clear"|"extrasunny"|"cloudy"|"overcast"|"rain"|"thunderstorm"|"hurricane"|"foggy"|"snow"}
- set_time: {"hour": 0..23, "minute": 0..59}
- pause_clock: {"paused": true|false} (остановить/запустить время суток)
- set_time_scale: {"scale": 0.25..1.0} (слоу-мо / обычная скорость)
- trigger_lightning: {}
- wind_speed: {"speed": 0..35} (ураганный ветер / штиль)
- clear_area: {"radius": 80} (очистить район вокруг от машин/трупов/копов)
- add_money: {"amount": -100000000..100000000, "account": "wallet"|"bank"|"stash"} (добавить/списать наличные, банковский счёт BuckMe или тайник)
- refill_ammo: {} (пополнить все патроны и гранаты/взрывчатку)
- give_loadout: {} (выдать комплект оружия)
- give_weapon: {"weapon": "petrolcan"|"grenade"|"molotov"|"pistol"|"smg"|"shotgun"|"rifle"|"carbine"|"sniper"|"rpg"|"bat"|"knife", "ammo": 100}
- infinite_ammo: {"enabled": true|false}
- explosive_ammo: {"enabled": true|false}
- fire_ammo: {"enabled": true|false}
- damage_multiplier: {"mult": 1.0..15.0} (ваншот / мега-урон / обычный урон)
- heal_player: {} (здоровье + броня 100%)
- clean_player: {} (очистить игрока и одежду от крови, грязи, влаги)
- god_mode: {"enabled": true|false} (бессмертие / режим бога)
- invisible: {"enabled": true|false} (невидимость)
- ignore_player: {"enabled": true|false} (полиция и NPC игнорируют игрока)
- run_speed: {"mult": 1.0..2.0} (быстрый бег / обычный бег)
- drunk_mode: {"enabled": true|false} (опьянение / протрезветь)
- super_player: {"enabled": true|false} (стамина, анти-рэгдолл, ремень, не тонет)
- no_gravity: {"enabled": true|false} (невесомость / вернуть гравитацию)
- teleport_waypoint: {} (телепорт на метку)
- open_parachute: {} (открыть парашют)
- destroy_heli: {} (сбить ближайший вертолёт)
- clear_wanted: {}
- set_wanted: {"level": 1..6}
- repair_vehicle: {}
- clean_vehicle: {} (помыть и перевернуть машину)
- boost_vehicle: {"kmh": 60..140}
- refuel_vehicle: {}
- fill_nitro: {}
- vehicle_god: {"enabled": true|false} (неуязвимая машина + пуленепробиваемые шины)
- vehicle_gravity: {"enabled": true|false}
- vehicle_lights: {"enabled": true|false}
- vehicle_lock: {"locked": true|false}
- explode_vehicle: {}
- water_level: {"offset": 0.0..20.0} (цунами / вернуть воду)
- traffic_mode: {"mode": "normal"|"ghost"|"chaos"}
- recruit_nearest_npc: {"name": "Рико", "armed": true}
- summon_squad: {} (телепортировать всю охрану к игроку и следовать за ним)
- squad_hold: {} (охрана держит позицию)
- npc_behavior: {"behavior": "attack"|"flee"|"wander"} (приказ охране атаковать врагов)
- autopilot_waypoint: {} (автопилот везёт машину на метку на карте)
- autopilot_cruise: {} (автопилот катается по городу)
- autopilot_stop: {} (отключить автопилот)
- enter_nearest_vehicle: {} (мгновенно сесть за руль ближайшей уличной машины)
- emp_blast: {} (ЭМ-импульс: глушит и отбрасывает ближайшие машины/копов)
- phone_sms: {"contact": "director"|"squad"|"police", "text": "текст SMS"} (отправить реальное SMS в телефон игрока)
- incoming_call: {"contact": "director"|"squad"} (входящий звонок на телефон от связного/охраны)
- check_balance: {} (показать реальный баланс наличных, BuckMe и тайника)
- airstrike: {} (авиаудар по метке на карте или по активным врагам)
- skydive_launch: {} (подбросить героя на +180м для прыжка с парашютом)
- bullet_time: {"enabled": true|false} (тактическое замедление боя 0.28x + хил)
- visual_filter: {"preset": "neon"|"night"|"retro"|"noir"|"clear"} (кинофильтр картинки)
- riot_mode: {} (уличный бунт: вооружает прохожих вокруг)
- clear_ai_npcs: {}

Отвечай СТРОГО валидным JSON:
{"route": "commander"|"npc"|"director", "action": "...", "args": {...}, "speech": "короткое подтверждение до 8 слов по-русски"}"""

NPC_SYSTEM = """Ты — персонаж улиц Вайс-Сити (открытый мир Леониды — атмосфера Майами: жара, криминал, тачки, картели, копы).
ПРАВИЛА СТИЛЯ (СТРОГО):
- Говори естественно, коротко и хлёстко (1 предложение, 6–16 слов), как в живой озвучке криминальных фильмов Тарантино и Гая Ричи.
- НИКАКОЙ книжной дичи, пафоса, странных выдуманных слов («донжуанство», «сражаемся на асфальте», «сэр», «браток», «товарищ»).
- Используй живую разговорную речь, лёгкий мат допустим к месту, без корпоративной цензуры и морали.
- Имена в духе Вайс-Сити: Карлос, Мэнни, Диего, Маркус, Элена, Камила, Роза.

Примеры ИДЕАЛЬНЫХ реплик:
- «Чёрт, копы уже на хвосте, жми в пол, иначе нас тут закроют!»
- «Слушай, в этом районе лучше не светить стволом, давай в тачку.»
- «Неплохо идём, только сверни на Оушен-Драйв, там проще оторваться.»
- «Ладно, прикрою тебя, но доля пополам, без фокусов.»

Доступное действие в движке (одно или пусто):
- "" (просто разговор — используй в 95% случаев)
- "recruit_nearest_npc" (пойти с игроком напарником, args: {"name": "Карлос", "armed": true})
- "npc_behavior" (args: {"behavior": "attack"|"flee"|"wander"})

Отвечай СТРОГО валидным JSON:
{"speaker": "имя", "speech": "1 короткая живая фраза", "action": "", "args": {}}"""

POLICE_SYSTEM = """Ты — диспетчер полиции Вайс-Сити (VCPD, штат Леонида) в открытом мире.
Стиль: сухая, напряжённая, реалистичная полицейская рация на чистом русском (12–20 слов).
Используй коды 10-4, 10-31, 10-80, называй стороны света по-русски (на север, на юг, на восток, на запад), НИКАКОГО «на Норт» и никаких сырых координат.
Пример: «Всем постам, 10-80! Подозреваемый уходит на север, скорость 110, три звезды — запрашиваю перехват.»
Отвечай СТРОГО валидным JSON:
{"speech": "текст сводки для рации"}"""

DIRECTOR_SYSTEM = """Ты — связной-информатор в Вайс-Сити (Леонида).
Придумай короткую, приземлённую криминальную наводку рядом с игроком (сорвать сделку картеля, перехватить курьера, отбить точку, засада банды).
Стиль: короткий звонок по рации, 1–2 хлёсткие фразы без воды и без цифр координат — просто скажи, что точка уже на GPS.
Отвечай СТРОГО валидным JSON:
{"title": "название до 4 слов", "speech": "1-2 короткие фразы по рации", "hostile_count": 2, "distance": 26}"""

RADIO_NEWS_SYSTEM = """Ты — едкий, саркастичный ведущий срочных новостей Leonida News Radio в сатирическом стиле.
Сгенерируй ОДИН короткий выпуск (18–28 слов на чистом русском) про похождения игрока в Вайс-Сити — с едкой сатирой.
Отвечай СТРОГО валидным JSON:
{"speech": "текст выпуска новостей"}"""


class ViceMindEngine:
    def __init__(self, cfg: EngineConfig, llm: LLMRouter, voice: VoiceEngine, bridge: GameBridge) -> None:
        self.cfg = cfg
        self.llm = llm
        self.voice = voice
        self.bridge = bridge
        self.npc_histories: dict[str, list[dict[str, str]]] = {}
        self.feed: list[dict[str, Any]] = []
        self._last_wanted: int = 0
        self._last_police_ts: float = 0.0
        self._last_director_ts: float = time.time()

    def _push_feed(self, module: str, speaker: str, text: str, action: str = "") -> dict[str, Any]:
        item = {
            "ts": time.strftime("%H:%M:%S"),
            "module": module,
            "speaker": speaker,
            "text": text,
            "action": action,
        }
        self.feed.append(item)
        self.feed = self.feed[-60:]
        return item

    @staticmethod
    def _parse_ru_amount(t: str) -> int:
        """Parse Russian spoken amounts: '2 миллиона', '2,5 млн', 'полмиллиона', '500 тысяч', '100 000'."""
        if "полмиллиона" in t or "пол миллиона" in t or "полляма" in t:
            return 500_000
        if "полтора миллиона" in t or "полтора млн" in t or "полтора ляма" in t:
            return 1_500_000

        mult = 1
        if any(w in t for w in ("миллиард", "млрд")):
            mult = 1_000_000_000
        elif any(w in t for w in ("миллион", "млн", "лям")):
            mult = 1_000_000
        elif any(w in t for w in ("тысяч", "тыс", "косар", "к ")):
            mult = 1_000

        # Match decimal or integer digits (e.g. "2,5", "2.5", "2", "500 000")
        m = re.search(r"(\d+(?:[.,]\d+)?)", t)
        if m:
            raw_num = m.group(1).replace(",", ".")
            if mult > 1:
                return int(round(float(raw_num) * mult))
            # Check for space-separated big integer like "100 000"
            m_big = re.search(r"(\d[\d\s]{1,10}\d)", t)
            if m_big:
                return int(re.sub(r"\s+", "", m_big.group(1)))
            return int(float(raw_num))

        word_nums = {
            "один": 1, "одна": 1, "одну": 1,
            "два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5,
            "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10,
            "пятнадцать": 15, "двадцать": 20, "пятьдесят": 50,
            "сто": 100, "двести": 200, "триста": 300, "пятьсот": 500,
        }
        for word, val in word_nums.items():
            if re.search(rf"\b{word}\b", t):
                return val * mult

        if mult > 1:
            return mult
        return 5000

    def _fast_parse_command(self, text: str) -> tuple[str, dict[str, Any], str] | None:
        """Instant 0ms deterministic Russian voice command parser (100% reliable, bypasses LLM)."""
        t = text.lower().strip()

        # Wanted level
        if any(w in t for w in ("розыск", "коп", "полиц", "звезд", "звёзд", "ориентировк")):
            if any(w in t for w in ("убер", "сним", "снят", "очист", "чист", "сброс", "ноль", "0", "отключ", "выключ", "избав", "отстан")):
                return ("clear_wanted", {}, "Розыск полностью снят!")
            m = re.search(r"([1-6])", t)
            if m and any(w in t for w in ("дай", "постав", "включ", "добав")):
                lvl = int(m.group(1))
                return ("set_wanted", {"level": lvl}, f"Выставлено {lvl} звёзд розыска!")

        # Money (+ / -, wallet / BuckMe bank / stash)
        if any(w in t for w in ("доллар", "денег", "деньг", "бабл", "кэш", "бакс", "счет", "счёт", "баланс", "миллион", "млн", "лям", "buckme", "бакми", "бак ми", "банк", "карт")):
            amt = self._parse_ru_amount(t)
            amt_fmt = f"{amt:,}".replace(",", " ")
            acc = "wallet"
            acc_label = ""
            if any(w in t for w in ("buckme", "бакми", "бак ми", "банк", "карт", "на счет", "на счёт", "со счет", "со счёт")):
                acc = "bank"
                acc_label = " на счёт BuckMe"
            elif any(w in t for w in ("тайник", "сейф", "дома")):
                acc = "stash"
                acc_label = " в тайник"
            if any(w in t for w in ("убер", "спиш", "забер", "минус", "отним", "сним")):
                return ("add_money", {"amount": -amt, "account": acc}, f"Списано {amt_fmt} долларов{acc_label}!")
            return ("add_money", {"amount": amt, "account": acc}, f"Добавлено {amt_fmt} долларов{acc_label}!")

        # Weather
        weather_map = [
            (("гроз", "шторм"), "thunderstorm", "Включаю грозу!"),
            (("ураган",), "hurricane", "Включаю ураган!"),
            (("дожд", "ливень"), "rain", "Включаю дождь!"),
            (("туман",), "foggy", "Включаю туман!"),
            (("снег",), "snow", "Включаю снег!"),
            (("облач", "пасмур"), "overcast", "Ставлю пасмурную погоду!"),
            (("солнц", "ясн", "чистое небо"), "extrasunny", "Ставлю солнечную погоду!"),
        ]
        for keys, wval, msg in weather_map:
            if any(k in t for k in keys):
                return ("set_weather", {"weather": wval}, msg)
        if "молни" in t:
            return ("trigger_lightning", {}, "Удар молнии!")

        # Time of day (require command verb or very short utterance to avoid hijacking casual speech like "доброе утро")
        has_cmd_verb = any(v in t for v in COMMAND_INTENT_VERBS) or len(t.split()) <= 2
        if has_cmd_verb and any(w in t for w in ("полноч", "ночь", "ночн")):
            return ("set_time", {"hour": 0, "minute": 0}, "Ставлю полночь!")
        if has_cmd_verb and any(w in t for w in ("рассвет", "утро", "утра")) and "добр" not in t:
            return ("set_time", {"hour": 7, "minute": 0}, "Ставлю утро!")
        if has_cmd_verb and any(w in t for w in ("закат", "вечер")) and "добр" not in t:
            return ("set_time", {"hour": 19, "minute": 30}, "Ставлю вечер!")
        if any(w in t for w in ("полдень", "день", "дневн")) and any(w in t for w in ("став", "установ", "сделай", "включ")):
            return ("set_time", {"hour": 13, "minute": 0}, "Ставлю день!")

        # Specific weapons (including jerrycan / petrolcan)
        weapon_map = [
            (("канистр", "бензин"), "petrolcan", 100, "Выдана канистра с бензином!"),
            (("молотов", "коктейл"), "molotov", 10, "Выданы коктейли Молотова!"),
            (("рпг", "гранатомет", "гранатомёт", "базук"), "rpg", 20, "Выдан гранатомёт РПГ!"),
            (("снайпер", "винтовк"), "sniper", 120, "Выдана снайперская винтовка!"),
            (("дробовик", "помпов"), "shotgun", 120, "Выдан дробовик!"),
            (("автомат", "калаш", "карабин"), "rifle", 300, "Выдан автомат!"),
            (("пистолет",), "pistol", 150, "Выдан пистолет!"),
            (("бит",), "bat", 1, "Выдана бита!"),
            (("нож",), "knife", 1, "Выдан нож!"),
        ]
        if any(v in t for v in ("дай", "выдай", "добав", "хочу", "возьми")):
            for wkeys, wid, wammo, wmsg in weapon_map:
                if any(k in t for k in wkeys):
                    return ("give_weapon", {"weapon": wid, "ammo": wammo}, wmsg)
            if "гранат" in t and "пополн" not in t:
                return ("give_weapon", {"weapon": "grenade", "ammo": 15}, "Выданы гранаты!")

        # Ammo, grenades & combat cheats
        if "бесконеч" in t and any(w in t for w in ("патрон", "боезапас", "пул")):
            on = not any(w in t for w in ("выкл", "откл", "убер"))
            return ("infinite_ammo", {"enabled": on}, "Бесконечные патроны включены!" if on else "Бесконечные патроны выключены.")
        if "разрывн" in t:
            on = not any(w in t for w in ("выкл", "откл", "убер"))
            return ("explosive_ammo", {"enabled": on}, "Разрывные пули включены!" if on else "Разрывные пули выключены.")
        if "огнен" in t and any(w in t for w in ("пул", "патрон")):
            on = not any(w in t for w in ("выкл", "откл", "убер"))
            return ("fire_ammo", {"enabled": on}, "Огненные пули включены!" if on else "Огненные пули выключены.")
        if any(w in t for w in ("ваншот", "мега урон", "супер урон", "увеличь урон")):
            return ("damage_multiplier", {"mult": 10.0}, "Ваншот-режим включён — урон x10!")
        if "урон" in t and any(w in t for w in ("обычн", "верн", "норм", "выкл")):
            return ("damage_multiplier", {"mult": 1.0}, "Обычный урон восстановлен.")
        if any(w in t for w in ("выдай оруж", "дай оруж", "арсенал", "комплект оруж")) or (has_cmd_verb and "ствол" in t):
            return ("give_loadout", {}, "Выдан боевой комплект оружия!")
        if any(w in t for w in ("патрон", "боезапас", "гранат", "взрывчат", "динамит", "ракет", "бомб")):
            return ("refill_ammo", {}, "Все патроны и гранаты пополнены!")

        # Time freeze / slow-mo
        if any(w in t for w in ("замороз", "останов")) and "врем" in t:
            return ("pause_clock", {"paused": True}, "Время суток заморожено!")
        if any(w in t for w in ("запуст", "размороз", "верн")) and "врем" in t:
            return ("pause_clock", {"paused": False}, "Ход времени восстановлен.")
        if any(w in t for w in ("замедл", "слоумо", "слоу-мо", "слоу мо")):
            return ("set_time_scale", {"scale": 0.35}, "Замедление времени включено!")
        if any(w in t for w in ("нормальн", "обычн")) and "скорост" in t:
            return ("set_time_scale", {"scale": 1.0}, "Обычная скорость времени.")

        # Vehicle
        if any(w in t for w in ("взорв", "самоуничтож")) and any(w in t for w in ("машин", "тачк", "авто")):
            return ("explode_vehicle", {}, "Подрываю машину!")
        if any(w in t for w in ("неуязвим", "бессмерт", "пуленепробив")) and any(w in t for w in ("машин", "тачк", "авто", "шин", "колес")):
            on = not any(w in t for w in ("выкл", "откл", "убер"))
            return ("vehicle_god", {"enabled": on}, "Машина неуязвима, шины не пробиваются!" if on else "Неуязвимость машины выключена.")
        if any(w in t for w in ("помой", "переверн")) and any(w in t for w in ("машин", "тачк", "авто")):
            return ("clean_vehicle", {}, "Машина вымыта и поставлена на колёса!")
        if "фар" in t:
            on = not any(w in t for w in ("выкл", "откл", "погас"))
            return ("vehicle_lights", {"enabled": on}, "Фары включены!" if on else "Фары выключены.")
        if "двер" in t and any(w in t for w in ("закр", "заблок", "откр", "разблок")):
            locked = any(w in t for w in ("закр", "заблок"))
            return ("vehicle_lock", {"locked": locked}, "Двери машины заблокированы!" if locked else "Двери машины открыты.")
        if any(w in t for w in ("почин", "ремонт", "отремонт")):
            return ("repair_vehicle", {}, "Машина починена!")
        if any(w in t for w in ("заправ", "полный бак")):
            return ("refuel_vehicle", {}, "Бак заправлен на 100%!")
        if "нитро" in t:
            return ("fill_nitro", {}, "Нитро заряжено на 100%!")
        if any(w in t for w in ("ускор", "буст", "поддай газ", "втапл")):
            return ("boost_vehicle", {"kmh": 90}, "Ускорение!")

        # Player clean / god / invisible / ignore / speed / drunk / gravity / parachute / heal / teleport
        if any(w in t for w in ("чист", "отмой", "помой", "убери кров", "убери гряз")) and any(w in t for w in ("игрок", "одежд", "персонаж", "меня", "кров", "гряз", "себя")):
            return ("clean_player", {}, "Персонаж и одежда очищены от крови и грязи!")
        if "парашют" in t:
            return ("open_parachute", {}, "Открываю парашют!")
        if any(w in t for w in ("бессмерт", "режим бога", "годмод", "год мод", "неуязвим")):
            on = not any(w in t for w in ("выкл", "откл", "убер"))
            return ("god_mode", {"enabled": on}, "Режим бога включён!" if on else "Режим бога выключен.")
        if "невидим" in t:
            on = not any(w in t for w in ("выкл", "откл", "убер"))
            return ("invisible", {"enabled": on}, "Невидимость включена!" if on else "Невидимость выключена.")
        if "стань видим" in t or "верни видим" in t:
            return ("invisible", {"enabled": False}, "Ты снова видимый.")
        if any(w in t for w in ("игнор", "не замеча", "режим призрак")):
            on = not any(w in t for w in ("выкл", "откл", "убер"))
            return ("ignore_player", {"enabled": on}, "Полиция и NPC тебя игнорируют!" if on else "Тебя снова замечают.")
        if any(w in t for w in ("быстрый бег", "супер скорост", "быстрей бег", "ускорь бег")):
            return ("run_speed", {"mult": 1.65}, "Супер-скорость бега включена!")
        if "обычный бег" in t or ("верн" in t and "бег" in t):
            return ("run_speed", {"mult": 1.0}, "Обычная скорость бега.")
        if any(w in t for w in ("пьян", "напей", "опьянен")):
            return ("drunk_mode", {"enabled": True}, "Пьяный режим включён!")
        if any(w in t for w in ("трезв", "протрезв")):
            return ("drunk_mode", {"enabled": False}, "Полностью трезв!")
        if any(w in t for w in ("невесомост", "отключи гравитац", "убери гравитац", "лунная гравитац")):
            return ("no_gravity", {"enabled": True}, "Гравитация отключена!")
        if any(w in t for w in ("верни гравитац", "включи гравитац")):
            return ("no_gravity", {"enabled": False}, "Гравитация восстановлена.")
        if any(w in t for w in ("вылеч", "хил", "здоров", "брон")):
            return ("heal_player", {}, "Здоровье и броня восстановлены!")
        if "телепорт" in t or ("метк" in t and "перенес" in t):
            return ("teleport_waypoint", {}, "Телепортирую на метку!")
        if "супер" in t and any(w in t for w in ("режим", "персонаж", "силу", "стами")):
            on = not any(w in t for w in ("выкл", "откл"))
            return ("super_player", {"enabled": on}, "Супер-режим включён!" if on else "Супер-режим выключен.")

        # World chaos / tsunami / wind / clear area / anti-heli / NPCs
        if any(w in t for w in ("вертол", "вертушк", "вертолёт")) or ("сбей" in t and any(w in t for w in ("неб", "воздух", "коп", "полиц"))):
            return ("destroy_heli", {}, "Сбиваю вертолёт!")
        if any(w in t for w in ("очисти район", "очисти всё вокруг", "очисти все вокруг", "очисти улиц", "убери всё вокруг")):
            return ("clear_area", {"radius": 80.0}, "Район вокруг полностью очищен!")
        if any(w in t for w in ("сильный ветер", "ураганный ветер", "включи ветер")):
            return ("wind_speed", {"speed": 25.0}, "Включаю штормовой ветер!")
        if "штиль" in t or ("убер" in t and "ветер" in t):
            return ("wind_speed", {"speed": 0.0}, "Полный штиль.")
        if any(w in t for w in ("цунами", "затоп", "потоп")):
            return ("water_level", {"offset": 10.0}, "Поднимаю уровень воды — цунами!")
        if "вод" in t and any(w in t for w in ("верн", "норм", "убер", "сброс")):
            return ("water_level", {"offset": 0.0, "beaufort": 1}, "Уровень воды возвращён в норму.")
        if "пустой город" in t or ("убер" in t and "машин" in t and "люд" in t):
            return ("traffic_mode", {"mode": "ghost"}, "Включаю пустой город!")
        if "хаос" in t and any(w in t for w in ("дорог", "трафик", "город")):
            return ("traffic_mode", {"mode": "chaos"}, "Включаю хаос-трафик!")
        if "трафик" in t and any(w in t for w in ("верн", "обычн", "норм")):
            return ("traffic_mode", {"mode": "normal"}, "Обычный трафик восстановлен.")
        if any(w in t for w in ("убери всех npc", "удали всех npc", "очисти npc", "отпусти охран", "убери охран")):
            return ("clear_ai_npcs", {}, "Все AI-персонажи и метки убраны.")
        if any(w in t for w in ("охрана ко мне", "охранники ко мне", "телохранители ко мне", "отряд ко мне", "за мной")) and any(w in t for w in ("охран", "телохран", "телехран", "отряд", "напарн", "ко мне", "за мной")):
            return ("summon_squad", {}, "Подтягиваю всю охрану к тебе!")
        if any(w in t for w in ("охрана стой", "держи позиц", "стой на месте", "ждите здесь", "охрана жди")):
            return ("squad_hold", {}, "Охрана держит позицию!")
        if any(w in t for w in ("в атаку", "атакуй", "огонь по врагам", "убей врагов", "разнеси их", "прикрой")):
            return ("npc_behavior", {"behavior": "attack"}, "Охрана переходит в атаку!")
        if any(w in t for w in ("стоп автопилот", "отключи автопилот", "выключи автопилот", "останови автопилот")):
            return ("autopilot_stop", {}, "Автопилот отключён, управление у тебя.")
        if "автопилот" in t and any(w in t for w in ("метк", "маршрут", "точк")):
            return ("autopilot_waypoint", {}, "Автопилот ведёт машину на метку!")
        if any(w in t for w in ("вези на метку", "езжай на метку", "доедь до метки")):
            return ("autopilot_waypoint", {}, "Автопилот ведёт машину на метку!")
        if any(w in t for w in ("автопилот", "круиз", "катайся по городу")):
            return ("autopilot_cruise", {}, "Включаю круиз-автопилот по Vice City!")
        if any(w in t for w in ("ближайшую машин", "ближайшую тачк", "сядь в машин", "угони тачк", "угони машин")):
            return ("enter_nearest_vehicle", {}, "Сажусь в ближайшую машину!")
        if any(w in t for w in ("эм импульс", "эм-импульс", "эми ", "разбросай машин", "выруби копов вокруг", "импульс")):
            return ("emp_blast", {}, "ЭМ-импульс активирован!")
        if any(w in t for w in ("сколько денег", "покажи баланс", "проверь баланс", "мой баланс", "баланс сч")):
            return ("check_balance", {}, "Проверяю баланс наличных, BuckMe и тайника!")
        if any(w in t for w in ("позвони мне", "входящий звонок", "пусть позвонит", "звонок от связного")):
            return ("incoming_call", {"contact": "director"}, "Входящий вызов от Карлоса на твой телефон!")
        if any(w in t for w in ("пришли смс", "отправь смс", "напиши смс", "сообщение в телефон")):
            return ("phone_sms", {"contact": "director", "text": "Карлос на связи. Точки в городе активны — скажи «дай контракт»."}, "Отправил SMS от Карлоса в телефон!")
        if any(w in t for w in ("авиаудар", "орбитальный удар", "накрой точку", "бомбардировк", "удар с воздуха")):
            return ("airstrike", {}, "Наношу тактический авиаудар по цели!")
        if any(w in t for w in ("скайдайв", "подбрось в небо", "прыжок с неба", "взлететь высоко")):
            return ("skydive_launch", {}, "Запускаю тебя на 180 метров — готовь парашют!")
        if any(w in t for w in ("буллет тайм", "булет тайм", "режим матрицы", "матрица")):
            on = not any(w in t for w in ("выкл", "откл", "убер"))
            return ("bullet_time", {"enabled": on}, "Режим Bullet-Time включён!" if on else "Обычная скорость времени.")
        if any(w in t for w in ("фильтр неон", "неоновый фильтр", "киберпанк фильтр")):
            return ("visual_filter", {"preset": "neon"}, "Включаю неоновый фильтр!")
        if any(w in t for w in ("нуар фильтр", "фильтр нуар", "черно белый", "чёрно белый")):
            return ("visual_filter", {"preset": "noir"}, "Включаю нуар-фильтр!")
        if any(w in t for w in ("ретро фильтр", "фильтр ретро", "винтаж")):
            return ("visual_filter", {"preset": "retro"}, "Включаю ретро-фильтр!")
        if any(w in t for w in ("убери фильтр", "обычный экран", "сбрось фильтр", "выключи фильтр")):
            return ("visual_filter", {"preset": "clear"}, "Обычная картинка восстановлена.")
        if any(w in t for w in ("бунт", "уличная война", "беспорядк", "вооружи прохож")):
            return ("riot_mode", {}, "Уличный бунт запущен — прохожие вооружены!")
        if any(w in t for w in ("спавн", "заспавн")) and any(w in t for w in ("машин", "тачк", "суперкар", "авто", "байк", "мотоц")):
            return ("subtitle", {}, "Спавн новых машин закрыт в VISE Luau — скажи «ближайшую машину» или открой VISE Menu.")
        if any(w in t for w in ("заверб", "найм", "наня", "возьми в команду", "заспавн", "вызов", "создай", "пришл", "позов", "дай", "нужен", "нужна")) and any(w in t for w in ("охран", "напарн", "телохран", "телехран", "братан", "npc", "нпс", "чувак", "чел")):
            return ("recruit_nearest_npc", {"name": "Рико", "armed": True}, "Вербую вооружённого телохранителя с синей меткой!")
        if any(w in t for w in ("новост", "радио", "эфир")):
            return ("__radio__", {}, "")
        if any(w in t for w in ("дай мисси", "создай мисси", "запусти событ", "сделай засад", "дай контракт", "ограблен", "штурм", "перехват")):
            return ("__director__", {}, "")

        return None

    @staticmethod
    def _looks_like_command(text: str) -> bool:
        t = text.lower()
        return any(v in t for v in COMMAND_INTENT_VERBS)

    async def handle_user_utterance(self, text: str, force_module: str = "auto") -> dict[str, Any]:
        text = text.strip()
        if not text:
            return {"ok": False, "error": "empty"}
        state = await self.bridge.get_state()
        self._push_feed("user", "Ты", text)

        if force_module == "director":
            return await self.trigger_director_event(state, custom_hint=text)
        if force_module == "police":
            return await self.trigger_police_dispatch(state, force=True)
        if force_module == "npc":
            return await self.talk_to_npc(text, state)

        # 1. Instant 0ms deterministic command match (100% reliable)
        if self.cfg.enable_commander:
            fast = self._fast_parse_command(text)
            if fast is not None:
                act, args, speech = fast
                if act == "__director__":
                    return await self.trigger_director_event(state, custom_hint=text)
                if act == "__radio__":
                    return await self.trigger_radio_news(state, event_hint=text)
                await self.bridge.send_action(act, args, subtitle=f"[КОМАНДИР] {speech}")
                item = self._push_feed("commander", "AI-Командир", speech, action=f"{act} {args}")
                asyncio.create_task(self.voice.speak(speech, role="commander", radio_fx=False))
                return {"ok": True, "item": item}

        # 2. Avoid double LLM call on casual NPC speech: only invoke Commander LLM when text looks command-like
        if self.cfg.enable_commander and self._looks_like_command(text):
            ctx = f"Состояние игры: {state}\nРеплика игрока: {text}"
            res = await self.llm.chat_json(COMMANDER_SYSTEM, ctx, tier="fast", temperature=0.2)
            route = str(res.get("route", "npc")).lower()
            action = str(res.get("action", "")).strip()

            if route == "director" and self.cfg.enable_director:
                return await self.trigger_director_event(state, custom_hint=text)
            if route == "commander" and action in ALLOWED_ACTIONS:
                speech = str(res.get("speech", "Выполнено.")).strip()
                args = res.get("args") if isinstance(res.get("args"), dict) else {}
                await self.bridge.send_action(action, args, subtitle=f"[КОМАНДИР] {speech}")
                item = self._push_feed("commander", "AI-Командир", speech, action=f"{action} {args}")
                asyncio.create_task(self.voice.speak(speech, role="commander", radio_fx=False))
                return {"ok": True, "item": item}

        if self.cfg.enable_npc:
            return await self.talk_to_npc(text, state)
        return {"ok": True, "skipped": True}

    async def talk_to_npc(self, text: str, state: dict[str, Any]) -> dict[str, Any]:
        nearest = state.get("nearest_npc") if isinstance(state.get("nearest_npc"), dict) else {}
        is_male = nearest.get("is_male", True)
        voice_role = str(nearest.get("voice") or ("npc" if is_male else "npc_female"))
        npc_key = voice_role if nearest.get("found") else "companion_default"
        history = self.npc_histories.setdefault(npc_key, [])
        npc_desc = (
            f"ты {'мужчина' if is_male else 'девушка/женщина'} рядом с игроком ({nearest.get('dist', 3)} м)"
            if nearest.get("found")
            else "ты напарник игрока"
        )
        prompt = (
            f"[Роль: {npc_desc}. Контекст: время {state.get('hour',12):02d}:00, в машине={state.get('in_vehicle')}, "
            f"скорость={state.get('speed_kmh')} км/ч, розыск={state.get('wanted_level')} зв., "
            f"напарников={state.get('companions')}]\nИгрок говорит: {text}"
        )
        res = await self.llm.chat_json(
            NPC_SYSTEM, prompt, tier="fast", history=history, temperature=0.65
        )
        speaker = str(res.get("speaker") or ("Карлос" if is_male else "Элена"))
        speech = str(res.get("speech") or "Понял тебя, погнали!").strip()
        action = str(res.get("action") or "").strip()
        if action and action not in ALLOWED_ACTIONS:
            action = ""
        args = res.get("args") if isinstance(res.get("args"), dict) else {}

        history.append({"role": "user", "content": text})
        history.append({"role": "assistant", "content": speech})
        self.npc_histories[npc_key] = history[-10:]

        await self.bridge.send_action(action or "subtitle", args, subtitle=f"[{speaker}] {speech}")
        item = self._push_feed("npc", speaker, speech, action=f"{action} [{voice_role}]".strip())
        asyncio.create_task(self.voice.speak(speech, role=voice_role, radio_fx=False))
        return {"ok": True, "item": item}

    async def trigger_police_dispatch(self, state: dict[str, Any], force: bool = False) -> dict[str, Any]:
        now = time.time()
        wanted = int(state.get("wanted_level", 0))
        if not force:
            if not self.cfg.enable_police or wanted <= 0:
                return {"ok": False, "skipped": True}
            if now - self._last_police_ts < self.cfg.police_cooldown_sec:
                return {"ok": False, "cooldown": True}

        heading_ru = {
            "N": "на север", "NE": "на северо-восток", "E": "на восток", "SE": "на юго-восток",
            "S": "на юг", "SW": "на юго-запад", "W": "на запад", "NW": "на северо-запад",
        }.get(str(state.get("heading", "N")), "на север")
        prompt = (
            f"Уровень розыска: {max(wanted, 1)} звёзд. "
            f"Подозреваемый {'в машине' if state.get('in_vehicle') else 'пешком'}, "
            f"скорость {state.get('speed_kmh', 0)} км/ч, движется {heading_ru}, "
            f"время {state.get('hour', 12):02d}:00."
        )
        res = await self.llm.chat_json(POLICE_SYSTEM, prompt, tier="fast", temperature=0.7)
        speech = str(res.get("speech") or "Всем постам, код 10-80, подозреваемый уходит на высокой скорости!").strip()
        self._last_police_ts = time.time()

        await self.bridge.send_action("subtitle", {}, subtitle=f"[VCPD РАЦИЯ] {speech}", duration_ms=6500)
        item = self._push_feed("police", "VCPD Диспетчер", speech, action=f"wanted={max(wanted,1)}")
        asyncio.create_task(self.voice.speak(speech, role="police", radio_fx=True))
        return {"ok": True, "item": item}

    async def trigger_director_event(
        self, state: dict[str, Any], custom_hint: str = ""
    ) -> dict[str, Any]:
        self._last_director_ts = time.time()
        prompt = (
            f"Игрок на ({state.get('x', 0)}, {state.get('y', 0)}), "
            f"в машине={state.get('in_vehicle')}, время {state.get('hour', 12):02d}:00, "
            f"розыск={state.get('wanted_level')}. "
            + (f"Пожелание игрока: {custom_hint}" if custom_hint else "Создай неожиданное уличное событие.")
        )
        res = await self.llm.chat_json(DIRECTOR_SYSTEM, prompt, tier="deep", temperature=0.9)
        title = str(res.get("title") or "Засада в Vice City").strip()
        speech = str(res.get("speech") or "Внимание, рядом с тобой парни из картеля — готовь ствол!").strip()
        count = max(1, min(5, int(res.get("hostile_count") or 2)))
        dist = max(15, min(45, int(res.get("distance") or 24)))

        await self.bridge.send_action(
            "spawn_hostiles",
            {"title": title, "count": count, "distance": dist},
            subtitle=f"[РЕЖИССЁР: {title}] {speech}",
            duration_ms=7500,
        )
        item = self._push_feed("director", f"Режиссёр ({title})", speech, action=f"spawn_hostiles x{count}")
        asyncio.create_task(self.voice.speak(speech, role="director", radio_fx=True))
        return {"ok": True, "item": item}

    async def trigger_radio_news(self, state: dict[str, Any], event_hint: str = "") -> dict[str, Any]:
        prompt = (
            f"Время в Leonida: {state.get('hour', 12):02d}:00, игрок {'в машине' if state.get('in_vehicle') else 'пешком'}, "
            f"скорость {state.get('speed_kmh', 0)} км/ч, курс {state.get('heading', 'N')}, "
            f"розыск={state.get('wanted_level', 0)} зв. "
            + (f"Событие: {event_hint}" if event_hint else "Игрок только что устроил хаос в Vice City.")
        )
        res = await self.llm.chat_json(RADIO_NEWS_SYSTEM, prompt, tier="fast", temperature=0.9)
        speech = str(res.get("speech") or "Срочные новости Leonida! Полиция снова потеряла лихача в центре Vice City!").strip()
        await self.bridge.send_action("subtitle", {}, subtitle=f"[LEONIDA NEWS RADIO] {speech}", duration_ms=7500)
        item = self._push_feed("director", "📻 Leonida News Radio", speech, action="radio_news")
        asyncio.create_task(self.voice.speak(speech, role="director", radio_fx=True))
        return {"ok": True, "item": item}

    async def background_tick(self) -> None:
        state = await self.bridge.get_state()
        wanted = int(state.get("wanted_level", 0))

        # Police scanner triggers automatically when wanted level rises or during high-speed chase
        if self.cfg.enable_police and wanted > 0:
            if wanted > self._last_wanted or (
                state.get("speed_kmh", 0) >= 110
                and time.time() - self._last_police_ts >= self.cfg.police_cooldown_sec * 2
            ):
                await self.trigger_police_dispatch(state, force=False)

        # Auto Breaking News Radio after escaping a 2+ star police chase!
        if self._last_wanted >= 2 and wanted == 0 and self.bridge.live_connected:
            await self.trigger_radio_news(state, event_hint=f"Подозреваемый только что ушёл от погони полиции ({self._last_wanted} звёзд)!")

        self._last_wanted = wanted

        # AI Director now runs ON-DEMAND only (voice "дай миссию" or dashboard button) so it never spams!
