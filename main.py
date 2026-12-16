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
import io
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

import economy
import fun
import groups
import iris_cmds
import premium
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, MenuButtonWebApp, Update, User, WebAppInfo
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

try:  # мини-приложение (рамки, кейсы, календарь); если файла нет — бот работает без него
    import miniapp
except Exception as _e:  # noqa
    miniapp = None
    log.warning("miniapp.py не загрузился (%r) — мини-приложение отключено.", _e)
MINIAPP_OK = False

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
# Кейс стоит 5000 MOGG (miniapp.CASE_PRICE), примерно 15 минут активной игры. Защита от накрутки: economy.DAILY_CAP в сутки.
REWARD_FAST = 100
REWARD_CAPTCHA = 100       # максимум за капчу (быстрый ответ)


def captcha_reward(elapsed: float) -> int:
    """Награда за капчу по скорости: ≤1 с = 300, ≤1.5 с = 280, ≤2 с = 200, ≤2.5 с = 100, дальше 50."""
    if elapsed <= 1.0:
        return 300
    if elapsed <= 1.5:
        return 280
    if elapsed <= 2.0:
        return 200
    if elapsed <= 2.5:
        return 100
    return 50


REWARD_EMOJI = 100
REWARD_QUIZ = 100
REWARD_NUMBER = 150
REWARD_PHONE = 30          # каждому участнику «Испорченного телефона»

REWARD_HANG = 120
REWARD_ANAGRAM = 100
REWARD_REACT = 80
REWARD_BATTLE_WIN = 150
REWARD_BATTLE_TIE = 50

# Сколько секунд даётся на игру
GAME_SECONDS = {
    "fast": 45, "captcha": 45, "emoji": 60, "quiz": 45, "number": 90,
    "hang": 180, "anagram": 60,
}
PHONE_STEP_SECONDS = 120   # на каждый шаг «Испорченного телефона» (в личке)
PHONE_JOIN_SECONDS = 90    # сколько идёт набор игроков
PHONE_MIN, PHONE_MAX = 3, 6
BATTLE_INVITE_SECONDS = 60   # время на ответ на приглашение в муз-баттл
BATTLE_SETUP_SECONDS = 180   # время на то, чтобы загадать песню (в личке)
BATTLE_GUESS_SECONDS = 90    # время на угадывание
BATTLE_ATTEMPTS = 3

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
    "Тру Ам Ам",  # секретный уровень (картинка level_14.jpg)
]
SECRET_LEVEL = "Тру Ам Ам"
SECRET_IDX = LEVELS.index(SECRET_LEVEL)
# Кому секретный уровень выдаётся сразу (остальные добираются до него сами).
# Нужные @username (без @, маленькими буквами) можно поменять здесь.
SECRET_LEVEL_USERS = {"fafklaf", "zxc_yatoro"}

# Особые пользователи: оценка всегда 10/10, а уровень ауры не ниже указанного
VIP_USERS = {
    "fafklaf": LEVELS.index("Absolute beauty of Adam"),
    "zxc_yatoro": LEVELS.index("chad"),
}
for _name in SECRET_LEVEL_USERS:  # секретный уровень сразу
    VIP_USERS[_name] = SECRET_IDX

CHAD_PENALTY = 100  # сколько ауры теряет тот, кто пытается моггнуть чада дня

# Платные команды: ключ -> (название, цена в MOGG, фразы-команды)
PAID_COMMANDS = {
    "punch": ("👊 Дать на ротан / на клыка", 3000, ("дать на ротан", "дать на клыка")),
    "slap": ("🖐 Дать леща", 1500, ("дать леща",)),
    "toss": ("🤹 Подбросить в воздух", 1000, ("подбросить",)),
    "dance": ("💃 Станцевать", 800, ("станцевать",)),
    "suck": ("😏 Отсосать", 5000, ("отсосать",)),
}
LOCKED = {phrase: key for key, (_n, _p, phrases) in PAID_COMMANDS.items() for phrase in phrases}

