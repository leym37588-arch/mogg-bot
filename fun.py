"""MOGG BOT — ники (+ник) и мини-игры на MOGG-коины.

Подключается так же, как iris_cmds: main.py передаёт сюда свои функции (G = globals()).
Что внутри:
  • +ник Клауд / -ник / ник / ники — бот всегда называет человека выбранным ником вместо @юзернейма;
  • передать, ограбить, богачи — экономика;
  • монетка, кубы, слоты, рулетка, кнб, блэкджек, битва на ставку — мини-игры;
  • гороскоп, правда или действие, магический шар — просто для веселья.
"""

import asyncio
import html
import random
import re
import time
from collections import namedtuple

import groups

G = None
P = namedtuple("P", "id username first_name")

NICK_MAX = 24
MIN_BET = 10
MAX_BET = 5000
BET_PAUSE = 3          # секунд между ставками одного человека
BJ_TIMEOUT = 180       # блэкджек: сколько можно думать
DUEL_TIMEOUT = 120     # битва на ставку: сколько ждать ответ
ROB_COOLDOWN = 3600    # ограбление раз в час
ROB_CHANCE = 0.40
ROB_MAX_LOOT = 1000
TRANSFER_FEE = 0.10     # комиссия за перевод (сгорает)
TRANSFER_MIN = 10
TRANSFER_DAILY = 5000   # сколько MOGG можно отправить в сутки

_ready = False
_last_bet = {}   # user_id -> время последней ставки
_duels = {}      # (chat_id, кому) -> (P кто, ставка, время)
_bj = {}         # (chat_id, user_id) -> состояние блэкджека
_rob_last = {}   # user_id -> время последнего ограбления
_sent = {}       # user_id -> (день, сколько уже отправил)


def g(name):
    return G[name]


async def say(update, text):
    await g("say")(update, text)


def mu(u) -> str:
    return g("mention_user")(u)


def init(glob) -> None:
    global G
    G = glob
    ensure()


def ensure() -> None:
    global _ready
    if _ready:
        return
    g("db_run")("CREATE TABLE IF NOT EXISTS nicks (user_id BIGINT PRIMARY KEY, nick TEXT NOT NULL)")
    cache = g("NICKS")
    cache.clear()
    for uid, nick in g("db_run")("SELECT user_id, nick FROM nicks", (), "all") or []:
        cache[int(uid)] = nick
    _ready = True


# ----------------------------------------------------------------- ники ----
BAD_NICK = re.compile(r"[<>@\n\r]|https?:|t\.me|tg:|www\.", re.I)


def clean_nick(raw):
    nick = re.sub(r"\s+", " ", raw or "").strip()
    if not nick:
        return None, "Напиши ник после команды, например: «+ник Клауд»."
    if len(nick) > NICK_MAX:
        return None, f"Ник слишком длинный, максимум {NICK_MAX} символов."
    if BAD_NICK.search(nick) or nick.startswith("/"):
        return None, "В нике нельзя @, ссылки и угловые скобки."
    return nick, None


def set_nick(uid: int, nick: str) -> None:
    g("db_run")("INSERT INTO nicks (user_id, nick) VALUES (?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET nick = excluded.nick", (uid, nick))
    g("NICKS")[uid] = nick


def del_nick(uid: int) -> None:
    g("db_run")("DELETE FROM nicks WHERE user_id = ?", (uid,))
    g("NICKS").pop(uid, None)


async def nick_target(update, ctx, chat, user):
    """Кому ставим ник: себе, а админ может ответом на сообщение — другому. None — отказано (ответ уже отправлен)."""
    reply = update.effective_message.reply_to_message
    if reply and reply.from_user and not reply.from_user.is_bot and reply.from_user.id != user.id:
        if not await g("iris_cmds").is_admin(ctx, chat.id, user.id):
            await say(update, "🚫 Менять ник другим могут только администраторы чата.")
            return None
        return reply.from_user
    return user


