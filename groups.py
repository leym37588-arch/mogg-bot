"""MOGG BOT — работа со многими группами.

У каждой группы всё своё: топ луксмаксеров, аура, титулы, репутация, браки, чад дня, статистика сообщений.
MOGG-коины, рамки, ники и купленные команды у человека общие для всех групп.

Что добавляет этот модуль:
  • приветствие, когда бота добавили в новую группу;
  • запись о том, кто добавил бота в группу (для вкладки «Рефералы» в приложении: награды за число групп);
  • настройки группы для админов: Настройки, Казино вкл/выкл, Ограбления вкл/выкл, Рейтинг групп вкл/выкл;
  • Группа — сводка по своей группе, Топ групп — общий рейтинг (только группы, которые сами включили);
  • Пригласить — ссылка, чтобы добавить бота в свою группу.
"""

import html
import time

from telegram import Update
from telegram.ext import ChatMemberHandler, ContextTypes

G = None

MIN_MEMBERS = 10       # группа идёт в зачёт рефералов, если в ней от стольки человек (остальные условия: miniapp.py)

DEFAULTS = {"casino": 1, "rob": 1, "ranking": 0}
LABELS = {
    "casino": "Казино и ставки (монетка, кубы, слоты, рулетка, КНБ, блэкджек, битва)",
    "rob": "Ограбления",
    "ranking": "Участие в общем рейтинге групп",
}
NAMES = {"казино": "casino", "ограбление": "rob", "ограбления": "rob", "рейтинг групп": "ranking"}

_ready = False
_cache = {}  # (chat_id, key) -> 0/1


def g(name):
    return G[name]


async def say(update, text):
    await g("say")(update, text)


def init(glob) -> None:
    global G
    G = glob
    ensure()


def ensure() -> None:
    global _ready
    if _ready:
        return
    run = g("db_run")
    run("""CREATE TABLE IF NOT EXISTS chat_settings (chat_id BIGINT NOT NULL, key TEXT NOT NULL, val BIGINT NOT NULL,
           PRIMARY KEY (chat_id, key))""")
    run("""CREATE TABLE IF NOT EXISTS group_refs (chat_id BIGINT PRIMARY KEY, inviter_id BIGINT NOT NULL,
           ts BIGINT NOT NULL DEFAULT 0, tg_members BIGINT NOT NULL DEFAULT 0)""")
    # таблица могла быть создана старой версией без этой колонки; в Postgres IF NOT EXISTS не даёт ошибки, в SQLite он не поддерживается
    for sql in ("ALTER TABLE group_refs ADD COLUMN IF NOT EXISTS tg_members BIGINT NOT NULL DEFAULT 0",
                "ALTER TABLE group_refs ADD COLUMN tg_members BIGINT NOT NULL DEFAULT 0"):
        try:
            run(sql)
            break
        except Exception:
            continue
    _ready = True


# ------------------------------------------------------------ настройки ----
def enabled(chat_id: int, key: str) -> bool:
    ensure()
    ck = (chat_id, key)
    if ck not in _cache:
        row = g("db_run")("SELECT val FROM chat_settings WHERE chat_id = ? AND key = ?", (chat_id, key), "one")
        _cache[ck] = int(row[0]) if row else DEFAULTS[key]
    return bool(_cache[ck])


def set_flag(chat_id: int, key: str, on: bool) -> None:
    g("db_run")("INSERT INTO chat_settings (chat_id, key, val) VALUES (?, ?, ?) "
                "ON CONFLICT(chat_id, key) DO UPDATE SET val = excluded.val", (chat_id, key, 1 if on else 0))
    _cache[(chat_id, key)] = 1 if on else 0


def settings_text(chat_id: int) -> str:
    lines = [f"{'✅' if enabled(chat_id, k) else '⛔'} {LABELS[k]}" for k in LABELS]
    return ("⚙️ <b>Настройки группы</b>\n" + "\n".join(lines) +
            "\n\nАдмины меняют так: «Казино выкл», «Ограбления выкл», «Рейтинг групп вкл».")


