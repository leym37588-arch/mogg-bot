"""
MOGG BOT — мини-приложение: рамки, кейсы, адвент-календарь, GIF-карточки.

Этот файл подключается из main.py (ничего запускать отдельно не нужно).
"""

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
import tempfile
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image, ImageDraw, ImageFont, ImageSequence

import economy

log = logging.getLogger("mogg-bot.app")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ============================================================ каталог ====
# Рамки (коллекции). Файлы лежат в frames/<folder>/<prefix>_level_01..13.webp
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
# Если рамка уже есть, возвращается ЧАСТЬ цены кейса (в процентах от цены), а не фиксированная сумма.
# Так возврат никогда не превышает цену кейса и дубликаты нельзя «фармить». Хочешь вообще без возврата: поставь 0 во всех.
FREE_DUP_BASE = 1000   # от какой суммы считается возврат за повтор из бесплатных кейсов и подарков
DUP_REFUND_PCT = {"common": 0.10, "uncommon": 0.15, "rare": 0.25, "epic": 0.35, "mythic": 0.45, "legendary": 0.50, "exclusive": 0.50, "base": 0}


def dup_refund(skin_key: str, price: int = 0) -> int:
    """Сколько MOGG вернуть за уже имеющуюся рамку. price — цена кейса (0 — бесплатный кейс или подарок: считаем от FREE_DUP_BASE)."""
    pct = DUP_REFUND_PCT.get(SKINS[skin_key]["rarity"], 0)
    return int((price or FREE_DUP_BASE) * pct)

CASE_PRICE = 5000          # цена обычного кейса: нужно именно нафармить (≈15 минут активной игры)
ADVENT_COINS_SCALE = 1.0   # множитель монет в календаре (1 = как задумано, 0.5 = вдвое меньше)
ADMIN_USERNAMES = {"fafklaf"}                       # только этот ник видит вкладку «Управление»
ADMIN_IDS = {int(x) for x in os.environ.get("ADMIN_IDS", "").replace(" ", "").split(",") if x.isdigit()}

# Новые коллекции рамок (frames/<ключ>/<ключ>_level_01..13.webp)
def _add_sets(cat, rows):
    for key, title, rarity in rows:
        SKINS[key] = {"title": title, "folder": key, "prefix": key, "rarity": rarity, "cat": cat}

_add_sets("games", [
    ("g3_blocks", "Мир блоков", "common"), ("g6_capsule", "Капсулы", "uncommon"), ("g4_adventure", "Приключение", "rare"),
    ("g5_neon", "Неон 2077", "epic"), ("g2_torn", "Рваное знамя", "mythic"), ("g1_immortal", "Бессмертный коготь", "legendary")])
_add_sets("newyear", [
    ("n1_garland", "Гирлянда", "common"), ("n4_candy", "Леденцы", "uncommon"), ("n2_wreath", "Венок", "rare"),
    ("n6_baubles", "Ёлочные шары", "epic"), ("n5_frost", "Мороз", "mythic"), ("n3_santa", "Дед Мороз", "legendary")])
_add_sets("holidays", [
    ("h5_party", "Вечеринка", "common"), ("h4_flowers", "8 Марта", "uncommon"), ("h3_hearts", "Валентин", "rare"),
    ("h2_ghosts", "Призраки", "epic"), ("h1_pumpkin", "Хэллоуин", "mythic"), ("h6_fireworks", "Салют", "legendary")])
_add_sets("movies", [
    ("m7_film", "Киноплёнка", "common"), ("m6_bioglow", "Биолюминесценция", "uncommon"), ("m3_wizard", "Магическая школа", "rare"),
    ("m2_matrix", "Матрица", "epic"), ("m1_sabers", "Световые мечи", "mythic"), ("m5_cosmos", "Чёрная дыра", "mythic"),
    ("m4_onering", "Кольцо с рунами", "legendary")])
for _k in ("ink", "fire", "ice_miyabi", "essence", "gloomy_moon", "blood_web", "raccoon", "snow_leopard", "moon_wolf"):
    SKINS[_k]["cat"] = "classic"

CATEGORIES = [("classic", "Классика", "🗝"), ("games", "Игры", "🎮"), ("newyear", "Новый год", "🎄"),
              ("holidays", "Праздники", "🎉"), ("movies", "Кино", "🎬")]