async def nick_cmds(update, ctx, chat, user, t: str, low: str):
    """None — это не про ники; True — обработано."""
    m = re.fullmatch(r"\+\s*ник(?:\s+(.+))?", t, re.I | re.S)
    if m:
        target = await nick_target(update, ctx, chat, user)
        if target is None:
            return True
        nick, err = clean_nick(m.group(1))
        if err:
            await say(update, err)
            return True
        set_nick(target.id, nick)
        await say(update, f"✏️ Готово! Теперь бот называет {mu(target)} именно так (во всех группах).")
        return True
    if re.fullmatch(r"(?:-ник|снять ник|убрать ник|удалить ник|сбросить ник)", low):
        target = await nick_target(update, ctx, chat, user)
        if target is None:
            return True
        if target.id not in g("NICKS"):
            await say(update, "Ник и так не задан 🙂")
            return True
        del_nick(target.id)
        await say(update, "🧹 Ник сброшен, дальше бот пишет обычное имя.")
        return True
    if low in ("ник", "мой ник"):
        nick = g("NICKS").get(user.id)
        await say(update, f"✏️ Твой ник: <b>{html.escape(nick)}</b>" if nick
                  else "Ник не задан. Поставить: «+ник Клауд», сбросить: «-ник».")
        return True
    if low == "ники":
        rows = g("db_run")("SELECT n.nick, m.first_name FROM nicks n JOIN members m ON m.user_id = n.user_id "
                           "WHERE m.chat_id = ? ORDER BY n.nick LIMIT 40", (chat.id,), "all")
        if not rows:
            await say(update, "В этой группе ников пока нет. Поставь себе: «+ник Клауд»")
            return True
        await say(update, "✏️ <b>Ники группы</b>\n" + "\n".join(
            f"• {html.escape(r[0])} — {html.escape(r[1] or '?')}" for r in rows))
        return True
    return None


# ------------------------------------------------------------- ставки ----
def money(n: int) -> str:
    return f"{n:,}".replace(",", " ")


async def take_bet(update, user, token, usage: str, required: bool = True):
    """Списывает ставку. Возвращает ставку (0 — игра без ставки) или None (ответ уже отправлен)."""
    if not token:
        if required:
            await say(update, f"Укажи ставку, например: <b>{usage}</b>\nОт {MIN_BET} до {money(MAX_BET)} MOGG, или «все».")
            return None
        return 0
    bet = min(g("coins_get")(user.id), MAX_BET) if token in ("все", "всё") else int(token)
    if bet < MIN_BET:
        await say(update, f"Минимальная ставка: {MIN_BET} MOGG.")
        return None
    if bet > MAX_BET:
        await say(update, f"Максимальная ставка: {money(MAX_BET)} MOGG.")
        return None
    now = time.time()
    if now - _last_bet.get(user.id, 0) < BET_PAUSE:
        await say(update, "⏳ Не так быстро, подожди пару секунд.")
        return None
    if not g("coins_spend")(user.id, bet):
        await say(update, f"Не хватает MOGG. У тебя: {money(g('coins_get')(user.id))}.")
        return None
    _last_bet[user.id] = now
    return bet


async def settle(update, user, bet: int, payout: int, text: str) -> bool:
    """Выплата и итог. payout — сколько вернуть игроку (0 — проиграл, bet — ничья)."""
    if payout:
        g("coins_add")(user.id, payout)
    if bet == 0:
        line = ""
    elif payout > bet:
        line = f"\n🏆 {mu(user)} выигрывает <b>+{money(payout - bet)} MOGG</b>"
    elif payout == bet:
        line = "\n🤝 Ничья, ставка возвращена"
    else:
        line = f"\n💸 {mu(user)} теряет <b>{money(bet - payout)} MOGG</b>"
    if bet and payout < bet and g("MINIAPP_OK"):   # страховка из магазина возвращает часть проигрыша
        back = g("miniapp").casino_insure(user.id, bet - payout)
        if back:
            line += f"\n🛡 Страховка вернула <b>+{money(back)} MOGG</b>"
    bal = f"\nБаланс: {money(g('coins_get')(user.id))} MOGG" if bet else ""
    await say(update, text + line + bal)
    return True


