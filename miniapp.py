"""
MOGG BOT — мини-приложение: рамки, кейсы, адвент, фоны, питомцы, магазин, промокоды, игры, управление.

Этот файл подключается из main.py (ничего запускать отдельно не нужно).
Что нужно от main.py — см. INTEGRATION.md (bind(...) и несколько вызовов в командах).
"""

import calendar
import hashlib
import hmac
import io
import json
import logging
import math
import mimetypes
import os
import random
import re
import secrets
import tempfile
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image, ImageDraw, ImageFont, ImageSequence

log = logging.getLogger("mogg-bot.app")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ============================================== масштаб экономики ====
# Кейс стоит ~5000 MOGG, это примерно 15 минут активной игры. Хочешь легче или тяжелее — крути эти числа:
PRICE_SCALE = 10       # кейсы: 500 -> 5000, Dota 700 -> 7000 и т.д.
COSMETIC_SCALE = 5     # фоны и яйца питомцев
INCOME_SCALE = 3       # награды: мини-игры, ежедневный кейс, задания

# ============================================================ каталог ====
# Рамки. Файлы лежат в frames/<folder>/<prefix>_level_01..13.webp
SKINS = {
    "ink":          {"title": "Чернила",          "folder": "01_ink",          "prefix": "ink",     "rarity": "base"},
    "fire":         {"title": "Огонь",            "folder": "02_fire",         "prefix": "fire",    "rarity": "legendary"},
    "ice_miyabi":   {"title": "Лёд Мияби",        "folder": "03_ice_miyabi",   "prefix": "ice",     "rarity": "mythic"},
    "essence":      {"title": "Эссенция",         "folder": "04_essence",      "prefix": "essence", "rarity": "exclusive"},
    "gloomy_moon":  {"title": "Мрачная луна",     "folder": "05_gloomy_moon",  "prefix": "gloom",   "rarity": "rare"},
    "blood_web":    {"title": "Кровавая паутина", "folder": "06_blood_web",    "prefix": "web",     "rarity": "epic"},
    "raccoon":      {"title": "Енот",             "folder": "07_raccoon",      "prefix": "raccoon", "rarity": "common"},
    "snow_leopard": {"title": "Снежный барс",     "folder": "08_snow_leopard", "prefix": "leopard", "rarity": "uncommon"},
    "moon_wolf":    {"title": "Лунный волк",      "folder": "09_moon_wolf",    "prefix": "wolf",    "rarity": "exclusive"},
}
# новые рамки: key -> (название, папка, префикс, редкость, категория)
_NEW_SKINS = {
    "dota_immortal": ("Dota: Бессмертный коготь", "10_dota_immortal", "immortal", "legendary", "dota"),
    "dota_torn":     ("Dota: Рваное знамя",       "11_dota_torn",     "torn",     "epic",      "dota"),
    "dota_radiant":  ("Dota: Radiant",            "12_dota_radiant",  "radiant",  "epic",      "dota"),
    "dota_dire":     ("Dota: Dire",               "13_dota_dire",     "dire",     "epic",      "dota"),
    "dota_aegis":    ("Dota: Аегис",              "14_dota_aegis",    "aegis",    "legendary", "dota"),
    "blocks":        ("Мир блоков",               "15_blocks",        "blocks",   "rare",      "games"),
    "adventure":     ("Приключение",              "16_adventure",     "adventure", "epic",     "games"),
    "neon":          ("Неон 2077",                "17_neon",          "neon",     "mythic",    "games"),
    "capsule":       ("Капсулы",                  "18_capsule",       "capsule",  "uncommon",  "games"),
    "garland":       ("Гирлянда",                 "19_garland",       "garland",  "common",    "new_year"),
    "wreath":        ("Ёлочный венок",           "20_wreath",        "wreath",   "uncommon",  "new_year"),
    "santa":         ("Дед Мороз",                "21_santa",         "santa",    "rare",      "new_year"),
    "candy":         ("Леденцы",                  "22_candy",         "candy",    "uncommon",  "new_year"),
    "frost":         ("Мороз",                    "23_frost",         "frost",    "epic",      "new_year"),
    "baubles":       ("Ёлочные шары",            "24_baubles",       "baubles",  "rare",      "new_year"),
    "pumpkin":       ("Хэллоуин: тыквы",         "25_pumpkin",       "pumpkin",  "rare",      "holidays"),
    "ghosts":        ("Хэллоуин: призраки",      "26_ghosts",        "ghosts",   "epic",      "holidays"),
    "hearts":        ("День Валентина",           "27_hearts",        "hearts",   "uncommon",  "holidays"),
    "flowers":       ("8 Марта: цветы",          "28_flowers",       "flowers",  "uncommon",  "holidays"),
    "party":         ("Вечеринка",                "29_party",         "party",    "common",    "holidays"),
    "fireworks":     ("Салют",                    "30_fireworks",     "fireworks", "legendary", "holidays"),
    "sabers":        ("Световые мечи",            "31_sabers",        "sabers",   "legendary", "movies"),
    "matrix":        ("Матрица",                  "32_matrix",        "matrix",   "epic",      "movies"),
    "wizard":        ("Магическая школа",         "33_wizard",        "wizard",   "epic",      "movies"),
    "onering":       ("Кольцо с рунами",          "34_onering",       "onering",  "mythic",    "movies"),
    "cosmos":        ("Чёрная дыра",             "35_cosmos",        "cosmos",   "legendary", "movies"),
    "bioglow":       ("Биолюминесценция",         "36_bioglow",       "bioglow",  "rare",      "movies"),
    "film":          ("Киноплёнка",              "37_film",          "film",     "common",    "movies"),
}
for _k, (_t, _f, _p, _r, _c) in _NEW_SKINS.items():
    SKINS[_k] = {"title": _t, "folder": _f, "prefix": _p, "rarity": _r, "cat": _c}
for _s in SKINS.values():
    _s.setdefault("cat", "classic")
DEFAULT_SKIN = "ink"
FRAME_VARIANTS = 13  # в паке 13 вариантов рамки (по уровню); на 14-м уровне берём 13-й

RARITIES = {
    "base":      ("Базовая",     "#cbd5e1"),
    "common":    ("Обычная",     "#9aa4b2"),
    "uncommon":  ("Необычная",   "#4ade80"),
    "rare":      ("Редкая",      "#3b9cff"),
    "epic":      ("Эпическая",   "#a855f7"),
    "mythic":    ("Мифическая",  "#ff4d6d"),
    "legendary": ("Легендарная", "#ffc23c"),
    "exclusive": ("Эксклюзив",   "#ff7ad9"),
}
# Если рамка уже есть, возвращается ЧАСТЬ цены кейса, а не фиксированная сумма: дубликаты нельзя «фармить».
# Хочешь вообще без возврата: поставь 0 везде.
FREE_DUP_BASE = 1000   # от какой суммы считается возврат за повтор из бесплатных кейсов и подарков
DUP_REFUND_PCT = {"common": 0.10, "uncommon": 0.15, "rare": 0.25, "epic": 0.35, "mythic": 0.45, "legendary": 0.50, "exclusive": 0.50, "base": 0}


def dup_refund(skin_key: str, price: int = 0) -> int:
    """Сколько MOGG вернуть за уже имеющуюся рамку. price — цена кейса (0 — бесплатный кейс или подарок)."""
    return int((price or FREE_DUP_BASE) * DUP_REFUND_PCT.get(SKINS[skin_key]["rarity"], 0))


CASE_PRICE = 500 * PRICE_SCALE
CASE_CATEGORY_ICONS = {"classic": "🗝", "games": "🎮", "dota": "⚔️", "new_year": "🎄", "holidays": "🎉", "movies": "🎬"}
CASE_CATEGORIES = [("classic", "Классика"), ("games", "Игры"), ("dota", "Dota"), ("new_year", "Новый год"),
                   ("holidays", "Праздники"), ("movies", "Кино")]
# Кейсы. chance — проценты, в сумме 100.
CASES = [
    {"key": "first", "cat": "classic", "title": "Первая коллекция", "subtitle": "6 рамок: от обычной до легендарной", "price": CASE_PRICE, "status": "open",
     "items": [("raccoon", 75), ("snow_leopard", 11), ("gloomy_moon", 7), ("blood_web", 4), ("ice_miyabi", 2), ("fire", 1)]},
    {"key": "games", "cat": "games", "title": "Игры", "subtitle": "Блоки, капсулы, приключение, неон", "price": 500 * PRICE_SCALE, "status": "open",
     "items": [("capsule", 38), ("blocks", 32), ("adventure", 20), ("neon", 10)]},
    {"key": "dota", "cat": "dota", "title": "Dota", "subtitle": "Когти, Radiant, Dire, Аегис", "price": 700 * PRICE_SCALE, "status": "open",
     "items": [("dota_torn", 38), ("dota_radiant", 24), ("dota_dire", 20), ("dota_aegis", 12), ("dota_immortal", 6)]},
    {"key": "new_year", "cat": "new_year", "title": "Новый год", "subtitle": "Гирлянда, венок, Дед Мороз, мороз", "price": 600 * PRICE_SCALE, "status": "open",
     "items": [("garland", 30), ("candy", 25), ("wreath", 20), ("baubles", 13), ("santa", 8), ("frost", 4)]},
    {"key": "holidays", "cat": "holidays", "title": "Праздники", "subtitle": "Хэллоуин, Валентин, 8 Марта, салют", "price": 600 * PRICE_SCALE, "status": "open",
     "items": [("party", 30), ("hearts", 24), ("flowers", 20), ("pumpkin", 14), ("ghosts", 8), ("fireworks", 4)]},
    {"key": "movies", "cat": "movies", "title": "Кино", "subtitle": "Мечи, матрица, школа магии, космос", "price": 800 * PRICE_SCALE, "status": "open",
     "items": [("film", 30), ("bioglow", 24), ("matrix", 16), ("wizard", 14), ("sabers", 8), ("cosmos", 5), ("onering", 3)]},
]
CASES_BY_KEY = {c["key"]: c for c in CASES}

# Адвент-календарь 2026: день -> награда
ADVENT_YEAR, ADVENT_MONTH = 2026, 12
ADVENT = {
    1: ("coins", 100), 2: ("coins", 150), 3: ("case", 1), 4: ("coins", 200), 5: ("coins", 250),
    6: ("case", 1), 7: ("coins", 300), 8: ("case", 1), 9: ("coins", 300), 10: ("coins", 400),
    11: ("case", 1), 12: ("coins", 400), 13: ("coins", 500), 14: ("case", 1), 15: ("coins", 500),
    16: ("case", 1), 17: ("coins", 600), 18: ("case", 1), 19: ("coins", 600), 20: ("coins", 700),
    21: ("case", 2), 22: ("coins", 700), 23: ("coins", 800), 24: ("case", 2), 25: ("skin", "moon_wolf"),
    26: ("coins", 900), 27: ("case", 2), 28: ("coins", 1000), 29: ("coins", 1000), 30: ("case", 3),
    31: ("skin", "essence"),
}

# ---------------------------------------------------------- фоны ("Мой лукс") ----
# файлы: backgrounds/<key>.jpg (768x912)
BACKGROUNDS = {
    "ink":          ("Манга-вспышка",       "classic",  600, "common"),
    "dusk_city":    ("Закат над городом",   "classic",  700, "uncommon"),
    "night_forest": ("Ночной лес",          "classic",  700, "uncommon"),
    "neon_city":    ("Неон-сити",           "games",   1200, "epic"),
    "pixel_meadow": ("Пиксельный луг",      "games",    900, "rare"),
    "ruins_fire":   ("Руины у костра",      "games",   1100, "rare"),
    "sky_islands":  ("Небесные острова",    "games",   1100, "rare"),
    "radiant":      ("Свет Radiant",        "dota",    1500, "epic"),
    "dire":         ("Пустоши Dire",        "dota",    1500, "epic"),
    "roshan":       ("Яма Рошана",          "dota",    2000, "legendary"),
    "ny_village":   ("Новогодняя деревня",  "new_year", 1200, "rare"),
    "ny_tree":      ("Ёлка у камина",       "new_year", 1200, "rare"),
    "aurora":       ("Северное сияние",     "new_year", 1800, "epic"),
    "candy":        ("Леденцовая страна",   "new_year", 1000, "uncommon"),
    "halloween":    ("Ночь Хэллоуина",      "holidays", 1200, "rare"),
    "love":         ("Сердечки",            "holidays", 1000, "uncommon"),
    "spring":       ("Весенний сад",        "holidays", 1000, "uncommon"),
    "fireworks":    ("Праздничный салют",   "holidays", 1500, "epic"),
    "sabers":       ("Дуэль",               "movies",  1500, "epic"),
    "matrix":       ("Код",                 "movies",  1500, "epic"),
    "castle":       ("Замок волшебников",   "movies",  1800, "epic"),
    "blackhole":    ("Чёрная дыра",         "movies",  2200, "legendary"),
    "pandora":      ("Светящийся лес",      "movies",  1800, "epic"),
    "cinema":       ("Кинозал",             "movies",  1200, "rare"),
}
BG_REFUND = 0.5   # доля цены, если фон уже куплен (при выдаче из кейса/промо)
BACKGROUNDS = {k: (n, c, p * COSMETIC_SCALE, r) for k, (n, c, p, r) in BACKGROUNDS.items()}

# ------------------------------------------------------------ питомцы ----
# files: pets/<key>/{idle,egg,hatch}.{webp,gif}, icon.png, egg_icon.png
PETS = {
    "hamster": ("Бублик",     "Хомяк",         "common"),
    "chick":   ("Пух",        "Цыплёнок",      "common"),
    "frog":    ("Квак",       "Лягушонок",     "common"),
    "mouse":   ("Сырок",      "Мышонок",       "common"),
    "kitten":  ("Мурзик",     "Котёнок",       "uncommon"),
    "puppy":   ("Бим",        "Щенок",         "uncommon"),
    "fox":     ("Рыжик",      "Лисёнок",       "uncommon"),
    "panda":   ("Бамбук",     "Панда",         "uncommon"),
    "raccoon": ("Полосатик",  "Енот",          "rare"),
    "penguin": ("Фрост",      "Пингвин",       "rare"),
    "owl":     ("Полуночница", "Сова",         "rare"),
    "wolf":    ("Лунный",     "Волк",          "epic"),
    "leopard": ("Айрис",      "Снежный барс",  "epic"),
    "dragon":  ("Искра",      "Дракончик",     "epic"),
    "phoenix": ("Заря",       "Феникс",        "mythic"),
    "unicorn": ("Радуга",     "Единорог",      "legendary"),
}
EGG_PRICE = {"common": 400, "uncommon": 900, "rare": 2200, "epic": 5500, "mythic": 12000, "legendary": 25000}
PET_DUP_REFUND = {"common": 150, "uncommon": 350, "rare": 900, "epic": 2200, "mythic": 5000, "legendary": 10000}
PET_BONUS = {"common": 1.0, "uncommon": 2.0, "rare": 3.0, "epic": 5.0, "mythic": 8.0, "legendary": 12.0}  # % к наградам
PET_MAX_LEVEL = 10
PET_FEED_COST, PET_FEED_XP = 150 * INCOME_SCALE, 30
RANDOM_EGGS = {
    "rnd_basic": {"title": "Обычное яйцо",   "price": 500,  "odds": [("common", 70), ("uncommon", 30)]},
    "rnd_rare":  {"title": "Редкое яйцо",    "price": 2000, "odds": [("uncommon", 35), ("rare", 40), ("epic", 25)]},
    "rnd_myth":  {"title": "Мифическое яйцо", "price": 7000, "odds": [("epic", 50), ("mythic", 32), ("legendary", 18)]},
}
EGG_PRICE = {k: v * COSMETIC_SCALE for k, v in EGG_PRICE.items()}
PET_DUP_REFUND = {k: v * COSMETIC_SCALE for k, v in PET_DUP_REFUND.items()}
for _e in RANDOM_EGGS.values():
    _e["price"] *= COSMETIC_SCALE