# Кейсы. chance — проценты, в сумме 100.
CASES = [
    {"key": "first", "cat": "classic", "title": "Первая коллекция", "subtitle": "6 рамок: от обычной до легендарной", "price": CASE_PRICE, "status": "open",
     "items": [("raccoon", 75), ("snow_leopard", 11), ("gloomy_moon", 7), ("blood_web", 4), ("ice_miyabi", 2), ("fire", 1)]},
    {"key": "games", "cat": "games", "title": "Игры", "subtitle": "6 рамок: когти, знамя, неон, блоки", "price": CASE_PRICE, "status": "open",
     "items": [("g3_blocks", 45), ("g6_capsule", 25), ("g4_adventure", 15), ("g5_neon", 9), ("g2_torn", 5), ("g1_immortal", 1)]},
    {"key": "dota", "cat": "games", "title": "Dota", "subtitle": "Бессмертный коготь и Рваное знамя", "price": 7000, "status": "open",
     "items": [("g2_torn", 85), ("g1_immortal", 15)]},
    {"key": "newyear", "cat": "newyear", "title": "Новый год", "subtitle": "гирлянда, венок, Дед Мороз, мороз, шары", "price": CASE_PRICE, "status": "open",
     "items": [("n1_garland", 45), ("n4_candy", 25), ("n2_wreath", 15), ("n6_baubles", 9), ("n5_frost", 5), ("n3_santa", 1)]},
    {"key": "holidays", "cat": "holidays", "title": "Праздники", "subtitle": "Хэллоуин, Валентин, 8 Марта, салют", "price": CASE_PRICE, "status": "open",
     "items": [("h5_party", 45), ("h4_flowers", 25), ("h3_hearts", 15), ("h2_ghosts", 9), ("h1_pumpkin", 5), ("h6_fireworks", 1)]},
    {"key": "movies", "cat": "movies", "title": "Кино", "subtitle": "мечи, матрица, магия, кольцо, космос", "price": CASE_PRICE, "status": "open",
     "items": [("m7_film", 40), ("m6_bioglow", 25), ("m3_wizard", 15), ("m2_matrix", 9), ("m1_sabers", 6), ("m5_cosmos", 4), ("m4_onering", 1)]},
    # ежедневный кейс: бесплатно раз в сутки, выпадают только простые рамки (дубликат = монеты)
    {"key": "daily", "cat": "daily", "title": "Ежедневный кейс", "subtitle": "бесплатно раз в сутки", "price": 0, "status": "open", "daily": True,
     "items": [("raccoon", 22), ("snow_leopard", 12), ("g3_blocks", 14), ("g6_capsule", 10), ("n1_garland", 14), ("n4_candy", 8),
               ("h5_party", 10), ("h4_flowers", 5), ("m7_film", 3), ("m6_bioglow", 2)]},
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
# монеты в календаре уменьшены (кейсы и рамки остались как были); уже полученные награды не меняются
ADVENT = {d: (k, int(round(v * ADVENT_COINS_SCALE, -1)) if k == "coins" else v) for d, (k, v) in ADVENT.items()}

CARD_VERSION = "v2"
APP_BUILD = "r10-promo-games"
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


def init_schema():
    with B.db_lock:
        B.db_exec("""CREATE TABLE IF NOT EXISTS skins_owned (
            user_id BIGINT NOT NULL, skin TEXT NOT NULL, got_ts BIGINT NOT NULL DEFAULT 0,
            PRIMARY KEY (user_id, skin))""")
        B.db_exec("""CREATE TABLE IF NOT EXISTS skin_equipped (
            user_id BIGINT PRIMARY KEY, skin TEXT NOT NULL)""")
        B.db_exec("""CREATE TABLE IF NOT EXISTS cases_inv (
            user_id BIGINT NOT NULL, case_key TEXT NOT NULL, qty BIGINT NOT NULL DEFAULT 0,
            PRIMARY KEY (user_id, case_key))""")
        B.db_exec("""CREATE TABLE IF NOT EXISTS advent_claims (
            user_id BIGINT NOT NULL, day BIGINT NOT NULL, kind TEXT NOT NULL, value TEXT NOT NULL, ts BIGINT NOT NULL DEFAULT 0,
            PRIMARY KEY (user_id, day))""")
        B.db_exec("""CREATE TABLE IF NOT EXISTS gif_cache (
            key TEXT PRIMARY KEY, file_id TEXT NOT NULL)""")
        B.db_exec("""CREATE TABLE IF NOT EXISTS promos (
            code TEXT PRIMARY KEY, rewards TEXT NOT NULL, max_uses BIGINT NOT NULL DEFAULT 0, uses BIGINT NOT NULL DEFAULT 0,
            expires_ts BIGINT NOT NULL DEFAULT 0, owner BIGINT NOT NULL DEFAULT 0, active BIGINT NOT NULL DEFAULT 1,
            note TEXT NOT NULL DEFAULT '', created_ts BIGINT NOT NULL DEFAULT 0)""")
        B.db_exec("""CREATE TABLE IF NOT EXISTS promo_uses (
            code TEXT NOT NULL, user_id BIGINT NOT NULL, ts BIGINT NOT NULL DEFAULT 0, PRIMARY KEY (code, user_id))""")
        B.db_exec("""CREATE TABLE IF NOT EXISTS app_users (
            user_id BIGINT PRIMARY KEY, username TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '', seen_ts BIGINT NOT NULL DEFAULT 0)""")
        B.db_exec("""CREATE TABLE IF NOT EXISTS daily_claims (user_id BIGINT PRIMARY KEY, day BIGINT NOT NULL)""")
        B.db_exec("""CREATE TABLE IF NOT EXISTS task_progress (
            user_id BIGINT NOT NULL, task TEXT NOT NULL, n BIGINT NOT NULL DEFAULT 0, claimed BIGINT NOT NULL DEFAULT 0,
            PRIMARY KEY (user_id, task))""")
        B.db_exec("""CREATE TABLE IF NOT EXISTS game_earn (
            user_id BIGINT NOT NULL, day BIGINT NOT NULL, coins BIGINT NOT NULL DEFAULT 0, PRIMARY KEY (user_id, day))""")
    log.info("Мини-приложение: таблицы готовы.")


_op_lock = threading.RLock()  # чтобы покупки/награды не пересекались

# ============================================================ рамки ====
def owned_skins(uid: int) -> set:
    rows = B.db_run("SELECT skin FROM skins_owned WHERE user_id = ?", (uid,), "all")
    s = {r[0] for r in rows if r[0] in SKINS}
    s.add(DEFAULT_SKIN)
    return s


def give_skin(uid: int, skin: str) -> bool:
    """True — рамка новая; False — уже была."""
    with _op_lock:
        if skin in owned_skins(uid):
            return False
        B.db_run("INSERT INTO skins_owned (user_id, skin, got_ts) VALUES (?, ?, ?) ON CONFLICT(user_id, skin) DO NOTHING",
                 (uid, skin, int(time.time())))
        return True


def equipped_skin(uid: int) -> str:
    row = B.db_run("SELECT skin FROM skin_equipped WHERE user_id = ?", (uid,), "one")
    skin = row[0] if row else DEFAULT_SKIN
    return skin if skin in owned_skins(uid) else DEFAULT_SKIN


def equip_skin(uid: int, skin: str) -> bool:
    if skin not in SKINS or skin not in owned_skins(uid):
        return False
    B.db_run("""INSERT INTO skin_equipped (user_id, skin) VALUES (?, ?)
                ON CONFLICT(user_id) DO UPDATE SET skin = excluded.skin""", (uid, skin))
    return True


# ============================================================ кейсы ====
def today_num() -> int:
    return int((time.time() + B.tz * 3600) // 86400)


def daily_available(uid: int) -> bool:
    row = B.db_run("SELECT day FROM daily_claims WHERE user_id = ?", (uid,), "one")
    return not row or int(row[0]) < today_num()


def daily_next_in() -> int:
    return int(86400 - ((time.time() + B.tz * 3600) % 86400))


def free_cases(uid: int, case_key: str = "first") -> int:
    row = B.db_run("SELECT qty FROM cases_inv WHERE user_id = ? AND case_key = ?", (uid, case_key), "one")
    return int(row[0]) if row else 0


def add_free_cases(uid: int, case_key: str, n: int) -> None:
    B.db_run("""INSERT INTO cases_inv (user_id, case_key, qty) VALUES (?, ?, ?)
                ON CONFLICT(user_id, case_key) DO UPDATE SET qty = cases_inv.qty + excluded.qty""", (uid, case_key, n))


def use_free_case(uid: int, case_key: str) -> bool:
    with _op_lock:
        if free_cases(uid, case_key) <= 0:
            return False
        B.db_run("UPDATE cases_inv SET qty = qty - 1 WHERE user_id = ? AND case_key = ?", (uid, case_key))
        return True


_rng = random.SystemRandom()


def roll_case(case: dict) -> str:
    r = _rng.uniform(0, sum(c for _, c in case["items"]))
    acc = 0.0
    for skin, chance in case["items"]:
        acc += chance
        if r < acc:
            return skin
    return case["items"][0][0]


def build_reel(case: dict, winner: str, length: int = 46, win_index: int = 38):
    """Лента для анимации открытия: победитель стоит на позиции win_index."""
    reel = [roll_case(case) for _ in range(length)]
    reel[win_index] = winner
    return reel, win_index


def open_cases_multi(uid: int, case_key: str, use_free: bool, count: int):
    """Открыть сразу 3 / 5 / 10 кейсов. Возвращает список выпавшего."""
    case = CASES_BY_KEY.get(case_key)
    if count not in (3, 5, 10) or not case or case["status"] != "open" or case.get("daily"):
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
                refund = dup_refund(skin, case["price"])
                if refund:
                    B.coins_add(uid, refund)
                refund_total += refund
            results.append({"skin": skin, "title": SKINS[skin]["title"], "rarity": SKINS[skin]["rarity"], "new": new, "refund": refund})
    return {"multi": True, "results": results, "refund_total": refund_total, "balance": B.coins_get(uid), "free": free_cases(uid, case_key)}


def open_case(uid: int, case_key: str, use_free: bool):
    case = CASES_BY_KEY.get(case_key)
    if not case or case["status"] != "open":
        return {"error": "Этот кейс пока недоступен."}
    with _op_lock:
        if case.get("daily"):
            if not daily_available(uid):
                return {"error": "Ежедневный кейс уже открыт. Приходи завтра."}
            B.db_run("""INSERT INTO daily_claims (user_id, day) VALUES (?, ?)
                        ON CONFLICT(user_id) DO UPDATE SET day = excluded.day""", (uid, today_num()))
        elif use_free:
            if not use_free_case(uid, case_key):
                return {"error": "У тебя нет бесплатных кейсов."}
        else:
            if not B.coins_spend(uid, case["price"]):
                return {"error": f"Не хватает MOGG: нужно {case['price']}."}
        skin = roll_case(case)
        new = give_skin(uid, skin)
        refund = 0
        if not new:
            refund = dup_refund(skin, case["price"])
            if refund:
                B.coins_add(uid, refund)
        reel, win_index = build_reel(case, skin)
    return {"skin": skin, "title": SKINS[skin]["title"], "rarity": SKINS[skin]["rarity"], "new": new, "refund": refund,
            "reel": reel, "win_index": win_index, "balance": B.coins_get(uid), "free": free_cases(uid, case_key)}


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
    rows = B.db_run("SELECT day, kind, value FROM advent_claims WHERE user_id = ?", (uid,), "all")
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
                refund = dup_refund(val)
                B.coins_add(uid, refund); result["refund"] = refund
        B.db_run("INSERT INTO advent_claims (user_id, day, kind, value, ts) VALUES (?, ?, ?, ?, ?) ON CONFLICT(user_id, day) DO NOTHING",
                 (uid, day, kind, str(val), int(time.time())))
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



# ============================================================ пользователи / админ ====
def record_user(user: dict) -> None:
    """Запоминаем ник, чтобы админ мог выдавать по @username."""
    try:
        uid = int(user["id"]); un = (user.get("username") or "").lower(); nm = user.get("first_name") or ""
        B.db_run("""INSERT INTO app_users (user_id, username, name, seen_ts) VALUES (?, ?, ?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET username = excluded.username, name = excluded.name, seen_ts = excluded.seen_ts""",
                 (uid, un, nm, int(time.time())))
    except Exception as e:
        log.warning("record_user: %r", e)


def is_admin(user: dict) -> bool:
    return (user.get("username") or "").lower() in ADMIN_USERNAMES or int(user.get("id", 0)) in ADMIN_IDS


def resolve_target(target: str):
    t = (target or "").strip().lstrip("@").lower()
    if not t:
        return None
    if t.isdigit():
        return int(t)
    row = B.db_run("SELECT user_id FROM app_users WHERE username = ?", (t,), "one")
    return int(row[0]) if row else None


# ============================================================ награды / промокоды ====
CODE_RE = re.compile(r"[A-Z0-9_-]{3,32}")


def grant(uid: int, rw: dict) -> list:
    """Выдаёт набор наград {coins, cases:{key:qty}, skins:[..], aura}. Возвращает список строк для показа."""
    out = []
    with _op_lock:
        coins = int(rw.get("coins") or 0)
        if coins:
            B.coins_add(uid, coins); out.append(f"💰 +{coins} MOGG")
        for ck, qty in (rw.get("cases") or {}).items():
            qty = int(qty)
            if ck in CASES_BY_KEY and qty > 0 and not CASES_BY_KEY[ck].get("daily"):
                add_free_cases(uid, ck, qty); out.append(f"🎁 кейс «{CASES_BY_KEY[ck]['title']}» ×{qty}")
        for sk in rw.get("skins") or []:
            if sk in SKINS:
                if give_skin(uid, sk):
                    out.append(f"🖼 рамка «{SKINS[sk]['title']}»")
                else:
                    refund = dup_refund(sk)
                    if refund:
                        B.coins_add(uid, refund)
                    out.append(f"🖼 «{SKINS[sk]['title']}» уже была: +{refund} MOGG")
        aura = int(rw.get("aura") or 0)
        if aura:
            out.append(grant_aura(uid, aura, rw.get("chat_id")))
    return out


def grant_aura(uid: int, amount: int, chat_id=None) -> str:
    fn = getattr(B, "lux_add", None)
    if not fn:
        return "✨ аура: функция lux_add не подключена в main.py"
    try:
        if not chat_id:
            groups = B.user_groups(uid)
            best = None
            for cid, _t in groups:
                row = B.lux_get(cid, uid); pts = row[0] if row else 0
                if best is None or pts > best[1]:
                    best = (cid, pts)
            if not best:
                return "✨ аура: у игрока нет общих групп с ботом"
            chat_id = best[0]
        fn(int(chat_id), uid, int(amount))
        return f"✨ аура {amount:+d}"
    except Exception as e:
        log.warning("grant_aura: %r", e)
        return "✨ аура: не удалось выдать"


def _promo_row(code: str):
    return B.db_run("SELECT code, rewards, max_uses, uses, expires_ts, owner, active, note, created_ts FROM promos WHERE code = ?", (code,), "one")


def promo_dict(r) -> dict:
    return {"code": r[0], "rewards": json.loads(r[1] or "{}"), "max_uses": int(r[2]), "uses": int(r[3]), "expires_ts": int(r[4]),
            "owner": int(r[5]), "active": bool(r[6]), "note": r[7], "created_ts": int(r[8])}


def make_code(n: int = 8) -> str:
    return "".join(_rng.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(n))


def clean_rewards(body: dict) -> dict:
    rw = {}
    if int(body.get("coins") or 0) > 0:
        rw["coins"] = min(int(body["coins"]), 10_000_000)
    cs = {k: min(int(v), 1000) for k, v in (body.get("cases") or {}).items() if k in CASES_BY_KEY and int(v or 0) > 0 and not CASES_BY_KEY[k].get("daily")}
    if cs:
        rw["cases"] = cs
    sk = [k for k in (body.get("skins") or []) if k in SKINS]
    if sk:
        rw["skins"] = sk
    if int(body.get("aura") or 0) > 0:
        rw["aura"] = min(int(body["aura"]), 10_000_000)
    return rw


def promo_create(body: dict, by: int, owner: int = 0, code: str = ""):
    rw = clean_rewards(body)
    if not rw:
        return {"error": "Выбери хотя бы одну награду."}
    code = (code or str(body.get("code") or "")).strip().upper() or make_code()
    if not CODE_RE.fullmatch(code):
        return {"error": "Код: 3–32 символа, A–Z, цифры, - и _."}
    hours = float(body.get("hours") or 0)
    exp = int(time.time() + hours * 3600) if hours > 0 else 0
    with _op_lock:
        if _promo_row(code):
            return {"error": "Такой код уже существует."}
        B.db_run("INSERT INTO promos (code, rewards, max_uses, uses, expires_ts, owner, active, note, created_ts) VALUES (?, ?, ?, 0, ?, ?, 1, ?, ?)",
                 (code, json.dumps(rw, ensure_ascii=False), max(0, int(body.get("max_uses") or 0)), exp, owner,
                  str(body.get("note") or "")[:80], int(time.time())))
    return {"ok": True, "code": code, "rewards": rw, "expires_ts": exp}


def promo_redeem(uid: int, code: str):
    code = (code or "").strip().upper()
    if not CODE_RE.fullmatch(code):
        return {"error": "Неверный формат кода."}
    with _op_lock:
        r = _promo_row(code)
        if not r:
            return {"error": "Такого промокода нет."}
        pr = promo_dict(r)
        if not pr["active"]:
            return {"error": "Промокод отключён."}
        if pr["expires_ts"] and time.time() > pr["expires_ts"]:
            return {"error": "Срок действия промокода истёк."}
        if pr["owner"] and pr["owner"] != uid:
            return {"error": "Этот промокод выдан другому игроку."}
        if pr["max_uses"] and pr["uses"] >= pr["max_uses"]:
            return {"error": "Промокод закончился."}
        if B.db_run("SELECT 1 FROM promo_uses WHERE code = ? AND user_id = ?", (code, uid), "one"):
            return {"error": "Ты уже активировал этот промокод."}
        B.db_run("INSERT INTO promo_uses (code, user_id, ts) VALUES (?, ?, ?) ON CONFLICT(code, user_id) DO NOTHING", (code, uid, int(time.time())))
        B.db_run("UPDATE promos SET uses = uses + 1 WHERE code = ?", (code,))
        got = grant(uid, pr["rewards"])
    return {"ok": True, "got": got, "balance": B.coins_get(uid)}


def promos_list() -> list:
    rows = B.db_run("SELECT code, rewards, max_uses, uses, expires_ts, owner, active, note, created_ts FROM promos ORDER BY created_ts DESC", (), "all")
    return [promo_dict(r) for r in rows[:100]]


def admin_give(body: dict):
    uid = resolve_target(str(body.get("target", "")))
    if not uid:
        return {"error": "Игрок не найден. Нужен числовой ID или @ник того, кто открывал приложение/писал боту."}
    coins, aura = int(body.get("coins") or 0), int(body.get("aura") or 0)
    rw = clean_rewards({"cases": {body.get("case"): body.get("case_qty") or 1} if body.get("case") else {},
                        "skins": [body.get("skin")] if body.get("skin") else []})
    if not rw and not coins and not aura:
        return {"error": "Выбери, что выдать или забрать."}
    got = []
    with _op_lock:
        if coins > 0:
            B.coins_add(uid, coins); got.append(f"💰 +{coins} MOGG")
        elif coins < 0:
            take = min(-coins, B.coins_get(uid))
            if take:
                B.coins_spend(uid, take)
            got.append(f"💰 −{take} MOGG (забрано)")
        if aura:
            if body.get("chat_id"):
                rw["chat_id"] = body["chat_id"]
            got.append(grant_aura(uid, aura, body.get("chat_id")))
        if rw:
            got += grant(uid, rw)
    return {"ok": True, "uid": uid, "got": got, "balance": B.coins_get(uid)}


# ============================================================ задания ====
TASKS = [
    {"key": "cmds50", "title": "Использовать 50 команд бота", "goal": 50, "reward": {"coins": 500}},
]
TASKS_BY_KEY = {t["key"]: t for t in TASKS}


def _task_row(uid, key):
    r = B.db_run("SELECT n, claimed FROM task_progress WHERE user_id = ? AND task = ?", (uid, key), "one")
    return (int(r[0]), bool(r[1])) if r else (0, False)


def task_count_command(uid: int):
    """Вызывается на каждую команду бота (см. extras.py). Возвращает промокод, если задание только что выполнено."""
    t = TASKS_BY_KEY["cmds50"]
    with _op_lock:
        n, claimed = _task_row(uid, t["key"])
        if claimed:
            return None
        n += 1
        B.db_run("""INSERT INTO task_progress (user_id, task, n, claimed) VALUES (?, ?, ?, 0)
                    ON CONFLICT(user_id, task) DO UPDATE SET n = excluded.n""", (uid, t["key"], n))
        if n >= t["goal"]:
            return task_finish(uid, t)
    return None


def task_finish(uid: int, t: dict):
    B.db_run("UPDATE task_progress SET claimed = 1 WHERE user_id = ? AND task = ?", (uid, t["key"]))
    res = promo_create(t["reward"], by=0, owner=uid, code="TASK-" + make_code(6))
    return res.get("code")


def tasks_view(uid: int) -> list:
    out = []
    for t in TASKS:
        n, claimed = _task_row(uid, t["key"])
        item = {"key": t["key"], "title": t["title"], "goal": t["goal"], "n": min(n, t["goal"]), "reward": t["reward"], "done": claimed}
        if claimed:  # показываем уже выданный промокод
            rows = B.db_run("SELECT code FROM promos WHERE owner = ? ORDER BY created_ts DESC", (uid,), "all")
            item["code"] = next((r[0] for r in rows if r[0].startswith("TASK-")), None)
        out.append(item)
    return out


# ============================================================ мини-игры ====
GAMES = {
    # score -> монеты; rate — максимум очков в секунду (защита от накрутки); cap — максимум монет за заход
    "snake":    {"title": "Змейка",      "icon": "🐍", "per": 3,  "rate": 2.5, "cap": 150, "min_s": 5},
    "tetris":   {"title": "Тетрис",      "icon": "🧱", "per": 8,  "rate": 0.6, "cap": 240, "min_s": 10},
    "arena":    {"title": "Арена: Adam vs саб", "icon": "⚔️", "per": 2, "rate": 6, "cap": 700, "min_s": 20, "win_bonus": 200},
    "reaction": {"title": "Реакция",     "icon": "⚡", "per": 1,  "rate": 100, "cap": 120, "min_s": 5},
    "memory":   {"title": "Мемори",      "icon": "🃏", "per": 1,  "rate": 100, "cap": 100, "min_s": 10},
}
GAMES_DAILY_CAP = economy.DAILY_CAP   # общий дневной лимит с играми в чате (см. economy.py)
_sessions = {}


def game_earned(uid: int) -> int:
    r = B.db_run("SELECT coins FROM game_earn WHERE user_id = ? AND day = ?", (uid, today_num()), "one")
    return int(r[0]) if r else 0


def game_start(uid: int, game: str):
    if game not in GAMES:
        return {"error": "Нет такой игры."}
    now = time.time()
    for k in [k for k, v in _sessions.items() if now - v[2] > 3600]:
        _sessions.pop(k, None)
    sid = make_code(16)
    _sessions[sid] = (uid, game, now)
    return {"sid": sid, "earned": game_earned(uid), "cap": GAMES_DAILY_CAP}


def game_finish(uid: int, sid: str, score: int, win: bool = False):
    sess = _sessions.pop(sid, None)
    if not sess or sess[0] != uid:
        return {"error": "Игровая сессия не найдена."}
    g = GAMES[sess[1]]; el = time.time() - sess[2]
    score = max(0, int(score))
    if el < g["min_s"] or score > el * g["rate"] + 3:
        return {"ok": True, "coins": 0, "note": "Результат не засчитан (слишком быстро).", "balance": B.coins_get(uid), "earned": game_earned(uid), "cap": GAMES_DAILY_CAP}
    if sess[1] == "memory":
        coins = max(0, 100 - int(el) * 1) if score else 0           # score=1 — собрал все пары; чем быстрее, тем больше
    elif sess[1] == "reaction":
        coins = min(g["cap"], max(0, score))                        # score = сумма очков за 5 раундов (посчитана на клиенте)
    else:
        coins = score * g["per"] + (g.get("win_bonus", 0) if win else 0)
    coins = min(coins, g["cap"] + g.get("win_bonus", 0))
    with _op_lock:
        left = max(0, GAMES_DAILY_CAP - game_earned(uid))
        coins = min(coins, left)
        if coins > 0:
            B.db_run("""INSERT INTO game_earn (user_id, day, coins) VALUES (?, ?, ?)
                        ON CONFLICT(user_id, day) DO UPDATE SET coins = game_earn.coins + excluded.coins""", (uid, today_num(), coins))
            coins *= getattr(B, "premium_mult", lambda u: 1)(uid)   # премиум: ×2 / ×3
            B.coins_add(uid, coins)
    return {"ok": True, "coins": coins, "balance": B.coins_get(uid), "earned": game_earned(uid), "cap": GAMES_DAILY_CAP,
            "note": "Дневной лимит монет за игры достигнут." if left <= 0 else ""}


# ============================================================ /капча ====
def captcha_coins(seconds: float) -> int:
    """Награда за капчу (как в main.py): ≤1 с = 300, ≤1.5 с = 280, ≤2 с = 200, ≤2.5 с = 100, дальше 50."""
    return 300 if seconds <= 1 else 280 if seconds <= 1.5 else 200 if seconds <= 2 else 100 if seconds <= 2.5 else 50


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
    skins = []
    for key, s in SKINS.items():
        src = "default" if key == DEFAULT_SKIN else ("case" if any(key == k for c in CASES for k, _ in c["items"]) else "advent")
        dropc = next((c["title"] for c in CASES if not c.get("daily") and any(key == k for k, _ in c["items"])), "")
        skins.append({"key": key, "title": s["title"], "rarity": s["rarity"], "owned": key in owned, "source": src,
                      "folder": s["folder"], "prefix": s["prefix"], "cat": s.get("cat", "classic"), "drop_case": dropc})
    cases = []
    for c in CASES:
        cases.append({"key": c["key"], "title": c["title"], "subtitle": c["subtitle"], "price": c["price"], "status": c["status"],
                      "cat": c.get("cat", "classic"), "daily": bool(c.get("daily")),
                      "free": 0 if c.get("daily") else free_cases(uid, c["key"]),
                      "items": [{"skin": k, "chance": ch, "title": SKINS[k]["title"], "rarity": SKINS[k]["rarity"]} for k, ch in c["items"]]})
    return {"user": {"id": uid, "name": user.get("first_name") or user.get("username") or "Игрок", "username": user.get("username")},
            "balance": B.coins_get(uid), "equipped": equipped_skin(uid), "groups": groups, "skins": skins,
            "rarities": {k: {"name": n, "color": c} for k, (n, c) in RARITIES.items()},
            "cases": cases, "advent": advent_view(uid), "levels": [level_name(i) for i in range(B.secret_idx)],
            "frame_variants": FRAME_VARIANTS, "case_price": CASE_PRICE,
            "categories": [{"key": k, "title": t, "icon": i} for k, t, i in CATEGORIES],
            "daily": {"available": daily_available(uid), "next_in": daily_next_in()},
            "is_admin": is_admin(user), "tasks": tasks_view(uid),
            "premium": getattr(B, "premium_info", lambda u: {"tier": 0, "until": 0, "mult": 1})(uid),
            "games": {k: {"title": g["title"], "icon": g["icon"]} for k, g in GAMES.items()},
            "game_earned": game_earned(uid), "game_cap": GAMES_DAILY_CAP}


# ============================================== GIF-карточка с рамкой ====
def _frame_roots():
    out = [os.environ.get("FRAMES_DIR", "").strip(),
           os.path.join(BASE_DIR, "frames"),
           os.path.join(BASE_DIR, "frames", "frames"),
           os.path.join(BASE_DIR, "webp_transparent"),
           os.path.join(BASE_DIR, "ANIMATED_VIEW", "webp_transparent"),
           BASE_DIR]
    return [c for c in out if c and os.path.isdir(c)]


def find_frame(folder: str, fname: str):
    """Ищет файл рамки где угодно: <корень>/<папка>/<файл> или просто <корень>/<файл>
    (на случай, если файлы загрузили на GitHub россыпью, без папки)."""
    for r in _frame_roots():
        for p in (os.path.join(r, folder, fname), os.path.join(r, fname)):
            if os.path.isfile(p):
                return p
    return None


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
    # мягкая тень по краю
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


def _fit_text(draw, text, max_w, start, minimum=14):
    size = start
    while size > minimum:
        f = _font(size)
        if draw.textlength(text, font=f) <= max_w:
            return f
        size -= 1
    return _font(minimum)


_render_lock = threading.Lock()


def card_cache_path(skin: str, level_idx: int) -> str:
    d = os.path.join(tempfile.gettempdir(), "mogg_cards")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, f"{CARD_VERSION}_{skin}_{level_idx}.gif")


def render_card(skin: str, level_idx: int) -> str | None:
    """GIF: по центру круг с портретом и рамкой, снизу «УРОВЕНЬ N» и название. Возвращает путь к файлу."""
    out = card_cache_path(skin, level_idx)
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
        bg = _background(accent)
        # портрет
        pr = _portrait_circle(level_idx)
        cx, cy = FRAME_BOX[0] + 144, FRAME_BOX[1] + 144
        bg.alpha_composite(pr, (cx - pr.width // 2, cy - pr.height // 2))
        # текст
        d = ImageDraw.Draw(bg)
        lvl_num = min(level_idx + 1, len(B.LEVELS))
        t1 = f"УРОВЕНЬ {lvl_num}"
        f1 = _font(30); w1 = d.textlength(t1, font=f1)
        d.text(((CARD_W - w1) / 2, 326), t1, font=f1, fill=(255, 255, 255, 255))
        name = level_name(level_idx)
        f2 = _fit_text(d, name, CARD_W - 56, 25)
        w2 = d.textlength(name, font=f2)
        acc2 = tuple(min(255, int(c * 0.55 + 125)) for c in accent)
        d.text(((CARD_W - w2) / 2, 372), name, font=f2, fill=acc2 + (255,))
        f3 = _font(13); t3 = "MOGG BOT"; w3 = d.textlength(t3, font=f3)
        d.text(((CARD_W - w3) / 2, 424), t3, font=f3, fill=(150, 158, 175, 255))
        out_frames = []
        for fr in frames:
            canvas = bg.copy()
            canvas.alpha_composite(fr, FRAME_BOX)
            out_frames.append(canvas.convert("RGB"))
        # общая палитра
        samp = out_frames[:: max(1, len(out_frames) // 4)][:4]
        sheet = Image.new("RGB", (CARD_W * len(samp), CARD_H))
        for i, s in enumerate(samp):
            sheet.paste(s, (CARD_W * i, 0))
        pal = sheet.quantize(colors=250, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        q = [f.quantize(palette=pal, dither=Image.Dither.FLOYDSTEINBERG) for f in out_frames]
        tmp = out + ".tmp"
        q[0].save(tmp, format="GIF", save_all=True, append_images=q[1:], duration=80, loop=0, disposal=1, optimize=False)
        os.replace(tmp, out)
    return out


def gif_cache_key(skin: str, level_idx: int) -> str:
    return f"{CARD_VERSION}:{skin}:{level_idx}"


def gif_file_id(skin: str, level_idx: int):
    row = B.db_run("SELECT file_id FROM gif_cache WHERE key = ?", (gif_cache_key(skin, level_idx),), "one")
    return row[0] if row else None


def gif_file_id_save(skin: str, level_idx: int, file_id: str) -> None:
    B.db_run("""INSERT INTO gif_cache (key, file_id) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET file_id = excluded.file_id""", (gif_cache_key(skin, level_idx), file_id))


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
            uid = int(init_data.split(":", 1)[1])
            return {"id": uid, "first_name": f"Dev{uid}", "username": f"dev{uid}"}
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
    server_version = "MoggApp/1.0"
    # ИСПРАВЛЕНИЕ утечки потоков: HTTP/1.0 закрывает соединение после каждого ответа,
    # а timeout не даёт зависшим соединениям держать поток вечно.
    protocol_version = "HTTP/1.0"
    timeout = 10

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
        record_user(u)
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
            if path == "/games.js":
                return self._file(os.path.join(BASE_DIR, "games.js"), "no-cache")
            m = re.fullmatch(r"/frames/([A-Za-z0-9_]+)/([A-Za-z0-9_]+\.webp)", path)
            if m:
                fp = find_frame(m.group(1), m.group(2))
                if not fp:
                    return self._send(404, b"no frames", "text/plain")
                return self._file(fp)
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
            m = re.fullmatch(r"/preview/([a-z0-9_]+)\.png", path)
            if m and m.group(1) in SKINS:
                data = preview_png(m.group(1))
                if not data:
                    return self._send(404, b"no preview", "text/plain")
                return self._send(200, data, "image/png", {"Cache-Control": "public, max-age=86400"})
            m = re.fullmatch(r"/card/([a-z0-9_]+)/(\d{1,2})\.gif", path)
            if m and m.group(1) in SKINS and int(m.group(2)) < 14:
                p = render_card(m.group(1), int(m.group(2)))
                return self._file(p) if p else self._send(404, b"no card", "text/plain")
            if path == "/api/state":
                u = self._user()
                if u:
                    self._json(200, state(int(u["id"]), u))
                return
            if path == "/api/admin/promos":
                u = self._user()
                if u:
                    if not is_admin(u):
                        return self._json(403, {"error": "Нет доступа."})
                    self._json(200, {"promos": promos_list()})
                return
            self._send(404, b"not found", "text/plain")
        except Exception as e:
            log.exception("GET %s: %r", self.path, e)
            self._json(500, {"error": "Ошибка сервера."})

    def do_POST(self):
        try:
            path = urllib.parse.urlparse(self.path).path
            n = int(self.headers.get("Content-Length", "0") or 0)
            body = json.loads(self.rfile.read(min(n, 20000)) or b"{}")
            u = self._user()
            if not u:
                return
            uid = int(u["id"])
            if path == "/api/equip":
                ok = equip_skin(uid, str(body.get("skin", "")))
                return self._json(200 if ok else 400, {"ok": ok, "equipped": equipped_skin(uid)} if ok else {"error": "Эта рамка тебе ещё не принадлежит."})
            if path == "/api/case/open":
                cnt = int(body.get("count") or 1)
                res = open_cases_multi(uid, str(body.get("case", "")), bool(body.get("free")), cnt) if cnt > 1 else open_case(uid, str(body.get("case", "")), bool(body.get("free")))
                return self._json(400 if "error" in res else 200, res)
            if path == "/api/advent/claim":
                res = advent_claim(uid, int(body.get("day", 0)))
                return self._json(400 if "error" in res else 200, res)
            if path == "/api/promo/redeem":
                res = promo_redeem(uid, str(body.get("code", "")))
                return self._json(400 if "error" in res else 200, res)
            if path == "/api/game/start":
                res = game_start(uid, str(body.get("game", "")))
                return self._json(400 if "error" in res else 200, res)
            if path == "/api/game/finish":
                res = game_finish(uid, str(body.get("sid", "")), int(body.get("score", 0)), bool(body.get("win")))
                return self._json(400 if "error" in res else 200, res)
            if path.startswith("/api/admin/"):
                if not is_admin(u):
                    return self._json(403, {"error": "Нет доступа."})
                if path == "/api/admin/promo/create":
                    res = promo_create(body, uid)
                elif path == "/api/admin/promo/toggle":
                    r = _promo_row(str(body.get("code", "")).upper())
                    if not r:
                        res = {"error": "Нет такого кода."}
                    else:
                        B.db_run("UPDATE promos SET active = ? WHERE code = ?", (0 if r[6] else 1, r[0])); res = {"ok": True}
                elif path == "/api/admin/promo/delete":
                    B.db_run("DELETE FROM promos WHERE code = ?", (str(body.get("code", "")).upper(),)); res = {"ok": True}
                elif path == "/api/admin/give":
                    res = admin_give(body)
                else:
                    return self._send(404, b"not found", "text/plain")
                return self._json(400 if "error" in res else 200, res)
            self._send(404, b"not found", "text/plain")
        except Exception as e:
            log.exception("POST %s: %r", self.path, e)
            self._json(500, {"error": "Ошибка сервера."})


_server = None


def _keepalive_loop(url: str, every: int = 240):
    """Раз в 4 минуты заходит на собственный публичный адрес, чтобы платформа
    видела входящий трафик и не усыпляла сервис. Отключить: KEEPALIVE=0."""
    import urllib.request
    time.sleep(30)
    ok_logged = False
    while True:
        try:
            req = urllib.request.Request(url.rstrip("/") + "/healthz",
                                         headers={"User-Agent": "mogg-keepalive"})
            with urllib.request.urlopen(req, timeout=20) as r:
                if not ok_logged:
                    log.info("Keepalive: публичный адрес отвечает (%s), дальше пишу только ошибки.", r.status)
                    ok_logged = True
        except Exception as e:
            log.warning("Keepalive: не удалось зайти на %s: %r", url, e)
            ok_logged = False
        time.sleep(every)


class QuietServer(ThreadingHTTPServer):
    """Не засоряет лог обрывами соединения (проверки платформы, закрытие страницы)."""
    daemon_threads = True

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
    except Exception as e:
        log.warning("Не удалось проверить рамки: %r", e)
    url = os.environ.get("WEBAPP_URL", "").strip()
    if url.startswith("https://") and os.environ.get("KEEPALIVE", "1") != "0":
        threading.Thread(target=_keepalive_loop, args=(url,), name="mogg-keepalive", daemon=True).start()
    return _server


def stop_server():
    global _server
    if _server:
        _server.shutdown(); _server.server_close(); _server = None