# ----------------------------------------------------------- сводка ----
def group_info(chat_id: int):
    run = g("db_run")
    members = int(run("SELECT COUNT(*) FROM members WHERE chat_id = ?", (chat_id,), "one")[0])
    row = run("SELECT COALESCE(SUM(points), 0), COUNT(*) FROM luxmax WHERE chat_id = ?", (chat_id,), "one")
    aura, players = int(row[0]), int(row[1])
    msgs = run("SELECT COALESCE(SUM(n), 0) FROM msgcount WHERE chat_id = ?", (chat_id,), "one")
    higher = run("SELECT COUNT(*) FROM (SELECT chat_id, SUM(points) AS s FROM luxmax GROUP BY chat_id) x WHERE x.s > ?",
                 (aura,), "one")
    total = run("SELECT COUNT(DISTINCT chat_id) FROM luxmax", (), "one")
    return members, aura, players, int(msgs[0]), int(higher[0]) + 1, int(total[0])


async def info_cmd(update, chat) -> bool:
    members, aura, players, msgs, rank, total = group_info(chat.id)
    top = g("lux_top")(chat.id, 1)
    lead = ""
    if top:
        r = top[0]
        lead = f"\n👑 Лидер: {g('mention')(r[0], r[2], r[3])} ({r[1]} ауры)"
    await say(update, f"🏠 <b>{html.escape(chat.title or 'Группа')}</b>\n"
                      f"Участников, которых знаю: {members}\nИграют в луксмакс: {players}\n"
                      f"Общая аура: {aura}\nСообщений посчитано: {msgs}\n"
                      f"Место среди всех групп бота: {rank} из {total}{lead}")
    return True


async def ranking_cmd(update) -> bool:
    rows = g("db_run")(
        """SELECT c.title, SUM(l.points) AS tot, (SELECT COUNT(*) FROM members m WHERE m.chat_id = l.chat_id) AS n
           FROM luxmax l JOIN chats c ON c.chat_id = l.chat_id
           JOIN chat_settings cs ON cs.chat_id = l.chat_id AND cs.key = 'ranking' AND cs.val = 1
           GROUP BY l.chat_id, c.title ORDER BY tot DESC LIMIT 10""", (), "all")
    if not rows:
        await say(update, "В рейтинге групп пока никого. Админ может включить участие: «Рейтинг групп вкл».")
        return True
    await say(update, "🌍 <b>Топ групп по ауре</b>\n" + "\n".join(
        f"{i}. {html.escape(r[0] or 'Группа')}: <b>{int(r[1])}</b> ауры, {int(r[2])} чел." for i, r in enumerate(rows, 1)))
    return True


async def invite_cmd(update, ctx) -> bool:
    await say(update, f"➕ Добавь меня в свою группу: https://t.me/{ctx.bot.username}?startgroup=true\n"
                      f"Там будет свой топ и свой лукс с нуля. За группы от {MIN_MEMBERS} человек есть награды: "
                      f"приложение → вкладка «Рефералы» (за 50 групп главный приз 100 000 MOGG).")
    return True


async def refs_cmd(update, user) -> bool:
    if not g("MINIAPP_OK"):
        return False
    r = await __import__("asyncio").to_thread(g("miniapp").ref_view, user.id)
    nxt = next((t for t in r["tiers"] if t["status"] == "locked"), None)
    ready = sum(1 for t in r["tiers"] if t["status"] == "ready")
    text = f"👥 <b>Рефералы {g('mention_user')(user)}</b>\nЗасчитано групп: <b>{r['count']}</b> из {r['max']}"
    if r["pending"]:
        text += f" (на проверке: {r['pending']})"
    if ready:
        text += f"\n🎁 Ждут награды: {ready}, забери в приложении"
    if nxt:
        text += f"\nСледующая награда за {nxt['n']} групп: {nxt['text']}"
    await say(update, text + "\nДобавить бота: команда «Пригласить»")
    return True


