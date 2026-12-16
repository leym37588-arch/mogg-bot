"""MOGG BOT — команды в стиле Iris (всё бесплатно).

Подключается из main.py: main сам передаёт сюда свои функции (G = globals()).
Модерация работает для Telegram-администраторов чата; боту нужны права админа.
"""

import asyncio
import html
import random
import re
import time
from collections import namedtuple
from datetime import datetime, timedelta, timezone

from telegram import ChatPermissions

import fun
import groups

G = None  # словарь main.py, ставится из main
U = namedtuple("U", "id username first_name")
_ready = False
_last_rep = {}      # (chat, user) -> когда в последний раз ставил плюс/минус
_proposals = {}     # (chat, кому) -> (кто, когда)
FARM_COOLDOWN = 4 * 3600
WARN_LIMIT = 3


def g(name):
    return G[name]


def ensure():
    global _ready
    if _ready:
        return
    run = g("db_run")
    run("""CREATE TABLE IF NOT EXISTS rep (chat_id BIGINT NOT NULL, user_id BIGINT NOT NULL, points BIGINT NOT NULL DEFAULT 0,
           PRIMARY KEY (chat_id, user_id))""")
    run("""CREATE TABLE IF NOT EXISTS marriages (chat_id BIGINT NOT NULL, user_id BIGINT NOT NULL, partner_id BIGINT NOT NULL,
           ts BIGINT NOT NULL DEFAULT 0, PRIMARY KEY (chat_id, user_id))""")
    run("""CREATE TABLE IF NOT EXISTS warns (chat_id BIGINT NOT NULL, user_id BIGINT NOT NULL, n BIGINT NOT NULL DEFAULT 0,
           PRIMARY KEY (chat_id, user_id))""")
    run("""CREATE TABLE IF NOT EXISTS msgcount (chat_id BIGINT NOT NULL, user_id BIGINT NOT NULL, day BIGINT NOT NULL,
           n BIGINT NOT NULL DEFAULT 0, PRIMARY KEY (chat_id, user_id, day))""")
    run("""CREATE TABLE IF NOT EXISTS farm (user_id BIGINT PRIMARY KEY, last_ts BIGINT NOT NULL DEFAULT 0)""")
    _ready = True