NICK_JOKE_TEXT = (
    "Ну как я понял блять они меня блять подписали блять блять блять..."
    "Сами не могут за себя заставиться."
)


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
        _exec(
            """
            CREATE TABLE IF NOT EXISTS unlocks (
                user_id BIGINT NOT NULL,
                key     TEXT NOT NULL,
                PRIMARY KEY (user_id, key)
            )
            """
        )
        _exec(
            """
            CREATE TABLE IF NOT EXISTS chad_day (
                chat_id BIGINT PRIMARY KEY,
                day     TEXT NOT NULL,
                user_id BIGINT NOT NULL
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


def find_member(chat_id: int, username: str):
    """Участник группы по @username (регистр не важен) или None."""
    return db_run(
        "SELECT user_id, username, first_name FROM members "
        "WHERE chat_id = ? AND lower(username) = lower(?)",
        (chat_id, username),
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
    boost = aura_boost_mult(user_id)   # буст ауры и питомец (до блокировки, иначе зависнет)
    with _db_lock:
        row = _exec(
            "SELECT points, last_ts FROM luxmax WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
            "one",
        )
        points, last_ts = (int(row[0]), int(row[1])) if row else (0, 0)
        left = int(LUX_COOLDOWN_SECONDS * premium.cdf(user_id)) - (now - last_ts)
        if row and left > 0:
            return ("wait", left)
        gained = max(1, int(random.randint(LUX_MIN, LUX_MAX) * premium.mult(user_id) * boost))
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
        gained = random.randint(DAILY_MIN, DAILY_MAX) * premium.mult(user_id)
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


def unlock_has(user_id: int, key: str) -> bool:
    return db_run("SELECT 1 FROM unlocks WHERE user_id = ? AND key = ?", (user_id, key), "one") is not None


def unlock_add(user_id: int, key: str) -> None:
    db_run(
        "INSERT INTO unlocks (user_id, key) VALUES (?, ?) ON CONFLICT(user_id, key) DO NOTHING",
        (user_id, key),
    )


def lux_add(chat_id: int, user_id: int, delta: int):
    """Добавить (или отнять) ауру, не уходя ниже нуля. Возвращает (было, стало)."""
    with _db_lock:
        row = _exec(
            "SELECT points FROM luxmax WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
            "one",
        )
        before = int(row[0]) if row else 0
        after = max(0, before + delta)
        _exec(
            """
            INSERT INTO luxmax (chat_id, user_id, points, last_ts) VALUES (?, ?, ?, 0)
            ON CONFLICT(chat_id, user_id) DO UPDATE SET points = excluded.points
            """,
            (chat_id, user_id, after),
        )
    return before, after


def lux_floor(chat_id: int, user_id: int, floor: int) -> None:
    """Поднять ауру до минимума floor (если она ниже)."""
    with _db_lock:
        row = _exec(
            "SELECT points FROM luxmax WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
            "one",
        )
        if row is None:
            _exec(
                "INSERT INTO luxmax (chat_id, user_id, points, last_ts) VALUES (?, ?, ?, 0)",
                (chat_id, user_id, floor),
            )
        elif int(row[0]) < floor:
            _exec(
                "UPDATE luxmax SET points = ? WHERE chat_id = ? AND user_id = ?",
                (floor, chat_id, user_id),
            )


def ensure_vip(chat_id: int, user) -> None:
    """Особым пользователям держим уровень ауры не ниже заданного."""
    name = getattr(user, "username", None)
    if user is None or getattr(user, "is_bot", False) or not name:
        return
    level = VIP_USERS.get(name.lower())
    if level is not None:
        lux_floor(chat_id, user.id, level * LUX_POINTS_PER_LEVEL)


def today_str() -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=TZ_OFFSET_HOURS)).strftime("%Y-%m-%d")


def chad_today_id(chat_id: int, bot_id: int):
    """Чад дня в этой группе (выбирается один раз за день и запоминается). None, если некого."""
    day = today_str()
    row = db_run("SELECT day, user_id FROM chad_day WHERE chat_id = ?", (chat_id,), "one")
    if row and row[0] == day and get_member(chat_id, int(row[1])) is not None:
        return int(row[1])
    pool = sorted(candidates(chat_id, [bot_id]), key=lambda r: r[0])
    if not pool:
        return None
    pick = random.Random(f"{chat_id}:{day}").choice(pool)
    db_run(
        """
        INSERT INTO chad_day (chat_id, day, user_id) VALUES (?, ?, ?)
        ON CONFLICT(chat_id) DO UPDATE SET day = excluded.day, user_id = excluded.user_id
        """,
        (chat_id, day, pick[0]),
    )
    return int(pick[0])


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
BOT_USERNAME = ""  # ставится при запуске, нужен для кнопки «Добавить в группу»
NICKS: dict = {}  # user_id -> ник, который человек поставил себе командой «+ник»


def mention(user_id: int, username: str | None, first_name: str | None) -> str:
    """Ник (если поставил «+ник»), иначе @username, а если его нет — кликабельное имя по ID."""
    nick = NICKS.get(user_id)
    if nick:
        return f'<a href="tg://user?id={user_id}">{html.escape(nick)}</a>'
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
    "приложение": "app",
    "кто быстрее": "quiz",
    "испорченный телефон": "phone",
    "муз баттл": "mbattle",
    "музыкальный баттл": "mbattle",
    "музбаттл": "mbattle",
    "виселица": "hang",
    "анаграмма": "anagram",
    "быстрый стрелок": "react",
    "стоп игра": "stopgame",
    "затянуться": "smoke", "затянутся": "smoke", "затяг": "smoke",
    "выпить": "wine", "выпить вина": "wine", "пить вино": "wine",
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
    "mb": "mbattle", "баттл": "mbattle", "музбаттл": "mbattle",
    "hang": "hang", "виселица": "hang",
    "anagram": "anagram", "анаграмма": "anagram",
    "react": "react", "реакция": "react", "стрелок": "react",
    "daily": "daily", "аура": "daily",
    "balance": "balance", "баланс": "balance",
    "lux": "lux", "top": "top", "mine": "mine", "duel": "duel",
    "help": "help", "команды": "help",
    "stopgame": "stopgame",
    "app": "app", "приложение": "app",
}

# «@username Муз баттл» / «Муз баттл @username»
MB_RE_1 = re.compile(r"^\s*@([A-Za-z0-9_]{3,32})\s+(?:муз|музыкальный)\s*баттл\s*[!?.]*\s*$", re.IGNORECASE)
MB_RE_2 = re.compile(r"^\s*(?:муз|музыкальный)\s*баттл\s+@([A-Za-z0-9_]{3,32})\s*[!?.]*\s*$", re.IGNORECASE)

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
    # платные (открываются в магазине команд в личке)
    "дать на ротан": ("👊", "{a} дал {b} на ротан"),
    "дать на клыка": ("👊", "{a} дал {b} на клыка"),
    "дать леща": ("🖐", "{a} дал {b} леща"),
    "подбросить": ("🤹", "{a} подбросил {b} в воздух"),
    "станцевать": ("💃", "{a} станцевал с {b}"),
    "отсосать": ("😏", "{a} отсосал у {b}. Без комментариев 💀"),
    # бесплатная
    "трогаца": ("👉", "{a} потрогал {b}: тык-тык"),
    "трогаться": ("👉", "{a} потрогал {b}: тык-тык"),
    "потрогать": ("👉", "{a} потрогал {b}: тык-тык"),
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
    hide = {"трогаться", "потрогать", "дать на клыка"}
    names = []
    for phrase in ACTIONS:
        if phrase in hide:
            continue
        label = "Дать на ротан / на клыка" if phrase == "дать на ротан" else phrase.capitalize()
        names.append(label + (" 🔒" if phrase in LOCKED else ""))
    rp = ", ".join(names)
    return (
        "🤫 <b>MOGG BOT — команды</b>\n\n"
        "<b>Моггание</b>\n"
        "• Моггнуть — ответом на сообщение\n"
        "• Кого я моггаю\n"
        "• Кто меня моггает\n\n"
        "<b>Лукс</b>\n"
        f"• Луксмаксить — набрать ауру (раз в {LUX_EVERY_TEXT})\n"
        "• Ежедневная аура — небольшой бонус раз в 24 часа\n"
        "• Затянуться — сколько мг затянул (раз в 59 минут), ведётся общий счёт\n"
        "• Выпить — бокал вина (раз в 59 минут), тоже со счётом\n"
        "• Мой лукс — уровень и место в топе\n"
        "• Топ луксмаксеры — рейтинг группы\n"
        "• Дуэль — ответом на сообщение, лукс-битва\n\n"
        "<b>Премиум</b>\n"
        "• /premium (в личке) — 3 уровня за Telegram Stars: ×2/×3 награды, меньше кулдауны, кейсы, рамка, свои команды\n\n"
        "<b>Как в Ирисе (бесплатно)</b>\n"
        "• Ферма — бесплатные MOGG раз в 4 часа\n"
        "• + / − ответом — репутация, «Рейтинг» — топ репутации\n"
        "• Брак, Брак да/нет, Развод, Мой брак, Браки\n"
        "• Кто я / Кто ты — анкета, Моя стата, Стата / Топ [сутки|неделя|месяц|вся]\n"
        "• Рандом, Инфа …, Выбери … или …, Данет, Жребий, Кто …, Шипперим, Скажи …, Пинг\n"
        "• Общий сбор — позвать всех\n"
        "• +ник Клауд — бот всегда называет тебя так вместо @юзернейма; -ник — сбросить, Ники — список\n"
        "• Для админов: Бан, Разбан, Кик, Мут, Размут, Варн, -Варн, Варны, Закреп, Открепить, -Смс\n\n"
        "<b>Казино и игры на MOGG</b>\n"
        "• Монетка 100 орел · Кубы 100 · Слоты 100 · Рулетка 100 красное · КНБ 100 камень\n"
        "• Блэкджек 100 — потом «Еще» / «Хватит»\n"
        "• Битва 100 — ответом на сообщение, соперник пишет «Битва да»\n"
        "• Передать 100 @ник, Ограбить (раз в час, 40% успеха), Богачи — топ MOGG\n"
        "• Гороскоп, Правда или действие, Магический шар …\n"
        "• Ставка от 10 до 5000 MOGG, можно «все»\n\n"
        "<b>Группы</b>\n"
        "• Настройки — что включено в этой группе; админам: Казино выкл, Ограбления выкл, Рейтинг групп вкл\n"
        "• Группа — сводка и место среди групп, Топ групп — общий рейтинг, Пригласить — ссылка на бота, Рефералы — сколько групп засчитано\n"
        "• Мой питомец, Промокод КОД — питомцы и промокоды (магазин, яйца и бусты в приложении)\n\n"
        "<b>Игры (награда в MOGG-коинах)</b>\n"
        "• Кто быстрее — вопрос (можно: скорость / логика / музыка)\n"
        "• /fast — задание на скорость\n"
        "• /капча — повтори код, без кулдауна: чем быстрее, тем больше (до 300 MOGG)\n"
        "• /число — угадай число за 90 секунд\n"
        "• /эмодзи — угадай по трём эмодзи\n"
        "• Муз баттл — ответом на сообщение: угадай песню по строчке\n"
        "• Испорченный телефон — фразы приходят в личку\n"
        "• /виселица, /анаграмма, Быстрый стрелок\n"
        "• Стоп игра — остановить свою игру\n"
        "• Баланс — твои MOGG\n"
        "• Приложение — рамки, кейсы, адвент-календарь\n\n"
        "<b>Прочее</b>\n"
        "• Чад дня — кто сегодня чад\n"
        "• @username Оценка — оценка от 0 до 10 (или ответом: Оценка)\n"
        "• Шанс что завтра будет дождь — вероятность чего угодно\n\n"
        "<b>РП (ответом на сообщение)</b>\n"
        f"{rp}\n"
        "🔒 — платные, открываются навсегда за MOGG\n\n"
        "🛒 Титулы и платные команды покупаются у меня в личке: напиши мне /start"
    )


HELP_TEXT = build_help()

_last_use: dict[tuple[str, int], float] = {}


def cooldown_left(cmd: str, user_id: int) -> int:
    last = _last_use.get((cmd, user_id))
    if last is None:
        return 0
    left = COOLDOWN_SECONDS * premium.cdf(user_id) - (time.monotonic() - last)
    return int(left) + 1 if left > 0 else 0


def start_cooldown(cmd: str, user_id: int) -> None:
    _last_use[(cmd, user_id)] = time.monotonic()


async def say(update: Update, text: str, markup=None):
    return await update.effective_message.reply_text(
        text,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
        reply_markup=markup,
    )


# ------------------------------------------------------------ обработчики --
def display_name(user_id: int, username: str | None, first_name: str | None) -> str:
    """Имя без @ (чтобы списки не пинговали всех подряд)."""
    return html.escape(first_name or username or str(user_id))


def progress_text(points: int) -> str:
    level = level_of(points)
    name = html.escape(LEVELS[level])
    if level >= SECRET_IDX:
        return f"Сейчас ты {name}: секретный уровень 🤫 Выше уже некуда (всего ауры: {points})."
    if level == SECRET_IDX - 1:  # про секретный уровень не говорим
        return f"Сейчас ты {name} — это максимальный уровень 👑 (всего ауры: {points})."
    need = (level + 1) * LUX_POINTS_PER_LEVEL - points
    return f"Сейчас ты {name}, до {html.escape(LEVELS[level + 1])} осталось {need} ауры."


def level_up_text(level: int) -> str:
    if level >= SECRET_IDX:
        return f"\n🤫 Секретный уровень открыт: {html.escape(LEVELS[level])}!"
    return f"\n🎉 Новый уровень: {html.escape(LEVELS[level])}!"


async def send_card_gif(update: Update, level: int, text: str) -> bool:
    """GIF-карточка: круг с портретом уровня в выбранной рамке. True — отправлено."""
    user = update.effective_user
    if not MINIAPP_OK or user is None or not miniapp.have_frames():
        return False
    msg = update.effective_message
    skin = await asyncio.to_thread(miniapp.equipped_skin, user.id)
    bg = await asyncio.to_thread(miniapp.equipped_bg, user.id)
    pet = await asyncio.to_thread(miniapp.active_pet, user.id)
    fid = await asyncio.to_thread(miniapp.gif_file_id, skin, level, bg, pet)
    if fid:
        try:
            await msg.reply_animation(animation=fid, caption=text, parse_mode=ParseMode.HTML)
            return True
        except Exception as e:  # file_id мог устареть — пересоберём
            log.warning("file_id карточки не подошёл (%r), собираю заново", e)
    path = await asyncio.to_thread(miniapp.render_card, skin, level, bg, pet)
    if not path:
        return False
    with open(path, "rb") as f:
        sent = await msg.reply_animation(animation=f, caption=text, parse_mode=ParseMode.HTML)
    new_id = getattr(getattr(sent, "animation", None), "file_id", None)
    if new_id:
        await asyncio.to_thread(miniapp.gif_file_id_save, skin, level, new_id, bg, pet)
    return True


async def send_level(update: Update, level: int, text: str) -> None:
    """Карточка уровня (GIF с рамкой) с подписью; запасной вариант — картинка или просто текст."""
    try:
        if await send_card_gif(update, level, text):
            return
    except Exception as e:
        log.warning("GIF-карточка не отправилась (%r), шлю обычную картинку", e)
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
        text += level_up_text(level)

    log.info("Луксмаксить: %s +%s, всего %s, уровень %s", user.id, gained, after, LEVELS[level])
    await send_level(update, level, text)


VICE_COOLDOWN = 59 * 60  # следующий затяг / бокал через 59 минут
_vice_ready = False


def _vice_table() -> None:
    global _vice_ready
    if not _vice_ready:
        db_run("""CREATE TABLE IF NOT EXISTS vices (
            chat_id BIGINT NOT NULL, user_id BIGINT NOT NULL, kind TEXT NOT NULL,
            last_ts BIGINT NOT NULL DEFAULT 0, total BIGINT NOT NULL DEFAULT 0,
            PRIMARY KEY (chat_id, user_id, kind))""")
        _vice_ready = True


def vice_try(chat_id: int, user_id: int, kind: str, lo: int, hi: int):
    """('wait', сек) или ('ok', набрано, всего)."""
    _vice_table()
    now = int(time.time())
    with _db_lock:
        row = _exec("SELECT last_ts, total FROM vices WHERE chat_id = ? AND user_id = ? AND kind = ?", (chat_id, user_id, kind), "one")
        vcd = int(VICE_COOLDOWN * premium.cdf(user_id))
        if row and vcd - (now - int(row[0])) > 0:
            return ("wait", vcd - (now - int(row[0])))
        got = random.randint(lo, hi)
        total = (int(row[1]) if row else 0) + got
        _exec("""INSERT INTO vices (chat_id, user_id, kind, last_ts, total) VALUES (?, ?, ?, ?, ?)
                 ON CONFLICT(chat_id, user_id, kind) DO UPDATE SET last_ts = excluded.last_ts, total = excluded.total""",
              (chat_id, user_id, kind, now, total))
    return ("ok", got, total)


async def handle_vice(update: Update, chat, user, kind: str) -> None:
    me = mention_user(user)
    if kind == "smoke":
        res = vice_try(chat.id, user.id, "smoke", 1, 100)
        if res[0] == "wait":
            await say(update, f"💨 {me}, лёгкие ещё не отошли. Следующий затяг через {format_wait(res[1])}.")
            return
        _, mg, total = res
        if mg >= 90:
            note = "Сегодня в ударе 🔥"
        elif mg >= 60:
            note = "Достойно, уважаю"
        elif mg > 10:
            note = "Можно было и больше"
        else:
            note = "Можно и больше"
        await say(update, f"💨 {me} затянулся косячком {mg}мг. {note}\nВ общем счёте занюхал {total}мг")
    else:
        res = vice_try(chat.id, user.id, "wine", 50, 400)
        if res[0] == "wait":
            await say(update, f"🍷 {me}, бокал ещё не допит. Следующий через {format_wait(res[1])}.")
            return
        _, ml, total = res
        if ml >= 350:
            note = "Вот это по-взрослому, сегодня в ударе 🔥"
        elif ml >= 200:
            note = "Хороший глоток"
        else:
            note = "Можно было и больше"
        await say(update, f"🍷 {me} выпил вина {ml}мл. {note}\nВ общем счёте выпито {total}мл")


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
        text += level_up_text(level)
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
    left = int(LUX_COOLDOWN_SECONDS * premium.cdf(user.id)) - (int(time.time()) - last_ts)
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
    cid = chad_today_id(chat.id, context.bot.id)
    row = get_member(chat.id, cid) if cid is not None else None
    if row is None:
        await say(
            update,
            "Пока я знаю слишком мало участников этой группы 😕\n"
            "Пусть напишут хотя бы по одному сообщению.",
        )
        return False
    await say(
        update,
        f"👑 | Чад дня: {mention_row(row)}\n"
        "Сегодня его нельзя моггнуть, а оценка у него всегда 10/10.",
    )
    return True


async def cmd_mogg(update: Update, context, chat, user) -> bool:
    target = await reply_target(update, user, "Моггнуть")
    if target is None:
        return False
    me = mention_user(user)
    cid = chad_today_id(chat.id, context.bot.id)
    if cid is not None and target.id == cid:
        before, _after = lux_add(chat.id, user.id, -CHAD_PENALTY)
        ensure_vip(chat.id, user)
        now_points = (lux_get(chat.id, user.id) or (0, 0))[0]
        lost = max(before - now_points, 0)
        loss = f"−{lost} ауры (теперь {now_points})" if lost else "аура и так на нуле, отнимать нечего"
        await say(
            update,
            f"🛡 | {me}, вы попытались моггнуть {mention_user(target)}, но он чад дня 👑\n{loss}.",
        )
        return True
    await say(update, f"🤫 | {me} моггнул {mention_user(target)}")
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
    chat = update.effective_chat
    text = msg.text or ""
    mentioned = text_mention_rate_target(msg)  # человек без username, выбранный из списка
    m = RATE_RE_1.match(text) or RATE_RE_2.match(text)
    target_id = None
    target_username = None
    if mentioned is not None:
        if mentioned.is_bot:
            await say(update, "Ботов не оцениваю 🤖")
            return False
        target = mention_user(mentioned)
        target_id, target_username = mentioned.id, mentioned.username
    elif m:
        username = m.group(1)
        bot_name = (context.bot.username or "").lower()
        if bot_name and username.lower() == bot_name:
            await say(update, "Меня оценивать не надо — я и так 10/10 😎")
            return True
        target = "@" + username
        target_username = username
        row = find_member(chat.id, username)
        if row:
            target_id = row[0]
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
        target_id, target_username = replied.from_user.id, replied.from_user.username

    note = ""
    if target_username and target_username.lower() in VIP_USERS:
        score = 10
    elif target_id is not None and target_id == chad_today_id(chat.id, context.bot.id):
        score = 10
        note = " Чад дня всегда 10/10 👑"
    else:
        score = random.randint(0, 10)
    comment = random.choice(RATE_COMMENTS[score])
    await say(update, f"{target}, я оцениваю тебя на {score}/10 — {comment}{note}")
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


GAMES_BY_ID: dict[int, dict] = {}   # id -> игра (для кнопок и сообщений в личку)
DM_PENDING: dict[int, tuple] = {}   # user_id -> ("mb"/"ph", id игры): от кого ждём сообщение в личке
_game_counter = [0]


def next_game_id() -> int:
    _game_counter[0] += 1
    return _game_counter[0]


def _drop_game(chat_id: int, game: dict) -> None:
    """Убрать игру из реестров (таймер не трогаем)."""
    if GAMES.get(chat_id) is game:
        GAMES.pop(chat_id, None)
    gid = game.get("id")
    if gid is not None:
        GAMES_BY_ID.pop(gid, None)
        for uid in [u for u, v in DM_PENDING.items() if v[1] == gid]:
            DM_PENDING.pop(uid, None)


def _cancel_task(task) -> None:
    if not task:
        return
    try:
        current = asyncio.current_task()
    except RuntimeError:
        current = None
    if task is not current:  # себя из самого таймера отменять нельзя
        task.cancel()


def schedule_timeout(bot, chat_id: int, game: dict, seconds: float, action=None) -> None:
    """
    Через `seconds` секунд: если задана `action` — выполняем её (async def action(bot, game)),
    иначе просто завершаем игру и пишем game["timeout_text"].
    """
    _cancel_task(game.get("task"))

    async def runner():
        try:
            await asyncio.sleep(seconds)
        except asyncio.CancelledError:
            return
        if GAMES.get(chat_id) is not game:
            return
        if action is not None:
            try:
                await action(bot, game)
            except Exception:
                log.exception("Ошибка в таймере игры")
            return
        _drop_game(chat_id, game)
        text = game["timeout_text"]
        if callable(text):
            text = text(game)
        try:
            await bot.send_message(chat_id, text, parse_mode=ParseMode.HTML)
        except Exception as e:
            log.warning("Не удалось отправить сообщение об окончании игры: %r", e)

    game["task"] = asyncio.create_task(runner())


def finish_game(chat_id: int) -> None:
    game = GAMES.get(chat_id)
    if game is None:
        return
    _cancel_task(game.get("task"))
    _drop_game(chat_id, game)


async def busy_check(update: Update, chat) -> bool:
    if chat.id in GAMES:
        await say(
            update,
            "🎮 В этом чате уже идёт игра. Дождитесь конца "
            "(тот, кто её запустил, может написать «Стоп игра»).",
        )
        return True
    return False


async def launch_game(update, context, chat, user, kind, intro, seconds, timeout_text, photo=None, **data):
    game = {"kind": kind, "starter": user.id, "timeout_text": timeout_text, "task": None, **data}
    GAMES[chat.id] = game  # сначала регистрируем игру, потом отправляем сообщение
    schedule_timeout(context.bot, chat.id, game, seconds)
    try:
        if photo is not None:
            sent = await update.effective_message.reply_photo(
                photo=photo, caption=intro, parse_mode=ParseMode.HTML
            )
        else:
            sent = await say(update, intro)
        game["prompt_id"] = sent.message_id
        game["sent_at"] = time.monotonic()
    except Exception:
        finish_game(chat.id)
        raise
    return game


async def award_win(update: Update, user, reward: int, what: str = "оказался быстрее всех!", tail: str = "") -> None:
    reward = economy.earn(user.id, reward)  # с учётом дневного лимита и премиума
    if reward:
        await say(update, f"🏆 {mention_user(user)} {what} +{reward} MOGG.{tail}")
    else:
        await say(update, f"🏆 {mention_user(user)} {what} Но дневной лимит монет за игры ({economy.DAILY_CAP}) уже набран, завтра снова.{tail}")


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
# Ответ, начинающийся с «=», засчитывается только если сообщение целиком равно ему
# (для коротких слов вроде «оно», «такси», чтобы не срабатывало в обычной болтовне).
EMOJI_PUZZLES = [
    # --- лёгкие и популярные
    ("🧊🚢💔", "фильм", "Титаник", ["титаник", "titanic"]),
    ("🧙‍♂️⚡🪄", "фильм", "Гарри Поттер", ["гарри поттер", "harry potter", "поттер"]),
    ("🦖🏝️🚙", "фильм", "Парк Юрского периода", ["парк юрского периода", "юрский парк", "jurassic park", "мир юрского периода", "jurassic world"]),
    ("🦇🌃🃏", "фильм", "Тёмный рыцарь", ["темный рыцарь", "the dark knight", "dark knight", "бэтмен", "бетмен", "batman"]),
    ("🕷️🕸️🏙️", "фильм", "Человек-паук", ["человек паук", "spider man", "spiderman", "спайдермен"]),
    ("🚢🏴‍☠️💀", "фильм", "Пираты Карибского моря", ["пираты карибского моря", "пираты карибского", "pirates of the caribbean", "пираты"]),
    ("👽🚲🌕", "фильм", "Инопланетянин", ["инопланетянин", "e t", "=et"]),
    ("🦁👑🌅", "мультфильм", "Король Лев", ["король лев", "the lion king", "lion king"]),
    ("🐠🌊🔍", "мультфильм", "В поисках Немо", ["в поисках немо", "поиски немо", "немо", "finding nemo", "nemo"]),
    ("❄️👸⛄", "мультфильм", "Холодное сердце", ["холодное сердце", "frozen"]),
    ("🧸🤠🚀", "мультфильм", "История игрушек", ["история игрушек", "toy story"]),
    ("🐼🥋🍜", "мультфильм", "Кунг-фу Панда", ["кунг фу панда", "kung fu panda"]),
    ("🐀👨‍🍳🍲", "мультфильм", "Рататуй", ["рататуй", "ratatouille"]),
    ("👹🚪👧", "мультфильм", "Корпорация монстров", ["корпорация монстров", "monsters inc", "monsters incorporated"]),
    ("🚗💨🏁", "фильм", "Форсаж", ["форсаж", "fast and furious", "fast furious", "быстрые и яростные"]),
    ("🏎️⚡🏆", "мультфильм", "Тачки", ["тачки", "=cars"]),
    ("🧅🧌🐴", "мультфильм", "Шрек", ["шрек", "shrek"]),
    ("🐉🧒🖤", "мультфильм", "Как приручить дракона", ["как приручить дракона", "how to train your dragon", "беззубик"]),
    ("🏠🎈👴", "мультфильм", "Вверх", ["=вверх", "=up"]),
    ("🤖🌱🚀", "мультфильм", "ВАЛЛ-И", ["валли", "валл и", "wall e", "walle"]),
    # --- фантастика и приключения
    ("🌽🚀🕳️", "фильм", "Интерстеллар", ["интерстеллар", "interstellar"]),
    ("💊🕶️💻", "фильм", "Матрица", ["матрица", "the matrix", "matrix"]),
    ("🔵🌳🐉", "фильм", "Аватар", ["аватар", "avatar"]),
    ("🏜️🪱👑", "фильм", "Дюна", ["дюна", "dune"]),
    ("🤖💀🔫", "фильм", "Терминатор", ["терминатор", "terminator"]),
    ("🦍🏙️💥", "фильм", "Кинг-Конг", ["кинг конг", "king kong", "конг", "kong"]),
    ("🦸‍♂️💎🌌", "фильм", "Мстители", ["мстители", "avengers", "война бесконечности", "infinity war"]),
    ("🛡️🇺🇸⭐", "фильм", "Первый мститель", ["первый мститель", "captain america", "капитан америка"]),
    ("🔨⚡🌩️", "фильм", "Тор", ["=тор", "=thor"]),
    ("🐜🦸‍♂️🔬", "фильм", "Человек-муравей", ["человек муравей", "ant man", "antman"]),
    ("🧑‍🚀🌕🇺🇸", "фильм", "Человек на Луне", ["человек на луне", "первый человек", "first man"]),
    ("⭐⚔️🌌", "фильм", "Звёздные войны", ["звездные войны", "star wars", "звездные воины"]),
    ("🦾🔴🟡", "фильм", "Железный человек", ["железный человек", "iron man", "ironman"]),
    ("🧬🦸‍♂️❌", "фильм", "Люди Икс", ["люди икс", "x men", "xmen", "люди х"]),
    ("🦈🌊🚤", "фильм", "Челюсти", ["челюсти", "jaws"]),
    ("🧒🏠🎄", "фильм", "Один дома", ["один дома", "home alone"]),
    ("🕰️🚗⚡", "фильм", "Назад в будущее", ["назад в будущее", "back to the future"]),
    ("🏹🔥👧", "фильм", "Голодные игры", ["голодные игры", "hunger games"]),
    ("🧑‍🚀🌱🥔", "фильм", "Марсианин", ["марсианин", "the martian", "martian"]),
    ("🏝️🏐✈️", "фильм", "Изгой", ["изгой", "cast away", "castaway"]),
    # --- ужасы и триллеры
    ("👧📺👻", "фильм", "Звонок", ["звонок", "=ring", "the ring"]),
    ("🤡🎈🩸", "фильм", "Оно", ["=оно", "=it", "it 2017"]),
    ("🪓🏨❄️", "фильм", "Сияние", ["сияние", "the shining", "shining"]),
    ("😴🌌👻", "фильм", "Астрал", ["астрал", "insidious"]),
    ("🧸🔪😈", "фильм", "Чаки", ["чаки", "детская игра", "chucky", "childs play"]),
    ("😱🔪🎭", "фильм", "Крик", ["крик", "scream"]),
    ("🧛‍♂️🩸🌙", "фильм", "Дракула", ["дракула", "dracula"]),
    ("🌆🐕🧟", "фильм", "Я — легенда", ["я легенда", "i am legend"]),
    ("🌲📹🧙‍♀️", "фильм", "Ведьма из Блэр", ["ведьма из блэр", "ведьма из блер", "blair witch"]),
    ("🏚️✝️👻", "фильм", "Заклятие", ["заклятие", "the conjuring", "conjuring"]),
    ("🛏️📹👻", "фильм", "Паранормальное явление", ["паранормальное явление", "paranormal activity"]),
    ("🧟‍♀️🧪☣️", "фильм", "Обитель зла", ["обитель зла", "resident evil"]),
    ("🪞👹😱", "фильм", "Окулус", ["окулус", "oculus"]),
    ("👽🥚🚀", "фильм", "Чужой", ["чужой", "чужие", "=alien", "=aliens"]),
    ("🪚🧩🔒", "фильм", "Пила", ["=пила", "=saw", "пила игра на выживание"]),
    # --- комедии и драмы
    ("💼🐺💰", "фильм", "Волк с Уолл-стрит", ["волк с уолл стрит", "волк с уолстрит", "wolf of wall street"]),
    ("🃏🪜🤡", "фильм", "Джокер", ["джокер", "joker"]),
    ("🏠📉💰", "фильм", "Игра на понижение", ["игра на понижение", "the big short", "big short"]),
    ("📓👦🏫", "фильм", "Дневник слабака", ["дневник слабака", "diary of a wimpy kid"]),
    ("👨🔄👦🏀", "фильм", "Папе снова 17", ["папе снова 17", "снова 17", "17 снова", "17 again"]),
    ("🥊🥩🏆", "фильм", "Рокки", ["рокки", "rocky"]),
    ("🏀🐰👽", "фильм", "Космический джем", ["космический джем", "space jam"]),
    ("👨‍💻👍🌐", "фильм", "Социальная сеть", ["социальная сеть", "social network"]),
    ("🎤👑🎸", "фильм", "Богемская рапсодия", ["богемская рапсодия", "bohemian rhapsody"]),
    ("🕺💼🔫", "фильм", "Криминальное чтиво", ["криминальное чтиво", "pulp fiction"]),
    ("🍳🚚🌮", "фильм", "Шеф", ["=шеф", "=chef", "повар на колесах"]),
    ("🇬🇷💃👰", "фильм", "Мамма Миа!", ["мамма миа", "mamma mia"]),
    ("👨‍👦🏃💰", "фильм", "В погоне за счастьем", ["в погоне за счастьем", "погоня за счастьем", "pursuit of happyness", "pursuit of happiness"]),
    ("🎰💵🃏", "фильм", "Казино", ["=казино", "=casino"]),
    ("🎸🏫🧑‍🏫", "фильм", "Школа рока", ["школа рока", "school of rock"]),
    # --- культовые
    ("🧼👊🏚️", "фильм", "Бойцовский клуб", ["бойцовский клуб", "fight club"]),
    ("🌀💤🏙️", "фильм", "Начало", ["=начало", "inception"]),
    ("🐕🔫🕶️", "фильм", "Бешеные псы", ["бешеные псы", "reservoir dogs"]),
    ("7️⃣📦😱", "фильм", "Семь", ["=семь", "=seven", "=se7en", "=7"]),
    ("🧠🗑️💔", "фильм", "Вечное сияние чистого разума", ["вечное сияние чистого разума", "вечное сияние", "eternal sunshine"]),
    ("🧑‍🚀🛰️💥", "фильм", "Гравитация", ["гравитация", "gravity"]),
    ("🕴️🐴🇮🇹", "фильм", "Крёстный отец", ["крестный отец", "godfather"]),
    ("🏃‍♂️🍫🪶", "фильм", "Форрест Гамп", ["форрест гамп", "форест гамп", "forrest gump", "гамп"]),
    ("🥋🐉👊", "фильм", "Выход дракона", ["выход дракона", "enter the dragon"]),
    ("🕵️‍♂️🚂🔪", "фильм", "Убийство в Восточном экспрессе", ["убийство в восточном экспрессе", "murder on the orient express", "восточный экспресс", "orient express"]),
    # --- сказки и мультфильмы
    ("🧜‍♀️🌊🐚", "мультфильм", "Русалочка", ["русалочка", "little mermaid", "ариэль"]),
    ("🧞‍♂️🕌🪔", "мультфильм", "Аладдин", ["аладдин", "aladdin"]),
    ("🐻🍯🌳", "мультфильм", "Винни-Пух", ["винни пух", "winnie the pooh", "winnie pooh", "=пух"]),
    ("👸🍎🪞", "мультфильм", "Белоснежка", ["белоснежка", "snow white"]),
    ("🐺👧🧺", "сказка", "Красная Шапочка", ["красная шапочка", "красная шапка", "red riding hood"]),
    ("🏯⚔️🐉", "мультфильм", "Мулан", ["мулан", "mulan"]),
    ("🎃💀🎄", "мультфильм", "Кошмар перед Рождеством", ["кошмар перед рождеством", "nightmare before christmas"]),
    ("🌪️👠🦁", "фильм", "Волшебник страны Оз", ["волшебник страны оз", "wizard of oz", "волшебник изумрудного города"]),
    ("🐯🐍🐻", "мультфильм", "Книга джунглей", ["книга джунглей", "jungle book", "маугли"]),
    ("🐧🕺❄️", "мультфильм", "Делай ноги", ["делай ноги", "happy feet"]),
    ("🧑‍🚀🌍☄️", "фильм", "Армагеддон", ["армагеддон", "armageddon"]),
    ("🏹🧝‍♂️💍", "фильм", "Властелин колец", ["властелин колец", "lord of the rings", "братство кольца", "две крепости", "возвращение короля"]),
    ("🧔🐻❄️", "фильм", "Выживший", ["выживший", "the revenant", "revenant"]),
    ("🏛️⚔️🛡️", "фильм", "Гладиатор", ["гладиатор", "gladiator"]),
    ("🥷🐢🍕", "мультфильм", "Черепашки-ниндзя", ["черепашки ниндзя", "ninja turtles", "tmnt"]),
    ("🐈👢⚔️", "мультфильм", "Кот в сапогах", ["кот в сапогах", "puss in boots"]),
    ("🦍🧪🧬", "фильм", "Планета обезьян", ["планета обезьян", "восстание планеты обезьян", "planet of the apes"]),
    ("🚕🇫🇷🏎️", "фильм", "Такси", ["=такси", "=taxi"]),
    ("🦴🛰️🔴", "фильм", "2001 год: Космическая одиссея", ["космическая одиссея", "space odyssey", "=2001"]),
    ("🎸🕺🇺🇸", "фильм", "Элвис", ["элвис", "elvis", "элвис пресли"]),
    # --- игры, песни и праздники
    ("⛏️🟩🧱", "игра", "Майнкрафт", ["майнкрафт", "minecraft"]),
    ("🍄👨‍🔧🏰", "игра", "Супер Марио", ["марио", "супер марио", "mario", "super mario"]),
    ("🚗🔫🌴", "игра", "GTA", ["=gta", "=гта", "grand theft auto"]),
    ("🐺🐷🏠", "сказка", "Три поросёнка", ["три поросенка"]),
    ("🎃👻🍬", "праздник", "Хэллоуин", ["хэллоуин", "хеллоуин", "хэлоуин", "halloween"]),
    ("🎂🕯️🎁", "праздник", "День рождения", ["день рождения", "день варенья", "birthday"]),
    ("🚀🌕👨‍🚀", "событие", "Полёт на Луну", ["полет на луну", "высадка на луну", "аполлон", "apollo"]),
    ("🪂🔫🏝️", "игра", "PUBG", ["=pubg", "=пабг"]),
    ("🧟🌱🧠", "игра", "Растения против зомби", ["растения против зомби", "plants vs zombies", "pvz"]),
    ("🐦🐷💥", "игра", "Angry Birds", ["angry birds", "злые птицы", "энгри бердс"]),
    ("🟡👻🍒", "игра", "Pac-Man", ["pacman", "pac man", "пакман", "пак ман"]),
    ("🏨🌴🎸", "песня", "Hotel California", ["hotel california", "отель калифорния"]),
    ("🌂☔🎤", "песня", "Umbrella", ["umbrella", "амбрелла"]),
]

# «Мешок» загадок: пока не показаны все, повторов в чате не будет
EMOJI_BAGS: dict[int, list] = {}


def next_emoji_puzzle(chat_id: int):
    bag = EMOJI_BAGS.get(chat_id)
    if not bag:
        bag = list(range(len(EMOJI_PUZZLES)))
        random.shuffle(bag)
        EMOJI_BAGS[chat_id] = bag
    return EMOJI_PUZZLES[bag.pop()]


def emoji_check(text: str, answers) -> bool:
    """Ответ верный, если совпал с названием (допускаем пару опечаток)."""
    for a in answers:
        if a.startswith("="):
            if normalize(text) == normalize(a[1:]):
                return True
        elif title_matches(text, a):
            return True
    return False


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


# ---- Капча-картинка (текст на картинке скопировать нельзя)
def render_captcha(code: str):
    """Картинка с кодом (BytesIO) или None, если нет Pillow."""
    try:
        from PIL import Image, ImageDraw, ImageFilter, ImageFont
    except Exception as e:
        log.warning("Pillow не установлен, капча будет текстом: %r", e)
        return None
    try:
        W, H = 340, 110
        bg = random.randint(232, 250)
        img = Image.new("RGB", (W, H), (bg, bg, bg))
        font = None
        for path in (
            "DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "LiberationSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ):
            try:
                font = ImageFont.truetype(path, 46)
                break
            except Exception:
                continue
        if font is None:
            font = ImageFont.load_default(size=46)  # Pillow 10.1+
        d = ImageDraw.Draw(img)
        for _ in range(6):  # линии под буквами
            c = tuple(random.randint(120, 200) for _ in range(3))
            d.line([(random.randint(0, W), random.randint(0, H)),
                    (random.randint(0, W), random.randint(0, H))], fill=c, width=2)
        step = (W - 60) / max(len(code), 1)
        for i, ch in enumerate(code):
            layer = Image.new("RGBA", (70, 90), (0, 0, 0, 0))
            shade = random.randint(0, 90)
            ImageDraw.Draw(layer).text((10, 14), ch, font=font, fill=(shade, shade, shade + 40, 255))
            layer = layer.rotate(random.randint(-28, 28), resample=Image.BICUBIC)
            img.paste(layer, (int(14 + i * step), random.randint(0, 8)), layer)
        d = ImageDraw.Draw(img)
        for _ in range(5):  # линии поверх букв
            c = tuple(random.randint(60, 150) for _ in range(3))
            d.line([(random.randint(0, W), random.randint(0, H)),
                    (random.randint(0, W), random.randint(0, H))], fill=c, width=1)
        for _ in range(250):
            c = tuple(random.randint(0, 200) for _ in range(3))
            d.point((random.randint(0, W - 1), random.randint(0, H - 1)), fill=c)
        img = img.filter(ImageFilter.GaussianBlur(0.6))
        buf = io.BytesIO()
        img.save(buf, "PNG")
        buf.seek(0)
        buf.name = "captcha.png"
        return buf
    except Exception as e:
        log.warning("Не удалось нарисовать капчу: %r", e)
        return None


async def start_captcha(update, context, chat, user, arg) -> bool:
    if await busy_check(update, chat):
        return False
    code, label = make_captcha(arg)
    sec = GAME_SECONDS["captcha"]
    photo = render_captcha(code)
    if photo is not None:
        intro = (
            f"⌨️ <b>КЛАВИАТУРНЫЙ ХАОС!</b> Перепишите код с картинки ({label}).\n\n"
            f"⏱ {sec} секунд. Чем быстрее, тем больше MOGG (до 300)."
        )
    else:
        # запасной вариант без картинки: между символами невидимые знаки,
        # при копировании они попадут в ответ и ответ не засчитается
        shown = "\u200b".join(code)
        intro = (
            f"⌨️ <b>КЛАВИАТУРНЫЙ ХАОС!</b> Перепишите код вручную ({label}):\n\n"
            f"<code>{shown}</code>\n\n⏱ {sec} секунд."
        )
    await launch_game(
        update, context, chat, user, "captcha", intro, sec,
        f"⌛ Время вышло, никто не успел. Код был: <code>{code}</code>",
        photo=photo,
        check=lambda t: t.strip().replace(" ", "").lower() == code.lower(),
        reward=REWARD_CAPTCHA,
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
    emojis, category, title, answers = next_emoji_puzzle(chat.id)
    sec = GAME_SECONDS["emoji"]
    await launch_game(
        update, context, chat, user, "emoji",
        f"🎬 <b>УГАДАЙ ПО ТРЁМ ЭМОДЗИ!</b>\n\n{emojis}\n\nКатегория: {category}. У вас {sec} секунд.",
        sec,
        f"⌛ Время вышло. Это было: «{html.escape(title)}»",
        check=lambda t: emoji_check(t, answers), reward=REWARD_EMOJI,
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


# ---- Нечёткое сравнение названий (для муз-баттла: допускаем опечатки)
TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ж": "zh", "з": "z",
    "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p",
    "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "ts", "ч": "ch",
    "ш": "sh", "щ": "sch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def translit(text: str) -> str:
    return "".join(TRANSLIT.get(c, c) for c in text)


def lev(a: str, b: str) -> int:
    """Расстояние Левенштейна (сколько правок нужно, чтобы из a получить b)."""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _allowed_typos(n: int) -> int:
    if n <= 3:
        return 0
    if n <= 7:
        return 1
    if n <= 12:
        return 2
    return 3


def _script(text: str) -> str:
    """'cyr' / 'lat' / 'mix' — какими буквами написан текст."""
    cyr = any("а" <= c <= "я" or c == "ё" for c in text)
    lat = any("a" <= c <= "z" for c in text)
    return "mix" if cyr and lat else ("cyr" if cyr else "lat")


def _fuzzy_equal(guess: str, title: str, allow_translit: bool = True) -> bool:
    g, t = guess.replace(" ", ""), title.replace(" ", "")
    if not t or not g:
        return False
    allowed = _allowed_typos(len(t))
    if lev(g, t) <= allowed:
        return True
    # «хотел калифорния» ~ «hotel california», «шейп оф ю» ~ «shape of you»:
    # если guess и title написаны разными алфавитами, сравниваем ещё и в транслите
    if allow_translit and len(t) >= 5 and {_script(g), _script(t)} == {"cyr", "lat"}:
        extra = 0 if len(t) < 8 else (1 if len(t) < 10 else 2)
        d = lev(translit(g), translit(t))
        return d <= allowed + extra and d <= 0.4 * len(t)
    return False


def title_matches(guess: str, title: str) -> bool:
    """Похоже ли `guess` на название песни `title` (пара опечаток — не беда)."""
    g_norm = normalize(guess)
    if not g_norm:
        return False
    variants = {title, re.sub(r"[\(\[].*?[\)\]]", "", title)}  # и без скобок: «(feat. ...)»
    for var in variants:
        t_norm = normalize(var)
        if not t_norm:
            continue
        if _fuzzy_equal(g_norm, t_norm):
            return True
        # название внутри фразы: «это песня bohemian rapsody» (здесь без транслита)
        words = g_norm.split()
        n = len(t_norm.split())
        for size in {n - 1, n, n + 1}:
            if 1 <= size <= len(words):
                for i in range(len(words) - size + 1):
                    if _fuzzy_equal(" ".join(words[i:i + size]), t_norm, allow_translit=False):
                        return True
    return False


# ---- Виселица / Анаграмма / Быстрый стрелок
HANG_WORDS = [
    ("компьютер", "техника"), ("телефон", "техника"), ("клавиатура", "техника"),
    ("наушники", "техника"), ("микрофон", "техника"), ("гитара", "музыка"),
    ("барабан", "музыка"), ("пианино", "музыка"), ("скрипка", "музыка"),
    ("жираф", "животное"), ("пингвин", "животное"), ("крокодил", "животное"),
    ("медведь", "животное"), ("попугай", "животное"), ("черепаха", "животное"),
    ("арбуз", "еда"), ("бутерброд", "еда"), ("мороженое", "еда"),
    ("шоколад", "еда"), ("пельмени", "еда"), ("футбол", "спорт"),
    ("баскетбол", "спорт"), ("велосипед", "спорт"), ("самокат", "транспорт"),
    ("вертолет", "транспорт"), ("самолет", "транспорт"),
    ("космонавт", "профессия"), ("программист", "профессия"), ("повар", "профессия"),
    ("библиотека", "место"), ("университет", "место"), ("аквапарк", "место"),
    ("динозавр", "существо"), ("робот", "существо"), ("дракон", "существо"),
]
HANG_MAX_LIVES = 6


def hang_status(word: str, guessed: set, wrong: set, lives: int) -> str:
    mask = " ".join(c.upper() if c in guessed else "_" for c in word)
    hearts = "❤️" * lives + "🖤" * (HANG_MAX_LIVES - lives)
    wrong_txt = ", ".join(sorted(c.upper() for c in wrong)) or "—"
    return f"<code>{mask}</code>\n{hearts}\nНе подошли: {wrong_txt}"


async def start_hang(update, context, chat, user) -> bool:
    if await busy_check(update, chat):
        return False
    word, category = random.choice(HANG_WORDS)
    sec = GAME_SECONDS["hang"]
    await launch_game(
        update, context, chat, user, "hang",
        f"🔤 <b>ВИСЕЛИЦА!</b> Категория: {category}.\n"
        f"Пишите по одной букве или слово целиком. Ошибиться можно {HANG_MAX_LIVES} раз.\n\n"
        f"{hang_status(word, set(), set(), HANG_MAX_LIVES)}\n\n⏱ {sec} секунд.",
        sec,
        f"⌛ Время вышло. Слово было «{word}».",
        word=word, guessed=set(), wrong=set(), lives=HANG_MAX_LIVES,
    )
    return True


def scramble(word: str) -> str:
    letters = list(word)
    for _ in range(30):
        random.shuffle(letters)
        if "".join(letters) != word:
            break
    return " ".join(c.upper() for c in letters)


async def start_anagram(update, context, chat, user) -> bool:
    if await busy_check(update, chat):
        return False
    word, category = random.choice(HANG_WORDS)
    sec = GAME_SECONDS["anagram"]
    await launch_game(
        update, context, chat, user, "anagram",
        f"🔀 <b>АНАГРАММА!</b> Составьте слово из букв (категория: {category}):\n\n"
        f"<code>{scramble(word)}</code>\n\n⏱ {sec} секунд.",
        sec,
        f"⌛ Время вышло. Слово было «{word}».",
        check=lambda t: clean_answer(t) == word, reward=REWARD_ANAGRAM,
    )
    return True


async def react_end(bot, game):
    _drop_game(game["chat_id"], game)
    await bot.send_message(game["chat_id"], "⌛ Никто не успел нажать на курок 🤷")


async def react_go(bot, game):
    game["state"] = "go"
    await bot.send_message(game["chat_id"], "🔫 <b>ПЫЩ!</b> Пишите «пыщ» СЕЙЧАС!", parse_mode=ParseMode.HTML)
    game["go_at"] = time.monotonic()
    schedule_timeout(bot, game["chat_id"], game, 15, action=react_end)


async def start_react(update, context, chat, user) -> bool:
    if await busy_check(update, chat):
        return False
    game = {
        "kind": "react", "starter": user.id, "task": None, "timeout_text": "",
        "state": "wait", "out": set(), "go_at": None, "chat_id": chat.id,
    }
    GAMES[chat.id] = game
    schedule_timeout(context.bot, chat.id, game, random.uniform(3, 8), action=react_go)
    await say(
        update,
        "🤠 <b>БЫСТРЫЙ СТРЕЛОК!</b>\n"
        "Когда я напишу «ПЫЩ!», первым напишите слово <b>пыщ</b>.\n"
        "Поторопитесь раньше времени — выбываете!",
    )
    return True


# ---- Муз-баттл
def battle_player(user) -> tuple:
    """(id, упоминание, имя)"""
    return (user.id, mention_user(user), display_name(user.id, user.username, user.first_name))


async def start_mbattle(update, context, chat, user, arg) -> bool:
    if await busy_check(update, chat):
        return False
    if arg.startswith("@"):
        row = find_member(chat.id, arg[1:])
        if row is None:
            await say(update, "Не знаю такого участника 😕 Пусть он напишет хоть одно сообщение в чате.")
            return False
        if row[0] == user.id:
            await say(update, "С собой играть нельзя 🙂")
            return False
        target = (row[0], mention_row(row), display_name(row[0], row[1], row[2]))
    else:
        t = await reply_target(update, user, "Муз баттл")
        if t is None:
            return False
        target = battle_player(t)
    me = battle_player(user)
    bid = next_game_id()
    game = {
        "kind": "mbattle", "id": bid, "chat_id": chat.id, "starter": user.id, "task": None,
        "timeout_text": "", "players": [me, target], "rounds": [(0, 1), (1, 0)],
        "round": 0, "scores": [0, 0], "stage": "invite",
        "title": None, "line": None, "attempts": 0, "prompt_id": None,
    }
    GAMES[chat.id] = game
    GAMES_BY_ID[bid] = game
    schedule_timeout(context.bot, chat.id, game, BATTLE_INVITE_SECONDS, action=battle_invite_timeout)
    kb = InlineKeyboardMarkup(
        [[
            InlineKeyboardButton("✅ Принять", callback_data=f"mb:y:{bid}"),
            InlineKeyboardButton("❌ Отказаться", callback_data=f"mb:n:{bid}"),
        ]]
    )
    await update.effective_message.reply_text(
        f"🎵 <b>МУЗ-БАТТЛ!</b>\n{me[1]} вызывает {target[1]} на музыкальный баттл!\n\n"
        "Два раунда. В раунде один загадывает песню: название присылает мне в личку "
        "(это секрет), а я показываю в чате строчку из неё. Второй угадывает название. "
        "Потом меняетесь. Кто угадал больше — победил.\n\n"
        f"{target[1]}, принимаешь? ⏱ {BATTLE_INVITE_SECONDS} сек.",
        parse_mode=ParseMode.HTML,
        reply_markup=kb,
    )
    return True


async def battle_invite_timeout(bot, game):
    _drop_game(game["chat_id"], game)
    await bot.send_message(
        game["chat_id"], f"⌛ {game['players'][1][1]} не ответил — баттл отменён.", parse_mode=ParseMode.HTML
    )


async def battle_begin_round(bot, game):
    ai, gi = game["rounds"][game["round"]]
    asker, guesser = game["players"][ai], game["players"][gi]
    game["stage"] = "wait_title"
    game["title"] = game["line"] = None
    kb = InlineKeyboardMarkup(
        [[InlineKeyboardButton(
            "🔒 Загадать песню (в личке)",
            url=f"https://t.me/{bot.username}?start=mb_{game['id']}",
        )]]
    )
    await bot.send_message(
        game["chat_id"],
        f"🎵 <b>Раунд {game['round'] + 1} из {len(game['rounds'])}.</b> "
        f"{asker[1]} загадывает песню, {guesser[1]} угадывает.\n\n"
        f"{asker[1]}, нажми кнопку, пришли мне в личку название песни и строчку из неё. "
        f"⏱ {BATTLE_SETUP_SECONDS // 60} мин.",
        parse_mode=ParseMode.HTML,
        reply_markup=kb,
    )
    schedule_timeout(bot, game["chat_id"], game, BATTLE_SETUP_SECONDS, action=battle_setup_timeout)


async def battle_setup_timeout(bot, game):
    asker = game["players"][game["rounds"][game["round"]][0]]
    _drop_game(game["chat_id"], game)
    await bot.send_message(
        game["chat_id"], f"⌛ {asker[1]} не загадал песню — баттл отменён.", parse_mode=ParseMode.HTML
    )


async def battle_dm_start(update, context, bid: int) -> None:
    """Игрок нажал кнопку «Загадать песню» (ссылка /start mb_<id>)."""
    user = update.effective_user
    game = GAMES_BY_ID.get(bid)
    msg = update.effective_message
    if game is None or game["kind"] != "mbattle" or game["stage"] != "wait_title":
        await msg.reply_text("Эта игра уже закончилась или сейчас не твоя очередь загадывать 🙂")
        return
    asker = game["players"][game["rounds"][game["round"]][0]]
    if user.id != asker[0]:
        await msg.reply_text("Сейчас загадывает другой игрок 🙂")
        return
    DM_PENDING[user.id] = ("mb", bid)
    await msg.reply_text(
        "🎵 Напиши <b>название песни</b>, которую загадываешь. Оно останется секретом.",
        parse_mode=ParseMode.HTML,
    )


async def battle_dm_message(update, context, game) -> None:
    user = update.effective_user
    msg = update.effective_message
    text = " ".join((msg.text or "").split())
    if game["stage"] == "wait_title":
        if len(text) < 2:
            await msg.reply_text("Слишком коротко. Напиши название песни.")
            return
        game["title"] = text[:100]
        game["stage"] = "wait_line"
        await msg.reply_text(
            "Принято ✅ Теперь пришли <b>строчку из песни</b> (одну-две строки), "
            "я покажу её в чате.",
            parse_mode=ParseMode.HTML,
        )
        return
    if game["stage"] == "wait_line":
        if len(text) < 3:
            await msg.reply_text("Слишком коротко. Пришли строчку из песни.")
            return
        game["line"] = text[:300]
        game["stage"] = "guess"
        game["attempts"] = BATTLE_ATTEMPTS
        DM_PENDING.pop(user.id, None)
        ai, gi = game["rounds"][game["round"]]
        asker, guesser = game["players"][ai], game["players"][gi]
        await msg.reply_text("Готово! Строчка отправлена в чат, ждём ответ 🎧")
        sent = await context.bot.send_message(
            game["chat_id"],
            f"🎵 <b>Строчка от {asker[1]}:</b>\n«{html.escape(game['line'])}»\n\n"
            f"{guesser[1]}, назови песню <b>ответом на это сообщение</b>! "
            f"Попыток: {BATTLE_ATTEMPTS} · ⏱ {BATTLE_GUESS_SECONDS} сек.",
            parse_mode=ParseMode.HTML,
        )
        game["prompt_id"] = sent.message_id
        schedule_timeout(context.bot, game["chat_id"], game, BATTLE_GUESS_SECONDS, action=battle_guess_timeout)


async def battle_next(bot, game) -> None:
    game["round"] += 1
    if game["round"] < len(game["rounds"]):
        await battle_begin_round(bot, game)
        return
    p1, p2 = game["players"]
    s1, s2 = game["scores"]
    finish_game(game["chat_id"])
    head = f"🏁 <b>Муз-баттл окончен!</b>\n{p1[2]}: {s1} · {p2[2]}: {s2}\n"
    if s1 == s2:
        economy.earn(p1[0], REWARD_BATTLE_TIE)
        economy.earn(p2[0], REWARD_BATTLE_TIE)
        tail = f"🤝 Ничья! Каждому +{REWARD_BATTLE_TIE} MOGG (в пределах дневного лимита)."
    else:
        winner = p1 if s1 > s2 else p2
        economy.earn(winner[0], REWARD_BATTLE_WIN)
        tail = f"🏆 Победил {winner[1]}! +{REWARD_BATTLE_WIN} MOGG (в пределах дневного лимита)."
    await bot.send_message(game["chat_id"], head + tail, parse_mode=ParseMode.HTML)


async def battle_guess_timeout(bot, game) -> None:
    await bot.send_message(
        game["chat_id"],
        f"⌛ Время вышло. Это была «{html.escape(game['title'])}».",
        parse_mode=ParseMode.HTML,
    )
    await battle_next(bot, game)


async def battle_guess(update, context, chat, user, game) -> bool:
    if game["stage"] != "guess":
        return False
    gi = game["rounds"][game["round"]][1]
    guesser = game["players"][gi]
    msg = update.effective_message
    reply = msg.reply_to_message
    if user.id != guesser[0] or reply is None or reply.message_id != game["prompt_id"]:
        return False
    title = game["title"]
    if title_matches(msg.text or "", title):
        game["scores"][gi] += 1
        _cancel_task(game.get("task"))
        await say(update, f"✅ Правильно! Это «{html.escape(title)}» 🎉")
        await battle_next(context.bot, game)
        return True
    game["attempts"] -= 1
    if game["attempts"] > 0:
        await say(update, f"❌ Не то. Осталось попыток: {game['attempts']}")
        return True
    _cancel_task(game.get("task"))
    await say(update, f"❌ Попытки кончились. Это была «{html.escape(title)}».")
    await battle_next(context.bot, game)
    return True


# ---- «Испорченный телефон» (фразы приходят каждому в личку)
PHONE_LABELS = {"write": "Оригинал", "rewrite": "Пересказ", "continue": "Продолжение"}


async def try_dm(bot, user_id: int, text: str) -> bool:
    try:
        await bot.send_message(user_id, text, parse_mode=ParseMode.HTML)
        return True
    except Exception as e:
        log.info("Не удалось написать в личку %s: %r", user_id, e)
        return False


def phone_join_text(game: dict) -> str:
    names = ", ".join(p["mention"] for p in game["players"]) or "пока никого"
    return (
        "📞 <b>ИСПОРЧЕННЫЙ ТЕЛЕФОН</b>\n"
        "Я пришлю каждому в личку фразу от предыдущего игрока: нужно её изменить и отправить мне. "
        "В конце покажу в чате, во что превратилась первая фраза.\n\n"
        f"Нужно от {PHONE_MIN} до {PHONE_MAX} человек. Нажмите «Участвую».\n"
        "⚠️ Сначала откройте личку со мной и нажмите «Старт», иначе я не смогу вам написать.\n\n"
        f"Участники ({len(game['players'])}): {names}\n"
        f"⏱ Набор {PHONE_JOIN_SECONDS} сек. Начать раньше может тот, кто запустил игру."
    )


def phone_join_keyboard(pid: int, bot_username: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✋ Участвую", callback_data=f"ph:j:{pid}"),
                InlineKeyboardButton("▶️ Начать", callback_data=f"ph:s:{pid}"),
            ],
            [InlineKeyboardButton("🤖 Открыть личку с ботом", url=f"https://t.me/{bot_username}")],
        ]
    )


async def start_phone(update, context, chat, user) -> bool:
    if await busy_check(update, chat):
        return False
    pid = next_game_id()
    game = {
        "kind": "phone", "id": pid, "chat_id": chat.id, "starter": user.id, "task": None,
        "timeout_text": "", "stage": "join", "players": [], "order": [], "i": 0,
        "text": None, "chain": [], "cur_kind": "write", "join_msg_id": None,
    }
    GAMES[chat.id] = game
    GAMES_BY_ID[pid] = game
    schedule_timeout(context.bot, chat.id, game, PHONE_JOIN_SECONDS, action=phone_join_timeout)
    sent = await update.effective_message.reply_text(
        phone_join_text(game),
        parse_mode=ParseMode.HTML,
        reply_markup=phone_join_keyboard(pid, context.bot.username),
    )
    game["join_msg_id"] = sent.message_id
    return True


async def phone_join_timeout(bot, game) -> None:
    if len(game["players"]) >= PHONE_MIN:
        await phone_begin(bot, game)
        return
    _drop_game(game["chat_id"], game)
    await bot.send_message(
        game["chat_id"], f"⌛ Не набралось {PHONE_MIN} человек — игра отменена."
    )


async def phone_begin(bot, game) -> None:
    random.shuffle(game["players"])
    game["order"] = list(game["players"])
    game["stage"] = "run"
    game["i"] = 0
    await bot.send_message(
        game["chat_id"],
        "📞 <b>Игра началась!</b> Каждый получит фразу в личку, когда придёт его очередь.",
        parse_mode=ParseMode.HTML,
    )
    await phone_next(bot, game)


async def phone_next(bot, game) -> None:
    while True:
        i = game["i"]
        if i >= len(game["order"]):
            await phone_finish(bot, game)
            return
        p = game["order"][i]
        kind = "write" if i == 0 else ("rewrite" if i % 2 == 1 else "continue")
        if game["text"] is None:
            kind = "write"
        game["cur_kind"] = kind
        prev = html.escape(game["text"] or "")
        if kind == "write":
            body = "Придумай и пришли любое предложение."
        elif kind == "rewrite":
            body = f"Перепиши эту фразу <b>своими словами</b> и пришли мне:\n«{prev}»"
        else:
            body = f"<b>Продолжи</b> историю одним предложением и пришли мне:\n«{prev}»"
        ok = await try_dm(
            bot, p["id"],
            f"📞 <b>Твоя очередь!</b> (ход {i + 1} из {len(game['order'])})\n\n{body}\n\n"
            f"⏱ {PHONE_STEP_SECONDS} сек.",
        )
        if ok:
            DM_PENDING[p["id"]] = ("ph", game["id"])
            await bot.send_message(
                game["chat_id"],
                f"📞 Ход {i + 1} из {len(game['order'])}: {p['mention']} получил(а) фразу в личку.",
                parse_mode=ParseMode.HTML,
            )
            schedule_timeout(bot, game["chat_id"], game, PHONE_STEP_SECONDS, action=phone_step_timeout)
            return
        game["chain"].append((p["id"], p["name"], kind, None))  # не смог получить личку
        game["i"] += 1


async def phone_step_timeout(bot, game) -> None:
    p = game["order"][game["i"]]
    DM_PENDING.pop(p["id"], None)
    await try_dm(bot, p["id"], "⌛ Время вышло, тебя пропустили.")
    game["chain"].append((p["id"], p["name"], game["cur_kind"], None))
    game["i"] += 1
    await phone_next(bot, game)


async def phone_dm_message(update, context, game) -> None:
    user = update.effective_user
    msg = update.effective_message
    p = game["order"][game["i"]] if game["stage"] == "run" and game["i"] < len(game["order"]) else None
    if p is None or p["id"] != user.id:
        DM_PENDING.pop(user.id, None)
        await msg.reply_text("Сейчас не твоя очередь 🙂")
        return
    text = " ".join((msg.text or "").split())[:300]
    if len(text) < 2:
        await msg.reply_text("Слишком коротко, попробуй ещё раз.")
        return
    DM_PENDING.pop(user.id, None)
    game["chain"].append((p["id"], p["name"], game["cur_kind"], text))
    game["text"] = text
    game["i"] += 1
    await msg.reply_text("Принято! Передаю дальше 📞")
    await phone_next(context.bot, game)


async def phone_finish(bot, game) -> None:
    chain = game["chain"]
    finish_game(game["chat_id"])
    answered = [c for c in chain if c[3]]
    if not answered:
        await bot.send_message(game["chat_id"], "📞 Никто не прислал фразу — игра закончилась без результата.")
        return
    icons = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣"]
    lines = ["📞 <b>Испорченный телефон — итог</b>", ""]
    for i, (_uid, name, kind, text) in enumerate(chain):
        if text:
            lines.append(f"{icons[i]} <b>{PHONE_LABELS[kind]}</b> ({name}): {html.escape(text)}")
        else:
            lines.append(f"{icons[i]} {name}: пропустил(а)")
    for uid in {c[0] for c in answered}:
        economy.earn(uid, REWARD_PHONE)
    lines.append(f"\n🎁 Каждому, кто ответил, +{REWARD_PHONE} MOGG (в пределах дневного лимита).")
    await bot.send_message(game["chat_id"], "\n".join(lines), parse_mode=ParseMode.HTML)


# ---- кнопки в группе: муз-баттл и набор в телефон
async def on_game_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    user = q.from_user
    parts = (q.data or "").split(":")
    answered = [False]

    async def ack(text=None, alert=False):
        if not answered[0]:
            answered[0] = True
            await q.answer(text, show_alert=alert) if text else await q.answer()

    async def edit(text, markup=None):
        try:
            await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.HTML)
        except Exception as e:
            log.debug("edit_message_text: %r", e)

    try:
        if len(parts) != 3 or not parts[2].isdigit():
            await ack()
            return
        action, op, gid = parts[0], parts[1], int(parts[2])
        game = GAMES_BY_ID.get(gid)

        if action == "mb":
            if game is None or game["kind"] != "mbattle" or game["stage"] != "invite":
                await ack("Это приглашение уже неактуально.", True)
                return
            target = game["players"][1]
            if user.id != target[0]:
                await ack("Это приглашение не для тебя 🙂", True)
                return
            await ack()
            if op == "n":
                finish_game(game["chat_id"])
                await edit(f"❌ {target[1]} отказался от баттла.")
            elif op == "y":
                await edit(f"✅ {target[1]} принял вызов!")
                await battle_begin_round(context.bot, game)
            return

        if action == "ph":
            if game is None or game["kind"] != "phone" or game["stage"] != "join":
                await ack("Набор уже закончен.", True)
                return
            kb = phone_join_keyboard(gid, context.bot.username)
            if op == "j":
                if any(p["id"] == user.id for p in game["players"]):
                    await ack("Ты уже в игре ✅", True)
                    return
                if len(game["players"]) >= PHONE_MAX:
                    await ack("Мест больше нет.", True)
                    return
                ok = await try_dm(
                    context.bot, user.id,
                    "✅ Ты в игре «Испорченный телефон»! Жди своей очереди — я напишу сюда.",
                )
                if not ok:
                    await ack(
                        f"Сначала открой личку со мной и нажми «Старт»: t.me/{context.bot.username}",
                        True,
                    )
                    return
                game["players"].append(
                    {"id": user.id, "mention": mention_user(user),
                     "name": display_name(user.id, user.username, user.first_name)}
                )
                await ack("Ты в игре! ✅")
                await edit(phone_join_text(game), kb)
            elif op == "s":
                if user.id != game["starter"]:
                    await ack("Начать может только тот, кто запустил игру.", True)
                    return
                if len(game["players"]) < PHONE_MIN:
                    await ack(f"Нужно минимум {PHONE_MIN} человека.", True)
                    return
                await ack()
                await edit("📞 Набор закончен, начинаем!")
                await phone_begin(context.bot, game)
            return
        await ack()
    finally:
        if not answered[0]:
            try:
                await q.answer()
            except Exception:
                pass


async def on_private_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Текст в личке: ответы в играх (название песни, фраза в телефоне)."""
    user = update.effective_user
    msg = update.effective_message
    if user is None or msg is None or not msg.text:
        return
    pending = DM_PENDING.get(user.id)
    game = GAMES_BY_ID.get(pending[1]) if pending else None
    if pending is None or game is None:
        DM_PENDING.pop(user.id, None)
        for g in list(GAMES_BY_ID.values()):
            if g.get("kind") == "phone" and any(p["id"] == user.id for p in g["players"]):
                if g["stage"] == "join":
                    await msg.reply_text("Ты записан в игру 📞 Жди начала: я напишу, когда придёт твоя очередь.")
                    return
                if g["stage"] == "run":
                    await msg.reply_text("Сейчас не твоя очередь 🙂 Я напишу, когда она придёт.")
                    return
        await msg.reply_text("Привет! Напиши /start, чтобы открыть меню 🙂")
        return
    if pending[0] == "mb" and game["kind"] == "mbattle":
        await battle_dm_message(update, context, game)
    elif pending[0] == "ph" and game["kind"] == "phone":
        await phone_dm_message(update, context, game)


# ---- ответы участников во время игры
async def handle_game_message(update, context, chat, user) -> bool:
    """True — сообщение «съедено» игрой (дальше команды не ищем)."""
    game = GAMES.get(chat.id)
    msg = update.effective_message
    if game is None or not msg.text:
        return False
    text = msg.text
    kind = game["kind"]
    if kind in ("fast", "quiz", "captcha", "emoji", "anagram"):
        if game["check"](text):
            elapsed = time.monotonic() - game.get("sent_at", time.monotonic())
            finish_game(chat.id)
            reward = captcha_amount(user.id, elapsed) if kind == "captcha" else game["reward"]
            tail = f"\n⏱ Код введён за {elapsed:.2f} с (чем быстрее, тем больше MOGG)" if kind == "captcha" else ""
            await award_win(update, user, reward, tail=tail)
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
    if kind == "hang":
        t = clean_answer(text)
        word = game["word"]
        if t == word:
            finish_game(chat.id)
            await award_win(update, user, REWARD_HANG, "отгадал слово!", f"\nСлово: «{word}»")
            return True
        if not re.fullmatch(r"[а-я]", t):
            return False
        if t in game["guessed"] or t in game["wrong"]:
            await say(update, "Эта буква уже была 🙂")
            return True
        if t in word:
            game["guessed"].add(t)
            if all(c in game["guessed"] for c in word):
                finish_game(chat.id)
                await award_win(update, user, REWARD_HANG, "отгадал слово!", f"\nСлово: «{word}»")
            else:
                await say(update, f"✅ Есть буква «{t.upper()}»!\n"
                          + hang_status(word, game["guessed"], game["wrong"], game["lives"]))
        else:
            game["wrong"].add(t)
            game["lives"] -= 1
            if game["lives"] <= 0:
                finish_game(chat.id)
                await say(update, f"💀 Жизни кончились. Слово было «{word}».")
            else:
                await say(update, f"❌ Буквы «{t.upper()}» нет.\n"
                          + hang_status(word, game["guessed"], game["wrong"], game["lives"]))
        return True
    if kind == "react":
        if clean_answer(text) != "пыщ":
            return False
        if game["state"] == "wait":
            if user.id not in game["out"]:
                game["out"].add(user.id)
                await say(update, f"💥 {mention_user(user)} поспешил и выбывает!")
            return True
        if user.id in game["out"]:
            return True
        elapsed = time.monotonic() - (game["go_at"] or time.monotonic())
        finish_game(chat.id)
        await award_win(update, user, REWARD_REACT, "оказался самым быстрым!", f"\n⚡ ≈{elapsed:.1f} с")
        return True
    if kind == "mbattle":
        return await battle_guess(update, context, chat, user, game)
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
        return await cmd_mogg(update, context, chat, user)
    if cmd == "nickjoke":
        await say(update, NICK_JOKE_TEXT)
        return True
    if cmd.startswith("act:"):
        phrase = cmd[4:]
        emoji, template = ACTIONS[phrase]
        key = LOCKED.get(phrase)
        if key and not unlock_has(user.id, key):
            price = PAID_COMMANDS[key][1]
            await say(
                update,
                f"🔒 Команда «{html.escape(phrase.capitalize())}» платная: {price} MOGG (покупается один раз, "
                "работает во всех группах).\nКупить: напиши мне в личку /start → «Магазин команд».",
            )
            return False
        return await reply_action(update, user, phrase.capitalize(), emoji, template)
    if cmd in ("whom", "who"):
        chad_id = chad_today_id(chat.id, context.bot.id)  # чад дня «не выпадает»
        exclude = [user.id, context.bot.id] + ([chad_id] if chad_id is not None else [])
        pool = candidates(chat.id, exclude)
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
    if cmd == "mbattle":
        return await start_mbattle(update, context, chat, user, arg)
    if cmd == "hang":
        return await start_hang(update, context, chat, user)
    if cmd == "anagram":
        return await start_anagram(update, context, chat, user)
    if cmd == "react":
        return await start_react(update, context, chat, user)
    if cmd == "stopgame":
        return await cmd_stopgame(update, chat, user)
    if cmd == "balance":
        return await cmd_balance(update, chat, user)
    if cmd == "help":
        await say(update, HELP_TEXT)
        return True
    if cmd == "app":
        link = f"https://t.me/{context.bot.username}?start=app"
        await say(
            update,
            "📱 <b>Мини-приложение MOGG BOT</b>: профиль, рамки, кейсы и адвент-календарь.\n"
            "Открывается у меня в личке: нажми кнопку, затем «Открыть приложение».",
            InlineKeyboardMarkup([[InlineKeyboardButton("Открыть в личке", url=link)]]),
        )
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
    mb = MB_RE_1.match(raw) or MB_RE_2.match(raw)
    if mb:
        return "mbattle", "@" + mb.group(1)
    norm = normalize(raw)
    if bot_username and norm == f"изменить ник {bot_username.lower()}":
        return "nickjoke", ""
    cmd = COMMANDS.get(norm)
    if cmd:
        return cmd, ""
    for prefix, c in PREFIX_COMMANDS:
        if norm.startswith(prefix):
            return c, norm[len(prefix):]
    return None, ""


async def count_task_command(update: Update, user) -> None:
    """Задания в приложении (например «50 команд»): считаем команды, награду человек забирает во вкладке заданий."""
    if not MINIAPP_OK or user is None:
        return
    try:
        await asyncio.to_thread(miniapp.track_command, user.id)
    except Exception as e:
        log.warning("Счётчик заданий: %r", e)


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
    ensure_vip(chat.id, user)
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
    if iris_cmds.G is None:
        iris_cmds.G = globals()
    iris_cmds.count_message(chat.id, user.id)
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
        try:
            if await iris_cmds.handle(update, context, chat, user, msg.text):
                await count_task_command(update, user)
        except Exception as e:
            log.warning("iris_cmds: %r", e)
        return

    log.info("Команда '%s' от пользователя %s", cmd, user.id)

    # Луксмаксить и Ежедневная аура — свои кулдауны, они хранятся в базе
    if cmd == "lux":
        await handle_lux(update, chat, user)
        await count_task_command(update, user)
        return
    if cmd == "daily":
        await handle_daily(update, chat, user)
        await count_task_command(update, user)
        return
    if cmd in ("smoke", "wine"):
        await handle_vice(update, chat, user, cmd)
        await count_task_command(update, user)
        return

    # 4) Кулдаун (20 сек. на каждую команду для каждого пользователя). У /капча кулдауна нет.
    if cmd != "captcha":
        left = cooldown_left(cmd, user.id)
        if left > 0:
            await say(update, f"⏳ Подожди ещё {left} сек. перед повтором этой команды.")
            return

    if await run_command(cmd, update, context, chat, user, arg):
        if cmd != "captcha":
            start_cooldown(cmd, user.id)
        await count_task_command(update, user)


# ------------------------------------------------- личка: меню и магазин --
def webapp_url() -> str:
    url = os.environ.get("WEBAPP_URL", "").strip().rstrip("/")
    if not url.startswith("https://"):
        return ""
    return url if url.endswith("/hub") else url + "/hub"   # главная страница приложения: игры, магазин, питомцы, рефералы


def menu_keyboard() -> InlineKeyboardMarkup:
    top = []
    if MINIAPP_OK and webapp_url():
        top = [[InlineKeyboardButton("📱 Открыть приложение", web_app=WebAppInfo(url=webapp_url()))]]
    return InlineKeyboardMarkup(
        top
        + [
            [InlineKeyboardButton("🛒 Магазин титулов", callback_data="shop")],
            [InlineKeyboardButton("🧩 Магазин команд", callback_data="cs")],
            [
                InlineKeyboardButton("💰 Баланс", callback_data="bal"),
                InlineKeyboardButton("🏷 Мои титулы", callback_data="my"),
            ],
            [InlineKeyboardButton("📖 Команды", callback_data="help")],
        ]
        + ([[InlineKeyboardButton("➕ Добавить в группу", url=f"https://t.me/{BOT_USERNAME}?startgroup=true")]] if BOT_USERNAME else [])
    )


def back_keyboard(target: str = "menu", label: str = "⬅️ Назад") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton(label, callback_data=target)]])