# ------------------------------------------------------------ магазин ----
SHOP = {
    "shield24":      {"title": "Щит от ограбления", "desc": "24 часа тебя нельзя ограбить.", "price": 4000, "kind": "shield", "secs": 86400, "icon": "🛡"},
    "insurance":     {"title": "Страховка в казино", "desc": "Вернёт 50% проигрыша в следующих 5 ставках (до 15 000 MOGG).", "price": 3000, "kind": "insurance", "secs": 7 * 86400, "icon": "🎰"},
    "boost_farm":    {"title": "Буст ×2: ферма", "desc": "Урожай фермы ×2 на 1 час.", "price": 1000, "kind": "boost_farm", "secs": 3600, "icon": "🌾"},
    "boost_captcha": {"title": "Буст ×2: капча", "desc": "Награда за капчу ×2 на 1 час.", "price": 2500, "kind": "boost_captcha", "secs": 3600, "icon": "🔢"},
    "boost_aura":    {"title": "Буст ×2: аура", "desc": "Получаемая аура ×2 на 1 час.", "price": 1500, "kind": "boost_aura", "secs": 3600, "icon": "✨"},
}
INSURANCE_BETS, INSURANCE_CAP, INSURANCE_SHARE = 5, 15000, 0.5
FARM_MAX = 5
FARM_UPGRADE_PRICE = {2: 6000, 3: 15000, 4: 36000, 5: 90000}
FARM_COOLDOWN_MULT = {1: 1.0, 2: 0.90, 3: 0.80, 4: 0.70, 5: 0.60}
FARM_YIELD_MULT = {1: 1.0, 2: 1.15, 3: 1.30, 4: 1.50, 5: 1.80}
LOTTERY_PRICE = 500
LOTTERY_MAX_TICKETS = 200
LOTTERY_SEED = int(os.environ.get("LOTTERY_SEED", "0") or 0)
LOTTERY_WEEKDAY, LOTTERY_HOUR = 6, 20     # воскресенье 20:00 по времени бота

# --------------------------------------------------- промо / задания / игры ----
ADMIN_USERNAMES = {"fafklaf"}
ADMIN_IDS = {int(x) for x in re.findall(r"\d+", os.environ.get("ADMIN_IDS", ""))}

TASKS = [
    {"key": "cmd50",     "title": "Болтун",        "desc": "Используй 50 любых команд бота",   "ev": "command", "target": 50,  "rewards": {"coins": 300}},
    {"key": "cmd250",    "title": "Завсегдатай",   "desc": "Используй 250 команд бота",        "ev": "command", "target": 250, "rewards": {"coins": 1000, "cases": {"first": 1}}},
    {"key": "captcha15", "title": "Не робот",      "desc": "Реши 15 капч",                     "ev": "captcha", "target": 15,  "rewards": {"coins": 400}},
    {"key": "games10",   "title": "Игроман",       "desc": "Сыграй в 10 мини-игр",             "ev": "game",    "target": 10,  "rewards": {"coins": 500}},
    {"key": "daily7",    "title": "Каждый день",   "desc": "Открой ежедневный кейс 7 раз",     "ev": "daily",   "target": 7,   "rewards": {"cases": {"games": 1, "movies": 1}}},
    {"key": "hatch3",    "title": "Заводчик",      "desc": "Вылупи 3 питомцев",                "ev": "hatch",   "target": 3,   "rewards": {"eggs": {"rnd_basic": 2}}},
]
TASKS_BY_KEY = {t["key"]: t for t in TASKS}

DAILY = [
    {"kind": "coins", "amount": 50,   "w": 30}, {"kind": "coins", "amount": 100, "w": 24}, {"kind": "coins", "amount": 200, "w": 16},
    {"kind": "coins", "amount": 350,  "w": 9},  {"kind": "coins", "amount": 600, "w": 4},  {"kind": "coins", "amount": 1500, "w": 1},
    {"kind": "case", "case": "first", "qty": 1, "w": 7}, {"kind": "egg", "egg": "rnd_basic", "w": 4},
    {"kind": "skin", "pool": ["raccoon", "garland", "party", "film", "capsule", "candy", "hearts", "flowers"], "w": 5},
]

GAMES = {
    "snake":  {"title": "Змейка",        "emoji": "🐍", "min_s": 8,  "cap_run": 120, "cap_day": 400},
    "tetris": {"title": "Тетрис",        "emoji": "🧱", "min_s": 15, "cap_run": 150, "cap_day": 400},
    "arena":  {"title": "Арена: Адам vs сабы", "emoji": "⚔️", "min_s": 20, "cap_run": 700, "cap_day": 1200},
    "g2048":  {"title": "2048",          "emoji": "🔢", "min_s": 15, "cap_run": 250, "cap_day": 400},
    "memory": {"title": "Память",        "emoji": "🃏", "min_s": 8,  "cap_run": 80,  "cap_day": 240},
}

for _t in TASKS:
    if _t["rewards"].get("coins"):
        _t["rewards"]["coins"] *= INCOME_SCALE
for _d in DAILY:
    if _d["kind"] == "coins":
        _d["amount"] *= INCOME_SCALE
for _g in GAMES.values():
    _g["cap_run"] *= INCOME_SCALE
    _g["cap_day"] *= INCOME_SCALE

CAPTCHA_MIN = int(os.environ.get("CAPTCHA_MIN", "30"))
CAPTCHA_MAX = int(os.environ.get("CAPTCHA_MAX", "300"))
CAPTCHA_SLOW = float(os.environ.get("CAPTCHA_SLOW", "20"))   # через сколько секунд награда падает до минимума

CARD_VERSION = "v3"
APP_BUILD = "r10-pets-shop-promo+refs"
CARD_W, CARD_H = 384, 456
FRAME_BOX = (48, 18)       # где лежит рамка 288x288 на карточке
HOLE_R = 92                # радиус «дырки» в рамке (под портрет)

# ===================================================== связь с main.py ====
B = None  # сюда main.py кладёт нужные функции


def bind(**kw):
    global B
    class NS: pass
    B = NS()
    for k, v in kw.items():
        setattr(B, k, v)


def _hook(name):
    return getattr(B, name, None)


def init_schema():
    ddl = [
        """CREATE TABLE IF NOT EXISTS skins_owned (user_id BIGINT NOT NULL, skin TEXT NOT NULL, got_ts BIGINT NOT NULL DEFAULT 0, PRIMARY KEY (user_id, skin))""",
        """CREATE TABLE IF NOT EXISTS skin_equipped (user_id BIGINT PRIMARY KEY, skin TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS cases_inv (user_id BIGINT NOT NULL, case_key TEXT NOT NULL, qty BIGINT NOT NULL DEFAULT 0, PRIMARY KEY (user_id, case_key))""",
        """CREATE TABLE IF NOT EXISTS advent_claims (user_id BIGINT NOT NULL, day BIGINT NOT NULL, kind TEXT NOT NULL, value TEXT NOT NULL, ts BIGINT NOT NULL DEFAULT 0, PRIMARY KEY (user_id, day))""",
        """CREATE TABLE IF NOT EXISTS gif_cache (key TEXT PRIMARY KEY, file_id TEXT NOT NULL)""",
        # новое
        """CREATE TABLE IF NOT EXISTS users_seen (user_id BIGINT PRIMARY KEY, username TEXT, name TEXT, ts BIGINT NOT NULL DEFAULT 0)""",
        """CREATE TABLE IF NOT EXISTS promocodes (code TEXT PRIMARY KEY, rewards TEXT NOT NULL, max_uses BIGINT NOT NULL DEFAULT 0, uses BIGINT NOT NULL DEFAULT 0,
            expires_ts BIGINT NOT NULL DEFAULT 0, owner_id BIGINT NOT NULL DEFAULT 0, active BIGINT NOT NULL DEFAULT 1, note TEXT, created_by BIGINT NOT NULL DEFAULT 0, created_ts BIGINT NOT NULL DEFAULT 0)""",
        """CREATE TABLE IF NOT EXISTS promo_uses (code TEXT NOT NULL, user_id BIGINT NOT NULL, ts BIGINT NOT NULL DEFAULT 0, PRIMARY KEY (code, user_id))""",
        """CREATE TABLE IF NOT EXISTS tasks_progress (user_id BIGINT NOT NULL, task_key TEXT NOT NULL, progress BIGINT NOT NULL DEFAULT 0, claimed BIGINT NOT NULL DEFAULT 0, code TEXT, ts BIGINT NOT NULL DEFAULT 0, PRIMARY KEY (user_id, task_key))""",
        """CREATE TABLE IF NOT EXISTS daily_case (user_id BIGINT PRIMARY KEY, last_day TEXT, streak BIGINT NOT NULL DEFAULT 0, total BIGINT NOT NULL DEFAULT 0)""",
        """CREATE TABLE IF NOT EXISTS game_daily (user_id BIGINT NOT NULL, game TEXT NOT NULL, day TEXT NOT NULL, coins BIGINT NOT NULL DEFAULT 0, PRIMARY KEY (user_id, game, day))""",
        """CREATE TABLE IF NOT EXISTS admin_log (id TEXT PRIMARY KEY, ts BIGINT NOT NULL, admin_id BIGINT NOT NULL, action TEXT NOT NULL, details TEXT)""",
        """CREATE TABLE IF NOT EXISTS bg_owned (user_id BIGINT NOT NULL, bg TEXT NOT NULL, got_ts BIGINT NOT NULL DEFAULT 0, PRIMARY KEY (user_id, bg))""",
        """CREATE TABLE IF NOT EXISTS bg_equipped (user_id BIGINT PRIMARY KEY, bg TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS pets_owned (user_id BIGINT NOT NULL, pet TEXT NOT NULL, nick TEXT, level BIGINT NOT NULL DEFAULT 1, xp BIGINT NOT NULL DEFAULT 0, got_ts BIGINT NOT NULL DEFAULT 0, PRIMARY KEY (user_id, pet))""",
        """CREATE TABLE IF NOT EXISTS pet_active (user_id BIGINT PRIMARY KEY, pet TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS eggs_inv (user_id BIGINT NOT NULL, egg TEXT NOT NULL, qty BIGINT NOT NULL DEFAULT 0, PRIMARY KEY (user_id, egg))""",
        """CREATE TABLE IF NOT EXISTS effects (user_id BIGINT NOT NULL, kind TEXT NOT NULL, until_ts BIGINT NOT NULL DEFAULT 0, extra BIGINT NOT NULL DEFAULT 0, extra2 BIGINT NOT NULL DEFAULT 0, PRIMARY KEY (user_id, kind))""",
        """CREATE TABLE IF NOT EXISTS farm_levels (user_id BIGINT PRIMARY KEY, level BIGINT NOT NULL DEFAULT 1)""",
        """CREATE TABLE IF NOT EXISTS lottery_tickets (period TEXT NOT NULL, user_id BIGINT NOT NULL, qty BIGINT NOT NULL DEFAULT 0, PRIMARY KEY (period, user_id))""",
        """CREATE TABLE IF NOT EXISTS migrations (name TEXT PRIMARY KEY, ts BIGINT NOT NULL DEFAULT 0)""",
        """CREATE TABLE IF NOT EXISTS ref_claims (user_id BIGINT NOT NULL, tier BIGINT NOT NULL, choice TEXT, ts BIGINT NOT NULL DEFAULT 0, PRIMARY KEY (user_id, tier))""",
        """CREATE TABLE IF NOT EXISTS group_refs (chat_id BIGINT PRIMARY KEY, inviter_id BIGINT NOT NULL, ts BIGINT NOT NULL DEFAULT 0, tg_members BIGINT NOT NULL DEFAULT 0)""",
        """CREATE TABLE IF NOT EXISTS lottery_draws (period TEXT PRIMARY KEY, winner BIGINT NOT NULL, pot BIGINT NOT NULL, tickets BIGINT NOT NULL, ts BIGINT NOT NULL DEFAULT 0)""",
    ]
    with B.db_lock:
        for q in ddl:
            B.db_exec(q)
    log.info("Мини-приложение: таблицы готовы.")
    try:
        migrate_legacy()
    except Exception as e:   # миграция не должна мешать запуску
        log.warning("Перенос данных со старой версии: %r", e)


_op_lock = threading.RLock()  # чтобы покупки/награды не пересекались


# ============================================ перенос данных со старой версии (до r10) ====
# В r10 у части рамок и кейса «Новый год» поменялись названия. В базе у игроков лежат старые, и без переноса
# рамки «пропадают» (данные целы, но новая версия их не узнаёт). Перенос безопасно запускать сколько угодно раз.
LEGACY_SKIN_KEYS = {
    "g1_immortal": "dota_immortal", "g2_torn": "dota_torn", "g3_blocks": "blocks", "g4_adventure": "adventure",
    "g5_neon": "neon", "g6_capsule": "capsule",
    "n1_garland": "garland", "n2_wreath": "wreath", "n3_santa": "santa", "n4_candy": "candy", "n5_frost": "frost", "n6_baubles": "baubles",
    "h1_pumpkin": "pumpkin", "h2_ghosts": "ghosts", "h3_hearts": "hearts", "h4_flowers": "flowers", "h5_party": "party", "h6_fireworks": "fireworks",
    "m1_sabers": "sabers", "m2_matrix": "matrix", "m3_wizard": "wizard", "m4_onering": "onering", "m5_cosmos": "cosmos",
    "m6_bioglow": "bioglow", "m7_film": "film",
}
LEGACY_CASE_KEYS = {"newyear": "new_year"}


