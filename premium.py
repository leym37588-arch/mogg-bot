"""MOGG BOT — Премиум за Telegram Stars (3 уровня).

Оплата идёт звёздами внутри Telegram, выдача автоматическая. Подключение: main.py вызывает
premium.init(globals()) после db_init() и premium.register(application).
"""

import html
import logging
import re
import time
from datetime import datetime, timezone

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, LabeledPrice, Update
from telegram.constants import ParseMode
from telegram.ext import (Application, ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, ContextTypes,
                          MessageHandler, PreCheckoutQueryHandler, filters)

log = logging.getLogger("mogg-bot.premium")
G = None
DAYS = 30
TIERS = {
    1: {"title": "Премиум I",   "stars": 50,  "mult": 2, "cd": 1.00, "cases": 5,  "frame": False, "custom": False},
    2: {"title": "Премиум II",  "stars": 150, "mult": 2, "cd": 0.75, "cases": 5,  "frame": True,  "custom": False},
    3: {"title": "Премиум III", "stars": 350, "mult": 3, "cd": 0.50, "cases": 10, "frame": True,  "custom": True},
}
MAX_CUSTOM = 10
_cache = {}    # user_id -> (tier, until_ts)
_custom = {}   # user_id -> {trigger: reply}


def g(name):
    return G[name]


def perks_text(t: int) -> str:
    p = TIERS[t]
    cd = int(round((1 - p["cd"]) * 100))
    lines = [f"• {p['cases']} бесплатных кейсов каждого вида сразу после покупки",
             f"• ×{p['mult']} к ауре, MOGG за игры, капчу, ферму и награды"]
    if cd:
        lines.append(f"• −{cd}% к кулдауну команд")
    if p["frame"]:
        lines.append("• одна легендарная рамка на выбор")
    if p["custom"]:
        lines.append("• свои команды, которые может использовать только ты")
    return "\n".join(lines)


# ------------------------------------------------------------- данные ----
def init(globs) -> None:
    global G
    G = globs
    run = g("db_run")
    run("""CREATE TABLE IF NOT EXISTS premium (user_id BIGINT PRIMARY KEY, tier BIGINT NOT NULL DEFAULT 0,
           until_ts BIGINT NOT NULL DEFAULT 0, frame_pending BIGINT NOT NULL DEFAULT 0)""")
    run("""CREATE TABLE IF NOT EXISTS payments (charge_id TEXT PRIMARY KEY, user_id BIGINT NOT NULL, tier BIGINT NOT NULL,
           stars BIGINT NOT NULL, ts BIGINT NOT NULL DEFAULT 0, refunded BIGINT NOT NULL DEFAULT 0)""")
    run("""CREATE TABLE IF NOT EXISTS custom_cmds (user_id BIGINT NOT NULL, trigger TEXT NOT NULL, reply TEXT NOT NULL,
           PRIMARY KEY (user_id, trigger))""")
    _cache.clear(); _custom.clear()
    for r in run("SELECT user_id, tier, until_ts FROM premium", (), "all"):
        _cache[int(r[0])] = (int(r[1]), int(r[2]))
    for r in run("SELECT user_id, trigger, reply FROM custom_cmds", (), "all"):
        _custom.setdefault(int(r[0]), {})[r[1]] = r[2]
    # убираем из списков участников тех, кого просили убрать
    try:
        run("DELETE FROM members WHERE lower(username) = ?", ("zxc_yatoro",))
    except Exception as e:
        log.warning("purge members: %r", e)
    log.info("Премиум: загружено подписок: %s", len(_cache))


def tier(uid: int) -> int:
    t = _cache.get(uid)
    return t[0] if t and t[1] > time.time() else 0


def mult(uid: int) -> int:
    t = tier(uid)
    return TIERS[t]["mult"] if t else 1


def cdf(uid: int) -> float:
    t = tier(uid)
    return TIERS[t]["cd"] if t else 1.0


def info(uid: int) -> dict:
    t = tier(uid)
    return {"tier": t, "until": _cache[uid][1] if t else 0, "mult": mult(uid)}