def menu_text(user_id: int) -> str:
    return (
        "🤫 <b>MOGG BOT</b>\n\n"
        f"💰 У тебя {coins_get(user_id)} MOGG\n\n"
        "MOGG-коины выигрываются в играх в группе (/fast, /капча, /число, /эмодзи, "
        "«Кто быстрее», «Испорченный телефон», муз-баттл и другие). Здесь их можно потратить:\n"
        "• на титулы: виден рядом с твоим именем в группе, которую ты выберешь;\n"
        "• на платные РП-команды: покупаются один раз и работают во всех группах.\n\n"
        "➕ Добавь меня в свои группы кнопкой ниже: за каждую группу от 10 человек есть награды (приложение → Рефералы), за 50 групп главный приз — 100 000 MOGG. У каждой группы свой топ и свой лукс с нуля."
    )


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    user = update.effective_user
    if chat.type == "private":
        args = getattr(context, "args", None) or []
        if args and args[0].startswith("mb_") and args[0][3:].isdigit():
            await battle_dm_start(update, context, int(args[0][3:]))
            return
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
    if data.split(":")[0] in ("mb", "ph"):
        await on_game_callback(update, context)
        return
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

    elif action == "cs":
        buttons = []
        for key, (name, price, _phrases) in PAID_COMMANDS.items():
            owned = unlock_has(user.id, key)
            label = f"✅ {name}" if owned else f"{name} — {price} MOGG"
            buttons.append([InlineKeyboardButton(label, callback_data=f"cc:{key}")])
        buttons.append([InlineKeyboardButton("⬅️ Назад", callback_data="menu")])
        await show(
            "🧩 <b>Магазин команд</b>\n"
            f"💰 Твой баланс: {coins_get(user.id)} MOGG\n\n"
            "Платные РП-команды покупаются один раз и работают во всех группах, "
            "где есть MOGG BOT.",
            InlineKeyboardMarkup(buttons),
        )

    elif action == "cc" and len(parts) == 2 and parts[1] in PAID_COMMANDS:
        key = parts[1]
        name, price, phrases = PAID_COMMANDS[key]
        how = ", ".join(f"«{html.escape(p.capitalize())}»" for p in phrases)
        if unlock_has(user.id, key):
            await show(
                f"✅ <b>{html.escape(name)}</b> уже куплено!\nПиши ответом на сообщение: {how}.",
                back_keyboard("cs"),
            )
        else:
            await show(
                f"Купить <b>{html.escape(name)}</b> за {price} MOGG?\n"
                f"Команды: {how} (ответом на сообщение).\n\n"
                f"💰 Твой баланс: {coins_get(user.id)} MOGG",
                InlineKeyboardMarkup(
                    [
                        [InlineKeyboardButton("✅ Купить", callback_data=f"cb:{key}")],
                        [InlineKeyboardButton("❌ Отмена", callback_data="cs")],
                    ]
                ),
            )

    elif action == "cb" and len(parts) == 2 and parts[1] in PAID_COMMANDS:
        key = parts[1]
        name, price, phrases = PAID_COMMANDS[key]
        how = ", ".join(f"«{html.escape(p.capitalize())}»" for p in phrases)
        if unlock_has(user.id, key):
            await show(f"✅ <b>{html.escape(name)}</b> уже у тебя.", back_keyboard("cs"))
        elif not coins_spend(user.id, price):
            await show(
                f"Не хватает MOGG 😕 Нужно {price}, у тебя {coins_get(user.id)}.\n"
                "Выигрывай в играх в группе.",
                back_keyboard("cs"),
            )
        else:
            unlock_add(user.id, key)
            log.info("Куплена команда %s: user=%s", key, user.id)
            await show(
                f"✅ Готово! Открыто: <b>{html.escape(name)}</b>.\n"
                f"Пиши в группе ответом на сообщение: {how}.\n"
                f"💰 Остаток: {coins_get(user.id)} MOGG",
                back_keyboard("cs", "⬅️ В магазин команд"),
            )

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
_BOT = None   # ставятся при запуске, нужны для личных сообщений из потоков мини-приложения
_LOOP = None