def _table_exists(name: str) -> bool:
    for sql in ("SELECT 1 FROM information_schema.tables WHERE table_name = ?",
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?"):
        try:
            return bool(B.db_run(sql, (name,), "one"))
        except Exception:
            continue
    return False


def _map_rewards(rw: dict) -> dict:
    """Старые названия рамок и кейсов внутри награды промокода -> новые."""
    rw = dict(rw or {})
    if rw.get("skins"):
        rw["skins"] = [LEGACY_SKIN_KEYS.get(x, x) for x in rw["skins"]]
    if rw.get("cases"):
        rw["cases"] = {LEGACY_CASE_KEYS.get(k, k): v for k, v in rw["cases"].items()}
    return rw


def migrate_legacy() -> None:
    moved = 0
    for old, new in LEGACY_SKIN_KEYS.items():
        moved += int((_q_one("SELECT COUNT(*) FROM skins_owned WHERE skin = ?", (old,)) or [0])[0])
        _w("INSERT INTO skins_owned (user_id, skin, got_ts) SELECT user_id, CAST(? AS TEXT), got_ts FROM skins_owned "
           "WHERE skin = ? ON CONFLICT(user_id, skin) DO NOTHING", (new, old))
        _w("DELETE FROM skins_owned WHERE skin = ?", (old,))
        _w("UPDATE skin_equipped SET skin = ? WHERE skin = ?", (new, old))
        _w("UPDATE advent_claims SET value = ? WHERE kind = 'skin' AND value = ?", (new, old))
    for old, new in LEGACY_CASE_KEYS.items():
        _w("INSERT INTO cases_inv (user_id, case_key, qty) SELECT user_id, CAST(? AS TEXT), qty FROM cases_inv WHERE case_key = ? "
           "ON CONFLICT(user_id, case_key) DO UPDATE SET qty = cases_inv.qty + excluded.qty", (new, old))
        _w("DELETE FROM cases_inv WHERE case_key = ?", (old,))
    if moved:
        log.info("Перенос: рамок со старыми названиями переименовано: %s", moved)
    if _q_one("SELECT 1 FROM migrations WHERE name = ?", ("r9_to_r10",)):
        return
    if _table_exists("promos"):   # промокоды старой версии
        for code, rewards, mx, uses, exp, owner, active, note in _q_all(
                "SELECT code, rewards, max_uses, uses, expires_ts, owner, active, note FROM promos"):
            try:
                rw = json.dumps(_map_rewards(json.loads(rewards)), ensure_ascii=False)
            except Exception:
                rw = rewards
            _w("INSERT INTO promocodes (code, rewards, max_uses, uses, expires_ts, owner_id, active, note, created_ts) "
               "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(code) DO NOTHING",
               (code, rw, int(mx), int(uses), int(exp), int(owner), int(active), note, _now()))
    if _table_exists("app_users"):   # ники для поиска игроков из админки
        _w("INSERT INTO users_seen (user_id, username, name, ts) SELECT user_id, username, name, seen_ts FROM app_users WHERE user_id > 0 "
           "ON CONFLICT(user_id) DO NOTHING")
    _w("INSERT INTO migrations (name, ts) VALUES (?, ?) ON CONFLICT(name) DO NOTHING", ("r9_to_r10", _now()))
    log.info("Перенос данных со старой версии: готово.")


def _now() -> int:
    return int(time.time())


def _local_now() -> datetime:
    return datetime.now(timezone.utc) + timedelta(hours=B.tz)


def _day_key() -> str:
    return _local_now().strftime("%Y-%m-%d")


def _q_all(sql, params=()):
    return B.db_run(sql, params, "all")


def _q_one(sql, params=()):
    return B.db_run(sql, params, "one")


def _w(sql, params=()):
    return B.db_run(sql, params)


def _notify(uid: int, text: str) -> None:
    fn = _hook("notify")
    if fn:
        try:
            fn(uid, text)
        except Exception as e:
            log.warning("notify(%s) не удалось: %r", uid, e)


# ============================================================ рамки ====
def owned_skins(uid: int) -> set:
    rows = _q_all("SELECT skin FROM skins_owned WHERE user_id = ?", (uid,))
    s = {r[0] for r in rows if r[0] in SKINS}
    s.add(DEFAULT_SKIN)
    return s


def give_skin(uid: int, skin: str) -> bool:
    """True — рамка новая; False — уже была."""
    with _op_lock:
        if skin in owned_skins(uid):
            return False
        _w("INSERT INTO skins_owned (user_id, skin, got_ts) VALUES (?, ?, ?) ON CONFLICT(user_id, skin) DO NOTHING", (uid, skin, _now()))
        return True


def take_skin(uid: int, skin: str) -> bool:
    if skin == DEFAULT_SKIN:
        return False
    with _op_lock:
        _w("DELETE FROM skins_owned WHERE user_id = ? AND skin = ?", (uid, skin))
        row = _q_one("SELECT skin FROM skin_equipped WHERE user_id = ?", (uid,))
        if row and row[0] == skin:
            _w("DELETE FROM skin_equipped WHERE user_id = ?", (uid,))
        return True


def equipped_skin(uid: int) -> str:
    row = _q_one("SELECT skin FROM skin_equipped WHERE user_id = ?", (uid,))
    skin = row[0] if row else DEFAULT_SKIN
    return skin if skin in owned_skins(uid) else DEFAULT_SKIN


def equip_skin(uid: int, skin: str) -> bool:
    if skin not in SKINS or skin not in owned_skins(uid):
        return False
    _w("""INSERT INTO skin_equipped (user_id, skin) VALUES (?, ?)
          ON CONFLICT(user_id) DO UPDATE SET skin = excluded.skin""", (uid, skin))
    return True


# ============================================================ кейсы ====
def free_cases(uid: int, case_key: str = "first") -> int:
    row = _q_one("SELECT qty FROM cases_inv WHERE user_id = ? AND case_key = ?", (uid, case_key))
    return int(row[0]) if row else 0


def add_free_cases(uid: int, case_key: str, n: int) -> None:
    _w("""INSERT INTO cases_inv (user_id, case_key, qty) VALUES (?, ?, ?)
          ON CONFLICT(user_id, case_key) DO UPDATE SET qty = cases_inv.qty + excluded.qty""", (uid, case_key, n))


def use_free_case(uid: int, case_key: str) -> bool:
    with _op_lock:
        if free_cases(uid, case_key) <= 0:
            return False
        _w("UPDATE cases_inv SET qty = qty - 1 WHERE user_id = ? AND case_key = ?", (uid, case_key))
        return True


_rng = random.SystemRandom()


def roll_case(case: dict) -> str:
    items = [(sk, c) for sk, c in case["items"] if skin_ready(sk)] or case["items"]   # без битых картинок
    r = _rng.uniform(0, sum(c for _, c in items))
    acc = 0.0
    for skin, chance in items:
        acc += chance
        if r < acc:
            return skin
    return items[0][0]


def build_reel(case: dict, winner: str, length: int = 46, win_index: int = 38):
    """Лента для анимации открытия: победитель стоит на позиции win_index."""
    reel = [roll_case(case) for _ in range(length)]
    reel[win_index] = winner
    return reel, win_index


def open_case(uid: int, case_key: str, use_free: bool):
    case = CASES_BY_KEY.get(case_key)
    if not case or case["status"] != "open" or not case["items"]:
        return {"error": "Этот кейс пока недоступен."}
    with _op_lock:
        if use_free:
            if not use_free_case(uid, case_key):
                return {"error": "У тебя нет бесплатных кейсов."}
        else:
            if not B.coins_spend(uid, case["price"]):
                return {"error": f"Не хватает MOGG: нужно {case['price']}."}
        skin = roll_case(case)
        new = give_skin(uid, skin)
        refund = 0
        if not new:
            refund = dup_refund(skin, 0 if use_free else case["price"])
            if refund:
                B.coins_add(uid, refund)
        reel, win_index = build_reel(case, skin)
    return {"skin": skin, "title": SKINS[skin]["title"], "rarity": SKINS[skin]["rarity"], "new": new, "refund": refund,
            "reel": reel, "win_index": win_index, "balance": B.coins_get(uid), "free": free_cases(uid, case_key)}


def open_cases_multi(uid: int, case_key: str, use_free: bool, count: int):
    """Открыть сразу 3 / 5 / 10 кейсов. Возвращает список выпавшего."""
    case = CASES_BY_KEY.get(case_key)
    if count not in (3, 5, 10) or not case or case["status"] != "open" or not case["items"]:
        return {"error": "Так открыть этот кейс нельзя."}
    with _op_lock:
        if use_free:
            if free_cases(uid, case_key) < count:
                return {"error": f"Нужно {count} бесплатных кейсов, у тебя {free_cases(uid, case_key)}."}
            for _ in range(count):
                use_free_case(uid, case_key)
        elif not B.coins_spend(uid, case["price"] * count):
            return {"error": f"Не хватает MOGG: нужно {case['price'] * count}."}
        results, refund_total = [], 0
        for _ in range(count):
            skin = roll_case(case)
            new = give_skin(uid, skin)
            refund = 0
            if not new:
                refund = dup_refund(skin, 0 if use_free else case["price"])
                if refund:
                    B.coins_add(uid, refund)
                refund_total += refund
            results.append({"skin": skin, "title": SKINS[skin]["title"], "rarity": SKINS[skin]["rarity"], "new": new, "refund": refund})
    return {"multi": True, "results": results, "refund_total": refund_total, "balance": B.coins_get(uid), "free": free_cases(uid, case_key)}


# ========================================================== адвент ====
def advent_today() -> int:
    """Какой день календаря открыт сегодня (0 — ещё не начался, 31 — всё открыто)."""
    now = datetime.now(timezone.utc) + timedelta(hours=B.tz)
    if (now.year, now.month) < (ADVENT_YEAR, ADVENT_MONTH):
        return 0
    if (now.year, now.month) > (ADVENT_YEAR, ADVENT_MONTH):
        return 31
    return now.day


def advent_claims(uid: int) -> dict:
    rows = _q_all("SELECT day, kind, value FROM advent_claims WHERE user_id = ?", (uid,))
    return {int(r[0]): (r[1], r[2]) for r in rows}


def advent_claim(uid: int, day: int):
    with _op_lock:
        today = advent_today()
        if day not in ADVENT:
            return {"error": "Такого дня нет."}
        if day > today:
            return {"error": "Этот день ещё закрыт."}
        if day in advent_claims(uid):
            return {"error": "Награда уже получена."}
        kind, val = ADVENT[day]
        result = {"day": day, "kind": kind}
        if kind == "coins":
            B.coins_add(uid, int(val)); result["amount"] = int(val)
        elif kind == "case":
            add_free_cases(uid, "first", int(val)); result["amount"] = int(val)
        elif kind == "skin":
            new = give_skin(uid, val)
            result.update({"skin": val, "title": SKINS[val]["title"], "rarity": SKINS[val]["rarity"], "new": new})
            if not new:
                refund = dup_refund(val, 0)
                B.coins_add(uid, refund); result["refund"] = refund
        _w("INSERT INTO advent_claims (user_id, day, kind, value, ts) VALUES (?, ?, ?, ?, ?) ON CONFLICT(user_id, day) DO NOTHING",
           (uid, day, kind, str(val), _now()))
        result.update({"balance": B.coins_get(uid), "free": free_cases(uid, "first")})
        return result


def advent_view(uid: int) -> dict:
    today = advent_today(); claimed = advent_claims(uid); days = []
    for d in range(1, 32):
        item = {"day": d, "status": "locked"}
        if d in claimed:
            item["status"] = "claimed"
            kind, val = claimed[d]
            item["reward"] = _reward_dict(kind, val)
        elif d <= today:
            item["status"] = "open"
        days.append(item)
    return {"today": today, "days": days, "year": ADVENT_YEAR, "month": ADVENT_MONTH}


def _reward_dict(kind, val):
    if kind == "skin":
        return {"kind": "skin", "skin": val, "title": SKINS.get(val, {}).get("title", val)}
    return {"kind": kind, "amount": int(val)}


# ============================================================ фоны ====
def owned_bgs(uid: int) -> set:
    return {r[0] for r in _q_all("SELECT bg FROM bg_owned WHERE user_id = ?", (uid,)) if r[0] in BACKGROUNDS}


def give_bg(uid: int, bg: str) -> bool:
    with _op_lock:
        if bg in owned_bgs(uid):
            return False
        _w("INSERT INTO bg_owned (user_id, bg, got_ts) VALUES (?, ?, ?) ON CONFLICT(user_id, bg) DO NOTHING", (uid, bg, _now()))
        return True


def take_bg(uid: int, bg: str) -> None:
    with _op_lock:
        _w("DELETE FROM bg_owned WHERE user_id = ? AND bg = ?", (uid, bg))
        row = _q_one("SELECT bg FROM bg_equipped WHERE user_id = ?", (uid,))
        if row and row[0] == bg:
            _w("DELETE FROM bg_equipped WHERE user_id = ?", (uid,))


def equipped_bg(uid: int):
    row = _q_one("SELECT bg FROM bg_equipped WHERE user_id = ?", (uid,))
    return row[0] if row and row[0] in BACKGROUNDS and row[0] in owned_bgs(uid) else None


def equip_bg(uid: int, bg) -> bool:
    if not bg:
        _w("DELETE FROM bg_equipped WHERE user_id = ?", (uid,)); return True
    if bg not in BACKGROUNDS or bg not in owned_bgs(uid):
        return False
    _w("""INSERT INTO bg_equipped (user_id, bg) VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET bg = excluded.bg""", (uid, bg))
    return True


def buy_bg(uid: int, bg: str):
    if bg not in BACKGROUNDS:
        return {"error": "Такого фона нет."}
    with _op_lock:
        if bg in owned_bgs(uid):
            return {"error": "Этот фон у тебя уже есть."}
        price = BACKGROUNDS[bg][2]
        if not B.coins_spend(uid, price):
            return {"error": f"Не хватает MOGG: нужно {price}."}
        give_bg(uid, bg)
        equip_bg(uid, bg)
    return {"ok": True, "bg": bg, "balance": B.coins_get(uid)}


# ============================================================ питомцы ====
def egg_title(egg: str) -> str:
    if egg in RANDOM_EGGS:
        return RANDOM_EGGS[egg]["title"]
    if egg in PETS:
        return f"Яйцо: {PETS[egg][1].lower()}"
    return egg


def egg_valid(egg: str) -> bool:
    return egg in PETS or egg in RANDOM_EGGS


def egg_price(egg: str) -> int:
    if egg in RANDOM_EGGS:
        return RANDOM_EGGS[egg]["price"]
    return EGG_PRICE[PETS[egg][2]]


def eggs_inventory(uid: int) -> dict:
    return {r[0]: int(r[1]) for r in _q_all("SELECT egg, qty FROM eggs_inv WHERE user_id = ? AND qty > 0", (uid,)) if egg_valid(r[0])}


def give_egg(uid: int, egg: str, n: int = 1) -> None:
    _w("""INSERT INTO eggs_inv (user_id, egg, qty) VALUES (?, ?, ?)
          ON CONFLICT(user_id, egg) DO UPDATE SET qty = eggs_inv.qty + excluded.qty""", (uid, egg, n))


def use_egg(uid: int, egg: str) -> bool:
    with _op_lock:
        row = _q_one("SELECT qty FROM eggs_inv WHERE user_id = ? AND egg = ?", (uid, egg))
        if not row or int(row[0]) <= 0:
            return False
        _w("UPDATE eggs_inv SET qty = qty - 1 WHERE user_id = ? AND egg = ?", (uid, egg))
        return True


def buy_egg(uid: int, egg: str, qty: int = 1):
    if not egg_valid(egg):
        return {"error": "Такого яйца нет."}
    qty = max(1, min(int(qty), 20))
    price = egg_price(egg) * qty
    with _op_lock:
        if not B.coins_spend(uid, price):
            return {"error": f"Не хватает MOGG: нужно {price}."}
        give_egg(uid, egg, qty)
    return {"ok": True, "egg": egg, "qty": qty, "balance": B.coins_get(uid), "eggs": eggs_inventory(uid)}


def owned_pets(uid: int) -> dict:
    out = {}
    for pet, nick, lvl, xp in _q_all("SELECT pet, nick, level, xp FROM pets_owned WHERE user_id = ?", (uid,)):
        if pet in PETS:
            out[pet] = {"nick": nick or PETS[pet][0], "level": int(lvl), "xp": int(xp)}
    return out


def pet_xp_need(level: int) -> int:
    return 100 * level


def give_pet(uid: int, pet: str) -> bool:
    with _op_lock:
        if pet in owned_pets(uid):
            return False
        _w("INSERT INTO pets_owned (user_id, pet, nick, level, xp, got_ts) VALUES (?, ?, ?, 1, 0, ?) ON CONFLICT(user_id, pet) DO NOTHING",
           (uid, pet, PETS[pet][0], _now()))
        if not _q_one("SELECT pet FROM pet_active WHERE user_id = ?", (uid,)):
            _w("INSERT INTO pet_active (user_id, pet) VALUES (?, ?) ON CONFLICT(user_id) DO NOTHING", (uid, pet))
        return True


def take_pet(uid: int, pet: str) -> None:
    with _op_lock:
        _w("DELETE FROM pets_owned WHERE user_id = ? AND pet = ?", (uid, pet))
        row = _q_one("SELECT pet FROM pet_active WHERE user_id = ?", (uid,))
        if row and row[0] == pet:
            _w("DELETE FROM pet_active WHERE user_id = ?", (uid,))


def active_pet(uid: int):
    row = _q_one("SELECT pet FROM pet_active WHERE user_id = ?", (uid,))
    if row and row[0] in PETS and row[0] in owned_pets(uid):
        return row[0]
    return None


def set_active_pet(uid: int, pet: str) -> bool:
    if pet not in owned_pets(uid):
        return False
    _w("""INSERT INTO pet_active (user_id, pet) VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET pet = excluded.pet""", (uid, pet))
    return True


def roll_pet(egg: str) -> str:
    if egg in PETS:
        return egg
    odds = RANDOM_EGGS[egg]["odds"]
    r = _rng.uniform(0, sum(w for _, w in odds)); acc = 0.0; rar = odds[-1][0]
    for rr, w in odds:
        acc += w
        if r < acc:
            rar = rr; break
    pool = [k for k, v in PETS.items() if v[2] == rar]
    return _rng.choice(pool)


def hatch_egg(uid: int, egg: str):
    if not egg_valid(egg):
        return {"error": "Такого яйца нет."}
    with _op_lock:
        if not use_egg(uid, egg):
            return {"error": "У тебя нет такого яйца."}
        pet = roll_pet(egg)
        new = give_pet(uid, pet)
        refund = 0
        if not new:
            refund = PET_DUP_REFUND.get(PETS[pet][2], 0)
            B.coins_add(uid, refund)
        task_track(uid, "hatch")
    name, title, rar = PETS[pet]
    return {"pet": pet, "name": name, "title": title, "rarity": rar, "new": new, "refund": refund, "egg": egg,
            "balance": B.coins_get(uid), "eggs": eggs_inventory(uid), "active": active_pet(uid)}


def pet_feed(uid: int, pet: str):
    with _op_lock:
        own = owned_pets(uid).get(pet)
        if not own:
            return {"error": "У тебя нет такого питомца."}
        if own["level"] >= PET_MAX_LEVEL:
            return {"error": "Питомец уже на максимальном уровне."}
        if not B.coins_spend(uid, PET_FEED_COST):
            return {"error": f"Не хватает MOGG: нужно {PET_FEED_COST}."}
        xp = own["xp"] + PET_FEED_XP; lvl = own["level"]
        while lvl < PET_MAX_LEVEL and xp >= pet_xp_need(lvl):
            xp -= pet_xp_need(lvl); lvl += 1
        if lvl >= PET_MAX_LEVEL:
            xp = 0
        _w("UPDATE pets_owned SET level = ?, xp = ? WHERE user_id = ? AND pet = ?", (lvl, xp, uid, pet))
    return {"ok": True, "pet": pet, "level": lvl, "xp": xp, "need": pet_xp_need(lvl), "up": lvl > own["level"], "balance": B.coins_get(uid)}


def pet_rename(uid: int, pet: str, nick: str):
    nick = re.sub(r"[<>&\n\r\t]", "", (nick or "").strip())[:16]
    if not nick:
        return {"error": "Имя не может быть пустым."}
    if pet not in owned_pets(uid):
        return {"error": "У тебя нет такого питомца."}
    _w("UPDATE pets_owned SET nick = ? WHERE user_id = ? AND pet = ?", (nick, uid, pet))
    return {"ok": True, "nick": nick}


def pet_bonus_pct(uid: int) -> float:
    """Процент надбавки к наградам от активного питомца (применяй: base * (1 + pct/100))."""
    try:
        p = active_pet(uid)
        if not p:
            return 0.0
        o = owned_pets(uid)[p]
        return PET_BONUS[PETS[p][2]] + 0.5 * (o["level"] - 1)
    except Exception:
        return 0.0


# ======================================================= эффекты и магазин ====
def _effect_row(uid: int, kind: str):
    return _q_one("SELECT until_ts, extra, extra2 FROM effects WHERE user_id = ? AND kind = ?", (uid, kind))


def effect_until(uid: int, kind: str) -> int:
    r = _effect_row(uid, kind)
    return int(r[0]) if r and int(r[0]) > _now() else 0


def effect_set(uid: int, kind: str, until: int, extra: int = 0, extra2: int = 0) -> None:
    _w("""INSERT INTO effects (user_id, kind, until_ts, extra, extra2) VALUES (?, ?, ?, ?, ?)
          ON CONFLICT(user_id, kind) DO UPDATE SET until_ts = excluded.until_ts, extra = excluded.extra, extra2 = excluded.extra2""",
       (uid, kind, until, extra, extra2))


def has_shield(uid: int) -> bool:
    """Если True — игрока нельзя грабить (вызови в команде ограбления)."""
    return effect_until(uid, "shield") > 0


def shield_left(uid: int) -> int:
    return max(0, effect_until(uid, "shield") - _now())


def boost_mult(uid: int, kind: str) -> float:
    """kind: 'farm' | 'captcha' | 'aura'. Возвращает 2.0 при активном бусте, иначе 1.0."""
    return 2.0 if effect_until(uid, f"boost_{kind}") > 0 else 1.0


def casino_insure(uid: int, lost: int) -> int:
    """Вызови после проигрыша в казино. Возвращает, сколько MOGG вернули (0 — страховки нет)."""
    lost = int(lost)
    if lost <= 0:
        return 0
    with _op_lock:
        r = _effect_row(uid, "insurance")
        if not r or int(r[0]) <= _now() or int(r[1]) <= 0 or int(r[2]) <= 0:
            return 0
        refund = min(int(lost * INSURANCE_SHARE), int(r[2]))
        if refund <= 0:
            return 0
        effect_set(uid, "insurance", int(r[0]), int(r[1]) - 1, int(r[2]) - refund)
        B.coins_add(uid, refund)
        return refund


def farm_level(uid: int) -> int:
    r = _q_one("SELECT level FROM farm_levels WHERE user_id = ?", (uid,))
    return max(1, min(FARM_MAX, int(r[0]))) if r else 1


def farm_params(uid: int) -> dict:
    """Параметры фермы игрока: cooldown_mult (<1 — быстрее), yield_mult (>1 — больше), boost (×2 при бусте)."""
    lvl = farm_level(uid)
    return {"level": lvl, "cooldown_mult": FARM_COOLDOWN_MULT[lvl], "yield_mult": FARM_YIELD_MULT[lvl], "boost": boost_mult(uid, "farm")}


def farm_reward(uid: int, base: int) -> int:
    p = farm_params(uid)
    return int(base * p["yield_mult"] * p["boost"] * (1 + pet_bonus_pct(uid) / 100.0))


def farm_cooldown(uid: int, base_seconds: float) -> float:
    return base_seconds * farm_params(uid)["cooldown_mult"]


def farm_upgrade(uid: int):
    with _op_lock:
        lvl = farm_level(uid)
        if lvl >= FARM_MAX:
            return {"error": "Ферма уже на максимальном уровне."}
        price = FARM_UPGRADE_PRICE[lvl + 1]
        if not B.coins_spend(uid, price):
            return {"error": f"Не хватает MOGG: нужно {price}."}
        _w("""INSERT INTO farm_levels (user_id, level) VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET level = excluded.level""", (uid, lvl + 1))
    return {"ok": True, "level": lvl + 1, "balance": B.coins_get(uid), "farm": farm_view(uid)}


def farm_view(uid: int) -> dict:
    lvl = farm_level(uid)
    return {"level": lvl, "max": FARM_MAX, "cooldown_pct": int(round((1 - FARM_COOLDOWN_MULT[lvl]) * 100)),
            "yield_pct": int(round((FARM_YIELD_MULT[lvl] - 1) * 100)),
            "next_price": FARM_UPGRADE_PRICE.get(lvl + 1), "next_cooldown_pct": int(round((1 - FARM_COOLDOWN_MULT.get(lvl + 1, FARM_COOLDOWN_MULT[lvl])) * 100)),
            "next_yield_pct": int(round((FARM_YIELD_MULT.get(lvl + 1, FARM_YIELD_MULT[lvl]) - 1) * 100))}


def shop_buy(uid: int, item: str):
    it = SHOP.get(item)
    if not it:
        return {"error": "Такого товара нет."}
    with _op_lock:
        if not B.coins_spend(uid, it["price"]):
            return {"error": f"Не хватает MOGG: нужно {it['price']}."}
        now = _now()
        if it["kind"] == "insurance":
            effect_set(uid, "insurance", now + it["secs"], INSURANCE_BETS, INSURANCE_CAP)
        else:
            cur = effect_until(uid, it["kind"])
            effect_set(uid, it["kind"], max(now, cur) + it["secs"])
    return {"ok": True, "item": item, "balance": B.coins_get(uid), "effects": effects_view(uid)}


def effects_view(uid: int) -> dict:
    out = {}
    now = _now()
    for k, it in SHOP.items():
        r = _effect_row(uid, it["kind"])
        if r and int(r[0]) > now:
            d = {"left": int(r[0]) - now}
            if it["kind"] == "insurance":
                d.update({"bets": int(r[1]), "cap": int(r[2])})
                if d["bets"] <= 0 or d["cap"] <= 0:
                    continue
            out[k] = d
    return out


# ============================================================ лотерея ====
def lottery_period(now=None):
    now = now or _local_now()
    days = (LOTTERY_WEEKDAY - now.weekday()) % 7
    draw = (now + timedelta(days=days)).replace(hour=LOTTERY_HOUR, minute=0, second=0, microsecond=0)
    if draw <= now:
        draw += timedelta(days=7)
    return draw.strftime("%Y-%m-%d"), draw


def _period_draw_ts(period: str) -> int:
    local = datetime.strptime(period, "%Y-%m-%d").replace(hour=LOTTERY_HOUR)
    return int((local - timedelta(hours=B.tz)).replace(tzinfo=timezone.utc).timestamp())


def lottery_state(uid: int) -> dict:
    period, draw = lottery_period()
    tickets = {int(r[0]): int(r[1]) for r in _q_all("SELECT user_id, qty FROM lottery_tickets WHERE period = ?", (period,))}
    total = sum(tickets.values())
    last = _q_one("SELECT period, winner, pot, tickets, ts FROM lottery_draws ORDER BY ts DESC LIMIT 1")
    last_d = None
    if last:
        wname = None
        w = _q_one("SELECT username, name FROM users_seen WHERE user_id = ?", (int(last[1]),))
        if w:
            wname = ("@" + w[0]) if w[0] else (w[1] or None)
        last_d = {"period": last[0], "winner": int(last[1]), "winner_name": wname or f"id{last[1]}", "pot": int(last[2]), "tickets": int(last[3]), "ts": int(last[4]), "me": int(last[1]) == uid}
    return {"price": LOTTERY_PRICE, "period": period, "draw_ts": _period_draw_ts(period), "pot": total * LOTTERY_PRICE + LOTTERY_SEED,
            "tickets_total": total, "my": tickets.get(uid, 0), "max": LOTTERY_MAX_TICKETS, "last": last_d, "now": _now()}


def lottery_buy(uid: int, qty: int):
    qty = int(qty)
    if qty < 1:
        return {"error": "Количество должно быть больше нуля."}
    period, _ = lottery_period()
    with _op_lock:
        row = _q_one("SELECT qty FROM lottery_tickets WHERE period = ? AND user_id = ?", (period, uid))
        mine = int(row[0]) if row else 0
        if mine + qty > LOTTERY_MAX_TICKETS:
            return {"error": f"Максимум {LOTTERY_MAX_TICKETS} билетов на розыгрыш (у тебя {mine})."}
        cost = qty * LOTTERY_PRICE
        if not B.coins_spend(uid, cost):
            return {"error": f"Не хватает MOGG: нужно {cost}."}
        _w("""INSERT INTO lottery_tickets (period, user_id, qty) VALUES (?, ?, ?)
              ON CONFLICT(period, user_id) DO UPDATE SET qty = lottery_tickets.qty + excluded.qty""", (period, uid, qty))
    return {"ok": True, "balance": B.coins_get(uid), "lottery": lottery_state(uid)}


def lottery_tick() -> int:
    """Проводит розыгрыши, время которых настало. Вызывается фоновым потоком раз в несколько минут."""
    done = 0
    with _op_lock:
        for (period,) in _q_all("SELECT DISTINCT period FROM lottery_tickets"):
            if _period_draw_ts(period) > _now():
                continue
            if _q_one("SELECT period FROM lottery_draws WHERE period = ?", (period,)):
                continue
            rows = [(int(u), int(q)) for u, q in _q_all("SELECT user_id, qty FROM lottery_tickets WHERE period = ?", (period,)) if int(q) > 0]
            total = sum(q for _, q in rows)
            if not total:
                continue
            pot = total * LOTTERY_PRICE + LOTTERY_SEED
            r = _rng.uniform(0, total); acc = 0.0; winner = rows[-1][0]
            for u, q in rows:
                acc += q
                if r < acc:
                    winner = u; break
            B.coins_add(winner, pot)
            _w("INSERT INTO lottery_draws (period, winner, pot, tickets, ts) VALUES (?, ?, ?, ?, ?) ON CONFLICT(period) DO NOTHING", (period, winner, pot, total, _now()))
            done += 1
            log.info("Лотерея %s: выиграл %s, банк %s (%s билетов).", period, winner, pot, total)
            _notify(winner, f"🎟 Лотерея MOGG: ты выиграл весь банк — {pot} MOGG! Поздравляем!")
            for u, _ in rows:
                if u != winner:
                    _notify(u, f"🎟 Лотерея MOGG: розыгрыш прошёл, банк {pot} MOGG забрал игрок id{winner}. В следующий раз повезёт!")
    return done


def _lottery_loop():
    time.sleep(20)
    while True:
        try:
            lottery_tick()
        except Exception as e:
            log.warning("lottery_tick: %r", e)
        time.sleep(300)


# ================================================== награды / промокоды ====
def clean_rewards(r: dict) -> dict:
    out = {}
    coins = int(r.get("coins") or 0)
    if coins:
        if not 0 < coins <= 1_000_000:
            raise ValueError("Монеты: от 1 до 1 000 000.")
        out["coins"] = coins
    cases = {}
    for k, q in (r.get("cases") or {}).items():
        q = int(q)
        if q <= 0:
            continue
        if k not in CASES_BY_KEY:
            raise ValueError(f"Нет кейса «{k}».")
        if q > 100:
            raise ValueError("Кейсов не больше 100 за раз.")
        cases[k] = q
    if cases:
        out["cases"] = cases
    skins = list(r.get("skins") or [])
    for s in skins:
        if s not in SKINS:
            raise ValueError(f"Нет рамки «{s}».")
    if skins:
        out["skins"] = skins
    bgs = list(r.get("bgs") or [])
    for b in bgs:
        if b not in BACKGROUNDS:
            raise ValueError(f"Нет фона «{b}».")
    if bgs:
        out["bgs"] = bgs
    eggs = {}
    for e, q in (r.get("eggs") or {}).items():
        q = int(q)
        if q <= 0:
            continue
        if not egg_valid(e):
            raise ValueError(f"Нет яйца «{e}».")
        if q > 50:
            raise ValueError("Яиц не больше 50 за раз.")
        eggs[e] = q
    if eggs:
        out["eggs"] = eggs
    pets = list(r.get("pets") or [])
    for x in pets:
        if x not in PETS:
            raise ValueError(f"Нет питомца «{x}».")
    if pets:
        out["pets"] = pets
    if not out:
        raise ValueError("Награда пустая: добавь монеты, кейс, рамку, фон или яйцо.")
    return out


def apply_rewards(uid: int, rw: dict) -> dict:
    res = {"coins": 0, "cases": {}, "skins": [], "bgs": [], "eggs": {}, "pets": []}
    with _op_lock:
        if rw.get("coins"):
            B.coins_add(uid, int(rw["coins"])); res["coins"] = int(rw["coins"])
        for k, q in (rw.get("cases") or {}).items():
            add_free_cases(uid, k, int(q)); res["cases"][k] = int(q)
        for s in rw.get("skins") or []:
            new = give_skin(uid, s); refund = 0
            if not new:
                refund = dup_refund(s, 0)
                if refund:
                    B.coins_add(uid, refund)
            res["skins"].append({"skin": s, "title": SKINS[s]["title"], "new": new, "refund": refund})
        for b in rw.get("bgs") or []:
            new = give_bg(uid, b); refund = 0
            if not new:
                refund = int(BACKGROUNDS[b][2] * BG_REFUND)
                B.coins_add(uid, refund)
            res["bgs"].append({"bg": b, "title": BACKGROUNDS[b][0], "new": new, "refund": refund})
        for e, q in (rw.get("eggs") or {}).items():
            give_egg(uid, e, int(q)); res["eggs"][e] = int(q)
        for pk in rw.get("pets") or []:
            new = give_pet(uid, pk); refund = 0
            if not new:
                refund = PET_DUP_REFUND.get(PETS[pk][2], 0)
                B.coins_add(uid, refund)
            res["pets"].append({"pet": pk, "title": PETS[pk][0], "new": new, "refund": refund})
    res["balance"] = B.coins_get(uid)
    return res


def reward_text(res: dict) -> str:
    parts = []
    if res.get("coins"):
        parts.append(f"{res['coins']} MOGG")
    for k, q in (res.get("cases") or {}).items():
        parts.append(f"{q}× кейс «{CASES_BY_KEY[k]['title']}»")
    for s in res.get("skins") or []:
        parts.append(f"рамка «{s['title']}»" + ("" if s["new"] else f" (уже есть: +{s['refund']} MOGG)"))
    for b in res.get("bgs") or []:
        parts.append(f"фон «{b['title']}»" + ("" if b["new"] else f" (уже есть: +{b['refund']} MOGG)"))
    for e, q in (res.get("eggs") or {}).items():
        parts.append(f"{q}× {egg_title(e).lower()}")
    for p_ in res.get("pets") or []:
        parts.append(f"питомец «{p_['title']}»" + ("" if p_["new"] else f" (уже есть: +{p_['refund']} MOGG)"))
    return ", ".join(parts) or "—"


def rewards_text_plain(rw: dict) -> str:
    return reward_text({"coins": rw.get("coins", 0), "cases": rw.get("cases", {}),
                        "skins": [{"title": SKINS[s]["title"], "new": True, "refund": 0} for s in rw.get("skins", [])],
                        "bgs": [{"title": BACKGROUNDS[b][0], "new": True, "refund": 0} for b in rw.get("bgs", [])],
                        "eggs": rw.get("eggs", {}),
                        "pets": [{"title": PETS[x][0], "new": True, "refund": 0} for x in rw.get("pets", [])]})


_CODE_ALPHA = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def normalize_code(s: str) -> str:
    return re.sub(r"[^A-Z0-9_\-]", "", (s or "").strip().upper())[:32]


def gen_code(prefix: str = "MOGG") -> str:
    return f"{prefix}-" + "".join(secrets.choice(_CODE_ALPHA) for _ in range(4)) + "-" + "".join(secrets.choice(_CODE_ALPHA) for _ in range(4))


def promo_create(admin_id: int, code: str, rewards: dict, max_uses: int, ttl_hours: float, note: str = "", owner_id: int = 0):
    rw = clean_rewards(rewards)
    code = normalize_code(code) or gen_code()
    max_uses = max(0, int(max_uses or 0)); ttl_hours = float(ttl_hours or 0)
    exp = int(_now() + ttl_hours * 3600) if ttl_hours > 0 else 0
    with _op_lock:
        if _q_one("SELECT code FROM promocodes WHERE code = ?", (code,)):
            raise ValueError("Такой промокод уже есть.")
        _w("INSERT INTO promocodes (code, rewards, max_uses, uses, expires_ts, owner_id, active, note, created_by, created_ts) VALUES (?, ?, ?, 0, ?, ?, 1, ?, ?, ?)",
           (code, json.dumps(rw, ensure_ascii=False), max_uses, exp, int(owner_id), (note or "")[:120], int(admin_id), _now()))
    return {"code": code, "rewards": rw, "text": rewards_text_plain(rw), "max_uses": max_uses, "expires_ts": exp}


_promo_fails = {}


def _promo_blocked(uid: int) -> bool:
    now = time.time()
    lst = [t for t in _promo_fails.get(uid, []) if now - t < 600]
    _promo_fails[uid] = lst
    return len(lst) >= 8


def _promo_fail(uid: int) -> None:
    _promo_fails.setdefault(uid, []).append(time.time())


def promo_redeem(uid: int, raw: str):
    code = normalize_code(raw)
    if not code:
        return {"error": "Введи промокод."}
    if _promo_blocked(uid):
        return {"error": "Слишком много неверных попыток. Подожди пару минут."}
    with _op_lock:
        row = _q_one("SELECT rewards, max_uses, uses, expires_ts, owner_id, active FROM promocodes WHERE code = ?", (code,))
        if not row:
            _promo_fail(uid); return {"error": "Промокод не найден."}
        rewards_json, max_uses, uses, exp, owner, active = row
        max_uses, uses, exp, owner, active = int(max_uses), int(uses), int(exp), int(owner), int(active)
        if not active:
            return {"error": "Промокод отключён."}
        if exp and _now() > exp:
            return {"error": "Срок действия промокода истёк."}
        if owner and owner != uid:
            _promo_fail(uid); return {"error": "Этот промокод выдан другому игроку."}
        if max_uses and uses >= max_uses:
            return {"error": "Промокод уже закончился."}
        if _q_one("SELECT code FROM promo_uses WHERE code = ? AND user_id = ?", (code, uid)):
            return {"error": "Ты уже активировал этот промокод."}
        res = apply_rewards(uid, json.loads(rewards_json))
        _w("INSERT INTO promo_uses (code, user_id, ts) VALUES (?, ?, ?) ON CONFLICT(code, user_id) DO NOTHING", (code, uid, _now()))
        _w("UPDATE promocodes SET uses = uses + 1 WHERE code = ?", (code,))
    return {"ok": True, "code": code, "text": reward_text(res), "rewards": res, "balance": res["balance"]}


def promo_list(limit: int = 200) -> list:
    rows = _q_all("SELECT code, rewards, max_uses, uses, expires_ts, owner_id, active, note, created_ts FROM promocodes ORDER BY created_ts DESC LIMIT ?", (limit,))
    out = []
    for code, rw, mx, us, exp, owner, act, note, cts in rows:
        try:
            txt = rewards_text_plain(json.loads(rw))
        except Exception:
            txt = "?"
        out.append({"code": code, "text": txt, "max_uses": int(mx), "uses": int(us), "expires_ts": int(exp), "owner_id": int(owner),
                    "active": bool(int(act)), "note": note or "", "created_ts": int(cts)})
    return out


# ============================================================ админ ====
def is_admin(user: dict) -> bool:
    if not user:
        return False
    if int(user.get("id") or 0) in ADMIN_IDS:
        return True
    return (user.get("username") or "").lower() in ADMIN_USERNAMES


def admin_log(admin_id: int, action: str, details: str) -> None:
    _w("INSERT INTO admin_log (id, ts, admin_id, action, details) VALUES (?, ?, ?, ?, ?)",
       (secrets.token_hex(8), _now(), int(admin_id), action, (details or "")[:300]))


def resolve_target(raw: str):
    s = (raw or "").strip()
    if not s:
        raise ValueError("Укажи @username или ID игрока.")
    if re.fullmatch(r"-?\d{3,}", s):
        uid = int(s)
        r = _q_one("SELECT username, name FROM users_seen WHERE user_id = ?", (uid,))
        return uid, (("@" + r[0]) if r and r[0] else (r[1] if r and r[1] else f"id{uid}"))
    name = s.lstrip("@").lower()
    r = _q_one("SELECT user_id, username, name FROM users_seen WHERE lower(username) = ?", (name,))
    if not r:
        fn = _hook("find_user")
        if fn:
            try:
                uid = fn(name)
                if uid:
                    return int(uid), "@" + name
            except Exception:
                pass
        raise ValueError("Не нашёл такого игрока. Он должен хотя бы раз открыть мини-приложение — или укажи числовой ID.")
    return int(r[0]), "@" + r[1]


def admin_grant(admin_id: int, target: str, kind: str, p: dict):
    uid, disp = resolve_target(target)
    msg = ""
    with _op_lock:
        if kind == "coins":
            n = int(p.get("amount") or 0)
            if n == 0 or abs(n) > 10_000_000:
                raise ValueError("Сумма: от 1 до 10 000 000 (минус — списать).")
            if n > 0:
                B.coins_add(uid, n); msg = f"+{n} MOGG"
            else:
                if not B.coins_spend(uid, -n):
                    raise ValueError("У игрока меньше MOGG, чем ты хочешь списать.")
                msg = f"{n} MOGG"
        elif kind == "skin":
            s = str(p.get("skin") or "")
            if s not in SKINS:
                raise ValueError("Нет такой рамки.")
            msg = f"рамка «{SKINS[s]['title']}»" + (" выдана" if give_skin(uid, s) else " (уже была)")
        elif kind == "skin_take":
            s = str(p.get("skin") or "")
            if s not in SKINS or not take_skin(uid, s):
                raise ValueError("Эту рамку забрать нельзя.")
            msg = f"рамка «{SKINS[s]['title']}» забрана"
        elif kind == "case":
            k = str(p.get("case") or ""); q = int(p.get("qty") or 1)
            if k not in CASES_BY_KEY or not 0 < q <= 100:
                raise ValueError("Кейс или количество указаны неверно.")
            add_free_cases(uid, k, q); msg = f"{q}× кейс «{CASES_BY_KEY[k]['title']}»"
        elif kind == "bg":
            b = str(p.get("bg") or "")
            if b not in BACKGROUNDS:
                raise ValueError("Нет такого фона.")
            msg = f"фон «{BACKGROUNDS[b][0]}»" + (" выдан" if give_bg(uid, b) else " (уже был)")
        elif kind == "bg_take":
            b = str(p.get("bg") or "")
            if b not in BACKGROUNDS:
                raise ValueError("Нет такого фона.")
            take_bg(uid, b); msg = f"фон «{BACKGROUNDS[b][0]}» забран"
        elif kind == "pet":
            k = str(p.get("pet") or "")
            if k not in PETS:
                raise ValueError("Нет такого питомца.")
            msg = f"питомец «{PETS[k][0]}» ({PETS[k][1]})" + (" выдан" if give_pet(uid, k) else " (уже был)")
        elif kind == "pet_take":
            k = str(p.get("pet") or "")
            if k not in PETS:
                raise ValueError("Нет такого питомца.")
            take_pet(uid, k); msg = f"питомец «{PETS[k][0]}» забран"
        elif kind == "egg":
            e = str(p.get("egg") or ""); q = int(p.get("qty") or 1)
            if not egg_valid(e) or not 0 < q <= 50:
                raise ValueError("Яйцо или количество указаны неверно.")
            give_egg(uid, e, q); msg = f"{q}× {egg_title(e).lower()}"
        elif kind == "effect":
            k = str(p.get("item") or "")
            it = SHOP.get(k)
            if not it:
                raise ValueError("Нет такого эффекта.")
            now = _now()
            if it["kind"] == "insurance":
                effect_set(uid, "insurance", now + it["secs"], INSURANCE_BETS, INSURANCE_CAP)
            else:
                effect_set(uid, it["kind"], max(now, effect_until(uid, it["kind"])) + it["secs"])
            msg = f"эффект «{it['title']}»"
        elif kind == "farm":
            lvl = int(p.get("level") or 1)
            if not 1 <= lvl <= FARM_MAX:
                raise ValueError(f"Уровень фермы: 1–{FARM_MAX}.")
            _w("""INSERT INTO farm_levels (user_id, level) VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET level = excluded.level""", (uid, lvl))
            msg = f"ферма: уровень {lvl}"
        elif kind == "aura":
            n = int(p.get("amount") or 0)
            fn = _hook("aura_add")
            if not fn:
                raise ValueError("В боте не подключена функция aura_add (см. INTEGRATION.md).")
            if n == 0:
                raise ValueError("Укажи количество ауры.")
            chat = p.get("chat_id")
            chats = [int(chat)] if chat not in (None, "", 0, "0") else [c for c, _ in B.user_groups(uid)]
            if not chats:
                raise ValueError("У игрока нет групп. Укажи chat_id вручную.")
            for c in chats:
                fn(c, uid, n)
            msg = f"аура {n:+d} в {len(chats)} чат(ах)"
        else:
            raise ValueError("Неизвестное действие.")
    admin_log(admin_id, kind, f"{disp} ({uid}): {msg}")
    _notify(uid, f"🎁 Администратор выдал тебе: {msg}")
    return {"ok": True, "target": disp, "uid": uid, "text": msg}


def admin_state() -> dict:
    n_users = _q_one("SELECT COUNT(*) FROM users_seen")
    n_promo = _q_one("SELECT COUNT(*) FROM promocodes")
    logs = [{"ts": int(r[0]), "admin": int(r[1]), "action": r[2], "details": r[3]} for r in _q_all("SELECT ts, admin_id, action, details FROM admin_log ORDER BY ts DESC LIMIT 40")]
    return {"users": int(n_users[0]) if n_users else 0, "promos_total": int(n_promo[0]) if n_promo else 0, "promos": promo_list(),
            "log": logs, "catalog": catalog_view()}


def catalog_view() -> dict:
    return {"skins": [{"key": k, "title": v["title"], "rarity": v["rarity"], "cat": v["cat"]} for k, v in SKINS.items()],
            "cases": [{"key": c["key"], "title": c["title"]} for c in CASES],
            "bgs": [{"key": k, "title": v[0], "cat": v[1], "price": v[2], "rarity": v[3]} for k, v in BACKGROUNDS.items()],
            "pets": [{"key": k, "name": v[0], "title": v[1], "rarity": v[2]} for k, v in PETS.items()],
            "eggs": [{"key": k, "title": egg_title(k)} for k in list(RANDOM_EGGS) + list(PETS)],
            "shop": [{"key": k, "title": v["title"]} for k, v in SHOP.items()]}


_seen_cache = {}


def touch_user(user: dict) -> None:
    uid = int(user["id"]); now = time.time()
    if now - _seen_cache.get(uid, 0) < 300:
        return
    _seen_cache[uid] = now
    try:
        _w("""INSERT INTO users_seen (user_id, username, name, ts) VALUES (?, ?, ?, ?)
              ON CONFLICT(user_id) DO UPDATE SET username = excluded.username, name = excluded.name, ts = excluded.ts""",
           (uid, user.get("username") or "", user.get("first_name") or "", _now()))
    except Exception as e:
        log.warning("users_seen: %r", e)


# ============================================================ задания ====
def task_track(uid: int, ev: str, n: int = 1) -> None:
    """Засчитывает событие для заданий: 'command' | 'captcha' | 'game' | 'daily' | 'hatch'."""
    try:
        for t in TASKS:
            if t["ev"] != ev:
                continue
            _w("INSERT INTO tasks_progress (user_id, task_key, progress, claimed, ts) VALUES (?, ?, 0, 0, ?) ON CONFLICT(user_id, task_key) DO NOTHING", (uid, t["key"], _now()))
            _w("UPDATE tasks_progress SET progress = progress + ? WHERE user_id = ? AND task_key = ? AND claimed = 0", (n, uid, t["key"]))
    except Exception as e:
        log.warning("task_track: %r", e)


def tasks_view(uid: int) -> list:
    rows = {r[0]: (int(r[1]), int(r[2]), r[3]) for r in _q_all("SELECT task_key, progress, claimed, code FROM tasks_progress WHERE user_id = ?", (uid,))}
    out = []
    for t in TASKS:
        pr, cl, code = rows.get(t["key"], (0, 0, None))
        out.append({"key": t["key"], "title": t["title"], "desc": t["desc"], "target": t["target"], "progress": min(pr, t["target"]),
                    "done": pr >= t["target"], "claimed": bool(cl), "code": code if cl else None, "reward": rewards_text_plain(t["rewards"])})
    return out


def task_claim(uid: int, key: str):
    t = TASKS_BY_KEY.get(key)
    if not t:
        return {"error": "Такого задания нет."}
    with _op_lock:
        row = _q_one("SELECT progress, claimed, code FROM tasks_progress WHERE user_id = ? AND task_key = ?", (uid, key))
        if not row or int(row[0]) < t["target"]:
            return {"error": "Задание ещё не выполнено."}
        if int(row[1]):
            return {"ok": True, "code": row[2], "already": True, "text": rewards_text_plain(t["rewards"])}
        info = promo_create(0, gen_code("TASK"), t["rewards"], 1, 24 * 30, f"задание {key}", owner_id=uid)
        _w("UPDATE tasks_progress SET claimed = 1, code = ?, ts = ? WHERE user_id = ? AND task_key = ?", (info["code"], _now(), uid, key))
    _notify(uid, f"📋 Задание «{t['title']}» выполнено! Твой промокод: {info['code']} — активируй его в приложении или командой.")
    return {"ok": True, "code": info["code"], "text": info["text"], "expires_ts": info["expires_ts"]}


def track_command(uid: int) -> None:
    """Вызывай в обработчике КАЖДОЙ команды бота (для задания «50 команд»)."""
    task_track(int(uid), "command")


# ============================================================ капча ====
def captcha_reward(seconds: float) -> int:
    """Чем быстрее решил — тем больше MOGG: от CAPTCHA_MAX (мгновенно) до CAPTCHA_MIN (за CAPTCHA_SLOW секунд и дольше)."""
    s = max(0.0, float(seconds))
    k = max(0.0, 1.0 - s / CAPTCHA_SLOW) ** 1.4
    return int(round(CAPTCHA_MIN + (CAPTCHA_MAX - CAPTCHA_MIN) * k))


def on_captcha_solved(uid: int, seconds: float) -> dict:
    """Вызови, когда игрок правильно решил капчу. Начисляет награду (с бустом и питомцем), возвращает подробности."""
    base = captcha_reward(seconds)
    mult = boost_mult(uid, "captcha"); pet = pet_bonus_pct(uid)
    total = int(base * mult * (1 + pet / 100.0))
    B.coins_add(uid, total)
    task_track(uid, "captcha")
    return {"base": base, "boost": mult, "pet_pct": pet, "total": total, "balance": B.coins_get(uid)}


def aura_amount(uid: int, base: int) -> int:
    """Применяет буст ауры и бонус питомца к базовому количеству ауры."""
    return int(base * boost_mult(uid, "aura") * (1 + pet_bonus_pct(uid) / 100.0))


# ====================================================== ежедневный кейс ====
def daily_status(uid: int) -> dict:
    row = _q_one("SELECT last_day, streak, total FROM daily_case WHERE user_id = ?", (uid,))
    today = _day_key(); y = (_local_now() - timedelta(days=1)).strftime("%Y-%m-%d")
    last = row[0] if row else None; streak = int(row[1]) if row else 0
    nxt = (_local_now().replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)) - _local_now()
    return {"available": last != today, "streak": streak if last in (today, y) else 0, "total": int(row[2]) if row else 0,
            "next_in": int(nxt.total_seconds())}