def _fmt(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%d.%m.%Y")


def _pending(uid: int) -> bool:
    r = g("db_run")("SELECT frame_pending FROM premium WHERE user_id = ?", (uid,), "one")
    return bool(r and r[0])


def activate(uid: int, t: int, days: int = DAYS) -> int:
    """Продлевает или меняет уровень. Возвращает дату окончания."""
    now = int(time.time())
    cur = _cache.get(uid, (0, 0))
    base = cur[1] if (cur[0] == t and cur[1] > now) else now
    until = base + days * 86400
    pend = 1 if TIERS[t]["frame"] else 0
    old = g("db_run")("SELECT frame_pending FROM premium WHERE user_id = ?", (uid,), "one")
    pend = max(pend, int(old[0]) if old else 0)
    g("db_run")("""INSERT INTO premium (user_id, tier, until_ts, frame_pending) VALUES (?, ?, ?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET tier = excluded.tier, until_ts = excluded.until_ts, frame_pending = excluded.frame_pending""",
                (uid, t, until, pend))
    _cache[uid] = (t, until)
    return until


def grant_cases(uid: int, n: int) -> None:
    mini = G.get("miniapp")
    if not mini:
        return
    for c in mini.CASES:
        if not c.get("daily") and c.get("status") == "open":
            mini.add_free_cases(uid, c["key"], n)


def legendary_keys() -> list:
    mini = G.get("miniapp")
    return [k for k, s in mini.SKINS.items() if s["rarity"] == "legendary"] if mini else []


# ------------------------------------------------------------- команды ----
def tiers_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton(f"⭐ {p['title']} — {p['stars']} ⭐ / {DAYS} дн.", callback_data=f"prem:buy:{t}")]
                                 for t, p in TIERS.items()])


def frame_keyboard() -> InlineKeyboardMarkup:
    mini = G["miniapp"]
    return InlineKeyboardMarkup([[InlineKeyboardButton(f"🖼 {mini.SKINS[k]['title']}", callback_data=f"prem:frame:{k}")] for k in legendary_keys()])


def status_text(uid: int) -> str:
    t = tier(uid)
    head = f"💎 У тебя {TIERS[t]['title']} до {_fmt(_cache[uid][1])}\n\n" if t else "💎 <b>Премиум за Telegram Stars</b>\n\n"
    body = "\n\n".join(f"<b>{p['title']} — {p['stars']} ⭐ на {DAYS} дней</b>\n{perks_text(k)}" for k, p in TIERS.items())
    return head + body