def notify_user(user_id: int, text: str) -> None:
    """Личное сообщение игроку из любого потока (мини-приложение, лотерея)."""
    if _BOT is None or _LOOP is None:
        return
    try:
        asyncio.run_coroutine_threadsafe(_BOT.send_message(user_id, text, parse_mode="HTML"), _LOOP)
    except Exception as e:
        log.warning("notify_user: %s", e)


def find_user_by_username(username: str):
    row = db_run("SELECT user_id FROM members WHERE lower(username) = lower(?) LIMIT 1", (username.lstrip("@"),), "one")
    return int(row[0]) if row else None


def captcha_amount(uid: int, elapsed: float) -> int:
    """Награда за капчу с учётом буста и питомца (формула и задания в miniapp.py)."""
    if not MINIAPP_OK:
        return captcha_reward(elapsed)
    try:
        base = miniapp.captcha_reward(elapsed)
        mult = miniapp.boost_mult(uid, "captcha") * (1 + miniapp.pet_bonus_pct(uid) / 100.0)
        miniapp.task_track(uid, "captcha")
        return max(1, int(base * mult))
    except Exception as e:
        log.warning("captcha_amount: %s", e)
        return captcha_reward(elapsed)


def aura_boost_mult(uid: int) -> float:
    """Буст ауры и бонус питомца. Считается ДО блокировки базы."""
    if not MINIAPP_OK:
        return 1.0
    try:
        return miniapp.boost_mult(uid, "aura") * (1 + miniapp.pet_bonus_pct(uid) / 100.0)
    except Exception:
        return 1.0