def _daily_label(it: dict) -> dict:
    if it["kind"] == "coins":
        return {"kind": "coins", "icon": "💰", "label": f"{it['amount']} MOGG"}
    if it["kind"] == "case":
        return {"kind": "case", "icon": "🎁", "label": f"Кейс «{CASES_BY_KEY[it['case']]['title']}»"}
    if it["kind"] == "egg":
        return {"kind": "egg", "icon": "🥚", "label": egg_title(it["egg"])}
    return {"kind": "skin", "icon": "🖼", "label": "Рамка"}


def open_daily(uid: int):
    with _op_lock:
        st = daily_status(uid)
        if not st["available"]:
            return {"error": "Сегодняшний кейс уже открыт. Возвращайся завтра!"}
        row = _q_one("SELECT last_day, streak, total FROM daily_case WHERE user_id = ?", (uid,))
        y = (_local_now() - timedelta(days=1)).strftime("%Y-%m-%d")
        streak = (int(row[1]) + 1) if row and row[0] == y else 1
        total = (int(row[2]) if row else 0) + 1
        weights = [d["w"] for d in DAILY]
        it = _rng.choices(DAILY, weights=weights)[0]
        res_rw = {}
        label = _daily_label(it)
        if it["kind"] == "coins":
            amt = int(round(it["amount"] * (1 + min(streak, 7) * 0.05)))
            res_rw["coins"] = amt; label["label"] = f"{amt} MOGG"
        elif it["kind"] == "case":
            res_rw["cases"] = {it["case"]: it["qty"]}
        elif it["kind"] == "egg":
            res_rw["eggs"] = {it["egg"]: 1}
        else:
            sk = _rng.choice(it["pool"]); res_rw["skins"] = [sk]; label["label"] = f"Рамка «{SKINS[sk]['title']}»"; label["skin"] = sk
        bonus = None
        if streak % 7 == 0:
            res_rw.setdefault("cases", {})
            res_rw["cases"]["first"] = res_rw["cases"].get("first", 0) + 1; bonus = "Серия 7 дней: +1 кейс «Первая коллекция»!"
        res = apply_rewards(uid, res_rw)
        _w("""INSERT INTO daily_case (user_id, last_day, streak, total) VALUES (?, ?, ?, ?)
              ON CONFLICT(user_id) DO UPDATE SET last_day = excluded.last_day, streak = excluded.streak, total = excluded.total""",
           (uid, _day_key(), streak, total))
        task_track(uid, "daily")
        reel = [_daily_label(_rng.choices(DAILY, weights=weights)[0]) for _ in range(46)]
        reel[38] = label
    return {"reward": label, "text": reward_text(res), "bonus": bonus, "streak": streak, "reel": reel, "win_index": 38,
            "balance": res["balance"], "daily": daily_status(uid)}