def count_message(chat_id: int, user_id: int) -> None:
    try:
        ensure()
        day = int(time.time() // 86400)
        g("db_run")("""INSERT INTO msgcount (chat_id, user_id, day, n) VALUES (?, ?, ?, 1)
                       ON CONFLICT(chat_id, user_id, day) DO UPDATE SET n = msgcount.n + 1""", (chat_id, user_id, day))
    except Exception:
        pass


def men(u) -> str:
    return g("mention")(u.id, u.username, u.first_name)


async def say(update, text):
    await g("say")(update, text)


# --------------------------------------------------------------- цели ----
def find_member(chat_id: int, username: str):
    r = g("db_run")("SELECT user_id, username, first_name FROM members WHERE chat_id = ? AND lower(username) = ?",
                    (chat_id, username.lower().lstrip("@")), "one")
    return U(r[0], r[1], r[2]) if r else None


def get_target(update, chat, text: str = ""):
    m = update.effective_message
    if m.reply_to_message and m.reply_to_message.from_user and not m.reply_to_message.from_user.is_bot:
        u = m.reply_to_message.from_user
        return U(u.id, u.username, u.first_name)
    for e in m.entities or []:
        if e.type == "text_mention" and e.user is not None:
            return U(e.user.id, e.user.username, e.user.first_name)
    mm = re.search(r"@(\w{3,})", text or m.text or "")
    return find_member(chat.id, mm.group(1)) if mm else None


async def valid_pool(ctx, chat_id: int, need: int):
    """Случайные участники, которые ТОЧНО ещё в группе. Вышедших бот забывает и пропускает."""
    rows = [r for r in g("candidates")(chat_id, [ctx.bot.id])]
    random.shuffle(rows)
    good, checks = [], 0
    for r in rows:
        if len(good) >= need or checks >= 15:
            break
        checks += 1
        try:
            mb = await ctx.bot.get_chat_member(chat_id, r[0])
            gone = mb.status in ("left", "kicked") or (mb.status == "restricted" and getattr(mb, "is_member", True) is False)
        except Exception as e:
            gone = "user not found" in str(e).lower() or "participant_id_invalid" in str(e).lower()
        if gone:
            g("forget")(chat_id, r[0])
        else:
            good.append(r)
    return good


async def is_admin(ctx, chat_id: int, user_id: int) -> bool:
    try:
        mb = await ctx.bot.get_chat_member(chat_id, user_id)
        return mb.status in ("administrator", "creator")
    except Exception:
        return False


def parse_period(s: str, default: int = 0) -> int:
    """'10 минут' -> 600, 'сутки' -> 86400, 'навсегда'/пусто -> default."""
    s = (s or "").lower()
    if "навсегда" in s:
        return 0
    m = re.search(r"(\d+)\s*(мин|час|ч\b|сут|дн|нед|мес|год)", s)
    if m:
        n = int(m.group(1))
        k = m.group(2)
        mult = 60 if k == "мин" else 3600 if k in ("час", "ч") else 86400 if k in ("сут", "дн") else 604800 if k == "нед" else 2592000 if k == "мес" else 31536000
        return n * mult
    if "сутки" in s or "день" in s:
        return 86400
    if "час" in s:
        return 3600
    if "недел" in s:
        return 604800
    return default


def fmt_period(sec: int) -> str:
    if sec <= 0:
        return "навсегда"
    for size, name in ((31536000, "г"), (2592000, "мес"), (604800, "нед"), (86400, "дн"), (3600, "ч"), (60, "мин")):
        if sec >= size:
            return f"{sec // size} {name}"
    return f"{sec} сек"


# ------------------------------------------------------------- главная ----
PREFIX = re.compile(r"^(?:[!./]|ирис[, ]+|ириска[, ]+)", re.I)


async def handle(update, ctx, chat, user, raw: str) -> bool:
    """True — команда распознана и выполнена."""
    ensure()
    text = (raw or "").strip()
    if not text or len(text) > 500:
        return False
    t = PREFIX.sub("", text, count=1).strip()
    low = t.lower().replace("ё", "е")
    low = re.sub(r"\s+", " ", low)
    uid = user.id

    # ---- ники (+ник) и мини-игры на MOGG (fun.py)
    if groups.G is None:
        groups.G = G
    if await groups.handle(update, ctx, chat, user, low):  # настройки группы, топ групп, пригласить
        return True
    if fun.G is None:
        fun.G = G
    if await fun.handle(update, ctx, chat, user, t, low):
        return True

    # ---- пинг и простые ответы
    simple = {"пинг": "Понг 🏓", "кинг": "Конг 🦍", "пиу": "Пау 💥", "бот": "На месте 🤖"}
    if low in simple:
        await say(update, simple[low]); return True

    # ---- рандом / инфа / выбери / данет / жребий / кто / шипперим / скажи
    m = re.fullmatch(r"рандом(?: (-?\d+))?(?: (-?\d+))?", low)
    if m:
        a, b = (int(m.group(1)), int(m.group(2))) if m.group(2) else (0, int(m.group(1) or 100))
        if a > b:
            a, b = b, a
        await say(update, f"🎲 Выпало: <b>{random.randint(a, b)}</b>"); return True
    m = re.fullmatch(r"инфа (.+)", t, re.I | re.S)
    if m:
        await say(update, f"🔮 Вероятность того, что {html.escape(m.group(1).strip())}: <b>{random.randint(0, 100)}%</b>"); return True
    m = re.fullmatch(r"выбери (.+?) или (.+)", t, re.I | re.S)
    if m:
        await say(update, f"🤔 Я выбираю: <b>{html.escape(random.choice([m.group(1), m.group(2)]).strip())}</b>"); return True
    if re.fullmatch(r"данет( .*)?", low):
        await say(update, random.choice(["✅ Да", "❌ Нет", "🤷 Неопределённо"])); return True
    if low.startswith("жребий") or re.fullmatch(r"кто (?!я\b|ты\b|админ|быстрее|меня)(.+)", low):
        pool = await valid_pool(ctx, chat.id, 1)
        if not pool:
            await say(update, "Я пока мало кого знаю в этой группе 😕"); return True
        who = g("mention_row")(pool[0])
        mm = re.fullmatch(r"кто (.+)", t, re.I)
        await say(update, f"🎯 {who}" if low.startswith("жребий") else f"🎯 {html.escape(mm.group(1).strip())}: {who}")
        return True
    if low.startswith("шипперим"):
        pool = await valid_pool(ctx, chat.id, 2)
        if len(pool) < 2:
            await say(update, "Нужно хотя бы двое известных мне участников 😕"); return True
        a, b = pool
        await say(update, f"💘 {g('mention_row')(a)} + {g('mention_row')(b)} = любовь! Шанс: {random.randint(1, 100)}%"); return True
    m = re.fullmatch(r"скажи (.+)", t, re.I | re.S)
    if m:
        await say(update, html.escape(m.group(1).strip())); return True

    # ---- ферма (бесплатные MOGG раз в 4 часа)
    if low in ("ферма", "фарма", "фармить", "бизнес", "работа", "работать"):
        return await farm(update, user)

    # ---- репутация
    rm = re.fullmatch(r"(\++|-+|[+-]\d{1,2}|лайк|респект|уважение|плюс|красавчик|жиза|f)", low)
    if rm and update.effective_message.reply_to_message:
        return await give_rep(update, chat, user, rm.group(1))
    if low in ("рейтинг", "топ репутации", "репутация"):
        return await rep_top(update, chat)
    if low == "моя репутация":
        await say(update, f"⭐ Твоя репутация: <b>{rep_get(chat.id, uid)}</b>"); return True

    # ---- браки
    if low.startswith("брак") or low in ("развод", "мой брак", "браки"):
        return await marriage_cmd(update, chat, user, low, t)

    # ---- анкета
    if low in ("кто я", "профиль", "моя анкета") or low.startswith("кто ты") or low.startswith("анкета"):
        return await profile(update, chat, user, low, t)

    # ---- созвать всех
    if low in ("созвать всех", "общий сбор", "калл", "алл", "позвать всех"):
        return await call_all(update, ctx, chat, user)

    # ---- статистика сообщений
    m = re.fullmatch(r"(?:стата|топ)(?: (\d{1,2}))?(?: (сутки|неделя|месяц|вся))?", low)
    if m:
        return await stat_top(update, chat, int(m.group(1)) if m.group(1) else 10, m.group(2) or "сутки")
    if low == "моя стата":
        return await stat_me(update, chat, user)

    # ---- модерация (только админы чата)
    mod = re.match(r"(бан|разбан|кик|мут|размут|варн|пред|-варн|варны|закреп|открепить|-смс)\b(.*)", low)
    if mod:
        return await moderate(update, ctx, chat, user, mod.group(1), mod.group(2).strip(), t)
    return False


# ---------------------------------------------------------------- ферма ----
async def farm(update, user) -> bool:
    now = int(time.time())
    mini = g("miniapp") if g("MINIAPP_OK") else None
    cd = FARM_COOLDOWN * g("premium").cdf(user.id)
    if mini:
        cd = mini.farm_cooldown(user.id, cd)   # апгрейд фермы из магазина
    cd = int(cd)
    r = g("db_run")("SELECT last_ts FROM farm WHERE user_id = ?", (user.id,), "one")
    if r and cd - (now - int(r[0])) > 0:
        await say(update, f"🌾 Урожай ещё не созрел. Следующая ферма через {g('format_wait')(cd - (now - int(r[0])))}.")
        return True
    got = random.randint(50, 250) * g("premium").mult(user.id)   # ×3 к прежним 20–100, как и все награды
    if mini:
        got = mini.farm_reward(user.id, got)   # буст фермы, апгрейд и бонус питомца
    g("coins_add")(user.id, got)
    g("db_run")("""INSERT INTO farm (user_id, last_ts) VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET last_ts = excluded.last_ts""", (user.id, now))
    await say(update, f"🌾 {g('mention_user')(user)} собрал урожай: <b>+{got} MOGG</b>\nБаланс: {g('coins_get')(user.id)} MOGG")
    return True


# ------------------------------------------------------------ репутация ----
def rep_get(chat_id: int, uid: int) -> int:
    r = g("db_run")("SELECT points FROM rep WHERE chat_id = ? AND user_id = ?", (chat_id, uid), "one")
    return int(r[0]) if r else 0


async def give_rep(update, chat, user, sign: str) -> bool:
    tgt = update.effective_message.reply_to_message.from_user
    if tgt.is_bot or tgt.id == user.id:
        await say(update, "Себе и ботам репутацию не ставят 🙂"); return True
    key = (chat.id, user.id)
    if time.time() - _last_rep.get(key, 0) < 30:
        await say(update, "⏳ Репутацию можно ставить раз в 30 секунд."); return True
    if sign and sign[0] == "-":
        n = -min(3, int(sign[1:])) if sign[1:].isdigit() else -min(3, len(sign))
    elif sign and sign[0] == "+":
        n = min(3, int(sign[1:])) if sign[1:].isdigit() else min(3, len(sign))
    else:
        n = 1
    _last_rep[key] = time.time()
    g("db_run")("""INSERT INTO rep (chat_id, user_id, points) VALUES (?, ?, ?)
                   ON CONFLICT(chat_id, user_id) DO UPDATE SET points = rep.points + excluded.points""", (chat.id, tgt.id, n))
    await say(update, f"{'⭐' if n > 0 else '💢'} {g('mention_user')(user)} {'повысил' if n > 0 else 'понизил'} репутацию "
                      f"{g('mention_user')(tgt)} ({n:+d}). Теперь: <b>{rep_get(chat.id, tgt.id)}</b>")
    return True


async def rep_top(update, chat) -> bool:
    rows = g("db_run")("""SELECT r.user_id, m.username, m.first_name, r.points FROM rep r
                          LEFT JOIN members m ON m.chat_id = r.chat_id AND m.user_id = r.user_id
                          WHERE r.chat_id = ? ORDER BY r.points DESC LIMIT 10""", (chat.id,), "all")
    if not rows:
        await say(update, "Репутации пока ни у кого нет. Ответь «+» на чьё-то сообщение!"); return True
    lines = [f"{i}. {g('mention')(r[0], r[1], r[2])}: <b>{r[3]}</b>" for i, r in enumerate(rows, 1)]
    await say(update, "⭐ <b>Рейтинг репутации</b>\n" + "\n".join(lines)); return True


# ---------------------------------------------------------------- браки ----
def partner_of(chat_id: int, uid: int):
    r = g("db_run")("SELECT partner_id, ts FROM marriages WHERE chat_id = ? AND user_id = ?", (chat_id, uid), "one")
    return (int(r[0]), int(r[1])) if r else None


def name_of(chat_id: int, uid: int) -> str:
    r = g("db_run")("SELECT username, first_name FROM members WHERE chat_id = ? AND user_id = ?", (chat_id, uid), "one")
    return g("mention")(uid, r[0] if r else None, r[1] if r else str(uid))


async def marriage_cmd(update, chat, user, low: str, t: str) -> bool:
    cid, uid = chat.id, user.id
    if low == "развод":
        p = partner_of(cid, uid)
        if not p:
            await say(update, "Ты не в браке 🙂"); return True
        g("db_run")("DELETE FROM marriages WHERE chat_id = ? AND user_id IN (?, ?)", (cid, uid, p[0]))
        await say(update, f"💔 {g('mention_user')(user)} и {name_of(cid, p[0])} развелись."); return True
    if low in ("мой брак", "брак инфо"):
        p = partner_of(cid, uid)
        if not p:
            await say(update, "Ты не в браке. Предложить: «Брак» ответом на сообщение."); return True
        days = max(0, (int(time.time()) - p[1]) // 86400)
        await say(update, f"💍 {g('mention_user')(user)} в браке с {name_of(cid, p[0])}\nВместе: {days} дн."); return True
    if low == "браки":
        rows = g("db_run")("SELECT user_id, partner_id, ts FROM marriages WHERE chat_id = ? AND user_id < partner_id ORDER BY ts LIMIT 20", (cid,), "all")
        if not rows:
            await say(update, "В этом чате пока нет браков 💔"); return True
        await say(update, "💍 <b>Браки чата</b>\n" + "\n".join(
            f"{i}. {name_of(cid, r[0])} + {name_of(cid, r[1])} ({max(0, (int(time.time()) - int(r[2])) // 86400)} дн.)" for i, r in enumerate(rows, 1))); return True
    if low in ("брак да", "брак нет"):
        prop = _proposals.get((cid, uid))
        if not prop or time.time() - prop[1] > 600:
            await say(update, "Предложений брака для тебя нет."); return True
        _proposals.pop((cid, uid), None)
        if low == "брак нет":
            await say(update, f"💔 {g('mention_user')(user)} отказал(а)."); return True
        if partner_of(cid, uid) or partner_of(cid, prop[0]):
            await say(update, "Один из вас уже в браке."); return True
        now = int(time.time())
        for a, b in ((uid, prop[0]), (prop[0], uid)):
            g("db_run")("INSERT INTO marriages (chat_id, user_id, partner_id, ts) VALUES (?, ?, ?, ?) ON CONFLICT(chat_id, user_id) DO UPDATE SET partner_id = excluded.partner_id, ts = excluded.ts", (cid, a, b, now))
        await say(update, f"💒 {g('mention_user')(user)} и {name_of(cid, prop[0])} теперь в браке! Горько! 🥂"); return True
    if low == "брак" or low.startswith("брак "):
        tgt = get_target(update, chat, t)
        if not tgt or tgt.id == uid:
            await say(update, "Напиши «Брак» ответом на сообщение того, кому делаешь предложение."); return True
        if partner_of(cid, uid) or partner_of(cid, tgt.id):
            await say(update, "Один из вас уже в браке."); return True
        _proposals[(cid, tgt.id)] = (uid, time.time())
        await say(update, f"💍 {g('mention_user')(user)} предлагает брак {men(tgt)}!\nОтветь «Брак да» или «Брак нет» (10 минут).")
        return True
    return False


# --------------------------------------------------------------- анкета ----
async def profile(update, chat, user, low: str, t: str) -> bool:
    tgt = user
    if low.startswith("кто ты") or low.startswith("анкета") or (low == "профиль" and update.effective_message.reply_to_message):
        x = get_target(update, chat, t)
        if x:
            tgt = x
    uid = tgt.id
    row = g("lux_get")(chat.id, uid)
    pts = row[0] if row else 0
    lvl = g("level_of")(pts)
    lv = g("LEVELS")
    p = partner_of(chat.id, uid)
    await say(update, f"🪪 <b>{html.escape(tgt.first_name or '')}</b>\n"
                      f"Уровень: {lvl + 1} ({html.escape(str(lv[min(lvl, len(lv) - 1)]))})\n"
                      f"Аура: {pts}\nMOGG: {g('coins_get')(uid)}\nРепутация: {rep_get(chat.id, uid)}\n"
                      f"Брак: {name_of(chat.id, p[0]) if p else 'нет'}")
    return True


async def call_all(update, ctx, chat, user) -> bool:
    pool = g("candidates")(chat.id, [ctx.bot.id])
    if not pool:
        await say(update, "Я пока никого не знаю 😕"); return True
    for i in range(0, min(len(pool), 100), 30):
        await say(update, "📣 Общий сбор!\n" + " ".join(g("mention_row")(r) for r in pool[i:i + 30]))
    return True


# ----------------------------------------------------------- статистика ----
async def stat_top(update, chat, limit: int, period: str) -> bool:
    days = {"сутки": 1, "неделя": 7, "месяц": 30, "вся": 100000}.get(period, 1)
    since = int(time.time() // 86400) - days + 1
    rows = g("db_run")("""SELECT c.user_id, m.username, m.first_name, SUM(c.n) AS s FROM msgcount c
                          LEFT JOIN members m ON m.chat_id = c.chat_id AND m.user_id = c.user_id
                          WHERE c.chat_id = ? AND c.day >= ? GROUP BY c.user_id, m.username, m.first_name
                          ORDER BY s DESC LIMIT ?""", (chat.id, since, max(1, min(limit, 50))), "all")
    if not rows:
        await say(update, "Статистика пока пустая, я считаю сообщения с момента обновления."); return True
    await say(update, f"📊 <b>Топ: {({'сутки': 'за сутки', 'неделя': 'за неделю', 'месяц': 'за месяц', 'вся': 'за всё время'}).get(period, period)}</b>\n" + "\n".join(f"{i}. {g('mention')(r[0], r[1], r[2])}: <b>{r[3]}</b>" for i, r in enumerate(rows, 1)))
    return True


async def stat_me(update, chat, user) -> bool:
    r = g("db_run")("SELECT SUM(n) FROM msgcount WHERE chat_id = ? AND user_id = ?", (chat.id, user.id), "one")
    t = g("db_run")("SELECT n FROM msgcount WHERE chat_id = ? AND user_id = ? AND day = ?", (chat.id, user.id, int(time.time() // 86400)), "one")
    await say(update, f"📊 {g('mention_user')(user)}: сегодня {int(t[0]) if t else 0}, всего {int(r[0] or 0) if r else 0} сообщений"); return True


# ------------------------------------------------------------- модерация ----
async def moderate(update, ctx, chat, user, cmd: str, rest: str, t: str) -> bool:
    if not await is_admin(ctx, chat.id, user.id):
        if update.effective_message.reply_to_message and not rest:
            await say(update, "🚫 Эта команда только для администраторов чата."); return True
        return False
    m = update.effective_message
    if cmd in ("закреп", "открепить"):
        try:
            if cmd == "закреп" and m.reply_to_message:
                await ctx.bot.pin_chat_message(chat.id, m.reply_to_message.message_id)
            elif cmd == "открепить":
                await ctx.bot.unpin_chat_message(chat.id, m.reply_to_message.message_id if m.reply_to_message else None)
            else:
                await say(update, "Напиши «Закреп» ответом на сообщение."); return True
        except Exception as e:
            await say(update, f"Не вышло: {html.escape(str(e))}")
        return True
    if cmd == "-смс":
        try:
            if m.reply_to_message:
                await ctx.bot.delete_message(chat.id, m.reply_to_message.message_id)
            await m.delete()
        except Exception as e:
            await say(update, f"Не вышло удалить: {html.escape(str(e))}")
        return True
    tgt = get_target(update, chat, rest)
    if not tgt:
        await say(update, f"Напиши «{cmd.capitalize()}» ответом на сообщение или с @ником."); return True
    if tgt.id == ctx.bot.id:
        await say(update, "На себя не подниму руку 🤖"); return True
    try:
        if cmd == "бан":
            sec = parse_period(rest)
            await ctx.bot.ban_chat_member(chat.id, tgt.id, until_date=(datetime.now(timezone.utc) + timedelta(seconds=sec)) if sec else None)
            await say(update, f"🔨 {men(tgt)} забанен на {fmt_period(sec)}."); g("forget")(chat.id, tgt.id)
        elif cmd == "разбан":
            await ctx.bot.unban_chat_member(chat.id, tgt.id, only_if_banned=True)
            await say(update, f"✅ {men(tgt)} разбанен.")
        elif cmd == "кик":
            await ctx.bot.ban_chat_member(chat.id, tgt.id); await ctx.bot.unban_chat_member(chat.id, tgt.id)
            await say(update, f"👢 {men(tgt)} исключён из чата."); g("forget")(chat.id, tgt.id)
        elif cmd == "мут":
            sec = parse_period(rest, 604800)
            await ctx.bot.restrict_chat_member(chat.id, tgt.id, ChatPermissions(can_send_messages=False),
                                               until_date=datetime.now(timezone.utc) + timedelta(seconds=sec))
            await say(update, f"🤐 {men(tgt)} замучен на {fmt_period(sec)}.")
        elif cmd == "размут":
            await ctx.bot.restrict_chat_member(chat.id, tgt.id, ChatPermissions.all_permissions())
            await say(update, f"🔊 {men(tgt)} снова может писать.")
        elif cmd in ("варн", "пред"):
            g("db_run")("INSERT INTO warns (chat_id, user_id, n) VALUES (?, ?, 1) ON CONFLICT(chat_id, user_id) DO UPDATE SET n = warns.n + 1", (chat.id, tgt.id))
            n = int(g("db_run")("SELECT n FROM warns WHERE chat_id = ? AND user_id = ?", (chat.id, tgt.id), "one")[0])
            if n >= WARN_LIMIT:
                await ctx.bot.ban_chat_member(chat.id, tgt.id); await ctx.bot.unban_chat_member(chat.id, tgt.id)
                g("db_run")("DELETE FROM warns WHERE chat_id = ? AND user_id = ?", (chat.id, tgt.id))
                await say(update, f"⚠️ {men(tgt)} получил {WARN_LIMIT}/{WARN_LIMIT} предупреждений и исключён.")
            else:
                await say(update, f"⚠️ {men(tgt)}: предупреждение {n}/{WARN_LIMIT}.")
        elif cmd == "-варн":
            g("db_run")("UPDATE warns SET n = CASE WHEN n > 0 THEN n - 1 ELSE 0 END WHERE chat_id = ? AND user_id = ?", (chat.id, tgt.id))
            await say(update, f"✅ Снял одно предупреждение с {men(tgt)}.")
        elif cmd == "варны":
            r = g("db_run")("SELECT n FROM warns WHERE chat_id = ? AND user_id = ?", (chat.id, tgt.id), "one")
            await say(update, f"⚠️ У {men(tgt)}: {int(r[0]) if r else 0}/{WARN_LIMIT} предупреждений.")
        else:
            return False
    except Exception as e:
        await say(update, f"Не получилось: {html.escape(str(e)[:120])}\nПроверь, что у бота есть права администратора.")
    return True
