"""MOGG BOT — экономика: общий дневной лимит заработка MOGG.

Монеты из игр в чате и из мини-игр в приложении считаются вместе: больше DAILY_CAP в сутки (до премиум-множителя)
человек на них не заработает. Ферма, подарки, промокоды и календарь в лимит не входят.
Чтобы сделать фарм тяжелее или легче, меняй DAILY_CAP и награды (REWARD_* в main.py, GAMES в miniapp.py).
"""

import time

from telegram import Update
from telegram.ext import CommandHandler, ContextTypes, filters

DAILY_CAP = 50000   # сколько MOGG в сутки можно набрать играми в чате: капча, число, виселица и т.д. (это 10 кейсов; без учёта премиум-множителя ×2/×3)

G = None


def g(name):
    return G[name]


def init(glob) -> None:
    global G
    G = glob
    g("db_run")("""CREATE TABLE IF NOT EXISTS game_earn (
        user_id BIGINT NOT NULL, day BIGINT NOT NULL, coins BIGINT NOT NULL DEFAULT 0,
        PRIMARY KEY (user_id, day))""")


def today() -> int:
    return int((time.time() + int(g("TZ_OFFSET_HOURS")) * 3600) // 86400)


def used(uid: int) -> int:
    r = g("db_run")("SELECT coins FROM game_earn WHERE user_id = ? AND day = ?", (uid, today()), "one")
    return int(r[0]) if r else 0


def left(uid: int) -> int:
    return max(0, DAILY_CAP - used(uid))


def earn(uid: int, base: int) -> int:
    """Начислить награду за игру с учётом дневного лимита и премиума. Возвращает, сколько MOGG реально выдано (0 — лимит)."""
    got = min(int(base), left(uid))
    if got <= 0:
        return 0
    g("db_run")("INSERT INTO game_earn (user_id, day, coins) VALUES (?, ?, ?) "
                "ON CONFLICT(user_id, day) DO UPDATE SET coins = game_earn.coins + excluded.coins", (uid, today(), got))
    total = got * g("premium").mult(uid)
    g("coins_add")(uid, total)
    return total


# ---------------------------------------------------- обнуление MOGG (только владелец) ----
RESET_CONFIRM_SECONDS = 90
_pending = {}  # user_id -> когда запросил обнуление


def is_owner(user) -> bool:
    mini = G.get("miniapp")
    return bool(mini is not None and mini.is_admin({"id": user.id, "username": user.username}))


def coins_stats():
    row = g("db_run")("SELECT COUNT(*), COALESCE(SUM(balance), 0) FROM coins WHERE balance <> 0", (), "one")
    return int(row[0]), int(row[1])


def reset_all_coins() -> tuple:
    """Обнуляет MOGG у всех. Перед этим делает копию таблицы coins_backup_<время>, чтобы можно было вернуть."""
    players, total = coins_stats()
    name = f"coins_backup_{int(time.time())}"
    g("db_run")(f"CREATE TABLE {name} AS SELECT user_id, balance FROM coins")
    g("db_run")("UPDATE coins SET balance = 0")
    return players, total, name


async def cmd_resetcoins(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if user is None or not is_owner(user):
        return
    players, total = coins_stats()
    _pending[user.id] = time.time()
    await update.effective_message.reply_text(
        f"⚠️ Это обнулит MOGG у ВСЕХ игроков: {players} чел., всего {total} MOGG.\n"
        f"Рамки, кейсы, аура и титулы не тронутся. Перед обнулением я сохраню копию балансов.\n\n"
        f"Чтобы подтвердить, отправь /resetcoins_confirm в течение {RESET_CONFIRM_SECONDS} секунд.")


async def cmd_resetcoins_confirm(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if user is None or not is_owner(user):
        return
    asked = _pending.pop(user.id, 0)
    if time.time() - asked > RESET_CONFIRM_SECONDS:
        await update.effective_message.reply_text("Сначала отправь /resetcoins, потом подтверди в течение 90 секунд.")
        return
    players, total, backup = reset_all_coins()
    await update.effective_message.reply_text(
        f"✅ Готово: обнулено {players} игроков, всего было {total} MOGG.\nКопия балансов в таблице:\n{backup}")


def register(app) -> None:
    app.add_handler(CommandHandler("resetcoins", cmd_resetcoins, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("resetcoins_confirm", cmd_resetcoins_confirm, filters=filters.ChatType.PRIVATE))
