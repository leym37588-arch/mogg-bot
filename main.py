"""
MOGG BOT — Telegram-бот для групп.

Команды (писать обычным сообщением в группе):
  Моггнуть / Кого я моггаю / Кто меня моггает
  Луксмаксить            — набрать ауру (раз в 45 минут), уровень каждые 500 ауры
  Ежедневная аура        — небольшой бонус раз в 24 часа
  Мой лукс / Топ луксмаксеры / Дуэль / Чад дня / Шанс ... / @username Оценка
  Игры (награда в MOGG): Кто быстрее, /fast, /капча, /число, /эмодзи,
                         Испорченный телефон, Стоп игра, Баланс
  РП-команды ответом на сообщение (Обнять, Угостить, ...)
  Команды                — список всех команд

В личке с ботом (/start): меню, баланс MOGG и магазин титулов.
Служебные: /start, /menu, /ping, /stats
"""

import asyncio
import html
import logging
import os
import random
import re
import sqlite3
import ssl
import sys
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update, User
from telegram.constants import ParseMode
from telegram.error import Conflict, InvalidToken, NetworkError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# ---------------------------------------------------------------- логи ----
logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(message)s",
    level=logging.INFO,
    stream=sys.stdout,
)
# Библиотека httpx пишет в логи адреса запросов, в которых виден токен.
# Прячем эти строки, чтобы токен нигде не засветился.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
log = logging.getLogger("mogg-bot")

# ----------------------------------------------------------- настройки ----
COOLDOWN_SECONDS = 20

# Сдвиг от UTC (в часах) для «Чад дня»: день меняется в полночь по этому времени.
TZ_OFFSET_HOURS = int(os.environ.get("TZ_OFFSET_HOURS", "2"))

# --- Луксмаксить ---
LUX_COOLDOWN_SECONDS = 45 * 60       # раз в 45 минут
LUX_EVERY_TEXT = "45 минут"          # для сообщений
LUX_POINTS_PER_LEVEL = 500           # ауры на каждый уровень
LUX_MIN, LUX_MAX = 1, 100            # сколько ауры даёт одна попытка

# --- Ежедневная аура ---
DAILY_COOLDOWN_SECONDS = 24 * 60 * 60
DAILY_MIN, DAILY_MAX = 10, 50

# --- MOGG-коины: награды за игры ---
REWARD_FAST = 100
REWARD_CAPTCHA = 100
REWARD_EMOJI = 100
REWARD_QUIZ = 100
REWARD_NUMBER = 150
REWARD_PHONE = 30          # каждому участнику «Испорченного телефона»

# Сколько секунд даётся на игру
GAME_SECONDS = {"fast": 45, "captcha": 45, "emoji": 60, "quiz": 45, "number": 90}
PHONE_STEP_SECONDS = 120   # на каждый шаг «Испорченного телефона»

# Магазин титулов (ключ, название, цена в MOGG)
TITLES = {
    "sigma": ("🐺 Сигма", 300),
    "mind": ("🧠 Мозг чата", 400),
    "fire": ("🔥 Огонь чата", 500),
    "mogger": ("🗿 Моггер", 600),
    "king": ("👑 Король ауры", 1000),
    "legend": ("💎 Легенда", 2000),
}

# Уровни по порядку. Картинки: level_01.jpg ... level_13.jpg
LEVELS = [
    "саб 1", "саб 2", "саб 3", "саб 4", "саб 5",
    "ltn", "mtn", "htn", "htn+", "chad", "chad light",
    "true adam", "Absolute beauty of Adam",
]


def _default_db_path() -> str:
    """Если у хостинга есть постоянный диск /data — кладём базу туда."""
    env_path = os.environ.get("DB_PATH", "").strip()
    if env_path:
        return env_path
    if os.path.isdir("/data") and os.access("/data", os.W_OK):
        return "/data/mogg.db"
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "mogg.db")


DB_PATH = _default_db_path()

# --------------------------------------------------------- база данных ----
# Если у проекта есть переменная DATABASE_URL (аддон Postgres на EthioDeploy),
# всё хранится в Postgres: данные переживают перезапуски и деплои.
# Если её нет, используется файл SQLite. На хостинге без постоянного диска
# этот файл пропадает при каждом деплое.
_db_lock = threading.Lock()
_db = None
_use_pg = False


def _connect_pg(url: str):
    import pg8000.dbapi  # ставится из requirements.txt

    u = urllib.parse.urlparse(url)
    params = dict(
        user=urllib.parse.unquote(u.username or ""),
        password=urllib.parse.unquote(u.password or ""),
        host=u.hostname,
        port=u.port or 5432,
        database=(u.path or "/").lstrip("/") or None,
        timeout=30,
    )
    mode = (urllib.parse.parse_qs(u.query).get("sslmode") or [""])[0]
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    if mode == "disable":
        attempts = [None]
    elif mode in ("require", "verify-ca", "verify-full"):
        attempts = [ctx, None]
    else:
        attempts = [None, ctx]
    last_err = None
    for ssl_ctx in attempts:
        try:
            return pg8000.dbapi.connect(ssl_context=ssl_ctx, **params)
        except Exception as e:  # пробуем следующий вариант (с SSL / без SSL)
            last_err = e
    raise last_err


def _exec(sql: str, params=(), fetch=None):
    """Выполнить запрос (вызывать только под _db_lock). fetch: None / 'one' / 'all'."""
    global _db
    if _use_pg:
        sql = sql.replace("?", "%s")
    for attempt in (1, 2):
        try:
            cur = _db.cursor()
            cur.execute(sql, params)
            result = None
            if fetch == "one":
                result = cur.fetchone()
            elif fetch == "all":
                result = cur.fetchall()
            _db.commit()
            return result
        except Exception as e:
            if not _use_pg or attempt == 2:
                raise
            log.warning("Потеряно соединение с Postgres (%r), переподключаюсь...", e)
            try:
                _db.close()
            except Exception:
                pass
            _db = _connect_pg(os.environ["DATABASE_URL"].strip())


def db_run(sql: str, params=(), fetch=None):
    with _db_lock:
        return _exec(sql, params, fetch)


def db_init() -> None:
    global _db, _use_pg
    url = os.environ.get("DATABASE_URL", "").strip()
    if url:
        try:
            _db = _connect_pg(url)
            _use_pg = True
            log.info(
                "Использую базу PostgreSQL (хост %s). Данные сохраняются между деплоями.",
                urllib.parse.urlparse(url).hostname,
            )
        except Exception as e:
            log.error(
                "Не удалось подключиться к Postgres: %r. Временно использую файл SQLite, "
                "после деплоя данные пропадут!",
                e,
            )
    if not _use_pg:
        folder = os.path.dirname(DB_PATH)
        if folder:
            os.makedirs(folder, exist_ok=True)
        _db = sqlite3.connect(DB_PATH, check_same_thread=False)
        if not DB_PATH.startswith("/data/") and not os.environ.get("DB_PATH"):
            log.warning(
                "База лежит в обычном файле (%s). Если у хостинга нет постоянного диска, "
                "все данные (участники и аура) пропадут при деплое. "
                "Подключите аддон Postgres.",
                DB_PATH,
            )
        else:
            log.info("База данных SQLite: %s", DB_PATH)

    with _db_lock:
        _exec(
            """
            CREATE TABLE IF NOT EXISTS members (
                chat_id    BIGINT NOT NULL,
                user_id    BIGINT NOT NULL,
                username   TEXT,
                first_name TEXT,
                last_seen  BIGINT,
                PRIMARY KEY (chat_id, user_id)
            )
            """
        )
        _exec(
            """
            CREATE TABLE IF NOT EXISTS luxmax (
                chat_id  BIGINT NOT NULL,
                user_id  BIGINT NOT NULL,
                points   BIGINT NOT NULL DEFAULT 0,
                last_ts  BIGINT NOT NULL DEFAULT 0,
                PRIMARY KEY (chat_id, user_id)
            )
            """
        )
        _exec(
            """
            CREATE TABLE IF NOT EXISTS chats (
                chat_id BIGINT PRIMARY KEY,
                title   TEXT
            )
            """
        )
        _exec(
            """
            CREATE TABLE IF NOT EXISTS coins (
                user_id BIGINT PRIMARY KEY,
                balance BIGINT NOT NULL DEFAULT 0
            )
            """
        )
        _exec(
            """
            CREATE TABLE IF NOT EXISTS titles (
                chat_id BIGINT NOT NULL,
                user_id BIGINT NOT NULL,
                title   TEXT NOT NULL,
                PRIMARY KEY (chat_id, user_id)
            )
            """
        )
        _exec(
            """
            CREATE TABLE IF NOT EXISTS daily (
                chat_id BIGINT NOT NULL,
                user_id BIGINT NOT NULL,
                last_ts BIGINT NOT NULL DEFAULT 0,
                PRIMARY KEY (chat_id, user_id)
            )
            """
        )
    log.info("База данных готова.")