# --------------------------------------------------------------- игры ----
async def coin(update, user, bet_tok, side_tok):
    bet = await take_bet(update, user, bet_tok, "Монетка 100 орел", required=False)
    if bet is None:
        return True
    res = random.choice(["орел", "решка"])
    label = "Орёл 🦅" if res == "орел" else "Решка 🪙"
    if not bet:
        await say(update, f"🪙 Выпало: <b>{label}</b>")
        return True
    pick = side_tok or "орел"
    return await settle(update, user, bet, bet * 2 if pick == res else 0,
                        f"🪙 Ты поставил на {'орла' if pick == 'орел' else 'решку'}, выпало: <b>{label}</b>")


async def dice(update, user, bet_tok):
    bet = await take_bet(update, user, bet_tok, "Кубы 100")
    if bet is None:
        return True
    a, b = random.randint(1, 6), random.randint(1, 6)
    c, d = random.randint(1, 6), random.randint(1, 6)
    mine, theirs = a + b, c + d
    payout = bet * 2 if mine > theirs else bet if mine == theirs else 0
    return await settle(update, user, bet, payout, f"🎲 Ты: {a}+{b} = <b>{mine}</b>\n🎲 Бот: {c}+{d} = <b>{theirs}</b>")


SLOT_SYMBOLS = ["🍒", "🍋", "🍇", "🔔", "💎", "7️⃣"]
SLOT_WEIGHTS = [30, 28, 20, 12, 7, 3]
SLOT_TRIPLE = {"🍒": 5, "🍋": 8, "🍇": 12, "🔔": 25, "💎": 50, "7️⃣": 100}


def slot_payout(reels, bet: int) -> int:
    if reels[0] == reels[1] == reels[2]:
        return bet * SLOT_TRIPLE[reels[0]]
    if len(set(reels)) == 2:  # пара: ставка возвращается
        return bet
    return 0


async def slots(update, user, bet_tok):
    bet = await take_bet(update, user, bet_tok, "Слоты 100")
    if bet is None:
        return True
    reels = random.choices(SLOT_SYMBOLS, SLOT_WEIGHTS, k=3)
    payout = slot_payout(reels, bet)
    head = "🎰 | " + " | ".join(reels) + " |"
    if reels[0] == reels[1] == reels[2]:
        head += f"\n🔥 ДЖЕКПОТ ×{SLOT_TRIPLE[reels[0]]}!"
    return await settle(update, user, bet, payout, head)


RED = {1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36}
ROUL_USAGE = "Рулетка 100 красное (или черное, чет, нечет, зеро, число 0-36)"


def roulette_win(choice: str, n: int) -> int:
    """Множитель выплаты (0 — проигрыш)."""
    if choice in ("красное", "красный"):
        return 2 if n in RED else 0
    if choice in ("черное", "черный"):
        return 2 if n != 0 and n not in RED else 0
    if choice in ("чет", "четное"):
        return 2 if n != 0 and n % 2 == 0 else 0
    if choice in ("нечет", "нечетное"):
        return 2 if n % 2 == 1 else 0
    num = 0 if choice == "зеро" else int(choice)
    return 36 if num == n else 0


async def roulette(update, user, bet_tok, choice):
    if not choice or (choice.isdigit() and int(choice) > 36):
        await say(update, f"Выбери, на что ставишь: <b>{ROUL_USAGE}</b>")
        return True
    bet = await take_bet(update, user, bet_tok, ROUL_USAGE)
    if bet is None:
        return True
    n = random.randint(0, 36)
    color = "🟢" if n == 0 else "🔴" if n in RED else "⚫"
    return await settle(update, user, bet, bet * roulette_win(choice, n), f"🎡 Выпало: {color} <b>{n}</b>")


RPS = {"камень": "🪨", "ножницы": "✂️", "бумага": "📄"}
RPS_BEATS = {"камень": "ножницы", "ножницы": "бумага", "бумага": "камень"}


async def rps(update, user, bet_tok, pick):
    if not pick:
        await say(update, "Выбери: <b>КНБ 100 камень</b> (или ножницы, бумага; ставка не обязательна).")
        return True
    bet = await take_bet(update, user, bet_tok, "КНБ 100 камень", required=False)
    if bet is None:
        return True
    bot = random.choice(list(RPS))
    payout = bet * 2 if RPS_BEATS[pick] == bot else bet if pick == bot else 0
    text = f"{RPS[pick]} Ты  vs  Бот {RPS[bot]}"
    if not bet:
        text += "\n" + ("🏆 Ты выиграл!" if RPS_BEATS[pick] == bot else "🤝 Ничья" if pick == bot else "💥 Бот победил")
    return await settle(update, user, bet, payout, text)


