"""MOGG BOT — дополнения: счётчик команд для заданий, /promo, /tasks (в личке с ботом).
Подключается в main.py: extras.register(application)."""
import asyncio
import time

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

import miniapp

_seen = {}  # uid -> когда последний раз писали в таблицу ников


async def _track(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u, msg = update.effective_user, update.effective_message
    if not u or u.is_bot or not msg:
        return
    now = time.time()
    if now - _seen.get(u.id, 0) > 600:
        _seen[u.id] = now
        await asyncio.to_thread(miniapp.touch_user, {"id": u.id, "username": u.username, "first_name": u.first_name})
    if msg.text and msg.text.startswith("/") and update.effective_chat.type == "private":  # в группах команды считает main.py
        await asyncio.to_thread(miniapp.track_command, u.id)


async def _promo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg, u = update.effective_message, update.effective_user
    if update.effective_chat.type != "private":
        await msg.reply_text("Промокоды лучше активировать у меня в личке: /promo КОД")
        return
    if not ctx.args:
        await msg.reply_text("Напиши так: /promo КОД")
        return
    res = await asyncio.to_thread(miniapp.promo_redeem, u.id, ctx.args[0])
    if res.get("error"):
        await msg.reply_text("❌ " + str(res["error"]))
    else:
        await msg.reply_text(f"✅ Промокод активирован: {res.get('text', '')}\nБаланс: {res.get('balance', 0)} MOGG")


async def _tasks(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type != "private":
        await update.effective_message.reply_text("Задания смотри у меня в личке: /tasks")
        return
    rows = await asyncio.to_thread(miniapp.tasks_view, update.effective_user.id)
    lines = []
    for t in rows:
        mark = "✅" if t["claimed"] else ("🎁" if t["done"] else "▫️")
        lines.append(f"{mark} {t['title']}: {t['progress']}/{t['target']} (награда: {t['reward']})")
    await update.effective_message.reply_text("📋 Задания\n" + "\n".join(lines) + "\n\nНаграду забирай в приложении, вкладка «Промо».")


def register(app: Application):
    app.add_handler(MessageHandler(filters.ALL, _track, block=False), group=-1)
    app.add_handler(CommandHandler("promo", _promo))
    app.add_handler(CommandHandler("tasks", _tasks))