def remember(chat_id: int, user: User | None) -> None:
    """Запоминаем участника группы (ботов не сохраняем)."""
    if user is None or user.is_bot:
        return
    db_run(
        """
        INSERT INTO members (chat_id, user_id, username, first_name, last_seen)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(chat_id, user_id) DO UPDATE SET
            username   = excluded.username,
            first_name = excluded.first_name,
            last_seen  = excluded.last_seen
        """,
        (chat_id, user.id, user.username, user.first_name, int(time.time())),
    )


def forget(chat_id: int, user_id: int) -> None:
    db_run(
        "DELETE FROM members WHERE chat_id = ? AND user_id = ?",
        (chat_id, user_id),
    )


def get_member(chat_id: int, user_id: int):
    return db_run(
        "SELECT user_id, username, first_name FROM members "
        "WHERE chat_id = ? AND user_id = ?",
        (chat_id, user_id),
        "one",
    )


def candidates(chat_id: int, exclude_ids: list[int]):
    rows = db_run(
        "SELECT user_id, username, first_name FROM members WHERE chat_id = ?",
        (chat_id,),
        "all",
    )
    return [r for r in rows if r[0] not in exclude_ids]


def count_members(chat_id: int) -> int:
    return db_run(
        "SELECT COUNT(*) FROM members WHERE chat_id = ?", (chat_id,), "one"
    )[0]


def lux_try(chat_id: int, user_id: int):
    """
    Пытаемся сделать «Луксмаксить».
    Возвращает ("wait", секунд_осталось) если рано,
    или ("ok", получено, очков_до, очков_после).
    """
    now = int(time.time())
    with _db_lock:
        row = _exec(
            "SELECT points, last_ts FROM luxmax WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
            "one",
        )
        points, last_ts = (int(row[0]), int(row[1])) if row else (0, 0)
        left = LUX_COOLDOWN_SECONDS - (now - last_ts)
        if row and left > 0:
            return ("wait", left)
        gained = random.randint(LUX_MIN, LUX_MAX)
        new_points = points + gained
        _exec(
            """
            INSERT INTO luxmax (chat_id, user_id, points, last_ts)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(chat_id, user_id) DO UPDATE SET
                points  = excluded.points,
                last_ts = excluded.last_ts
            """,
            (chat_id, user_id, new_points, now),
        )
    return ("ok", gained, points, new_points)


_known_chats: dict[int, str] = {}


def chat_seen(chat_id: int, title: str | None) -> None:
    """Запоминаем название группы (нужно для магазина титулов в личке)."""
    title = title or "Группа"
    if _known_chats.get(chat_id) == title:
        return
    db_run(
        """
        INSERT INTO chats (chat_id, title) VALUES (?, ?)
        ON CONFLICT(chat_id) DO UPDATE SET title = excluded.title
        """,
        (chat_id, title),
    )
    _known_chats[chat_id] = title


def chat_title(chat_id: int) -> str:
    t = _known_chats.get(chat_id)
    if t:
        return t
    row = db_run("SELECT title FROM chats WHERE chat_id = ?", (chat_id,), "one")
    return row[0] if row and row[0] else "Группа"


def coins_get(user_id: int) -> int:
    row = db_run("SELECT balance FROM coins WHERE user_id = ?", (user_id,), "one")
    return int(row[0]) if row else 0


def coins_add(user_id: int, amount: int) -> None:
    db_run(
        """
        INSERT INTO coins (user_id, balance) VALUES (?, ?)
        ON CONFLICT(user_id) DO UPDATE SET balance = coins.balance + excluded.balance
        """,
        (user_id, amount),
    )


def coins_spend(user_id: int, amount: int) -> bool:
    """Списать MOGG. False, если не хватает."""
    with _db_lock:
        row = _exec("SELECT balance FROM coins WHERE user_id = ?", (user_id,), "one")
        if not row or int(row[0]) < amount:
            return False
        _exec("UPDATE coins SET balance = balance - ? WHERE user_id = ?", (amount, user_id))
        return True


def title_get(chat_id: int, user_id: int):
    row = db_run(
        "SELECT title FROM titles WHERE chat_id = ? AND user_id = ?",
        (chat_id, user_id),
        "one",
    )
    return row[0] if row else None


def title_set(chat_id: int, user_id: int, title: str) -> None:
    db_run(
        """
        INSERT INTO titles (chat_id, user_id, title) VALUES (?, ?, ?)
        ON CONFLICT(chat_id, user_id) DO UPDATE SET title = excluded.title
        """,
        (chat_id, user_id, title),
    )


def user_groups(user_id: int):
    """Группы, где бот видел этого человека: [(chat_id, название)]."""
    return db_run(
        """
        SELECT c.chat_id, c.title
        FROM members m JOIN chats c ON c.chat_id = m.chat_id
        WHERE m.user_id = ?
        ORDER BY c.title
        """,
        (user_id,),
        "all",
    )


def user_titles(user_id: int):
    """Купленные титулы: [(название группы, титул)]."""
    return db_run(
        """
        SELECT c.title, t.title
        FROM titles t JOIN chats c ON c.chat_id = t.chat_id
        WHERE t.user_id = ?
        ORDER BY c.title
        """,
        (user_id,),
        "all",
    )


def daily_try(chat_id: int, user_id: int):
    """Ежедневная аура. ("wait", секунд) или ("ok", получено, очков_до, очков_после)."""
    now = int(time.time())
    with _db_lock:
        row = _exec(
            "SELECT last_ts FROM daily WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
            "one",
        )
        if row:
            left = DAILY_COOLDOWN_SECONDS - (now - int(row[0]))
            if left > 0:
                return ("wait", left)
        gained = random.randint(DAILY_MIN, DAILY_MAX)
        prow = _exec(
            "SELECT points FROM luxmax WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
            "one",
        )
        before = int(prow[0]) if prow else 0
        after = before + gained
        _exec(
            """
            INSERT INTO luxmax (chat_id, user_id, points, last_ts) VALUES (?, ?, ?, 0)
            ON CONFLICT(chat_id, user_id) DO UPDATE SET points = excluded.points
            """,
            (chat_id, user_id, after),
        )
        _exec(
            """
            INSERT INTO daily (chat_id, user_id, last_ts) VALUES (?, ?, ?)
            ON CONFLICT(chat_id, user_id) DO UPDATE SET last_ts = excluded.last_ts
            """,
            (chat_id, user_id, now),
        )
    return ("ok", gained, before, after)


def lux_get(chat_id: int, user_id: int):
    """(очки, время_последнего_луксмакса) или None, если ещё не качался."""
    row = db_run(
        "SELECT points, last_ts FROM luxmax WHERE chat_id = ? AND user_id = ?",
        (chat_id, user_id),
        "one",
    )
    return (int(row[0]), int(row[1])) if row else None


def lux_top(chat_id: int, limit: int):
    return db_run(
        """
        SELECT l.user_id, l.points, m.username, m.first_name, t.title
        FROM luxmax l
        LEFT JOIN members m ON m.chat_id = l.chat_id AND m.user_id = l.user_id
        LEFT JOIN titles  t ON t.chat_id = l.chat_id AND t.user_id = l.user_id
        WHERE l.chat_id = ?
        ORDER BY l.points DESC, l.user_id
        LIMIT ?
        """,
        (chat_id, limit),
        "all",
    )


def lux_count(chat_id: int) -> int:
    return int(db_run("SELECT COUNT(*) FROM luxmax WHERE chat_id = ?", (chat_id,), "one")[0])


def lux_rank(chat_id: int, points: int) -> int:
    """Место в топе (1 = лучший)."""
    higher = db_run(
        "SELECT COUNT(*) FROM luxmax WHERE chat_id = ? AND points > ?",
        (chat_id, points),
        "one",
    )[0]
    return int(higher) + 1