# ========================================================= мини-игры ====
_sessions = {}
_sess_lock = threading.Lock()


def games_view(uid: int) -> list:
    day = _day_key(); out = []
    used = {r[0]: int(r[1]) for r in _q_all("SELECT game, coins FROM game_daily WHERE user_id = ? AND day = ?", (uid, day))}
    for k, g in GAMES.items():
        out.append({"key": k, "title": g["title"], "emoji": g["emoji"], "cap_day": g["cap_day"], "left": max(0, g["cap_day"] - used.get(k, 0)), "cap_run": g["cap_run"]})
    return out


def game_start(uid: int, game: str):
    if game not in GAMES:
        return {"error": "Такой игры нет."}
    sid = secrets.token_hex(8)
    with _sess_lock:
        now = time.time()
        for k in [k for k, v in _sessions.items() if now - v["ts"] > 4 * 3600]:
            _sessions.pop(k, None)
        _sessions[sid] = {"uid": uid, "game": game, "ts": now}
    return {"sid": sid, "game": game, "left": next(g["left"] for g in games_view(uid) if g["key"] == game)}


def _game_coins(game: str, elapsed: float, d: dict) -> int:
    def num(k, default=0):
        try:
            return max(0, int(float(d.get(k, default))))
        except Exception:
            return 0
    if game == "snake":
        apples = min(num("score"), int(elapsed / 0.18)); return apples * 2
    if game == "tetris":
        score = min(num("score"), int(elapsed * 40)); return score // 40 + min(num("lines"), int(elapsed / 1.5))
    if game == "arena":
        kills = min(num("kills"), int(elapsed * 3)); surv = min(num("survived"), int(elapsed) + 2)
        win = bool(d.get("win")) and surv >= 590 and elapsed >= 590
        return kills // 2 + surv // 10 + (150 if win else 0)
    if game == "g2048":
        best = num("best")
        table = {128: 10, 256: 25, 512: 60, 1024: 120, 2048: 250, 4096: 250}
        if best > 2 ** int(2 + elapsed / 1.2):
            best = 0
        return max([v for k, v in table.items() if best >= k] or [0])
    if game == "memory":
        if not d.get("solved"):
            return 0
        return max(10, int(80 - num("moves") * 2 - elapsed / 3))
    return 0