def setup_miniapp() -> bool:
    """Подключаем мини-приложение к базе и командам бота."""
    global MINIAPP_OK
    if miniapp is None:
        return False
    try:
        miniapp.bind(
            db_run=db_run, db_lock=_db_lock, db_exec=_exec,
            coins_get=coins_get, coins_add=coins_add, coins_spend=coins_spend,
            user_groups=user_groups, lux_get=lux_get, lux_add=lux_add, LEVELS=LEVELS, level_of=level_of,
            secret_idx=SECRET_IDX, per_level=LUX_POINTS_PER_LEVEL, tz=TZ_OFFSET_HOURS,
            token=lambda: os.environ.get("BOT_TOKEN", "").strip(),
            premium_mult=premium.mult, premium_info=premium.info,
            aura_add=lambda chat_id, user_id, amount: lux_add(chat_id, user_id, amount),
            notify=notify_user, find_user=find_user_by_username,
            bot_username=lambda: BOT_USERNAME,
        )
        miniapp.init_schema()
        MINIAPP_OK = True
    except Exception as e:
        log.error("Мини-приложение не включилось: %r", e)
        MINIAPP_OK = False
    return MINIAPP_OK


async def heartbeat():
    while True:
        await asyncio.sleep(600)
        log.info("Бот жив, polling работает.")