def level_of(points: int) -> int:
    return min(points // LUX_POINTS_PER_LEVEL, len(LEVELS) - 1)


def level_photo_path(level: int) -> str | None:
    """Ищем level_XX.jpg рядом с main.py (или в папке levels)."""
    base = os.path.dirname(os.path.abspath(__file__))
    name = f"level_{level + 1:02d}.jpg"
    for folder in (base, os.path.join(base, "levels")):
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            return path
    return None


def format_wait(seconds: int) -> str:
    seconds = max(int(seconds), 1)
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    if h:
        return f"{h} ч {m} мин"
    if m:
        return f"{m} мин"
    return f"{s} сек"


# -------------------------------------------------------------- помощники --
def mention(user_id: int, username: str | None, first_name: str | None) -> str:
    """@username, а если его нет — кликабельное имя по ID."""
    if username:
        return "@" + html.escape(username)
    name = html.escape(first_name or "Участник")
    return f'<a href="tg://user?id={user_id}">{name}</a>'


def mention_user(user: User) -> str:
    return mention(user.id, user.username, user.first_name)


def mention_row(row) -> str:
    return mention(row[0], row[1], row[2])


def normalize(text: str) -> str:
    """'Моггнуть!' -> 'моггнуть', 'Кого  я моггаю?' -> 'кого я моггаю'."""
    text = text.lower().replace("ё", "е")
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


COMMANDS = {
    "моггнуть": "mogg",
    "кого я моггаю": "whom",
    "кто меня моггает": "who",
    "луксмаксить": "lux",
    "ежедневная аура": "daily",
    "топ луксмаксеры": "top",
    "топ луксмаксеров": "top",
    "мой лукс": "mine",
    "дуэль": "duel",
    "чад дня": "chad",
    "команды": "help",
    "оценка": "rate",
    "кто быстрее": "quiz",
    "испорченный телефон": "phone",
    "стоп игра": "stopgame",
    "баланс": "balance",
    "мой баланс": "balance",
    "мои коины": "balance",
}

# Команды со слэшем: /fast, /капча, /число, /эмодзи ...
SLASH_COMMANDS = {
    "fast": "fast", "быстрее": "fast",
    "капча": "captcha", "captcha": "captcha",
    "число": "number", "number": "number",
    "эмодзи": "emoji", "emoji": "emoji",
    "quiz": "quiz", "викторина": "quiz",
    "phone": "phone", "телефон": "phone",
    "daily": "daily", "аура": "daily",
    "balance": "balance", "баланс": "balance",
    "lux": "lux", "top": "top", "mine": "mine", "duel": "duel",
    "help": "help", "команды": "help",
    "stopgame": "stopgame",
}

# Фразы, после которых идёт ещё текст
PREFIX_COMMANDS = (("шанс ", "chance"), ("кто быстрее ", "quiz"))
SLASH_RE = re.compile(r"^/([^\s@/]+)(?:@(\w+))?(?:\s+(.*))?$", re.S)

# Действия «ответом на сообщение»: фраза -> (смайл, шаблон; {a} — кто, {b} — кого)
ACTIONS = {
    "обнять": ("🤗", "{a} обнял {b}"),
    "похвалить": ("👏", "{a} похвалил {b}"),
    "пожать руку": ("🤝", "{a} пожал руку {b}"),
    "угостить": ("🍕", "{a} угостил {b} пиццей"),
    "накормить": ("🍜", "{a} накормил {b} вкусной лапшой"),
    "налить чай": ("☕", "{a} налил {b} горячий чай"),
    "подарить цветы": ("💐", "{a} подарил {b} букет цветов"),
    "дать пять": ("🙏", "{a} дал пять {b}"),
    "поздравить": ("🎉", "{a} поздравил {b} и сыплет конфетти"),
    "подбодрить": ("💪", "{a} подбодрил {b}: «Ты сможешь!»"),
    "сделать комплимент": ("💬", "{a} сделал комплимент {b}"),
    "отправить в космос": ("🚀", "{a} отправил {b} в космос"),
    "вручить медаль": ("🏅", "{a} вручил {b} золотую медаль"),
    "позвать гулять": ("🚶", "{a} позвал {b} гулять"),
    "укрыть пледом": ("🧣", "{a} укрыл {b} тёплым пледом"),
    "спеть песню": ("🎤", "{a} спел песню для {b}"),
    "позвать играть": ("🎮", "{a} позвал {b} играть"),
    "поблагодарить": ("🙌", "{a} поблагодарил {b}"),
    "помахать": ("👋", "{a} помахал {b}"),
    "подмигнуть": ("😉", "{a} подмигнул {b}"),
    "спасти": ("🦸", "{a} спас {b}"),
}
for _phrase in ACTIONS:
    COMMANDS[_phrase] = "act:" + _phrase

# «@username Оценка» и «Оценка @username» (регистр не важен)
RATE_RE_1 = re.compile(r"^\s*@([A-Za-z0-9_]{3,32})\s+оценк[аиуе]\s*[!?.…]*\s*$", re.IGNORECASE)
RATE_RE_2 = re.compile(r"^\s*оценк[аиуе]\s+@([A-Za-z0-9_]{3,32})\s*[!?.…]*\s*$", re.IGNORECASE)

# Подписи к оценкам 0..10 (одна выбирается случайно)
RATE_COMMENTS = {
    0: ["аура не обнаружена, ты в режиме невидимки 👻",
        "сканер завис и попросил перерыв 💀"],
    1: ["сходи в душ и возвращайся, разговор не окончен 🚿",
        "выйди из подвала, там свежий воздух 🌤"],
    2: ["сходи помойся 🛁",
        "ты как понедельник утром — никто не рад 😴"],
    3: ["есть куда расти: начни с зарядки и улыбки 💪",
        "потенциал есть, но он спит 😪"],
    4: ["ну такое, как бесплатный вайфай в метро 📶",
        "почти норм, но чего-то не хватает 🤔"],
    5: ["ровно посередине, ни рыба ни мясо 🐟",
        "золотая середина, можно жить 🙂"],
    6: ["норм, можно показывать людям 👍",
        "уже неплохо, держи планку 😌"],
    7: ["уже интересно, фонарик включать не надо 😎",
        "приятная аура, так держать ✨"],
    8: ["солидно, люди оборачиваются 🔥",
        "вот это уже уровень, респект 💪"],
    9: ["почти легенда, до идеала один шаг ✨",
        "аура светится, бот щурится 😳"],
    10: ["идеал! бот встал и аплодирует 👏👑",
         "абсолютный максимум, легенда чата 👑"],
}

def build_help() -> str:
    rp = ", ".join(p.capitalize() for p in ACTIONS)
    return (
        "🤫 <b>MOGG BOT — команды</b>\n\n"
        "<b>Моггание</b>\n"
        "• Моггнуть — ответом на сообщение\n"
        "• Кого я моггаю\n"
        "• Кто меня моггает\n\n"
        "<b>Лукс</b>\n"
        f"• Луксмаксить — набрать ауру (раз в {LUX_EVERY_TEXT})\n"
        "• Ежедневная аура — небольшой бонус раз в 24 часа\n"
        "• Мой лукс — уровень и место в топе\n"
        "• Топ луксмаксеры — рейтинг группы\n"
        "• Дуэль — ответом на сообщение, лукс-битва\n\n"
        "<b>Игры (награда в MOGG-коинах)</b>\n"
        "• Кто быстрее — вопрос (можно: скорость / логика / музыка)\n"
        "• /fast — задание на скорость\n"
        "• /капча — повтори код без ошибок\n"
        "• /число — угадай число за 90 секунд\n"
        "• /эмодзи — угадай по трём эмодзи\n"
        "• Испорченный телефон — игра цепочкой\n"
        "• Стоп игра — остановить свою игру\n"
        "• Баланс — твои MOGG\n\n"
        "<b>Прочее</b>\n"
        "• Чад дня — кто сегодня чад\n"
        "• @username Оценка — оценка от 0 до 10 (или ответом: Оценка)\n"
        "• Шанс что завтра будет дождь — вероятность чего угодно\n\n"
        "<b>РП (ответом на сообщение)</b>\n"
        f"{rp}\n\n"
        "🛒 Титулы за MOGG покупаются у меня в личке: напиши мне /start"
    )


HELP_TEXT = build_help()

_last_use: dict[tuple[str, int], float] = {}


def cooldown_left(cmd: str, user_id: int) -> int:
    last = _last_use.get((cmd, user_id))
    if last is None:
        return 0
    left = COOLDOWN_SECONDS - (time.monotonic() - last)
    return int(left) + 1 if left > 0 else 0


def start_cooldown(cmd: str, user_id: int) -> None:
    _last_use[(cmd, user_id)] = time.monotonic()


async def say(update: Update, text: str):
    return await update.effective_message.reply_text(
        text,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


# ------------------------------------------------------------ обработчики --
def display_name(user_id: int, username: str | None, first_name: str | None) -> str:
    """Имя без @ (чтобы списки не пинговали всех подряд)."""
    return html.escape(first_name or username or str(user_id))


def progress_text(points: int) -> str:
    level = level_of(points)
    name = html.escape(LEVELS[level])
    if level == len(LEVELS) - 1:
        return f"Сейчас ты {name} — это максимальный уровень 👑 (всего ауры: {points})."
    need = (level + 1) * LUX_POINTS_PER_LEVEL - points
    return f"Сейчас ты {name}, до {html.escape(LEVELS[level + 1])} осталось {need} ауры."


async def send_level(update: Update, level: int, text: str) -> None:
    """Картинка уровня с подписью; если картинки нет — просто текст."""
    path = level_photo_path(level)
    if path:
        try:
            with open(path, "rb") as f:
                await update.effective_message.reply_photo(
                    photo=f, caption=text, parse_mode=ParseMode.HTML
                )
            return
        except Exception as e:  # если картинка не отправилась — шлём хотя бы текст
            log.warning("Не удалось отправить картинку %s: %r", path, e)
    else:
        log.warning("Нет картинки для уровня %s (level_%02d.jpg)", LEVELS[level], level + 1)
    await say(update, text)


async def handle_lux(update: Update, chat, user) -> None:
    result = lux_try(chat.id, user.id)
    if result[0] == "wait":
        await say(
            update,
            f"⏳ Луксмаксить можно раз в {LUX_EVERY_TEXT}. Подожди ещё {format_wait(result[1])}.",
        )
        return

    _, gained, before, after = result
    level = level_of(after)
    text = f"И так луксмаксер, ты получил +{gained} ауры! {progress_text(after)}"
    if level > level_of(before):
        text += f"\n🎉 Новый уровень: {html.escape(LEVELS[level])}!"

    log.info("Луксмаксить: %s +%s, всего %s, уровень %s", user.id, gained, after, LEVELS[level])
    await send_level(update, level, text)


async def handle_daily(update: Update, chat, user) -> None:
    result = daily_try(chat.id, user.id)
    if result[0] == "wait":
        await say(
            update,
            f"⏳ Ежедневную ауру можно брать раз в 24 часа. Подожди ещё {format_wait(result[1])}.",
        )
        return
    _, gained, before, after = result
    level = level_of(after)
    text = f"🌅 Ежедневная аура: +{gained}! {progress_text(after)}"
    if level > level_of(before):
        text += f"\n🎉 Новый уровень: {html.escape(LEVELS[level])}!"
    log.info("Ежедневная аура: %s +%s, всего %s", user.id, gained, after)
    await send_level(update, level, text)


async def reply_target(update: Update, user, title: str):
    """Чьё сообщение процитировано. Если нельзя — объясняем и возвращаем None."""
    replied = update.effective_message.reply_to_message
    if replied is None or replied.from_user is None:
        await say(
            update,
            f"Напиши «{html.escape(title)}» <b>в ответ на сообщение</b> другого участника.",
        )
        return None
    target = replied.from_user
    if target.is_bot:
        await say(update, "На ботов это не работает 🤖")
        return None
    if target.id == user.id:
        await say(update, "На себя нельзя 🙂")
        return None
    return target


async def reply_action(update: Update, user, title: str, emoji: str, template: str) -> bool:
    target = await reply_target(update, user, title)
    if target is None:
        return False
    text = template.format(a=mention_user(user), b=mention_user(target))
    await say(update, f"{emoji} | {text}")
    return True


async def cmd_mine(update: Update, chat, user) -> bool:
    row = lux_get(chat.id, user.id)
    if row is None:
        await say(update, "Ты ещё не луксмаксил 🙂 Напиши «Луксмаксить», чтобы начать.")
        return False
    points, last_ts = row
    level = level_of(points)
    left = LUX_COOLDOWN_SECONDS - (int(time.time()) - last_ts)
    again = (
        f"Луксмаксить снова можно через {format_wait(left)} ⏳"
        if left > 0
        else "Луксмаксить можно прямо сейчас ✅"
    )
    my_title = title_get(chat.id, user.id)
    title_line = f"Титул: {html.escape(my_title)}\n" if my_title else ""
    text = (
        f"📊 {display_name(user.id, user.username, user.first_name)}, твоя стата:\n"
        f"{title_line}"
        f"Уровень: {html.escape(LEVELS[level])}\n"
        f"Аура: {points}\n"
        f"{progress_text(points)}\n"
        f"Место в топе: {lux_rank(chat.id, points)} из {lux_count(chat.id)}\n"
        f"{again}"
    )
    await send_level(update, level, text)
    return True


async def cmd_top(update: Update, chat) -> bool:
    rows = lux_top(chat.id, 20)
    if not rows:
        await say(update, "Пока никто не луксмаксил. Напиши «Луксмаксить» первым! 💪")
        return False
    total = lux_count(chat.id)
    medals = ["🥇", "🥈", "🥉"]
    lines = ["🏆 <b>Топ луксмаксеров</b>", ""]
    for i, (uid, points, username, first_name, title) in enumerate(rows):
        mark = medals[i] if i < 3 else f"{i + 1}."
        tag = f" [{html.escape(title)}]" if title else ""
        lines.append(
            f"{mark} {display_name(uid, username, first_name)}{tag} — "
            f"{html.escape(LEVELS[level_of(int(points))])} · {int(points)} ауры"
        )
    if total > len(rows):
        lines.append(f"\nи ещё {total - len(rows)}…")
    await say(update, "\n".join(lines))
    return True


async def cmd_duel(update: Update, chat, user) -> bool:
    target = await reply_target(update, user, "Дуэль")
    if target is None:
        return False
    pts_a = (lux_get(chat.id, user.id) or (0, 0))[0]
    pts_b = (lux_get(chat.id, target.id) or (0, 0))[0]
    lvl_a, lvl_b = level_of(pts_a), level_of(pts_b)
    # бросок 1..100, плюс небольшой бонус за уровень
    roll_a = random.randint(1, 100) + lvl_a * 5
    roll_b = random.randint(1, 100) + lvl_b * 5
    if roll_a == roll_b:
        winner = random.choice([user, target])
    else:
        winner = user if roll_a > roll_b else target
    await say(
        update,
        "⚔️ | <b>Лукс-дуэль!</b>\n"
        f"{mention_user(user)} ({html.escape(LEVELS[lvl_a])}) vs "
        f"{mention_user(target)} ({html.escape(LEVELS[lvl_b])})\n"
        f"🎲 {roll_a} : {roll_b}\n"
        f"🏆 Победил {mention_user(winner)}!",
    )
    return True


async def cmd_chad(update: Update, context, chat) -> bool:
    pool = candidates(chat.id, [context.bot.id])
    if not pool:
        await say(
            update,
            "Пока я знаю слишком мало участников этой группы 😕\n"
            "Пусть напишут хотя бы по одному сообщению.",
        )
        return False
    day = (datetime.now(timezone.utc) + timedelta(hours=TZ_OFFSET_HOURS)).strftime("%Y-%m-%d")
    pool = sorted(pool, key=lambda r: r[0])
    pick = random.Random(f"{chat.id}:{day}").choice(pool)  # один и тот же весь день
    await say(update, f"👑 | Чад дня: {mention_row(pick)}")
    return True


async def cmd_chance(update: Update) -> bool:
    parts = (update.effective_message.text or "").strip().split(None, 1)
    text = parts[1].strip().rstrip("?!. ")[:150] if len(parts) > 1 else ""
    if not text:
        await say(update, "Напиши так: «Шанс что завтра будет дождь»")
        return False
    await say(update, f"🎲 | Шанс «{html.escape(text)}» — {random.randint(0, 100)}%")
    return True


def strip_entity(text: str, entity) -> str:
    """Вырезает из текста кусок сообщения (Telegram считает позиции в UTF-16)."""
    raw = text.encode("utf-16-le")
    start = entity.offset * 2
    end = (entity.offset + entity.length) * 2
    return (raw[:start] + raw[end:]).decode("utf-16-le")


def text_mention_rate_target(msg):
    """
    «Вася Оценка» / «Оценка Вася», где Вася — упоминание человека БЕЗ username
    (выбрано из списка участников). Возвращает этого человека или None.
    """
    text = msg.text or ""
    for e in msg.entities or []:
        if e.type == "text_mention" and e.user is not None:
            if normalize(strip_entity(text, e)) == "оценка":
                return e.user
    return None


async def cmd_rate(update: Update, context) -> bool:
    msg = update.effective_message
    text = msg.text or ""
    mentioned = text_mention_rate_target(msg)  # человек без username, выбранный из списка
    m = RATE_RE_1.match(text) or RATE_RE_2.match(text)
    if mentioned is not None:
        if mentioned.is_bot:
            await say(update, "Ботов не оцениваю 🤖")
            return False
        target = mention_user(mentioned)
    elif m:
        username = m.group(1)
        bot_name = (context.bot.username or "").lower()
        if bot_name and username.lower() == bot_name:
            await say(update, "Меня оценивать не надо — я и так 10/10 😎")
            return True
        target = "@" + username
    else:
        replied = msg.reply_to_message
        if replied is None or replied.from_user is None:
            await say(
                update,
                "Напиши «@username Оценка» или ответь словом «Оценка» на чьё-то сообщение.",
            )
            return False
        if replied.from_user.is_bot:
            await say(update, "Ботов не оцениваю 🤖")
            return False
        target = mention_user(replied.from_user)
    score = random.randint(0, 10)
    comment = random.choice(RATE_COMMENTS[score])
    await say(update, f"{target}, я оцениваю тебя на {score}/10 — {comment}")
    return True


# ------------------------------------------------------------------ игры --
GAMES: dict[int, dict] = {}  # chat_id -> текущая игра (в чате одновременно одна)


def clean_answer(text: str) -> str:
    t = text.lower().replace("ё", "е")
    t = re.sub(r"\s+", " ", t).strip()
    return t.strip(" !.?,;:\"'«»")


def contains_phrase(text: str, phrases) -> bool:
    """Есть ли в ответе одна из фраз (как отдельные слова)."""
    padded = f" {normalize(text)} "
    for ph in phrases:
        n = normalize(ph)
        if n and f" {n} " in padded:
            return True
    return False


def schedule_timeout(bot, chat_id: int, game: dict, seconds: int) -> None:
    old = game.get("task")
    if old:
        old.cancel()

    async def runner():
        try:
            await asyncio.sleep(seconds)
        except asyncio.CancelledError:
            return
        if GAMES.get(chat_id) is game:
            GAMES.pop(chat_id, None)
            text = game["timeout_text"]
            if callable(text):
                text = text(game)
            try:
                await bot.send_message(chat_id, text, parse_mode=ParseMode.HTML)
            except Exception as e:
                log.warning("Не удалось отправить сообщение об окончании игры: %r", e)

    game["task"] = asyncio.create_task(runner())


def finish_game(chat_id: int) -> None:
    game = GAMES.pop(chat_id, None)
    if game and game.get("task"):
        game["task"].cancel()


async def busy_check(update: Update, chat) -> bool:
    if chat.id in GAMES:
        await say(
            update,
            "🎮 В этом чате уже идёт игра. Дождитесь конца "
            "(тот, кто её запустил, может написать «Стоп игра»).",
        )
        return True
    return False


async def launch_game(update, context, chat, user, kind, intro, seconds, timeout_text, **data):
    game = {"kind": kind, "starter": user.id, "timeout_text": timeout_text, "task": None, **data}
    GAMES[chat.id] = game  # сначала регистрируем игру, потом отправляем сообщение
    schedule_timeout(context.bot, chat.id, game, seconds)
    try:
        sent = await say(update, intro)
        game["prompt_id"] = sent.message_id
    except Exception:
        finish_game(chat.id)
        raise
    return game


async def award_win(update: Update, user, reward: int, what: str = "оказался быстрее всех!", tail: str = "") -> None:
    coins_add(user.id, reward)
    await say(update, f"🏆 {mention_user(user)} {what} +{reward} MOGG.{tail}")


# ---- банки заданий
FAST_WORDS = [
    "компьютер", "телефон", "клавиатура", "программа", "монитор", "интернет",
    "сообщение", "группа", "луксмакс", "миллион", "карандаш", "аватарка",
]


def make_fast_task():
    """Возвращает (задание, функция-проверка, правильный ответ для показа)."""
    kind = random.choice(["reverse", "remove", "repeat", "math"])
    if kind == "reverse":
        w = random.choice(FAST_WORDS)
        expected = w[::-1]
        return (
            f"Напишите слово «{w.upper()}» наоборот!",
            lambda t: clean_answer(t) == expected,
            expected,
        )
    if kind == "remove":
        w = random.choice(FAST_WORDS)
        letter = random.choice(sorted(set(w)))
        expected = w.replace(letter, "")
        return (
            f"Напишите слово «{w.upper()}» без буквы «{letter.upper()}»!",
            lambda t: clean_answer(t) == expected,
            expected,
        )
    if kind == "repeat":
        w = random.choice(["могг", "аура", "лукс", "чад", "бот"])
        n = random.randint(2, 4)
        shown = " ".join([w] * n)
        return (
            f"Напишите слово «{w.upper()}» {n} раза через пробел!",
            lambda t: clean_answer(t).split(" ") == [w] * n,
            shown,
        )
    op = random.choice(["+", "-", "×"])
    if op == "×":
        a, b = random.randint(3, 12), random.randint(3, 12)
        res = a * b
    else:
        a, b = random.randint(11, 59), random.randint(11, 59)
        if op == "-" and a < b:
            a, b = b, a
        res = a + b if op == "+" else a - b
    return (
        f"Сколько будет {a} {op} {b}?",
        lambda t: clean_answer(t) == str(res),
        str(res),
    )


def make_captcha(arg: str):
    if "цифр" in arg:
        mode = "digits"
    elif "букв" in arg:
        mode = "letters"
    elif "микс" in arg or "смес" in arg:
        mode = "mix"
    else:
        mode = random.choice(["digits", "letters", "mix"])
    if mode == "digits":
        alphabet, length, label = "0123456789", 5, "только цифры"
    elif mode == "letters":
        alphabet, length, label = "abcdefghijkmnpqrstuvwxyz", 6, "только маленькие латинские буквы"
    else:
        alphabet, length, label = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789", 6, "заглавные буквы и цифры"
    code = "".join(random.choice(alphabet) for _ in range(length))
    return code, label


# (эмодзи, категория, название для показа, допустимые ответы)
EMOJI_PUZZLES = [
    ("🚢🧊💔", "фильм", "Титаник", ["титаник", "titanic"]),
    ("🦁👑🌅", "мультфильм", "Король Лев", ["король лев", "the lion king", "lion king"]),
    ("🧙‍♂️💍🌋", "фильм", "Властелин колец", ["властелин колец", "lord of the rings", "братство кольца"]),
    ("🕷️🕸️🏙️", "фильм", "Человек-паук", ["человек паук", "spider man", "spiderman", "спайдермен"]),
    ("🦇🃏🌃", "фильм", "Бэтмен / Тёмный рыцарь", ["бэтмен", "бетмен", "темный рыцарь", "batman", "dark knight"]),
    ("🐠🔍🌊", "мультфильм", "В поисках Немо", ["немо", "в поисках немо", "finding nemo", "nemo"]),
    ("❄️👸⛄", "мультфильм", "Холодное сердце", ["холодное сердце", "frozen"]),
    ("🤖🌱🗑️", "мультфильм", "ВАЛЛ-И", ["валли", "валл и", "wall e", "walle"]),
    ("🦈🏖️🩸", "фильм", "Челюсти", ["челюсти", "jaws"]),
    ("🧪🚐🧑‍🔬", "сериал", "Во все тяжкие", ["во все тяжкие", "breaking bad"]),
    ("🏰🪄⚡", "фильм", "Гарри Поттер", ["гарри поттер", "harry potter"]),
    ("🦖🧬🏝️", "фильм", "Парк Юрского периода", ["парк юрского периода", "jurassic park", "мир юрского периода", "jurassic world"]),
    ("⛏️🟩🧱", "игра", "Майнкрафт", ["майнкрафт", "minecraft"]),
    ("🍄👨‍🔧🏰", "игра", "Супер Марио", ["марио", "супер марио", "mario", "super mario"]),
    ("🚗🔫🌴", "игра", "GTA", ["gta", "гта", "grand theft auto"]),
    ("🐺🐷🏠", "сказка", "Три поросёнка", ["три поросенка", "три поросёнка"]),
    ("🍎👸🪞", "сказка", "Белоснежка", ["белоснежка", "snow white"]),
    ("🎃👻🍬", "праздник", "Хэллоуин", ["хэллоуин", "хеллоуин", "хэлоуин", "halloween"]),
    ("🎂🕯️🎁", "праздник", "День рождения", ["день рождения", "день варенья", "birthday"]),
    ("🚀🌕👨‍🚀", "событие", "Полёт на Луну", ["полет на луну", "высадка на луну", "аполлон", "apollo"]),
    ("🪂🔫🏝️", "игра", "PUBG", ["pubg", "пабг"]),
    ("🧟🌱🧠", "игра", "Растения против зомби", ["растения против зомби", "plants vs zombies", "pvz"]),
    ("🐦🐷💥", "игра", "Angry Birds", ["angry birds", "злые птицы", "энгри бердс"]),
    ("🟡👻🍒", "игра", "Pac-Man", ["pacman", "pac man", "пакман", "пак ман"]),
    ("🏨🌴🎸", "песня", "Hotel California", ["hotel california", "отель калифорния"]),
    ("🌂☔🎤", "песня", "Umbrella", ["umbrella", "амбрелла", "зонтик"]),
]

QUIZ_LOGIC = [
    ("Что можно увидеть с закрытыми глазами?", ["сон", "сны"]),
    ("Сколько месяцев в году имеют 28 дней?", ["12", "двенадцать", "все"]),
    ("У отца Маши пять дочерей: Лала, Леле, Лили, Лоло. Как зовут пятую?", ["маша"]),
    ("Не лает, не кусает, а в дом не пускает. Что это?", ["замок"]),
    ("Сколько яиц можно съесть натощак?", ["1", "одно", "одно яйцо"]),
    ("Чем больше из неё берёшь, тем больше она становится. Что это?", ["яма"]),
    ("В комнате 4 угла, в каждом сидит кошка, напротив каждой кошки по 3 кошки. Сколько всего кошек?", ["4", "четыре"]),
    ("Какое число следующее: 2, 4, 8, 16, …?", ["32", "тридцать два"]),
    ("Что тяжелее: килограмм ваты или килограмм железа?", ["одинаково", "поровну", "равны", "одинаковы"]),
    ("У меня 3 яблока, я забрал 2. Сколько яблок у меня?", ["2", "два"]),
]

QUIZ_MUSIC = [
    ("Сколько струн у классической гитары?", ["6", "шесть"]),
    ("Как называется британская группа, в которой пел Фредди Меркьюри?", ["queen", "квин", "куин"]),
    ("Какой инструмент называют королём инструментов?", ["орган"]),
    ("Кто написал «Лунную сонату»?", ["бетховен", "beethoven"]),
    ("Сколько нот в музыкальной гамме?", ["7", "семь"]),
    ("Кто исполнил песню «Shape of You»?", ["ed sheeran", "эд ширан", "ширан"]),
    ("Как называлась группа Джона Леннона и Пола Маккартни?", ["битлз", "the beatles", "beatles"]),
    ("Какого певца называют королём поп-музыки?", ["майкл джексон", "michael jackson", "джексон"]),
    ("Из какой страны группа ABBA?", ["швеция", "sweden"]),
    ("Как называется прибор для отсчёта темпа в музыке?", ["метроном"]),
    ("Сколько клавиш у стандартного фортепиано?", ["88", "восемьдесят восемь"]),
    ("Кто написал скрипичный цикл «Времена года» — Вивальди или Моцарт?", ["вивальди", "vivaldi"]),
]


def make_quiz(arg: str):
    """Возвращает (рубрика, вопрос, список ответов)."""
    if "скор" in arg:
        cat = "speed"
    elif "логик" in arg:
        cat = "logic"
    elif "муз" in arg:
        cat = "music"
    else:
        cat = random.choice(["speed", "logic", "music"])
    if cat == "speed":
        a, b = random.randint(6, 19), random.randint(6, 19)
        return "⚡ Скорость", f"Кто быстрее решит: {a} × {b}?", [str(a * b)]
    if cat == "logic":
        q, answers = random.choice(QUIZ_LOGIC)
        return "🧠 Логика", q, answers
    q, answers = random.choice(QUIZ_MUSIC)
    return "🎵 Музыка", q, answers


# ---- запуск игр
async def start_fast(update, context, chat, user) -> bool:
    if await busy_check(update, chat):
        return False
    task, check, shown = make_fast_task()
    sec = GAME_SECONDS["fast"]
    await launch_game(
        update, context, chat, user, "fast",
        f"🤖 <b>ВНИМАНИЕ!</b> {html.escape(task)}\n⏱ У вас {sec} секунд.",
        sec,
        f"⌛ Время вышло, никто не успел. Правильный ответ: «{html.escape(shown)}»",
        check=check, reward=REWARD_FAST,
    )
    return True


async def start_captcha(update, context, chat, user, arg) -> bool:
    if await busy_check(update, chat):
        return False
    code, label = make_captcha(arg)
    sec = GAME_SECONDS["captcha"]
    await launch_game(
        update, context, chat, user, "captcha",
        f"⌨️ <b>КЛАВИАТУРНЫЙ ХАОС!</b> Повторите без ошибок ({label}):\n\n"
        f"<code>{code}</code>\n\n⏱ {sec} секунд.",
        sec,
        f"⌛ Время вышло, никто не успел. Код был: <code>{code}</code>",
        check=lambda t: t.strip() == code, reward=REWARD_CAPTCHA,
    )
    return True


async def start_number(update, context, chat, user) -> bool:
    if await busy_check(update, chat):
        return False
    secret = random.randint(1, 100)
    sec = GAME_SECONDS["number"]
    await launch_game(
        update, context, chat, user, "number",
        "🔢 <b>СЕКРЕТНОЕ ЧИСЛО!</b> Я загадал число от 1 до 100.\n"
        f"Пишите числа, а я скажу «выше» или «ниже». У вас {sec} секунд.",
        sec,
        f"⌛ Время вышло! Я загадал число {secret}.",
        secret=secret, attempts=0,
    )
    return True


async def start_emoji(update, context, chat, user) -> bool:
    if await busy_check(update, chat):
        return False
    emojis, category, title, answers = random.choice(EMOJI_PUZZLES)
    sec = GAME_SECONDS["emoji"]
    await launch_game(
        update, context, chat, user, "emoji",
        f"🎬 <b>УГАДАЙ ПО ТРЁМ ЭМОДЗИ!</b>\n\n{emojis}\n\nКатегория: {category}. У вас {sec} секунд.",
        sec,
        f"⌛ Время вышло. Это было: «{html.escape(title)}»",
        check=lambda t: contains_phrase(t, answers), reward=REWARD_EMOJI,
    )
    return True


async def start_quiz(update, context, chat, user, arg) -> bool:
    if await busy_check(update, chat):
        return False
    label, question, answers = make_quiz(arg)
    sec = GAME_SECONDS["quiz"]
    await launch_game(
        update, context, chat, user, "quiz",
        f"❓ <b>КТО БЫСТРЕЕ!</b> {label}\n\n{html.escape(question)}\n\n⏱ {sec} секунд.",
        sec,
        f"⌛ Время вышло, никто не ответил. Правильный ответ: «{html.escape(answers[0])}»",
        check=lambda t: contains_phrase(t, answers), reward=REWARD_QUIZ,
    )
    return True


# ---- «Испорченный телефон»
PHONE_STEPS = ["write", "rewrite", "continue", "rewrite"]
PHONE_LABELS = {"write": "Оригинал", "rewrite": "Пересказ", "continue": "Продолжение"}


def phone_prompt(step: int, prev_text: str | None) -> str:
    head = f"📞 <b>ИСПОРЧЕННЫЙ ТЕЛЕФОН</b> — шаг {step + 1} из {len(PHONE_STEPS)}\n\n"
    kind = PHONE_STEPS[step]
    if kind == "write":
        body = "Ответьте на это сообщение любым предложением, которое придумаете сами."
    elif kind == "rewrite":
        body = f"Перепишите своими словами (ответом на это сообщение):\n«{html.escape(prev_text or '')}»"
    else:
        body = f"Продолжите историю одним предложением (ответом на это сообщение):\n«{html.escape(prev_text or '')}»"
    return head + body + f"\n\n⏱ {PHONE_STEP_SECONDS} секунд. Каждый раз отвечает новый человек."


def phone_summary(chain) -> str:
    icons = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣"]
    lines = ["📞 <b>Испорченный телефон — итог</b>", ""]
    for i, (name, kind, text) in enumerate(chain):
        lines.append(f"{icons[i]} <b>{PHONE_LABELS[kind]}</b> ({name}): {html.escape(text)}")
    return "\n".join(lines)


def phone_timeout_text(game: dict) -> str:
    if not game["chain"]:
        return "⌛ Никто не ответил, игра остановлена."
    return "⌛ Время вышло, игра остановлена.\n\n" + phone_summary(game["chain"])


async def start_phone(update, context, chat, user) -> bool:
    if await busy_check(update, chat):
        return False
    await launch_game(
        update, context, chat, user, "phone",
        phone_prompt(0, None), PHONE_STEP_SECONDS, phone_timeout_text,
        step=0, chain=[], players=[], last_user=None,
    )
    return True


async def phone_message(update, context, chat, user, game) -> bool:
    msg = update.effective_message
    reply = msg.reply_to_message
    if reply is None or reply.message_id != game.get("prompt_id"):
        return False
    if user.id == game["last_user"]:
        await say(update, "Подожди, сейчас должен ответить кто-то другой 🙂")
        return True
    text = " ".join((msg.text or "").split())[:300]
    if len(text) < 2:
        return False
    step = game["step"]
    game["chain"].append(
        (display_name(user.id, user.username, user.first_name), PHONE_STEPS[step], text)
    )
    game["players"].append(user.id)
    game["last_user"] = user.id
    step += 1
    if step >= len(PHONE_STEPS):
        finish_game(chat.id)
        for uid in set(game["players"]):
            coins_add(uid, REWARD_PHONE)
        await say(
            update,
            phone_summary(game["chain"]) + f"\n\n🎁 Каждому участнику +{REWARD_PHONE} MOGG.",
        )
        return True
    game["step"] = step
    sent = await say(update, phone_prompt(step, text))
    game["prompt_id"] = sent.message_id
    schedule_timeout(context.bot, chat.id, game, PHONE_STEP_SECONDS)
    return True


# ---- ответы участников во время игры
async def handle_game_message(update, context, chat, user) -> bool:
    """True — сообщение «съедено» игрой (дальше команды не ищем)."""
    game = GAMES.get(chat.id)
    msg = update.effective_message
    if game is None or not msg.text:
        return False
    text = msg.text
    kind = game["kind"]
    if kind in ("fast", "quiz", "captcha", "emoji"):
        if game["check"](text):
            finish_game(chat.id)
            await award_win(update, user, game["reward"])
            return True
        return False
    if kind == "number":
        m = re.fullmatch(r"\s*(\d{1,3})\s*", text)
        if not m:
            return False
        n = int(m.group(1))
        if not 1 <= n <= 100:
            return False
        game["attempts"] += 1
        if n == game["secret"]:
            finish_game(chat.id)
            await award_win(
                update, user, REWARD_NUMBER, "угадал число!",
                f"\nЧисло было {n}, попыток всего: {game['attempts']}.",
            )
        else:
            await say(update, "⬆️ Выше" if game["secret"] > n else "⬇️ Ниже")
        return True
    if kind == "phone":
        return await phone_message(update, context, chat, user, game)
    return False


async def cmd_stopgame(update: Update, chat, user) -> bool:
    game = GAMES.get(chat.id)
    if game is None:
        await say(update, "Сейчас нет активной игры.")
        return False
    if game["starter"] != user.id:
        await say(update, "Остановить игру может только тот, кто её запустил.")
        return False
    finish_game(chat.id)
    await say(update, "🛑 Игра остановлена.")
    return True


async def cmd_balance(update: Update, chat, user) -> bool:
    bal = coins_get(user.id)
    t = title_get(chat.id, user.id)
    title_line = f"\nТитул в этой группе: {html.escape(t)}" if t else ""
    await say(
        update,
        f"💰 {display_name(user.id, user.username, user.first_name)}, у тебя {bal} MOGG.{title_line}\n"
        "🛒 Потратить их можно в личке со мной: напиши мне /start",
    )
    return True


async def run_command(cmd: str, update: Update, context, chat, user, arg: str = "") -> bool:
    """Выполняет команду. True — команда сработала (запускаем кулдаун)."""
    if cmd == "mogg":
        return await reply_action(update, user, "Моггнуть", "🤫", "{a} моггнул {b}")
    if cmd.startswith("act:"):
        phrase = cmd[4:]
        emoji, template = ACTIONS[phrase]
        return await reply_action(update, user, phrase.capitalize(), emoji, template)
    if cmd in ("whom", "who"):
        pool = candidates(chat.id, [user.id, context.bot.id])
        if not pool:
            await say(
                update,
                "Пока я знаю слишком мало участников этой группы 😕\n"
                "Пусть остальные напишут хотя бы по одному сообщению, "
                "и я смогу их выбирать.",
            )
            return False
        me = mention_user(user)
        other = mention_row(random.choice(pool))
        if cmd == "whom":
            await say(update, f"🤫 | {me} моггает {other}")
        else:
            await say(update, f"🤫 | {other} моггает {me}")
        return True
    if cmd == "top":
        return await cmd_top(update, chat)
    if cmd == "mine":
        return await cmd_mine(update, chat, user)
    if cmd == "duel":
        return await cmd_duel(update, chat, user)
    if cmd == "chad":
        return await cmd_chad(update, context, chat)
    if cmd == "chance":
        return await cmd_chance(update)
    if cmd == "rate":
        return await cmd_rate(update, context)
    if cmd == "fast":
        return await start_fast(update, context, chat, user)
    if cmd == "captcha":
        return await start_captcha(update, context, chat, user, arg)
    if cmd == "number":
        return await start_number(update, context, chat, user)
    if cmd == "emoji":
        return await start_emoji(update, context, chat, user)
    if cmd == "quiz":
        return await start_quiz(update, context, chat, user, arg)
    if cmd == "phone":
        return await start_phone(update, context, chat, user)
    if cmd == "stopgame":
        return await cmd_stopgame(update, chat, user)
    if cmd == "balance":
        return await cmd_balance(update, chat, user)
    if cmd == "help":
        await say(update, HELP_TEXT)
        return True
    return False


def detect_command(text: str, bot_username: str | None):
    """Находит команду в тексте. Возвращает (команда, остаток_текста) или (None, "")."""
    raw = (text or "").strip()
    m = SLASH_RE.match(raw)
    if m:
        word = m.group(1).lower()
        suffix = m.group(2)
        arg = (m.group(3) or "").strip().lower()
        if suffix and bot_username and suffix.lower() != bot_username.lower():
            return None, ""  # команда адресована другому боту
        cmd = SLASH_COMMANDS.get(word)
        return (cmd, arg) if cmd else (None, "")
    norm = normalize(raw)
    cmd = COMMANDS.get(norm)
    if cmd:
        return cmd, ""
    for prefix, c in PREFIX_COMMANDS:
        if norm.startswith(prefix):
            return c, norm[len(prefix):]
    return None, ""


async def on_group_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if msg is None or chat is None:
        return

    preview = (msg.text or "")[:40].replace("\n", " ")
    log.info(
        "Сообщение: чат=%s (%s) от=%s текст='%s'",
        chat.id,
        chat.title,
        user.id if user else None,
        preview,
    )

    # 1) Собираем участников
    chat_seen(chat.id, chat.title)
    remember(chat.id, user)
    if msg.new_chat_members:
        for u in msg.new_chat_members:
            remember(chat.id, u)
    if msg.left_chat_member:
        forget(chat.id, msg.left_chat_member.id)
    if msg.reply_to_message and msg.reply_to_message.from_user:
        remember(chat.id, msg.reply_to_message.from_user)
    for e in msg.entities or []:
        if e.type == "text_mention" and e.user is not None:
            remember(chat.id, e.user)

    # 2) Идёт ли игра — тогда проверяем, не ответ ли это
    if not msg.text or user is None or user.is_bot:
        return
    if await handle_game_message(update, context, chat, user):
        return

    # 3) Ищем команду
    cmd, arg = detect_command(msg.text, context.bot.username)
    if cmd is None and (
        RATE_RE_1.match(msg.text)
        or RATE_RE_2.match(msg.text)
        or text_mention_rate_target(msg) is not None
    ):
        cmd = "rate"
    if cmd is None:
        return

    log.info("Команда '%s' от пользователя %s", cmd, user.id)

    # Луксмаксить и Ежедневная аура — свои кулдауны, они хранятся в базе
    if cmd == "lux":
        await handle_lux(update, chat, user)
        return
    if cmd == "daily":
        await handle_daily(update, chat, user)
        return

    # 4) Кулдаун (20 сек. на каждую команду для каждого пользователя)
    left = cooldown_left(cmd, user.id)
    if left > 0:
        await say(update, f"⏳ Подожди ещё {left} сек. перед повтором этой команды.")
        return

    if await run_command(cmd, update, context, chat, user, arg):
        start_cooldown(cmd, user.id)


# ------------------------------------------------- личка: меню и магазин --
def menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🛒 Магазин титулов", callback_data="shop")],
            [
                InlineKeyboardButton("💰 Баланс", callback_data="bal"),
                InlineKeyboardButton("🏷 Мои титулы", callback_data="my"),
            ],
            [InlineKeyboardButton("📖 Команды", callback_data="help")],
        ]
    )