def game_finish(uid: int, sid: str, data: dict):
    with _sess_lock:
        s = _sessions.pop(sid, None)
    if not s or s["uid"] != uid:
        return {"error": "Сессия не найдена или уже завершена."}
    g = GAMES[s["game"]]; elapsed = time.time() - s["ts"]
    coins = 0; note = ""
    if elapsed < g["min_s"]:
        note = f"Слишком короткая игра: награда с {g['min_s']} секунд."
    else:
        coins = min(_game_coins(s["game"], elapsed, data or {}) * INCOME_SCALE, g["cap_run"])
    with _op_lock:
        day = _day_key()
        row = _q_one("SELECT coins FROM game_daily WHERE user_id = ? AND game = ? AND day = ?", (uid, s["game"], day))
        used = int(row[0]) if row else 0
        coins = max(0, min(coins, g["cap_day"] - used))
        if coins and not note:
            pct = pet_bonus_pct(uid)
            B.coins_add(uid, int(coins * (1 + pct / 100.0)))
            _w("""INSERT INTO game_daily (user_id, game, day, coins) VALUES (?, ?, ?, ?)
                  ON CONFLICT(user_id, game, day) DO UPDATE SET coins = game_daily.coins + excluded.coins""", (uid, s["game"], day, coins))
        elif not note and used >= g["cap_day"]:
            note = "Дневной лимит награды за эту игру исчерпан — приходи завтра!"
    if elapsed >= g["min_s"]:
        task_track(uid, "game")
    got = int(coins * (1 + pet_bonus_pct(uid) / 100.0)) if coins else 0
    return {"ok": True, "coins": got, "note": note, "balance": B.coins_get(uid), "games": games_view(uid)}


# ============================================================ рефералы ====
# Ты добавляешь бота в группы, группа засчитывается, и за количество засчитанных групп идут награды.
REF_MIN_MEMBERS = 10   # при добавлении бота в группе должно быть от стольки человек
REF_MIN_ACTIVE = 5     # и бот уже должен увидеть в ней столько разных людей (защита от пустых «накрученных» групп)
_RAR_ORDER = ["common", "uncommon", "rare", "epic", "mythic", "legendary"]


def _upto(rar: str) -> list:
    return _RAR_ORDER[:_RAR_ORDER.index(rar) + 1]


# n — сколько групп нужно. picks — награда «на выбор»: kind skin|bg|pet и допустимые редкости.
REF_TIERS = [
    {"n": 1,  "title": "Первая группа",   "coins": 3000, "cases": {"first": 1}},
    {"n": 2,  "title": "Две группы",      "eggs": {"rnd_basic": 2}},
    {"n": 3,  "title": "Три группы",      "picks": [{"kind": "skin", "rar": _upto("rare")}]},
    {"n": 5,  "title": "Пять групп",      "coins": 10000, "picks": [{"kind": "bg", "rar": ["uncommon", "rare"]}]},
    {"n": 8,  "title": "Восемь групп",    "picks": [{"kind": "pet", "rar": _upto("rare")}]},
    {"n": 10, "title": "Десять групп",    "cases": {"first": 3}, "picks": [{"kind": "skin", "rar": _upto("epic")}]},
    {"n": 15, "title": "Пятнадцать групп", "coins": 25000},
    {"n": 20, "title": "Двадцать групп",  "picks": [{"kind": "pet", "rar": _upto("epic")}, {"kind": "bg", "rar": _upto("epic")}]},
    {"n": 25, "title": "Двадцать пять",   "picks": [{"kind": "skin", "rar": _upto("legendary")}]},
    {"n": 30, "title": "Тридцать групп",  "coins": 40000, "eggs": {"rnd_myth": 1}},
    {"n": 40, "title": "Сорок групп",     "picks": [{"kind": "skin", "rar": ["mythic", "legendary"]}, {"kind": "pet", "rar": ["epic", "mythic"]}]},
    {"n": 50, "title": "ГЛАВНЫЙ ПРИЗ",    "coins": 100000, "picks": [{"kind": "pet", "rar": ["mythic", "legendary"]}], "big": True},
]
REF_TIER_BY_N = {t["n"]: t for t in REF_TIERS}
_PICK_NAME = {"skin": "рамка на выбор", "bg": "фон на выбор", "pet": "питомец на выбор"}


def _rar_span(rars: list) -> str:
    names = [RARITIES[r][0] for r in rars]
    return names[0] if len(names) == 1 else f"{names[0]}–{names[-1]}"


def tier_text(t: dict) -> str:
    parts = []
    if t.get("coins"):
        parts.append(f"{t['coins']:,}".replace(",", " ") + " MOGG")
    for k, q in (t.get("cases") or {}).items():
        parts.append(f"{q}× кейс «{CASES_BY_KEY[k]['title']}»")
    for e, q in (t.get("eggs") or {}).items():
        parts.append(f"{q}× {egg_title(e).lower()}")
    for pk in t.get("picks") or []:
        parts.append(f"{_PICK_NAME[pk['kind']]} ({_rar_span(pk['rar'])})")
    return " + ".join(parts)


def ref_groups(uid: int) -> list:
    rows = _q_all("""SELECT r.chat_id, c.title, r.ts, r.tg_members,
                            (SELECT COUNT(*) FROM members m WHERE m.chat_id = r.chat_id)
                     FROM group_refs r LEFT JOIN chats c ON c.chat_id = r.chat_id
                     WHERE r.inviter_id = ? ORDER BY r.ts""", (uid,))
    out = []
    for chat_id, title, ts, tgm, active in rows:
        tgm, active = int(tgm or 0), int(active or 0)
        out.append({"chat_id": int(chat_id), "title": title or "Группа", "ts": int(ts or 0), "members": tgm, "active": active,
                    "counted": tgm >= REF_MIN_MEMBERS and active >= REF_MIN_ACTIVE,
                    "small": tgm < REF_MIN_MEMBERS})
    return out


def ref_count(uid: int) -> int:
    return sum(1 for g in ref_groups(uid) if g["counted"])


def ref_view(uid: int) -> dict:
    groups = ref_groups(uid)
    cnt = sum(1 for g in groups if g["counted"])
    claimed = {int(r[0]): r[1] for r in _q_all("SELECT tier, choice FROM ref_claims WHERE user_id = ?", (uid,))}
    tiers = []
    for t in REF_TIERS:
        status = "claimed" if t["n"] in claimed else ("ready" if cnt >= t["n"] else "locked")
        tiers.append({"n": t["n"], "title": t["title"], "big": bool(t.get("big")), "text": tier_text(t), "status": status,
                      "picks": [{"kind": pk["kind"], "rar": pk["rar"], "label": _PICK_NAME[pk["kind"]]} for pk in t.get("picks") or []]})
    nxt = next((t["n"] for t in tiers if t["status"] == "locked"), None)
    bot = ""
    try:
        bot = (_hook("bot_username") or (lambda: ""))() or ""
    except Exception:
        pass
    return {"count": cnt, "pending": len(groups) - cnt, "groups": groups[-60:], "tiers": tiers, "next_n": nxt, "max": REF_TIERS[-1]["n"],
            "min_members": REF_MIN_MEMBERS, "min_active": REF_MIN_ACTIVE, "bot": bot,
            "link": f"https://t.me/{bot}?startgroup=true" if bot else ""}


def ref_claim(uid: int, n: int, picks) -> dict:
    tier = REF_TIER_BY_N.get(int(n))
    if not tier:
        return {"error": "Такой награды нет."}
    picks = [str(x) for x in (picks or [])] if isinstance(picks, list) else []
    with _op_lock:
        if _q_one("SELECT 1 FROM ref_claims WHERE user_id = ? AND tier = ?", (uid, tier["n"])):
            return {"error": "Эта награда уже получена."}
        cnt = ref_count(uid)
        if cnt < tier["n"]:
            return {"error": f"Нужно засчитанных групп: {tier['n']}, у тебя {cnt}."}
        specs = tier.get("picks") or []
        if len(picks) != len(specs):
            return {"error": "Сначала выбери награду."}
        rw = {"coins": tier.get("coins", 0), "cases": dict(tier.get("cases") or {}), "eggs": dict(tier.get("eggs") or {}),
              "skins": [], "bgs": [], "pets": []}
        for spec, key in zip(specs, picks):
            if spec["kind"] == "skin":
                ok, tgt = key in SKINS and SKINS[key]["rarity"] in spec["rar"], "skins"
            elif spec["kind"] == "bg":
                ok, tgt = key in BACKGROUNDS and BACKGROUNDS[key][3] in spec["rar"], "bgs"
            else:
                ok, tgt = key in PETS and PETS[key][2] in spec["rar"], "pets"
            if not ok:
                return {"error": "Эту награду выбрать нельзя."}
            rw[tgt].append(key)
        res = apply_rewards(uid, {k: v for k, v in rw.items() if v})
        _w("INSERT INTO ref_claims (user_id, tier, choice, ts) VALUES (?, ?, ?, ?)", (uid, tier["n"], json.dumps(picks), _now()))
    return {"ok": True, "text": reward_text(res), "balance": res["balance"], "ref": ref_view(uid)}


def groups_view(uid: int) -> list:
    """Лукс по группам: в каждой группе ты качаешься с нуля (саб 1) и растёшь отдельно."""
    out = []
    for chat_id, title in B.user_groups(uid)[:50]:
        row = B.lux_get(chat_id, uid)
        pts = row[0] if row else 0
        lvl = B.level_of(pts)
        out.append({"chat_id": chat_id, "title": title or "Группа", "points": pts, "level": lvl, "level_name": level_name(lvl),
                    "per_level": B.per_level, "secret": lvl >= B.secret_idx,
                    "next_need": None if lvl >= B.secret_idx - 1 else (lvl + 1) * B.per_level - pts})
    out.sort(key=lambda g: -g["points"])
    return out


# ============================================================ состояние ====
def level_name(idx: int) -> str:
    return B.LEVELS[min(idx, len(B.LEVELS) - 1)]


def state(uid: int, user: dict) -> dict:
    owned = owned_skins(uid)
    groups = []
    for chat_id, title in B.user_groups(uid)[:50]:
        row = B.lux_get(chat_id, uid)
        pts = row[0] if row else 0
        lvl = B.level_of(pts)
        groups.append({"chat_id": chat_id, "title": title or "Группа", "points": pts, "level": lvl, "level_name": level_name(lvl),
                       "secret": lvl >= B.secret_idx,
                       "next_need": None if lvl >= B.secret_idx - 1 else (lvl + 1) * B.per_level - pts})
    groups.sort(key=lambda g: -g["points"])
    in_cases = {k for c in CASES for k, _ in c["items"]}
    skins = []
    for key, s in SKINS.items():
        src = "default" if key == DEFAULT_SKIN else ("case" if key in in_cases else "advent")
        skins.append({"key": key, "title": s["title"], "rarity": s["rarity"], "owned": key in owned, "source": src,
                      "folder": s["folder"], "prefix": s["prefix"], "cat": s["cat"]})
    cases = []
    for c in CASES:
        cases.append({"key": c["key"], "cat": c["cat"], "title": c["title"], "subtitle": c["subtitle"], "price": c["price"], "status": c["status"],
                      "free": free_cases(uid, c["key"]),
                      "items": [{"skin": k, "chance": ch, "title": SKINS[k]["title"], "rarity": SKINS[k]["rarity"]} for k, ch in c["items"]]})
    return {"user": {"id": uid, "name": user.get("first_name") or user.get("username") or "Игрок", "username": user.get("username")},
            "balance": B.coins_get(uid), "equipped": equipped_skin(uid), "groups": groups, "skins": skins,
            "rarities": {k: {"name": n, "color": c} for k, (n, c) in RARITIES.items()},
            "cases": cases, "case_categories": [{"key": k, "title": t} for k, t in CASE_CATEGORIES],
            "categories": [{"key": k, "title": t, "icon": CASE_CATEGORY_ICONS.get(k, "🗂")} for k, t in CASE_CATEGORIES],   # для страницы рамок и кейсов
            "daily": {"available": False, "next_in": 0},   # ежедневный кейс теперь в «Хабе»
            "advent": advent_view(uid), "levels": [level_name(i) for i in range(B.secret_idx)],
            "frame_variants": FRAME_VARIANTS, "case_price": CASE_PRICE, "is_admin": is_admin(user)}


def hub_state(uid: int, user: dict) -> dict:
    owned = owned_skins(uid); eq = equipped_skin(uid); bgs_o = owned_bgs(uid); pets_o = owned_pets(uid); act = active_pet(uid)
    lvl_idx = 0
    try:
        gs = B.user_groups(uid)
        lvl_idx = max([B.level_of((B.lux_get(c, uid) or [0])[0]) for c, _ in gs] or [0])
    except Exception:
        pass
    return {"user": {"id": uid, "name": user.get("first_name") or user.get("username") or "Игрок", "username": user.get("username")},
            "balance": B.coins_get(uid), "is_admin": is_admin(user), "level_idx": min(lvl_idx, 12),
            "rarities": {k: {"name": n, "color": c} for k, (n, c) in RARITIES.items()},
            "daily": daily_status(uid), "tasks": tasks_view(uid), "games": games_view(uid),
            "shop": {"items": [dict(key=k, title=v["title"], desc=v["desc"], price=v["price"], icon=v["icon"]) for k, v in SHOP.items()],
                     "effects": effects_view(uid), "farm": farm_view(uid), "lottery": lottery_state(uid)},
            "skins": [{"key": k, "title": s["title"], "rarity": s["rarity"], "folder": s["folder"], "prefix": s["prefix"], "owned": k in owned, "cat": s["cat"]} for k, s in SKINS.items()],
            "equipped": eq,
            "bgs": [{"key": k, "title": v[0], "cat": v[1], "price": v[2], "rarity": v[3], "owned": k in bgs_o} for k, v in BACKGROUNDS.items()],
            "bg_equipped": equipped_bg(uid),
            "categories": [{"key": k, "title": t} for k, t in CASE_CATEGORIES],
            "pets": {"catalog": [{"key": k, "name": v[0], "title": v[1], "rarity": v[2], "egg_price": EGG_PRICE[v[2]], "bonus": PET_BONUS[v[2]],
                                  "owned": pets_o.get(k)} for k, v in PETS.items()],
                     "active": act, "eggs": eggs_inventory(uid),
                     "random_eggs": [{"key": k, "title": v["title"], "price": v["price"], "odds": v["odds"]} for k, v in RANDOM_EGGS.items()],
                     "feed_cost": PET_FEED_COST, "max_level": PET_MAX_LEVEL, "bonus_pct": pet_bonus_pct(uid)},
            "referrals": ref_view(uid), "groups": groups_view(uid)}