async def post_init(app: Application):
    global BOT_USERNAME, _BOT, _LOOP
    me = await app.bot.get_me()
    BOT_USERNAME = me.username or ""
    _BOT, _LOOP = app.bot, asyncio.get_running_loop()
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

    if MINIAPP_OK:
        port = int(os.environ.get("PORT", "8080") or 8080)
        try:
            miniapp.start_server(port)
        except Exception as e:
            log.warning("Сервер мини-приложения не запустился на порту %s: %r", port, e)
        if webapp_url():
            log.info("Мини-приложение: адрес %s", webapp_url())
            try:  # постоянная кнопка «Приложение» рядом с полем ввода в личке с ботом
                await app.bot.set_chat_menu_button(
                    menu_button=MenuButtonWebApp(text="Приложение", web_app=WebAppInfo(url=webapp_url()))
                )
            except Exception as e:
                log.warning("Не удалось поставить кнопку меню: %r", e)
        else:
            log.warning("WEBAPP_URL не задан — кнопка «Открыть приложение» не показывается. "
                        "Добавьте переменную WEBAPP_URL (https-адрес вашего сервиса).")
        if not miniapp.have_frames():
            log.warning("Папка с рамками (frames/) не найдена — GIF-карточки отключены, шлю обычные картинки.")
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
    setup_miniapp()
    premium.init(globals())
    fun.init(globals())
    groups.init(globals())
    economy.init(globals())

    app = Application.builder().token(token).post_init(post_init).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("menu", cmd_start))
    app.add_handler(CommandHandler("ping", cmd_ping))
    app.add_handler(CommandHandler("stats", cmd_stats))
    app.add_handler(CallbackQueryHandler(on_callback))
    premium.register(app)
    if MINIAPP_OK:  # /promo, /tasks, запись ников для выдачи из «Управления», команды в личке для заданий
        try:
            import extras
            extras.register(app)
        except Exception as e:
            log.warning("extras.py не подключился: %r", e)
    app.add_handler(
        MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND, on_private_message)
    )
    # Все сообщения в группах (включая команды со слэшем: /fast, /капча ...)
    app.add_handler(MessageHandler(filters.ChatType.GROUPS, on_group_message), group=1)
    groups.register(app)  # приветствие и награда, когда бота добавляют в новую группу
    economy.register(app)  # /resetcoins: обнуление MOGG (только владелец, с подтверждением)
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