def back_keyboard(target: str = "menu", label: str = "⬅️ Назад") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton(label, callback_data=target)]])


def menu_text(user_id: int) -> str:
    return (
        "🤫 <b>MOGG BOT</b>\n\n"
        f"💰 У тебя {coins_get(user_id)} MOGG\n\n"
        "MOGG-коины выигрываются в играх в группе (/fast, /капча, /число, /эмодзи, "
        "«Кто быстрее», «Испорченный телефон»). Здесь их можно потратить на титулы: "
        "титул виден рядом с твоим именем в группе, которую ты выберешь."
    )


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    user = update.effective_user
    if chat.type == "private":
        await update.effective_message.reply_text(
            menu_text(user.id),
            reply_markup=menu_keyboard(),
            parse_mode=ParseMode.HTML,
        )
        return
    await update.effective_message.reply_text(
        "Привет! Я MOGG BOT 🤫\nПиши в группе «Команды». "
        "А магазин титулов открывается у меня в личке: /start\n\n" + HELP_TEXT,
        parse_mode=ParseMode.HTML,
    )


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    user = q.from_user
    data = q.data or ""
    await q.answer()

    async def show(text: str, markup=None):
        try:
            await q.edit_message_text(
                text,
                reply_markup=markup,
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True,
            )
        except Exception as e:  # например, «сообщение не изменилось»
            log.debug("edit_message_text: %r", e)

    parts = data.split(":")
    action = parts[0]

    if action == "menu":
        await show(menu_text(user.id), menu_keyboard())

    elif action == "bal":
        await show(f"💰 Твой баланс: <b>{coins_get(user.id)}</b> MOGG", back_keyboard())

    elif action == "help":
        await show(HELP_TEXT, back_keyboard())

    elif action == "my":
        rows = user_titles(user.id)
        if not rows:
            await show("У тебя пока нет титулов. Загляни в магазин 🛒", back_keyboard())
        else:
            lines = ["🏷 <b>Твои титулы</b>", ""]
            for group, title in rows:
                lines.append(f"• {html.escape(group or 'Группа')} — {html.escape(title)}")
            await show("\n".join(lines), back_keyboard())

    elif action == "shop":
        buttons = [
            [InlineKeyboardButton(f"{name} — {price} MOGG", callback_data=f"t:{key}")]
            for key, (name, price) in TITLES.items()
        ]
        buttons.append([InlineKeyboardButton("⬅️ Назад", callback_data="menu")])
        await show(
            "🛒 <b>Магазин титулов</b>\n"
            f"💰 Твой баланс: {coins_get(user.id)} MOGG\n\n"
            "Выбери титул:",
            InlineKeyboardMarkup(buttons),
        )

    elif action == "t" and len(parts) == 2 and parts[1] in TITLES:
        key = parts[1]
        name, price = TITLES[key]
        groups = user_groups(user.id)[:20]
        if not groups:
            await show(
                "Я пока не знаю ни одной твоей группы 😕\n"
                "Напиши любое сообщение в группе, где есть MOGG BOT, и возвращайся сюда.",
                back_keyboard("shop"),
            )
        else:
            buttons = [
                [InlineKeyboardButton((title or "Группа")[:40], callback_data=f"g:{key}:{cid}")]
                for cid, title in groups
            ]
            buttons.append([InlineKeyboardButton("⬅️ Назад", callback_data="shop")])
            await show(
                f"Титул «{html.escape(name)}» — {price} MOGG.\nВ какой группе его показывать?",
                InlineKeyboardMarkup(buttons),
            )

    elif action == "g" and len(parts) == 3 and parts[1] in TITLES and parts[2].lstrip("-").isdigit():
        key, chat_id = parts[1], int(parts[2])
        name, price = TITLES[key]
        if get_member(chat_id, user.id) is None:
            await show("Не вижу тебя в этой группе. Напиши там сообщение и попробуй снова.", back_keyboard("shop"))
        else:
            old = title_get(chat_id, user.id)
            note = f"\nТекущий титул «{html.escape(old)}» будет заменён." if old else ""
            await show(
                f"Купить титул «{html.escape(name)}» за {price} MOGG\n"
                f"в группе «{html.escape(chat_title(chat_id))}»?{note}\n\n"
                f"💰 Твой баланс: {coins_get(user.id)} MOGG",
                InlineKeyboardMarkup(
                    [
                        [InlineKeyboardButton("✅ Купить", callback_data=f"b:{key}:{chat_id}")],
                        [InlineKeyboardButton("❌ Отмена", callback_data="shop")],
                    ]
                ),
            )

    elif action == "b" and len(parts) == 3 and parts[1] in TITLES and parts[2].lstrip("-").isdigit():
        key, chat_id = parts[1], int(parts[2])
        name, price = TITLES[key]
        if get_member(chat_id, user.id) is None:
            await show("Не вижу тебя в этой группе. Напиши там сообщение и попробуй снова.", back_keyboard("shop"))
        elif not coins_spend(user.id, price):
            await show(
                f"Не хватает MOGG 😕 Нужно {price}, у тебя {coins_get(user.id)}.\n"
                "Выигрывай в играх в группе: /fast, /капча, /число, /эмодзи, «Кто быстрее».",
                back_keyboard("shop"),
            )
        else:
            title_set(chat_id, user.id, name)
            log.info("Куплен титул %s: user=%s chat=%s", key, user.id, chat_id)
            await show(
                f"✅ Готово! Титул «{html.escape(name)}» теперь у тебя в группе "
                f"«{html.escape(chat_title(chat_id))}».\n💰 Остаток: {coins_get(user.id)} MOGG",
                back_keyboard("menu", "⬅️ В меню"),
            )
            try:
                await context.bot.send_message(
                    chat_id,
                    f"🎉 {mention_user(user)} купил титул «{html.escape(name)}»!",
                    parse_mode=ParseMode.HTML,
                )
            except Exception as e:
                log.warning("Не удалось сообщить о покупке в группу: %r", e)

    else:
        await show(menu_text(user.id), menu_keyboard())