# ============================================== GIF-карточка с рамкой ====
def _frame_roots():
    out = [os.environ.get("FRAMES_DIR", "").strip(),
           os.path.join(BASE_DIR, "frames"),
           os.path.join(BASE_DIR, "frames", "frames"),
           os.path.join(BASE_DIR, "webp_transparent"),
           os.path.join(BASE_DIR, "ANIMATED_VIEW", "webp_transparent"),
           BASE_DIR]
    return [c for c in out if c and os.path.isdir(c)]


# Старые папки с рамками (как они лежали в репозитории до r10): новая папка -> старая. Если новых файлов нет, берём старые.
LEGACY_FRAME_FOLDERS = {
    "10_dota_immortal": "g1_immortal", "11_dota_torn": "g2_torn", "15_blocks": "g3_blocks", "16_adventure": "g4_adventure",
    "17_neon": "g5_neon", "18_capsule": "g6_capsule",
    "19_garland": "n1_garland", "20_wreath": "n2_wreath", "21_santa": "n3_santa", "22_candy": "n4_candy",
    "23_frost": "n5_frost", "24_baubles": "n6_baubles",
    "25_pumpkin": "h1_pumpkin", "26_ghosts": "h2_ghosts", "27_hearts": "h3_hearts", "28_flowers": "h4_flowers",
    "29_party": "h5_party", "30_fireworks": "h6_fireworks",
    "31_sabers": "m1_sabers", "32_matrix": "m2_matrix", "33_wizard": "m3_wizard", "34_onering": "m4_onering",
    "35_cosmos": "m5_cosmos", "36_bioglow": "m6_bioglow", "37_film": "m7_film",
}


def find_frame(folder: str, fname: str):
    """Ищет файл рамки где угодно: <корень>/<папка>/<файл> или просто <корень>/<файл>
    (на случай, если файлы загрузили на GitHub россыпью, без папки). Если новой папки нет,
    пробует старую (g1_immortal, n1_garland и т.д.)."""
    for r in _frame_roots():
        for p in (os.path.join(r, folder, fname), os.path.join(r, fname)):
            if os.path.isfile(p):
                return p
    old = LEGACY_FRAME_FOLDERS.get(folder)
    m = re.fullmatch(r"(.+)_level_(\d+)\.webp", fname)
    if old and m:
        old_name = f"{old}_level_{m.group(2)}.webp"
        for r in _frame_roots():
            for p in (os.path.join(r, old, old_name), os.path.join(r, old_name)):
                if os.path.isfile(p):
                    return p
    return None


_ready_cache = {}


def skin_ready(skin: str) -> bool:
    """Есть ли у рамки файлы картинок. Рамки без файлов не выпадают из кейсов, чтобы не показывать битые картинки."""
    if skin not in _ready_cache:
        sk = SKINS[skin]
        _ready_cache[skin] = all(find_frame(sk["folder"], f"{sk['prefix']}_level_{i:02d}.webp") for i in (1, FRAME_VARIANTS))
    return _ready_cache[skin]


def frames_root():
    for r in _frame_roots():
        if os.path.isdir(os.path.join(r, SKINS[DEFAULT_SKIN]["folder"])) or \
           os.path.isfile(os.path.join(r, f"{SKINS[DEFAULT_SKIN]['prefix']}_level_01.webp")):
            return r
    return None


def frames_check():
    """Проверка файлов: размер и открывается ли картинка. Возвращает список проблемных."""
    bad, sizes = [], {}
    for k, sk in SKINS.items():
        for i in range(1, FRAME_VARIANTS + 1):
            fn = f"{sk['prefix']}_level_{i:02d}.webp"
            p = find_frame(sk["folder"], fn)
            if not p:
                bad.append(f"{fn}: НЕТ ФАЙЛА"); continue
            size = os.path.getsize(p)
            if k in ("gloomy_moon", "blood_web"):
                sizes[fn] = size
            try:
                with Image.open(p) as im:
                    im.seek(min(8, getattr(im, "n_frames", 1) - 1))
                    im.convert("RGBA")
            except Exception as e:
                bad.append(f"{fn}: {size} байт, ошибка {type(e).__name__}: {str(e)[:60]}")
    return bad, sizes


def frames_report():
    """Для логов: сколько из 13 файлов найдено для каждой рамки."""
    parts = []
    for k, sk in SKINS.items():
        n = sum(1 for i in range(1, FRAME_VARIANTS + 1)
                if find_frame(sk["folder"], f"{sk['prefix']}_level_{i:02d}.webp"))
        parts.append(f"{sk['folder']}={n}")
    return ", ".join(parts)


def frame_variant(level_idx: int) -> int:
    return max(1, min(level_idx + 1, FRAME_VARIANTS))


def frame_file(skin: str, level_idx: int):
    sk = SKINS.get(skin)
    if not sk:
        return None
    return find_frame(sk["folder"], f"{sk['prefix']}_level_{frame_variant(level_idx):02d}.webp")


def have_frames() -> bool:
    return frames_root() is not None and frame_file(DEFAULT_SKIN, 0) is not None


def _asset(*parts):
    """Файл из pets/ или backgrounds/ (ищем в корне проекта и в webapp/)."""
    for root in (BASE_DIR, os.path.join(BASE_DIR, "webapp")):
        p = os.path.join(root, *parts)
        if os.path.isfile(p):
            return p
    if len(parts) > 1 and parts[0] == "pets":   # питомцев могли залить в корень репозитория без папки pets/
        return _asset(*parts[1:])
    return None


def _font(size: int):
    for p in (os.path.join(BASE_DIR, "fonts", "DejaVuSans-Bold.ttf"),
              os.path.join(BASE_DIR, "DejaVuSans-Bold.ttf"),
              "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
              "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf"):
        if os.path.isfile(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _portrait_circle(level_idx: int, radius: int = HOLE_R + 2) -> Image.Image:
    """Круглый портрет уровня (голова выровнена по центру) на светлой подложке."""
    import numpy as np
    n = min(level_idx + 1, 14)
    path = os.path.join(BASE_DIR, f"level_{n:02d}.jpg")
    if not os.path.isfile(path):
        path = os.path.join(BASE_DIR, "levels", f"level_{n:02d}.jpg")
    im = Image.open(path).convert("RGB")
    a = np.array(im.convert("L")); ys, xs = np.where(a < 150)
    top, bot = ys.min(), ys.max(); hy = top + int((bot - top) * 0.5); sel = ys <= hy
    hx0, hx1 = xs[sel].min(), xs[sel].max(); hcx = (hx0 + hx1) / 2; hw = max(1, hx1 - hx0)
    d = radius * 2; scale = min((d * 0.84) / hw, 1.8)
    new = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)
    ox = int(round(radius - hcx * scale))
    oy = int(round(-6 if top <= 3 else (radius - radius * 0.92 - top * scale + 10)))
    cv = Image.new("RGB", (d, d), (252, 250, 246)); cv.paste(new, (ox, oy))
    sh = Image.new("L", (d, d), 0); ImageDraw.Draw(sh).ellipse((0, 0, d - 1, d - 1), fill=255)
    out = Image.new("RGBA", (d, d), (0, 0, 0, 0)); out.paste(cv, (0, 0), sh)
    return out


def _accent_color(frame_rgba: Image.Image):
    import numpy as np
    a = np.asarray(frame_rgba.convert("RGBA"), dtype=np.float32)
    al = a[..., 3] / 255.0
    rgb = a[..., :3]
    mx, mn = rgb.max(-1), rgb.min(-1)
    sat = (mx - mn) / (mx + 1e-6)
    w = al * (sat ** 1.5) * (mx / 255.0)
    if w.sum() < 1e-3:
        return (200, 205, 220)
    col = (rgb * w[..., None]).sum((0, 1)) / w.sum()
    return tuple(int(x) for x in col)


def _background(accent):
    w, h = CARD_W, CARD_H
    ax, ay = FRAME_BOX[0] + 144, FRAME_BOX[1] + 144
    import numpy as np
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    top = np.array([20, 22, 30], np.float32); bot = np.array([9, 10, 14], np.float32)
    k = (yy / h)[..., None]
    base = top * (1 - k) + bot * k
    d = np.sqrt((xx - ax) ** 2 + (yy - ay) ** 2)
    glow = np.exp(-(d / 175.0) ** 2)[..., None] * 0.34
    acc = np.array(accent, np.float32)
    img = base * (1 - glow) + (acc * 0.55 + 18) * glow
    vig = np.clip(1 - ((xx - w / 2) ** 2 / (w * 0.85) ** 2 + (yy - h / 2) ** 2 / (h * 0.95) ** 2) * 0.55, 0.55, 1)[..., None]
    img = np.clip(img * vig, 0, 255).astype(np.uint8)
    return Image.fromarray(img, "RGB").convert("RGBA")


def _bg_image(bg: str):
    """Купленный фон под карточку: по размеру карточки + затемнение снизу под текст."""
    p = _asset("backgrounds", f"{bg}.jpg")
    if not p:
        return None
    im = Image.open(p).convert("RGB")
    s = max(CARD_W / im.width, CARD_H / im.height)
    im = im.resize((int(im.width * s) + 1, int(im.height * s) + 1), Image.LANCZOS)
    x0, y0 = (im.width - CARD_W) // 2, (im.height - CARD_H) // 2
    im = im.crop((x0, y0, x0 + CARD_W, y0 + CARD_H)).convert("RGBA")
    shade = Image.new("RGBA", (CARD_W, CARD_H), (0, 0, 0, 0)); sd = ImageDraw.Draw(shade)
    for y in range(300, CARD_H):
        sd.line([(0, y), (CARD_W, y)], fill=(0, 0, 0, int(190 * ((y - 300) / (CARD_H - 300)) ** 1.2)))
    im.alpha_composite(shade)
    return im


_pet_frames_cache = {}


def _pet_frames(pet: str, size: int):
    key = (pet, size)
    if key in _pet_frames_cache:
        return _pet_frames_cache[key]
    p = _asset("pets", pet, "idle.webp")
    if not p:
        return None
    im = Image.open(p)
    fr = [f.convert("RGBA").resize((size, size), Image.LANCZOS) for f in ImageSequence.Iterator(im)]
    if len(_pet_frames_cache) > 24:
        _pet_frames_cache.clear()
    _pet_frames_cache[key] = fr
    return fr


def _fit_text(draw, text, max_w, start, minimum=14):
    size = start
    while size > minimum:
        f = _font(size)
        if draw.textlength(text, font=f) <= max_w:
            return f
        size -= 1
    return _font(minimum)


_render_lock = threading.Lock()


def card_cache_path(skin: str, level_idx: int, bg=None, pet=None) -> str:
    d = os.path.join(tempfile.gettempdir(), "mogg_cards")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, f"{CARD_VERSION}_{skin}_{level_idx}_{bg or 'x'}_{pet or 'x'}.gif")