# ----------------------------------------------------------- блэкджек ----
RANKS = ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"]
SUITS = "♠♥♦♣"


def draw():
    return random.choice(RANKS), random.choice(SUITS)


def hand_value(hand) -> int:
    total, aces = 0, 0
    for rank, _ in hand:
        if rank == "A":
            total += 11
            aces += 1
        elif rank in ("J", "Q", "K"):
            total += 10
        else:
            total += int(rank)
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total


def show_hand(hand) -> str:
    return " ".join(f"{r}{s}" for r, s in hand)


def bj_table(game, hide: bool) -> str:
    dealer = f"{game['dealer'][0][0]}{game['dealer'][0][1]} 🂠" if hide else f"{show_hand(game['dealer'])} = {hand_value(game['dealer'])}"
    return f"🃏 Твои: {show_hand(game['player'])} = <b>{hand_value(game['player'])}</b>\n🎩 Дилер: {dealer}"


async def bj_start(update, chat, user, bet_tok):
    key = (chat.id, user.id)
    old = _bj.get(key)
    if old and time.time() - old["ts"] < BJ_TIMEOUT:
        await say(update, "У тебя уже идёт игра. Напиши «Еще» или «Хватит».")
        return True
    _bj.pop(key, None)  # просроченная игра: ставка сгорела
    bet = await take_bet(update, user, bet_tok, "Блэкджек 100")
    if bet is None:
        return True
    game = {"bet": bet, "player": [draw(), draw()], "dealer": [draw(), draw()], "ts": time.time()}
    if hand_value(game["player"]) == 21:
        if hand_value(game["dealer"]) == 21:
            return await settle(update, user, bet, bet, bj_table(game, False) + "\nУ обоих блэкджек!")
        return await settle(update, user, bet, int(bet * 2.5), bj_table(game, False) + "\n🂡 БЛЭКДЖЕК! Выплата 3:2")
    _bj[key] = game
    await say(update, bj_table(game, True) + "\n\nНапиши «Еще» чтобы взять карту или «Хватит».")
    return True


async def bj_stand(update, user, key):
    game = _bj.pop(key)
    while hand_value(game["dealer"]) < 17:
        game["dealer"].append(draw())
    p, d = hand_value(game["player"]), hand_value(game["dealer"])
    if d > 21 or p > d:
        payout, tail = game["bet"] * 2, "Победа!" if d <= 21 else "У дилера перебор!"
    elif p == d:
        payout, tail = game["bet"], "Ничья"
    else:
        payout, tail = 0, "Дилер набрал больше"
    return await settle(update, user, game["bet"], payout, bj_table(game, False) + f"\n{tail}")


async def bj_move(update, chat, user, low):
    """«Еще» / «Хватит» во время игры. False — у человека нет активной игры."""
    key = (chat.id, user.id)
    game = _bj.get(key)
    if not game:
        return False
    if time.time() - game["ts"] > BJ_TIMEOUT:
        _bj.pop(key, None)
        await say(update, f"⌛ {mu(user)}, время вышло, ставка сгорела.")
        return True
    game["ts"] = time.time()
    if low in ("хватит", "стоп", "достаточно", "стенд"):
        return await bj_stand(update, user, key)
    game["player"].append(draw())
    value = hand_value(game["player"])
    if value > 21:
        _bj.pop(key, None)
        return await settle(update, user, game["bet"], 0, bj_table(game, False) + "\n💥 Перебор!")
    if value == 21:
        return await bj_stand(update, user, key)
    await say(update, bj_table(game, True) + "\n\n«Еще» или «Хватит»?")
    return True


