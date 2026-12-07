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
# сколько MOGG возвращается, если рамка из кейса уже есть
DUP_REFUND = {"common": 100, "uncommon": 200, "rare": 350, "epic": 600, "mythic": 1000, "legendary": 2000, "exclusive": 1500, "base": 0}

CASE_PRICE = 500
# Кейсы. chance — проценты, в сумме 100.
CASES = [
    {"key": "first", "title": "Первая коллекция", "subtitle": "6 рамок: от обычной до легендарной", "price": CASE_PRICE, "status": "open",
     "items": [("raccoon", 75), ("snow_leopard", 11), ("gloomy_moon", 7), ("blood_web", 4), ("ice_miyabi", 2), ("fire", 1)]},
    {"key": "neon", "title": "Неон", "subtitle": "Скоро", "price": CASE_PRICE, "status": "soon", "items": []},
    {"key": "gothic", "title": "Готика", "subtitle": "Скоро", "price": CASE_PRICE, "status": "soon", "items": []},
    {"key": "space", "title": "Космос", "subtitle": "Скоро", "price": CASE_PRICE, "status": "soon", "items": []},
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

CARD_VERSION = "v2"
APP_BUILD = "r9-keepalive"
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


def open_case(uid: int, case_key: str, use_free: bool):
    case = CASES_BY_KEY.get(case_key)
    if not case or case["status"] != "open":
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
            refund = DUP_REFUND.get(SKINS[skin]["rarity"], 0)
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
                refund = DUP_REFUND.get(SKINS[val]["rarity"], 0)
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
        skins.append({"key": key, "title": s["title"], "rarity": s["rarity"], "owned": key in owned, "source": src,
                      "folder": s["folder"], "prefix": s["prefix"]})
    cases = []
    for c in CASES:
        cases.append({"key": c["key"], "title": c["title"], "subtitle": c["subtitle"], "price": c["price"], "status": c["status"],
                      "free": free_cases(uid, c["key"]),
                      "items": [{"skin": k, "chance": ch, "title": SKINS[k]["title"], "rarity": SKINS[k]["rarity"]} for k, ch in c["items"]]})
    return {"user": {"id": uid, "name": user.get("first_name") or user.get("username") or "Игрок", "username": user.get("username")},
            "balance": B.coins_get(uid), "equipped": equipped_skin(uid), "groups": groups, "skins": skins,
            "rarities": {k: {"name": n, "color": c} for k, (n, c) in RARITIES.items()},
            "cases": cases, "advent": advent_view(uid), "levels": [level_name(i) for i in range(B.secret_idx)],
            "frame_variants": FRAME_VARIANTS, "case_price": CASE_PRICE}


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
                res = open_case(uid, str(body.get("case", "")), bool(body.get("free")))
                return self._json(400 if "error" in res else 200, res)
            if path == "/api/advent/claim":
                res = advent_claim(uid, int(body.get("day", 0)))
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