def _save_gif(frames, out: str, duration: int = 80, colors: int = 250):
    samp = frames[:: max(1, len(frames) // 4)][:4]
    sheet = Image.new("RGB", (frames[0].width * len(samp), frames[0].height))
    for i, s in enumerate(samp):
        sheet.paste(s, (frames[0].width * i, 0))
    pal = sheet.quantize(colors=colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    q = [f.quantize(palette=pal, dither=Image.Dither.FLOYDSTEINBERG) for f in frames]
    tmp = out + ".tmp"
    q[0].save(tmp, format="GIF", save_all=True, append_images=q[1:], duration=duration, loop=0, disposal=1, optimize=False)
    os.replace(tmp, out)


def render_card(skin: str, level_idx: int, bg=None, pet=None) -> str | None:
    """GIF: по центру круг с портретом и рамкой, фон (купленный) и питомец в углу, снизу «УРОВЕНЬ N».
    Возвращает путь к файлу."""
    if bg and bg not in BACKGROUNDS:
        bg = None
    if pet and pet not in PETS:
        pet = None
    out = card_cache_path(skin, level_idx, bg, pet)
    if os.path.isfile(out) and os.path.getsize(out) > 1000:
        return out
    ff = frame_file(skin, level_idx)
    if not ff:
        return None
    with _render_lock:
        if os.path.isfile(out) and os.path.getsize(out) > 1000:
            return out
        wp = Image.open(ff)
        frames = [f.convert("RGBA") for f in ImageSequence.Iterator(wp)]
        accent = _accent_color(frames[len(frames) // 3])
        base = _bg_image(bg) if bg else None
        bgim = base or _background(accent)
        pr = _portrait_circle(level_idx)
        cx, cy = FRAME_BOX[0] + 144, FRAME_BOX[1] + 144
        bgim.alpha_composite(pr, (cx - pr.width // 2, cy - pr.height // 2))
        pet_fr = _pet_frames(pet, 96) if pet else None
        d = ImageDraw.Draw(bgim)
        lvl_num = min(level_idx + 1, len(B.LEVELS))
        t1 = f"УРОВЕНЬ {lvl_num}"
        f1 = _font(30); w1 = d.textlength(t1, font=f1)
        d.text(((CARD_W - w1) / 2, 326), t1, font=f1, fill=(255, 255, 255, 255), stroke_width=2 if base else 0, stroke_fill=(0, 0, 0, 200))
        name = level_name(level_idx)
        f2 = _fit_text(d, name, CARD_W - 56, 25)
        w2 = d.textlength(name, font=f2)
        acc2 = tuple(min(255, int(c * 0.55 + 125)) for c in accent)
        d.text(((CARD_W - w2) / 2, 372), name, font=f2, fill=acc2 + (255,), stroke_width=2 if base else 0, stroke_fill=(0, 0, 0, 200))
        f3 = _font(13); t3 = "MOGG BOT"; w3 = d.textlength(t3, font=f3)
        d.text(((CARD_W - w3) / 2, 424), t3, font=f3, fill=(170, 178, 195, 255), stroke_width=1 if base else 0, stroke_fill=(0, 0, 0, 200))
        out_frames = []
        for i, fr in enumerate(frames):
            canvas = bgim.copy()
            canvas.alpha_composite(fr, FRAME_BOX)
            if pet_fr:
                canvas.alpha_composite(pet_fr[i % len(pet_fr)], (CARD_W - 100, 66))
            out_frames.append(canvas.convert("RGB"))
        _save_gif(out_frames, out, 80, 250)
    return out


def render_look(uid: int, level_idx: int = 0) -> str | None:
    """Команда «Мой лукс»: персонаж уровня + рамка + купленный фон + активный питомец. Возвращает путь к GIF."""
    return render_card(equipped_skin(uid), level_idx, equipped_bg(uid), active_pet(uid))


def render_pet_card(uid: int, pet: str | None = None) -> str | None:
    """Команда «Мой питомец»: анимированная карточка питомца (имя, уровень, бонус). Возвращает путь к GIF."""
    pet = pet or active_pet(uid)
    if not pet or pet not in PETS:
        return None
    own = owned_pets(uid).get(pet)
    if not own:
        return None
    bg = equipped_bg(uid)
    nick = own["nick"]
    key = hashlib.md5(f"{pet}|{nick}|{own['level']}|{own['xp']}|{bg}".encode()).hexdigest()[:12]
    d_ = os.path.join(tempfile.gettempdir(), "mogg_cards"); os.makedirs(d_, exist_ok=True)
    out = os.path.join(d_, f"{CARD_VERSION}_pet_{pet}_{key}.gif")
    if os.path.isfile(out) and os.path.getsize(out) > 1000:
        return out
    fr = _pet_frames(pet, 300)
    if not fr:
        return None
    name, title, rar = PETS[pet]
    rc = RARITIES.get(rar, ("", "#9aa4b2"))[1].lstrip("#")
    rgb = tuple(int(rc[i:i + 2], 16) for i in (0, 2, 4))
    with _render_lock:
        base = (_bg_image(bg) if bg else None) or _background(rgb)
        d = ImageDraw.Draw(base)
        f1 = _fit_text(d, nick, CARD_W - 60, 30); w1 = d.textlength(nick, font=f1)
        d.text(((CARD_W - w1) / 2, 322), nick, font=f1, fill=(255, 255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0, 200))
        sub = f"{title} · {RARITIES.get(rar, (rar,))[0]} · ур. {own['level']}"
        f2 = _fit_text(d, sub, CARD_W - 40, 19); w2 = d.textlength(sub, font=f2)
        d.text(((CARD_W - w2) / 2, 362), sub, font=f2, fill=rgb + (255,), stroke_width=2, stroke_fill=(0, 0, 0, 200))
        need = pet_xp_need(own["level"]); frac = 1.0 if own["level"] >= PET_MAX_LEVEL else min(1.0, own["xp"] / need)
        bx0, bx1, by = 62, CARD_W - 62, 396
        d.rounded_rectangle([bx0, by, bx1, by + 12], radius=6, fill=(0, 0, 0, 170))
        if frac > 0:
            d.rounded_rectangle([bx0, by, bx0 + max(12, (bx1 - bx0) * frac), by + 12], radius=6, fill=rgb + (255,))
        bonus = f"+{PET_BONUS[rar] + 0.5 * (own['level'] - 1):.1f}% к наградам"
        f3 = _font(14); w3 = d.textlength(bonus, font=f3)
        d.text(((CARD_W - w3) / 2, 418), bonus, font=f3, fill=(235, 240, 250, 255), stroke_width=1, stroke_fill=(0, 0, 0, 200))
        frames = []
        for f in fr:
            c = base.copy(); c.alpha_composite(f, ((CARD_W - 300) // 2, 14)); frames.append(c.convert("RGB"))
        _save_gif(frames, out, 83, 250)
    return out


def hatch_gif_path(pet: str, kind: str = "hatch"):
    """GIF вылупления для бота: kind = 'hatch' | 'egg' | 'idle'. Для отправки через send_animation."""
    return _asset("pets", pet, f"{kind}.gif") if pet in PETS else None


def gif_cache_key(skin: str, level_idx: int, bg=None, pet=None) -> str:
    return f"{CARD_VERSION}:{skin}:{level_idx}:{bg or '-'}:{pet or '-'}"


def gif_file_id(skin: str, level_idx: int, bg=None, pet=None):
    row = _q_one("SELECT file_id FROM gif_cache WHERE key = ?", (gif_cache_key(skin, level_idx, bg, pet),))
    return row[0] if row else None


def gif_file_id_save(skin: str, level_idx: int, file_id: str, bg=None, pet=None) -> None:
    _w("""INSERT INTO gif_cache (key, file_id) VALUES (?, ?)
          ON CONFLICT(key) DO UPDATE SET file_id = excluded.file_id""", (gif_cache_key(skin, level_idx, bg, pet), file_id))


_png_cache = {}


def portrait_png(level_idx: int) -> bytes:
    key = ("portrait", level_idx)
    if key not in _png_cache:
        buf = io.BytesIO(); _portrait_circle(level_idx).save(buf, "PNG", optimize=True); _png_cache[key] = buf.getvalue()
    return _png_cache[key]


def preview_png(skin: str):
    """Неподвижный кадр рамки (для ленты кейса и плиток)."""
    key = ("preview", skin)
    if key not in _png_cache:
        ff = frame_file(skin, FRAME_VARIANTS - 1)
        if not ff:
            return None
        im = Image.open(ff); im.seek(min(8, getattr(im, "n_frames", 1) - 1))
        buf = io.BytesIO(); im.convert("RGBA").save(buf, "PNG", optimize=True); _png_cache[key] = buf.getvalue()
    return _png_cache[key]


# =============================================================== сервер ====
def verify_init_data(init_data: str, token: str, max_age: int = 7 * 86400):
    """Проверка подписи Telegram Web App. Возвращает dict пользователя или None."""
    try:
        if os.environ.get("MOGG_DEV_AUTH") == "1" and init_data.startswith("dev:"):
            parts = init_data.split(":")
            uid = int(parts[1]); uname = parts[2] if len(parts) > 2 and parts[2] else f"dev{uid}"
            return {"id": uid, "first_name": f"Dev{uid}", "username": uname}
        parsed = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
        their = parsed.pop("hash", None)
        if not their:
            return None
        check = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
        secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
        mine = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(mine, their):
            return None
        if time.time() - int(parsed.get("auth_date", "0")) > max_age:
            return None
        user = json.loads(parsed["user"])
        return user if user.get("id") and not user.get("is_bot") else None
    except Exception:
        return None


STATIC_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
                ".webp": "image/webp", ".jpg": "image/jpeg", ".png": "image/png", ".gif": "image/gif", ".svg": "image/svg+xml"}


class Handler(BaseHTTPRequestHandler):
    server_version = "MoggApp/2.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # не засоряем логи
        pass

    # ---- ответы
    def _send(self, code, body: bytes, ctype="application/json; charset=utf-8", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), extra={"Cache-Control": "no-store"})

    def _file(self, path, cache="public, max-age=86400"):
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            return self._send(404, b"not found", "text/plain")
        if not data:  # пустые файлы не отдаём (и не кэшируем у клиента)
            return self._send(404, b"empty file", "text/plain")
        ctype = STATIC_TYPES.get(os.path.splitext(path)[1].lower()) or mimetypes.guess_type(path)[0] or "application/octet-stream"
        self._send(200, data, ctype, {"Cache-Control": cache})

    def _user(self):
        init = self.headers.get("X-Tg-Init-Data", "")
        token = B.token()
        u = verify_init_data(init, token) if init else None
        if not u:
            self._json(401, {"error": "Открой приложение из Telegram."})
            return None
        touch_user(u)
        return u

    # ---- маршруты
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        try:
            path = urllib.parse.urlparse(self.path).path
            ua = self.headers.get("User-Agent", "")
            if "uptimerobot" in ua.lower():
                log.info("Монитор UptimeRobot проверил сайт: %s %s", self.command, path)
            if path in ("/health", "/healthz"):
                return self._send(200, b"ok", "text/plain")
            if path == "/debug":
                bad, sizes = frames_check()
                info = {"build": APP_BUILD, "base_dir": BASE_DIR,
                        "bad_frames": bad, "sizes_05_06": sizes,
                        "frames": frames_report(),
                        "backgrounds_found": sum(1 for k in BACKGROUNDS if _asset("backgrounds", f"{k}.jpg")),
                        "pets_found": sum(1 for k in PETS if _asset("pets", k, "idle.webp")),
                        "root_webp_files": len([f for f in os.listdir(BASE_DIR) if f.endswith(".webp")]),
                        "root_entries": sorted(os.listdir(BASE_DIR))[:80]}
                return self._json(200, info)
            if path in ("/", "/index.html"):
                for cand in (os.path.join(BASE_DIR, "webapp", "index.html"),
                             os.path.join(BASE_DIR, "index.html")):
                    if os.path.isfile(cand):
                        return self._file(cand, "no-cache")
                # файла нет — всё равно отвечаем 200, чтобы health check не падал
                return self._send(200, b"MOGG BOT is running", "text/plain")
            if path in ("/hub", "/hub.html"):
                for cand in (os.path.join(BASE_DIR, "webapp", "hub.html"), os.path.join(BASE_DIR, "hub.html")):
                    if os.path.isfile(cand):
                        return self._file(cand, "no-cache")
                return self._send(404, b"hub.html not found", "text/plain")
            m = re.fullmatch(r"/frames/([A-Za-z0-9_]+)/([A-Za-z0-9_]+\.webp)", path)
            if m:
                fp = find_frame(m.group(1), m.group(2))
                if not fp:
                    return self._send(404, b"no frames", "text/plain")
                return self._file(fp)
            m = re.fullmatch(r"/backgrounds/([a-z_]+)\.jpg", path)
            if m and m.group(1) in BACKGROUNDS:
                fp = _asset("backgrounds", f"{m.group(1)}.jpg")
                return self._file(fp) if fp else self._send(404, b"no background", "text/plain")
            m = re.fullmatch(r"/pets/([a-z]+)/([a-z_]+\.(?:webp|gif|png))", path)
            if m and m.group(1) in PETS:
                fp = _asset("pets", m.group(1), m.group(2))
                return self._file(fp) if fp else self._send(404, b"no pet asset", "text/plain")
            m = re.fullmatch(r"/levels/(\d{1,2})\.jpg", path)
            if m:
                n = int(m.group(1))
                p = os.path.join(BASE_DIR, f"level_{n:02d}.jpg")
                if not os.path.isfile(p):
                    p = os.path.join(BASE_DIR, "levels", f"level_{n:02d}.jpg")
                return self._file(p)
            m = re.fullmatch(r"/portrait/(\d{1,2})\.png", path)
            if m and int(m.group(1)) < 14:
                return self._send(200, portrait_png(int(m.group(1))), "image/png", {"Cache-Control": "public, max-age=86400"})
            m = re.fullmatch(r"/preview/([a-z_]+)\.png", path)
            if m and m.group(1) in SKINS:
                data = preview_png(m.group(1))
                if not data:
                    return self._send(404, b"no preview", "text/plain")
                return self._send(200, data, "image/png", {"Cache-Control": "public, max-age=86400"})
            m = re.fullmatch(r"/card/([a-z_]+)/(\d{1,2})\.gif", path)
            if m and m.group(1) in SKINS and int(m.group(2)) < 14:
                p = render_card(m.group(1), int(m.group(2)))
                return self._file(p) if p else self._send(404, b"no card", "text/plain")
            if path == "/api/state":
                u = self._user()
                if u:
                    self._json(200, state(int(u["id"]), u))
                return
            if path == "/api/hub":
                u = self._user()
                if u:
                    self._json(200, hub_state(int(u["id"]), u))
                return
            if path == "/api/admin/state":
                u = self._user()
                if not u:
                    return
                if not is_admin(u):
                    return self._json(403, {"error": "Нет доступа."})
                return self._json(200, admin_state())
            self._send(404, b"not found", "text/plain")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return   # человек закрыл приложение или картинку на середине загрузки, это не ошибка
        except Exception as e:
            log.exception("GET %s: %r", self.path, e)
            try:
                self._json(500, {"error": "Ошибка сервера."})
            except Exception:
                pass

    def do_POST(self):
        try:
            path = urllib.parse.urlparse(self.path).path
            n = int(self.headers.get("Content-Length", "0") or 0)
            body = json.loads(self.rfile.read(min(n, 20000)) or b"{}")
            if not isinstance(body, dict):
                body = {}
            u = self._user()
            if not u:
                return
            uid = int(u["id"])

            def out(res, ok_code=200):
                self._json(400 if "error" in res else ok_code, res)

            if path == "/api/equip":
                ok = equip_skin(uid, str(body.get("skin", "")))
                return self._json(200 if ok else 400, {"ok": ok, "equipped": equipped_skin(uid)} if ok else {"error": "Эта рамка тебе ещё не принадлежит."})
            if path == "/api/case/open":
                cnt = int(body.get("count") or 1)
                if cnt > 1:
                    return out(open_cases_multi(uid, str(body.get("case", "")), bool(body.get("free")), cnt))
                return out(open_case(uid, str(body.get("case", "")), bool(body.get("free"))))
            if path == "/api/ref/claim":
                return out(ref_claim(uid, int(body.get("tier", 0)), body.get("picks") or []))
            if path == "/api/advent/claim":
                return out(advent_claim(uid, int(body.get("day", 0))))
            if path == "/api/promo/redeem":
                return out(promo_redeem(uid, str(body.get("code", ""))))
            if path == "/api/daily/open":
                return out(open_daily(uid))
            if path == "/api/task/claim":
                return out(task_claim(uid, str(body.get("task", ""))))
            if path == "/api/game/start":
                return out(game_start(uid, str(body.get("game", ""))))
            if path == "/api/game/finish":
                return out(game_finish(uid, str(body.get("sid", "")), body.get("data") or {}))
            if path == "/api/shop/buy":
                return out(shop_buy(uid, str(body.get("item", ""))))
            if path == "/api/farm/upgrade":
                return out(farm_upgrade(uid))
            if path == "/api/lottery/buy":
                return out(lottery_buy(uid, int(body.get("qty", 1))))
            if path == "/api/bg/buy":
                return out(buy_bg(uid, str(body.get("bg", ""))))
            if path == "/api/bg/equip":
                bg = body.get("bg") or None
                ok = equip_bg(uid, str(bg) if bg else None)
                return self._json(200 if ok else 400, {"ok": True, "bg_equipped": equipped_bg(uid)} if ok else {"error": "Этот фон тебе ещё не принадлежит."})
            if path == "/api/egg/buy":
                return out(buy_egg(uid, str(body.get("egg", "")), int(body.get("qty", 1))))
            if path == "/api/pet/hatch":
                return out(hatch_egg(uid, str(body.get("egg", ""))))
            if path == "/api/pet/active":
                ok = set_active_pet(uid, str(body.get("pet", "")))
                return self._json(200 if ok else 400, {"ok": True, "active": active_pet(uid)} if ok else {"error": "У тебя нет такого питомца."})
            if path == "/api/pet/feed":
                return out(pet_feed(uid, str(body.get("pet", ""))))
            if path == "/api/pet/rename":
                return out(pet_rename(uid, str(body.get("pet", "")), str(body.get("nick", ""))))
            if path.startswith("/api/admin/"):
                if not is_admin(u):
                    return self._json(403, {"error": "Нет доступа."})
                try:
                    if path == "/api/admin/promo/create":
                        info = promo_create(uid, str(body.get("code", "")), body.get("rewards") or {}, int(body.get("max_uses") or 0),
                                            float(body.get("ttl_hours") or 0), str(body.get("note", "")))
                        admin_log(uid, "promo_create", f"{info['code']}: {info['text']} (лимит {info['max_uses']})")
                        return self._json(200, {"ok": True, **info})
                    if path == "/api/admin/promo/toggle":
                        code = normalize_code(str(body.get("code", "")))
                        _w("UPDATE promocodes SET active = ? WHERE code = ?", (1 if body.get("active") else 0, code))
                        admin_log(uid, "promo_toggle", f"{code} -> {1 if body.get('active') else 0}")
                        return self._json(200, {"ok": True, "promos": promo_list()})
                    if path == "/api/admin/promo/delete":
                        code = normalize_code(str(body.get("code", "")))
                        _w("DELETE FROM promocodes WHERE code = ?", (code,)); _w("DELETE FROM promo_uses WHERE code = ?", (code,))
                        admin_log(uid, "promo_delete", code)
                        return self._json(200, {"ok": True, "promos": promo_list()})
                    if path == "/api/admin/grant":
                        res = admin_grant(uid, str(body.get("target", "")), str(body.get("kind", "")), body.get("payload") or {})
                        return self._json(200, res)
                    if path == "/api/admin/lookup":
                        t_uid, disp = resolve_target(str(body.get("target", "")))
                        return self._json(200, {"ok": True, "uid": t_uid, "name": disp, "balance": B.coins_get(t_uid),
                                                "skins": sorted(owned_skins(t_uid)), "bgs": sorted(owned_bgs(t_uid)),
                                                "pets": sorted(owned_pets(t_uid)), "farm": farm_level(t_uid)})
                except ValueError as e:
                    return self._json(400, {"error": str(e)})
            self._send(404, b"not found", "text/plain")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return   # человек закрыл приложение или картинку на середине загрузки, это не ошибка
        except Exception as e:
            log.exception("POST %s: %r", self.path, e)
            try:
                self._json(500, {"error": "Ошибка сервера."})
            except Exception:
                pass


_server = None


def _keepalive_loop(url: str, every: int = 240):
    """Раз в 4 минуты заходит на собственный публичный адрес, чтобы платформа
    видела входящий трафик и не усыпляла сервис. Отключить: KEEPALIVE=0."""
    import urllib.request
    time.sleep(30)
    ok_logged = False
    fails = 0
    while True:
        try:
            req = urllib.request.Request(url.rstrip("/") + "/healthz",
                                         headers={"User-Agent": "mogg-keepalive"})
            with urllib.request.urlopen(req, timeout=20) as r:
                if not ok_logged:
                    log.info("Keepalive: публичный адрес отвечает (%s), дальше пишу только ошибки.", r.status)
                    ok_logged = True
                fails = 0
        except Exception as e:
            if ok_logged or fails == 0 or fails % 30 == 0:   # не засоряем лог одним и тем же
                log.warning("Keepalive: не удалось зайти на %s: %r (это не ломает бота; отключить: KEEPALIVE=0)", url, e)
            fails += 1
            ok_logged = False
        time.sleep(every)


class QuietServer(ThreadingHTTPServer):
    """Не засоряет лог обрывами соединения (проверки платформы, закрытие страницы)."""
    def handle_error(self, request, client_address):
        import sys
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError, TimeoutError)):
            return
        super().handle_error(request, client_address)


def start_server(port: int):
    global _server
    if _server is not None:
        return _server
    _server = QuietServer(("0.0.0.0", port), Handler)
    _server.daemon_threads = True
    t = threading.Thread(target=_server.serve_forever, name="mogg-http", daemon=True)
    t.start()
    log.info("Мини-приложение: сервер запущен на порту %s", port)
    try:
        log.info("Сборка %s. Рамки найдены (файлов в папке): %s", APP_BUILD, frames_report())
        log.info("Фоны: %s/%s, питомцы: %s/%s", sum(1 for k in BACKGROUNDS if _asset("backgrounds", f"{k}.jpg")), len(BACKGROUNDS),
                 sum(1 for k in PETS if _asset("pets", k, "idle.webp")), len(PETS))
    except Exception as e:
        log.warning("Не удалось проверить ассеты: %r", e)
    url = os.environ.get("WEBAPP_URL", "").strip()
    if url.startswith("https://") and os.environ.get("KEEPALIVE", "1") != "0":
        threading.Thread(target=_keepalive_loop, args=(url,), name="mogg-keepalive", daemon=True).start()
    threading.Thread(target=_lottery_loop, name="mogg-lottery", daemon=True).start()
    return _server


def stop_server():
    global _server
    if _server:
        _server.shutdown(); _server.server_close(); _server = None