async def cmd_premium(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg, u = update.effective_message, update.effective_user
    if update.effective_chat.type != "private":
        await msg.reply_text("Премиум покупается у меня в личке: напиши мне /premium 💎")
        return
    await msg.reply_text(status_text(u.id), parse_mode=ParseMode.HTML, reply_markup=tiers_keyboard())
    if _pending(u.id):
        await msg.reply_text("🎁 У тебя есть невыбранная легендарная рамка. Выбери:", reply_markup=frame_keyboard())


async def on_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    parts = (q.data or "").split(":")
    uid = q.from_user.id
    if len(parts) == 3 and parts[1] == "buy" and parts[2].isdigit() and int(parts[2]) in TIERS:
        t = int(parts[2]); p = TIERS[t]
        await q.answer()
        await ctx.bot.send_invoice(chat_id=uid, title=f"{p['title']} · {DAYS} дней",
                                   description=perks_text(t).replace("• ", "")[:250], payload=f"prem:{t}:{uid}",
                                   provider_token="", currency="XTR", prices=[LabeledPrice(p["title"], p["stars"])])
    elif len(parts) == 3 and parts[1] == "frame":
        key = parts[2]
        if not _pending(uid) or key not in legendary_keys():
            await q.answer("Рамка уже выбрана или недоступна.", show_alert=True)
        else:
            mini = G["miniapp"]
            new = mini.give_skin(uid, key)
            refund = 0
            if not new:
                refund = mini.DUP_REFUND.get(mini.SKINS[key]["rarity"], 0)
                g("coins_add")(uid, refund)
            g("db_run")("UPDATE premium SET frame_pending = 0 WHERE user_id = ?", (uid,))
            await q.answer("Готово!")
            await q.edit_message_text(f"🖼 Рамка «{mini.SKINS[key]['title']}» теперь твоя!" + ("" if new else f" (она уже была, вернул {refund} MOGG)"))
    else:
        await q.answer()
    raise ApplicationHandlerStop


async def on_precheckout(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.pre_checkout_query
    try:
        _, t, uid = (q.invoice_payload or "").split(":")
        t = int(t)
        ok = (t in TIERS and q.currency == "XTR" and q.total_amount == TIERS[t]["stars"] and int(uid) == q.from_user.id)
    except Exception:
        ok = False
    await q.answer(ok=ok, error_message=None if ok else "Платёж не прошёл проверку. Попробуй ещё раз из /premium.")


async def on_paid(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg, u = update.effective_message, update.effective_user
    sp = msg.successful_payment
    try:
        _, t, uid = sp.invoice_payload.split(":")
        t = int(t)
        if t not in TIERS or int(uid) != u.id or sp.currency != "XTR" or sp.total_amount != TIERS[t]["stars"]:
            raise ValueError("payload mismatch")
    except Exception:
        log.warning("Странный платёж: %s", sp)
        await msg.reply_text("Платёж получен, но я не смог его распознать. Напиши администратору, он всё выдаст вручную.")
        raise ApplicationHandlerStop
    if g("db_run")("SELECT 1 FROM payments WHERE charge_id = ?", (sp.telegram_payment_charge_id,), "one"):
        raise ApplicationHandlerStop       # повтор, уже выдано
    g("db_run")("INSERT INTO payments (charge_id, user_id, tier, stars, ts, refunded) VALUES (?, ?, ?, ?, ?, 0)",
                (sp.telegram_payment_charge_id, u.id, t, sp.total_amount, int(time.time())))
    until = activate(u.id, t)
    grant_cases(u.id, TIERS[t]["cases"])
    await msg.reply_text(f"✅ {TIERS[t]['title']} активирован до {_fmt(until)}!\n\n{perks_text(t)}\n\n"
                         f"Кейсы уже в приложении (вкладка «Кейсы»)." + ("\nВыбери легендарную рамку:" if TIERS[t]["frame"] else ""),
                         reply_markup=frame_keyboard() if TIERS[t]["frame"] else None)
    log.info("Премиум %s куплен пользователем %s (%s звёзд)", t, u.id, sp.total_amount)
    raise ApplicationHandlerStop


def _is_admin(u) -> bool:
    mini = G.get("miniapp")
    return bool(mini and mini.is_admin({"username": u.username, "id": u.id}))


async def cmd_payments(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not _is_admin(update.effective_user) or update.effective_chat.type != "private":
        return
    rows = g("db_run")("SELECT charge_id, user_id, tier, stars, refunded FROM payments ORDER BY ts DESC LIMIT 10", (), "all")
    await update.effective_message.reply_text("\n".join(f"{r[1]} · ур.{r[2]} · {r[3]}⭐ {'(возврат)' if r[4] else ''}\n/refund {r[0]}" for r in rows) or "Платежей пока нет.")


async def cmd_refund(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u, msg = update.effective_user, update.effective_message
    if not _is_admin(u) or update.effective_chat.type != "private" or not ctx.args:
        return
    r = g("db_run")("SELECT user_id, refunded FROM payments WHERE charge_id = ?", (ctx.args[0],), "one")
    if not r or r[1]:
        await msg.reply_text("Платёж не найден или уже возвращён."); return
    try:
        await ctx.bot.refund_star_payment(user_id=int(r[0]), telegram_payment_charge_id=ctx.args[0])
    except Exception as e:
        await msg.reply_text(f"Не получилось вернуть: {html.escape(str(e)[:150])}"); return
    g("db_run")("UPDATE payments SET refunded = 1 WHERE charge_id = ?", (ctx.args[0],))
    g("db_run")("UPDATE premium SET until_ts = 0 WHERE user_id = ?", (int(r[0]),))
    _cache[int(r[0])] = (0, 0)
    await msg.reply_text("✅ Звёзды возвращены, премиум снят.")


# --------------------------------------------- выдача и снятие (для админа) ----
def _find_user(update, ctx):
    """Игрок по ответу на сообщение, @нику или ID."""
    msg = update.effective_message
    if msg.reply_to_message and msg.reply_to_message.from_user and not msg.reply_to_message.from_user.is_bot:
        return msg.reply_to_message.from_user.id
    for a in ctx.args or []:
        a = a.strip()
        if a.lstrip("-").isdigit() and len(a) > 5:
            return int(a)
        if a.startswith("@"):
            name = a[1:].lower()
            r = g("db_run")("SELECT user_id FROM members WHERE lower(username) = ?", (name,), "one") or \
                g("db_run")("SELECT user_id FROM app_users WHERE username = ?", (name,), "one")
            if r:
                return int(r[0])
    return None


async def cmd_givepremium(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u, msg = update.effective_user, update.effective_message
    if not _is_admin(u):
        return
    uid = _find_user(update, ctx)
    nums = [int(a) for a in (ctx.args or []) if a.isdigit() and len(a) <= 3]
    if not uid or not nums or nums[0] not in TIERS:
        await msg.reply_text("Как выдать: /givepremium @ник 3 30\n(уровень 1–3, дни по желанию, по умолчанию 30). "
                             "Можно ответом на сообщение: /givepremium 2\nИгрок находится по @нику, если он писал боту или открывал приложение.")
        return
    t, days = nums[0], (nums[1] if len(nums) > 1 else DAYS)
    until = activate(uid, t, days)
    grant_cases(uid, TIERS[t]["cases"])
    await msg.reply_text(f"✅ {TIERS[t]['title']} выдан игроку {uid} до {_fmt(until)} (кейсы начислены"
                         + (", рамку он выберет в /premium" if TIERS[t]["frame"] else "") + ").")
    try:
        await ctx.bot.send_message(uid, f"🎁 Тебе выдан {TIERS[t]['title']} до {_fmt(until)}!\n\n{perks_text(t)}\n\nОткрой /premium, чтобы выбрать рамку." if TIERS[t]["frame"]
                                   else f"🎁 Тебе выдан {TIERS[t]['title']} до {_fmt(until)}!\n\n{perks_text(t)}")
    except Exception:
        pass


async def cmd_takepremium(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u, msg = update.effective_user, update.effective_message
    if not _is_admin(u):
        return
    uid = _find_user(update, ctx)
    if not uid:
        await msg.reply_text("Как забрать: /takepremium @ник (или ответом на сообщение, или ID)")
        return
    g("db_run")("UPDATE premium SET until_ts = 0, frame_pending = 0 WHERE user_id = ?", (uid,))
    _cache[uid] = (0, 0)
    await msg.reply_text(f"🗑 Премиум у игрока {uid} снят.")


async def cmd_vips(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not _is_admin(update.effective_user):
        return
    now = time.time()
    rows = [(uid, t, until) for uid, (t, until) in _cache.items() if until > now]
    await update.effective_message.reply_text("\n".join(f"{uid} · ур.{t} · до {_fmt(until)}" for uid, t, until in rows) or "Активного премиума ни у кого нет.")


# ------------------------------------------------------- свои команды (III) ----
async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg, u = update.effective_message, update.effective_user
    if not msg or not msg.text or not u or u.is_bot:
        return
    text = msg.text.strip()
    low = re.sub(r"\s+", " ", text.lower())
    m = re.fullmatch(r"\+команда\s+(.+?)\s*\|\s*(.+)", text, re.I | re.S)
    if m:
        if tier(u.id) < 3:
            await msg.reply_text("Свои команды есть у Премиума III (350 ⭐). Подробнее: /premium в личке 💎"); return
        trig = re.sub(r"\s+", " ", m.group(1).strip().lower())
        reply = m.group(2).strip()
        if not 2 <= len(trig) <= 40 or len(reply) > 500:
            await msg.reply_text("Триггер: 2–40 символов, ответ до 500."); return
        try:
            builtin = g("detect_command")(trig, ctx.bot.username or "")
        except Exception:
            builtin = (None, "")
        if builtin and builtin[0] is not None:
            await msg.reply_text("Эта фраза уже занята командой бота. Придумай другую."); return
        if len(_custom.get(u.id, {})) >= MAX_CUSTOM and trig not in _custom.get(u.id, {}):
            await msg.reply_text(f"Максимум {MAX_CUSTOM} своих команд. Удали лишнюю: -команда фраза"); return
        g("db_run")("""INSERT INTO custom_cmds (user_id, trigger, reply) VALUES (?, ?, ?)
                       ON CONFLICT(user_id, trigger) DO UPDATE SET reply = excluded.reply""", (u.id, trig, reply))
        _custom.setdefault(u.id, {})[trig] = reply
        await msg.reply_text(f"✅ Готово! Теперь, когда ты напишешь «{trig}», я отвечу твоим текстом. Использовать её можешь только ты.")
        return
    m = re.fullmatch(r"-команда\s+(.+)", low)
    if m and tier(u.id) >= 1:
        trig = m.group(1).strip()
        if trig in _custom.get(u.id, {}):
            g("db_run")("DELETE FROM custom_cmds WHERE user_id = ? AND trigger = ?", (u.id, trig))
            _custom[u.id].pop(trig, None)
            await msg.reply_text("🗑 Команда удалена.")
        return
    if low == "мои команды" and _custom.get(u.id):
        await msg.reply_text("Твои команды:\n" + "\n".join(f"• {k}" for k in _custom[u.id]))
        return
    d = _custom.get(u.id)
    if d and low in d and tier(u.id) >= 3:
        mention = g("mention_user")
        out = html.escape(d[low]).replace("{я}", mention(u))
        tgt = msg.reply_to_message.from_user if msg.reply_to_message and msg.reply_to_message.from_user else None
        out = out.replace("{цель}", mention(tgt) if tgt else "никого")
        await msg.reply_text(out, parse_mode=ParseMode.HTML, disable_web_page_preview=True)


def register(app: Application) -> None:
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text, block=False), group=-3)
    app.add_handler(CallbackQueryHandler(on_cb, pattern=r"^prem:"), group=-2)
    app.add_handler(PreCheckoutQueryHandler(on_precheckout), group=-2)
    app.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT, on_paid), group=-2)
    app.add_handler(CommandHandler("premium", cmd_premium))
    app.add_handler(CommandHandler("payments", cmd_payments))
    app.add_handler(CommandHandler("refund", cmd_refund))
    app.add_handler(CommandHandler("givepremium", cmd_givepremium))
    app.add_handler(CommandHandler("takepremium", cmd_takepremium))
    app.add_handler(CommandHandler("vips", cmd_vips))