async def cmd_ping(update: Update, context: ContextTypes.DEFAULT_TYPE):
    log.info("/ping от %s в чате %s", update.effective_user.id, update.effective_chat.id)
    await update.effective_message.reply_text("pong 🏓 Бот работает.")


async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat.type == "private":
        await update.effective_message.reply_text("Эта команда работает в группе.")
        return
    await update.effective_message.reply_text(
        f"Участников в моей базе для этой группы: {count_members(chat.id)}"
    )


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE):
    err = context.error
    if isinstance(err, Conflict):
        log.error(
            "КОНФЛИКТ: этим же токеном бота уже пользуется другой запущенный "
            "экземпляр (другой хостинг, ваш компьютер или второй воркер). "
            "Остановите все остальные копии бота."
        )
    elif isinstance(err, NetworkError):
        log.warning("Проблема с сетью (бот попробует снова сам): %s", err)
    else:
        log.error("Ошибка в боте: %r", err, exc_info=err)


# ------------------------------------------------------ запуск и проверки --
async def heartbeat():
    while True:
        await asyncio.sleep(600)
        log.info("Бот жив, polling работает.")


async def post_init(app: Application):
    me = await app.bot.get_me()
    log.info("Подключение к Telegram успешно: @%s (id %s)", me.username, me.id)

    # Если раньше был включён webhook, polling не получит сообщения.
    info = await app.bot.get_webhook_info()
    if info.url:
        log.warning("Был найден webhook (%s) — удаляю его.", info.url)
    await app.bot.delete_webhook(drop_pending_updates=True)

    if me.can_read_all_group_messages:
        log.info("Privacy Mode ВЫКЛЮЧЕН — бот видит все сообщения в группах. Отлично.")
    else:
        log.warning(
            "Privacy Mode ВКЛЮЧЁН — бот НЕ видит обычные сообщения в группах! "
            "Откройте @BotFather -> /mybots -> ваш бот -> Bot Settings -> "
            "Group Privacy -> Turn off. Потом удалите бота из группы и добавьте снова."
        )

    app.bot_data["heartbeat"] = asyncio.create_task(heartbeat())
    log.info("MOGG BOT запущен и ждёт сообщений.")


def main() -> None:
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        log.error(
            "Переменная BOT_TOKEN не найдена или пустая! "
            "Добавьте её в настройках проекта на EthioDeploy."
        )
        sys.exit(1)

    db_init()

    app = Application.builder().token(token).post_init(post_init).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("menu", cmd_start))
    app.add_handler(CommandHandler("ping", cmd_ping))
    app.add_handler(CommandHandler("stats", cmd_stats))
    app.add_handler(CallbackQueryHandler(on_callback))
    # Все сообщения в группах (включая команды со слэшем: /fast, /капча ...)
    app.add_handler(MessageHandler(filters.ChatType.GROUPS, on_group_message), group=1)
    app.add_error_handler(on_error)

    log.info("Запускаю polling...")
    try:
        app.run_polling(
            allowed_updates=Update.ALL_TYPES,
            drop_pending_updates=True,
        )
    except InvalidToken:
        log.error(
            "Telegram не принял BOT_TOKEN (неверный токен). "
            "Проверьте переменную BOT_TOKEN: без пробелов и кавычек."
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