# ------------------------------------------------------------- главная ----
async def handle(update, ctx, chat, user, low: str) -> bool:
    """True — команда распознана и выполнена."""
    ensure()
    if low in ("настройки", "настройки группы"):
        await say(update, settings_text(chat.id))
        return True
    if low in ("группа", "инфо группы", "стата группы"):
        return await info_cmd(update, chat)
    if low in ("топ групп", "рейтинг групп"):
        return await ranking_cmd(update)
    if low in ("пригласить", "добавить бота", "добавить в группу"):
        return await invite_cmd(update, ctx)
    if low in ("рефералы", "мои рефералы"):
        return await refs_cmd(update, user)
    for name, key in NAMES.items():
        for word, on in (("вкл", True), ("выкл", False), ("on", True), ("off", False)):
            if low == f"{name} {word}":
                if not await g("iris_cmds").is_admin(ctx, chat.id, user.id):
                    await say(update, "🚫 Настройки меняют только администраторы чата.")
                    return True
                set_flag(chat.id, key, on)
                await say(update, f"{'✅ Включено' if on else '⛔ Выключено'}: {LABELS[key]}")
                return True
    return False


# ------------------------------------------------- бота добавили в группу ----
async def on_my_chat_member(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    cm = update.my_chat_member
    if cm is None:
        return
    chat = cm.chat
    if chat.type not in ("group", "supergroup"):
        return
    joined = cm.new_chat_member.status in ("member", "administrator") and cm.old_chat_member.status in ("left", "kicked")
    if not joined:
        return
    ensure()
    g("chat_seen")(chat.id, chat.title)
    me = await ctx.bot.get_me()
    tip = ""
    if not me.can_read_all_group_messages:
        tip = "\n\n⚠️ Чтобы я видел все сообщения, дайте мне права администратора."
    try:
        await ctx.bot.send_message(
            chat.id,
            "🤫 <b>MOGG BOT на связи!</b>\n"
            "У вашей группы будет свой топ луксмаксеров, своя аура, титулы, браки и репутация.\n\n"
            "Начните с команд: <b>Луксмаксить</b>, <b>Ферма</b>, <b>Слоты 100</b>, <b>Топ луксмаксеры</b>.\n"
            "Весь список: <b>Команды</b>. Свои настройки группы: <b>Настройки</b>." + tip,
            parse_mode="HTML")
    except Exception:
        return
    inviter = cm.from_user
    if inviter is None or inviter.is_bot:
        return
    if g("db_run")("SELECT 1 FROM group_refs WHERE chat_id = ?", (chat.id,), "one"):
        return
    try:
        count = await ctx.bot.get_chat_member_count(chat.id)
    except Exception:
        count = 0
    g("db_run")("INSERT INTO group_refs (chat_id, inviter_id, ts, tg_members) VALUES (?, ?, ?, ?) ON CONFLICT(chat_id) DO NOTHING",
                (chat.id, inviter.id, int(time.time()), int(count)))
    title = html.escape(chat.title or "группа")
    if count >= MIN_MEMBERS:
        note = (f"👥 Группа «{title}» записана на тебя. Она засчитается в Рефералах, когда бот увидит в ней 5 разных людей "
                f"(пусть напишут пару сообщений). Награды: приложение → Рефералы.")
    else:
        note = (f"👋 Спасибо, что добавил меня в «{title}»! Сейчас там {count} чел., а для Рефералов нужно от {MIN_MEMBERS}. "
                f"Когда группа вырастет, она засчитается сама.")
    try:
        await ctx.bot.send_message(inviter.id, note, parse_mode="HTML")
    except Exception:
        pass


def register(app) -> None:
    app.add_handler(ChatMemberHandler(on_my_chat_member, ChatMemberHandler.MY_CHAT_MEMBER))
