"""
MOGG BOT — Telegram-бот для групп.

Команды (писать обычным сообщением в группе):
  Моггнуть / Кого я моггаю / Кто меня моггает
  Луксмаксить            — набрать ауру и прокачать уровень (раз в 2 часа)
  Мой лукс               — свой уровень и место в топе
  Топ луксмаксеры        — рейтинг группы
  Дуэль                  — ответом на сообщение, лукс-битва
  Чад дня                — кто сегодня чад
  Шанс <текст>           — вероятность чего-либо
  @username Оценка       — случайная оценка от 0 до 10 (или ответом: Оценка)
  Обнять / Похвалить / Пожать руку — ответом на сообщение
  Команды                — список всех команд

Служебные: /start, /ping, /stats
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

from telegram import Update, User
from telegram.constants import ParseMode
from telegram.error import Conflict, InvalidToken, NetworkError
from telegram.ext import (
    Application,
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
LUX_COOLDOWN_SECONDS = 2 * 60 * 60   # раз в 2 часа
LUX_POINTS_PER_LEVEL = 1000          # ауры на каждый уровень
LUX_MIN, LUX_MAX = 1, 100            # сколько ауры даёт одна попытка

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
        SELECT l.user_id, l.points, m.username, m.first_name
        FROM luxmax l
        LEFT JOIN members m ON m.chat_id = l.chat_id AND m.user_id = l.user_id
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
    "топ луксмаксеры": "top",
    "топ луксмаксеров": "top",
    "мой лукс": "mine",
    "дуэль": "duel",
    "чад дня": "chad",
    "команды": "help",
    "оценка": "rate",
}

# Действия «ответом на сообщение»: фраза -> (смайл, глагол)
ACTIONS = {
    "обнять": ("🤗", "обнял"),
    "похвалить": ("👏", "похвалил"),
    "пожать руку": ("🤝", "пожал руку"),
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

HELP_TEXT = (
    "🤫 <b>MOGG BOT — команды</b>\n\n"
    "<b>Моггание</b>\n"
    "• Моггнуть — ответом на сообщение\n"
    "• Кого я моггаю\n"
    "• Кто меня моггает\n\n"
    "<b>Лукс</b>\n"
    "• Луксмаксить — набрать ауру (раз в 2 часа)\n"
    "• Мой лукс — твой уровень и место в топе\n"
    "• Топ луксмаксеры — рейтинг группы\n"
    "• Дуэль — ответом на сообщение, лукс-битва\n\n"
    "<b>Прочее</b>\n"
    "• Чад дня — кто сегодня чад\n"
    "• @username Оценка — оценка от 0 до 10 (или ответом: Оценка)\n"
    "• Шанс что завтра будет дождь — вероятность чего угодно\n"
    "• Обнять / Похвалить / Пожать руку — ответом на сообщение\n"
    "• Команды — этот список"
)

_last_use: dict[tuple[str, int], float] = {}


def cooldown_left(cmd: str, user_id: int) -> int:
    last = _last_use.get((cmd, user_id))
    if last is None:
        return 0
    left = COOLDOWN_SECONDS - (time.monotonic() - last)
    return int(left) + 1 if left > 0 else 0


def start_cooldown(cmd: str, user_id: int) -> None:
    _last_use[(cmd, user_id)] = time.monotonic()


async def say(update: Update, text: str) -> None:
    await update.effective_message.reply_text(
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
            f"⏳ Луксмаксить можно раз в 2 часа. Подожди ещё {format_wait(result[1])}.",
        )
        return

    _, gained, before, after = result
    level = level_of(after)
    text = f"И так луксмаксер, ты получил +{gained} ауры! {progress_text(after)}"
    if level > level_of(before):
        text += f"\n🎉 Новый уровень: {html.escape(LEVELS[level])}!"

    log.info("Луксмаксить: %s +%s, всего %s, уровень %s", user.id, gained, after, LEVELS[level])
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


async def reply_action(update: Update, user, title: str, emoji: str, verb: str) -> bool:
    target = await reply_target(update, user, title)
    if target is None:
        return False
    await say(update, f"{emoji} | {mention_user(user)} {verb} {mention_user(target)}")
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
    text = (
        f"📊 {display_name(user.id, user.username, user.first_name)}, твоя стата:\n"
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
    for i, (uid, points, username, first_name) in enumerate(rows):
        mark = medals[i] if i < 3 else f"{i + 1}."
        lines.append(
            f"{mark} {display_name(uid, username, first_name)} — "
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


async def cmd_rate(update: Update, context) -> bool:
    msg = update.effective_message
    text = msg.text or ""
    m = RATE_RE_1.match(text) or RATE_RE_2.match(text)
    if m:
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


async def run_command(cmd: str, update: Update, context, chat, user) -> bool:
    """Выполняет команду. True — команда сработала (запускаем кулдаун)."""
    if cmd == "mogg":
        return await reply_action(update, user, "Моггнуть", "🤫", "моггнул")
    if cmd.startswith("act:"):
        phrase = cmd[4:]
        emoji, verb = ACTIONS[phrase]
        return await reply_action(update, user, phrase.capitalize(), emoji, verb)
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
    if cmd == "help":
        await say(update, HELP_TEXT)
        return True
    return False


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
    remember(chat.id, user)
    if msg.new_chat_members:
        for u in msg.new_chat_members:
            remember(chat.id, u)
    if msg.left_chat_member:
        forget(chat.id, msg.left_chat_member.id)
    if msg.reply_to_message and msg.reply_to_message.from_user:
        remember(chat.id, msg.reply_to_message.from_user)

    # 2) Ищем команду
    if not msg.text or user is None or user.is_bot:
        return
    norm = normalize(msg.text)
    cmd = COMMANDS.get(norm)
    if cmd is None and norm.startswith("шанс "):
        cmd = "chance"
    if cmd is None and (RATE_RE_1.match(msg.text) or RATE_RE_2.match(msg.text)):
        cmd = "rate"
    if cmd is None:
        return

    log.info("Команда '%s' от пользователя %s", cmd, user.id)

    # Луксмаксить — свой кулдаун (2 часа), хранится в базе
    if cmd == "lux":
        await handle_lux(update, chat, user)
        return

    # 3) Кулдаун (20 сек. на каждую команду для каждого пользователя)
    left = cooldown_left(cmd, user.id)
    if left > 0:
        await say(update, f"⏳ Подожди ещё {left} сек. перед повтором этой команды.")
        return

    if await run_command(cmd, update, context, chat, user):
        start_cooldown(cmd, user.id)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "Привет! Я MOGG BOT 🤫\nДобавь меня в группу и пиши там «Команды».\n\n" + HELP_TEXT,
        parse_mode=ParseMode.HTML,
    )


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
    app.add_handler(CommandHandler("ping", cmd_ping))
    app.add_handler(CommandHandler("stats", cmd_stats))
    app.add_handler(
        MessageHandler(
            filters.ChatType.GROUPS & ~filters.COMMAND,
            on_group_message,
        )
    )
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