# ------------------------------------------------------ экономика, дуэли ----
async def transfer(update, ctx, chat, user, t: str, amount: int):
    tgt = g("iris_cmds").get_target(update, chat, t)
    if not tgt:
        await say(update, "Напиши «Передать 100» ответом на сообщение или «Передать 100 @ник».")
        return True
    if tgt.id == user.id or tgt.id == ctx.bot.id:
        await say(update, "Себе и боту переводить нет смысла 🙂")
        return True
    if amount < TRANSFER_MIN:
        await say(update, f"Минимальный перевод: {TRANSFER_MIN} MOGG.")
        return True
    day = int(time.time() // 86400)
    d, total = _sent.get(user.id, (day, 0))
    if d != day:
        total = 0
    if total + amount > TRANSFER_DAILY:
        await say(update, f"Лимит переводов: {money(TRANSFER_DAILY)} MOGG в сутки, ты уже отправил {money(total)}.")
        return True
    if not g("coins_spend")(user.id, amount):
        await say(update, f"Не хватает MOGG. У тебя: {money(g('coins_get')(user.id))}.")
        return True
    fee = max(1, int(amount * TRANSFER_FEE))
    _sent[user.id] = (day, total + amount)
    g("coins_add")(tgt.id, amount - fee)
    await say(update, f"💸 {mu(user)} передал {g('iris_cmds').men(tgt)} <b>{money(amount - fee)} MOGG</b> (комиссия {fee})")
    return True


async def rob(update, ctx, chat, user, t: str):
    left = ROB_COOLDOWN - (time.time() - _rob_last.get(user.id, 0))
    if left > 0:
        await say(update, f"🕶 Полиция ещё рядом. Следующее ограбление через {g('format_wait')(int(left))}.")
        return True
    tgt = g("iris_cmds").get_target(update, chat, t)
    if not tgt:
        await say(update, "Напиши «Ограбить» ответом на сообщение жертвы или «Ограбить @ник».")
        return True
    if tgt.id == user.id or tgt.id == ctx.bot.id:
        await say(update, "Себя и бота грабить не получится 😄")
        return True
    if g("MINIAPP_OK") and g("miniapp").has_shield(tgt.id):   # щит из магазина
        await say(update, f"🛡 У {g('iris_cmds').men(tgt)} включён щит, ограбить не получится.")
        return True
    victim, mine = g("coins_get")(tgt.id), g("coins_get")(user.id)
    if victim < 1000:
        await say(update, "У жертвы слишком мало MOGG, овчинка выделки не стоит.")
        return True
    if mine < 300:
        await say(update, "Нужно хотя бы 300 MOGG, чтобы заплатить штраф, если поймают.")
        return True
    _rob_last[user.id] = time.time()
    them = g("iris_cmds").men(tgt)
    if random.random() < ROB_CHANCE:
        loot = min(ROB_MAX_LOOT, max(1, int(victim * random.uniform(0.05, 0.15))))
        if g("coins_spend")(tgt.id, loot):
            g("coins_add")(user.id, loot)
            await say(update, f"🥷 {mu(user)} ограбил {them} на <b>{money(loot)} MOGG</b>!")
            return True
        await say(update, "Жертва успела всё потратить 😅")
        return True
    fine = min(300, mine)
    if g("coins_spend")(user.id, fine):
        g("coins_add")(tgt.id, fine)
    await say(update, f"🚨 {mu(user)} попался при ограблении {them} и заплатил штраф <b>{fine} MOGG</b>.")
    return True


async def rich_top(update, chat):
    rows = g("db_run")("SELECT m.user_id, m.username, m.first_name, c.balance FROM members m "
                       "JOIN coins c ON c.user_id = m.user_id WHERE m.chat_id = ? AND c.balance > 0 "
                       "ORDER BY c.balance DESC LIMIT 10", (chat.id,), "all")
    if not rows:
        await say(update, "Здесь пока ни у кого нет MOGG 😅")
        return True
    await say(update, "💰 <b>Богачи группы</b>\n" + "\n".join(
        f"{i}. {g('mention')(r[0], r[1], r[2])}: <b>{money(int(r[3]))}</b>" for i, r in enumerate(rows, 1)))
    return True


async def battle_offer(update, ctx, chat, user, t: str, bet_tok):
    tgt = g("iris_cmds").get_target(update, chat, t)
    if not tgt:
        await say(update, "Вызови на битву: «Битва 100» ответом на сообщение или «Битва 100 @ник».")
        return True
    if tgt.id == user.id or tgt.id == ctx.bot.id:
        await say(update, "Нужен настоящий соперник 🙂")
        return True
    if not bet_tok:
        await say(update, f"Укажи ставку: <b>Битва 100</b> (от {MIN_BET} до {money(MAX_BET)} MOGG).")
        return True
    bet = min(g("coins_get")(user.id), MAX_BET) if bet_tok in ("все", "всё") else int(bet_tok)
    if bet < MIN_BET or bet > MAX_BET:
        await say(update, f"Ставка в битве: от {MIN_BET} до {money(MAX_BET)} MOGG.")
        return True
    if g("coins_get")(user.id) < bet:
        await say(update, f"Не хватает MOGG. У тебя: {money(g('coins_get')(user.id))}.")
        return True
    _duels[(chat.id, tgt.id)] = (P(user.id, user.username, user.first_name), bet, time.time())
    await say(update, f"⚔️ {mu(user)} вызывает {g('iris_cmds').men(tgt)} на битву за <b>{money(bet)} MOGG</b>!\n"
                      f"Ответ: «Битва да» или «Битва нет» ({DUEL_TIMEOUT // 60} мин).")
    return True


async def battle_answer(update, chat, user, yes: bool):
    offer = _duels.pop((chat.id, user.id), None)
    if not offer or time.time() - offer[2] > DUEL_TIMEOUT:
        await say(update, "Вызовов на битву для тебя нет.")
        return True
    challenger, bet, _ = offer
    if not yes:
        await say(update, f"🏳 {mu(user)} отказался от битвы с {mu(challenger)}.")
        return True
    if not g("coins_spend")(challenger.id, bet):
        await say(update, f"У {mu(challenger)} уже не хватает MOGG, битва отменена.")
        return True
    if not g("coins_spend")(user.id, bet):
        g("coins_add")(challenger.id, bet)
        await say(update, f"{mu(user)}, тебе не хватает MOGG на ставку {money(bet)}. Битва отменена.")
        return True
    winner, loser = random.choice([(challenger, user), (user, challenger)])
    g("coins_add")(winner.id, bet * 2)
    await say(update, f"⚔️ {mu(challenger)} vs {mu(user)}\n🏆 Побеждает {mu(winner)} и забирает <b>{money(bet * 2)} MOGG</b>!")
    return True


# -------------------------------------------------------- для веселья ----
HOROSCOPE = [
    "Звёзды говорят: сегодня лучше луксмаксить, а не спорить.",
    "Сегодня тебе повезёт в играх, но только если не жадничать.",
    "Кто-то из чата хочет тебя моггнуть. Держи ауру.",
    "День подходит для больших решений и маленьких ставок.",
    "Тебя ждёт неожиданный +реп от человека, которого ты не ждал.",
    "Сегодня лучший день, чтобы наконец ответить на старое сообщение.",
    "Осторожно: ограбление возможно, прячь MOGG.",
    "Вселенная одобряет твой следующий мем.",
]
TRUTH = [
    "Правда: какое сообщение в этом чате ты бы удалил, если бы мог?",
    "Правда: кого из чата ты бы взял в команду на выживание?",
    "Правда: какая у тебя самая странная привычка?",
    "Правда: что тебя последнее время смешило больше всего?",
    "Действие: напиши в чат самое старое фото из галереи (без стыдного).",
    "Действие: поменяй аватарку на смешную на час.",
    "Действие: отправь голосовое, где ты поёшь любую песню.",
    "Действие: придумай прозвище для того, кто написал после тебя.",
]
BALL = ["Да ✅", "Нет ❌", "Скорее да", "Скорее нет", "Даже не думай", "Однозначно!", "Спроси позже 🤷",
        "Звёзды говорят «да»", "Шансы малы", "Без сомнений"]


async def horoscope(update, user):
    day = time.strftime("%Y-%m-%d", time.gmtime())
    rnd = random.Random(f"{user.id}-{day}")
    await say(update, f"🔮 <b>Гороскоп для {mu(user)}</b>\n{rnd.choice(HOROSCOPE)}\n"
                      f"Удача сегодня: <b>{rnd.randint(1, 100)}%</b> · Счастливое число: <b>{rnd.randint(1, 99)}</b>")
    return True


# ---------------------------------------------- питомцы и промокоды (miniapp) ----
async def promo_cmd(update, user, code: str) -> bool:
    if not g("MINIAPP_OK"):
        return False
    res = await asyncio.to_thread(g("miniapp").promo_redeem, user.id, code)
    if res.get("error"):
        await say(update, f"🎟 {html.escape(str(res['error']))}")
    else:
        await say(update, f"🎟 Промокод принят: {html.escape(str(res.get('text', '')))}\nБаланс: {money(g('coins_get')(user.id))} MOGG")
    return True


async def pet_cmd(update, user) -> bool:
    if not g("MINIAPP_OK"):
        return False
    path = await asyncio.to_thread(g("miniapp").render_pet_card, user.id)
    if not path:
        await say(update, "У тебя пока нет активного питомца. Яйца и питомцы: приложение → Питомцы 🐾")
        return True
    with open(path, "rb") as fh:
        await update.effective_message.reply_animation(animation=fh)
    return True


# ------------------------------------------------------------- главная ----
BET = r"(\d{1,9}|все)"


async def handle(update, ctx, chat, user, t: str, low: str) -> bool:
    """True — команда распознана и выполнена."""
    ensure()
    res = await nick_cmds(update, ctx, chat, user, t, low)
    if res is not None:
        return res

    if low in ("еще", "ещё", "взять", "хватит", "стоп", "достаточно", "стенд"):
        return await bj_move(update, chat, user, low)

    if re.match(r"(?:монетка|кубы|слоты|казино|рулетка|кнб|блэкджек|блекджек|битва)(?: |$)", low) \
            and not groups.enabled(chat.id, "casino"):
        await say(update, "⛔ В этой группе админ выключил казино и ставки.")
        return True
    if low.startswith("ограбить") and not groups.enabled(chat.id, "rob"):
        await say(update, "⛔ В этой группе ограбления выключены админом.")
        return True

    m = re.fullmatch(r"(?:монетка)(?: (орел|решка))?(?: " + BET + r")?(?: (орел|решка))?", low)
    if m:
        return await coin(update, user, m.group(2), m.group(1) or m.group(3))
    m = re.fullmatch(r"(?:кубы)(?: " + BET + ")?", low)
    if m:
        return await dice(update, user, m.group(1))
    m = re.fullmatch(r"(?:слоты|казино)(?: " + BET + ")?", low)
    if m:
        return await slots(update, user, m.group(1))
    m = re.fullmatch(r"рулетка(?: " + BET + r")?(?: (красное|красный|черное|черный|чет|четное|нечет|нечетное|зеро|\d{1,2}))?", low)
    if m:
        return await roulette(update, user, m.group(1), m.group(2))
    m = re.fullmatch(r"кнб(?: " + BET + r")?(?: (камень|ножницы|бумага))?", low)
    if m:
        return await rps(update, user, m.group(1), m.group(2))
    m = re.fullmatch(r"(?:блэкджек|блекджек)(?: " + BET + ")?", low)
    if m:
        return await bj_start(update, chat, user, m.group(1))

    m = re.fullmatch(r"(?:передать|перевод|перевести) (\d{1,9})(?: @\w{3,})?", low)
    if m:
        return await transfer(update, ctx, chat, user, t, int(m.group(1)))
    m = re.fullmatch(r"битва (да|нет)", low)
    if m:
        return await battle_answer(update, chat, user, m.group(1) == "да")
    m = re.fullmatch(r"битва(?: " + BET + r")?(?: @\w{3,})?", low)
    if m:
        return await battle_offer(update, ctx, chat, user, t, m.group(1))
    if re.fullmatch(r"ограбить(?: @\w{3,})?", low):
        return await rob(update, ctx, chat, user, t)
    if low in ("богачи", "топ богачей", "топ богатых", "богатые", "топ могг", "топ монет"):
        return await rich_top(update, chat)

    m = re.fullmatch(r"(?:промокод|промо|promo) (\S+)", low)
    if m:
        return await promo_cmd(update, user, m.group(1))
    if low == "мой питомец":
        return await pet_cmd(update, user)

    if low == "гороскоп":
        return await horoscope(update, user)
    if low == "правда или действие":
        await say(update, "🎭 " + random.choice(TRUTH))
        return True
    if re.fullmatch(r"(?:магический шар|шар судьбы|8 шар)\s*.*", low):
        await say(update, "🎱 " + random.choice(BALL))
        return True
    return False
