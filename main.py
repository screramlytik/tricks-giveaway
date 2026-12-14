
import os
import sqlite3
import random
import logging
import html
import hashlib
from datetime import datetime, timezone

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)

TOKEN = os.environ["BOT_TOKEN"]
DB = "tricks_giveaway.db"


def db():
    return sqlite3.connect(DB)


def setup_db():
    with db() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS giveaways (
                chat_id INTEGER PRIMARY KEY,
                prize TEXT NOT NULL,
                ends_at REAL NOT NULL,
                active INTEGER DEFAULT 1
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS participants (
                chat_id INTEGER,
                user_id INTEGER,
                name TEXT,
                PRIMARY KEY(chat_id, user_id)
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS lucky (
                chat_id INTEGER PRIMARY KEY,
                chance INTEGER NOT NULL,
                active INTEGER DEFAULT 1
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS paid_messages (
                chat_id INTEGER,
                message_id INTEGER,
                PRIMARY KEY(chat_id, message_id)
            )
        """)


async def is_admin(update, context):
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user

    if not message or not chat:
        return False

    # Anonymous administrator sending as the group
    if message.sender_chat and message.sender_chat.id == chat.id:
        return True

    if not user:
        return False

    try:
        member = await context.bot.get_chat_member(
            chat.id, user.id
        )
        return member.status in ("administrator", "creator")
    except Exception:
        logging.exception("Could not check administrator status")
        return False


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "🎁 TricksGiveaway\n\n"
        "Команды для администраторов группы:\n\n"
        "/giveaway Приз | 60 — создать розыгрыш на 60 минут\n"
        "/end — завершить розыгрыш\n"
        "/lucky 3 — Lucky Message с шансом 3%\n"
        "/endlucky — остановить Lucky Message\n\n"
        "Участники нажимают кнопку «Участвовать»."
    )


async def finish_giveaway(context, chat_id):
    with db() as con:
        row = con.execute(
            "SELECT prize FROM giveaways "
            "WHERE chat_id=? AND active=1",
            (chat_id,)
        ).fetchone()

        if not row:
            return

        users = con.execute(
            "SELECT user_id, name FROM participants WHERE chat_id=?",
            (chat_id,)
        ).fetchall()

        con.execute(
            "UPDATE giveaways SET active=0 WHERE chat_id=?",
            (chat_id,)
        )

    for job in context.job_queue.get_jobs_by_name(
        f"giveaway_{chat_id}"
    ):
        if job is not context.job:
            job.schedule_removal()

    prize = html.escape(row[0])

    if not users:
        await context.bot.send_message(
            chat_id,
            f"🎁 Розыгрыш завершён!\nПриз: {prize}\nУчастников нет.",
            parse_mode=ParseMode.HTML
        )
        return

    winner = random.choice(users)
    mention = (
        f'<a href="tg://user?id={winner[0]}">'
        f'{html.escape(winner[1])}</a>'
    )

    await context.bot.send_message(
        chat_id,
        f"🏆 Розыгрыш завершён!\n"
        f"🎁 Приз: {prize}\n"
        f"Победитель: {mention}",
        parse_mode=ParseMode.HTML
    )


async def giveaway_timer(context):
    await finish_giveaway(context, context.job.data)


async def giveaway(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message

    if not await is_admin(update, context):
        await message.reply_text(
            "Команда доступна только администраторам группы."
        )
        return

    raw = message.text.partition(" ")[2]
    parts = raw.split("|", 1)

    if len(parts) != 2:
        await message.reply_text(
            "Формат команды:\n/giveaway Приз | 60"
        )
        return

    prize = parts[0].strip()

    try:
        minutes = int(parts[1].strip())
        if not prize or not 1 <= minutes <= 10080:
            raise ValueError
    except ValueError:
        await message.reply_text(
            "Укажи приз и время от 1 до 10080 минут."
        )
        return

    chat_id = update.effective_chat.id
    ends_at = datetime.now(timezone.utc).timestamp() + minutes * 60

    with db() as con:
        con.execute(
            "INSERT OR REPLACE INTO giveaways "
            "(chat_id, prize, ends_at, active) VALUES (?, ?, ?, 1)",
            (chat_id, prize, ends_at)
        )
        con.execute(
            "DELETE FROM participants WHERE chat_id=?",
            (chat_id,)
        )

    for job in context.job_queue.get_jobs_by_name(
        f"giveaway_{chat_id}"
    ):
        job.schedule_removal()

    context.job_queue.run_once(
        giveaway_timer,
        minutes * 60,
        data=chat_id,
        name=f"giveaway_{chat_id}"
    )

    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton(
            "🎉 Участвовать",
            callback_data="join"
        )
    ]])

    await message.reply_text(
        f"🎁 Розыгрыш начался!\n"
        f"Приз: {html.escape(prize)}\n"
        f"Длительность: {minutes} минут.",
        reply_markup=keyboard,
        parse_mode=ParseMode.HTML
    )


async def join(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    chat_id = query.message.chat_id
    user = query.from_user

    with db() as con:
        active = con.execute(
            "SELECT active FROM giveaways WHERE chat_id=?",
            (chat_id,)
        ).fetchone()

        if not active or not active[0]:
            await query.answer(
                "Розыгрыш уже завершён.",
                show_alert=True
            )
            return

        con.execute(
            "INSERT OR IGNORE INTO participants "
            "(chat_id, user_id, name) VALUES (?, ?, ?)",
            (chat_id, user.id, user.full_name)
        )

        added = con.execute(
            "SELECT changes()"
        ).fetchone()[0]

    await query.answer(
        "Ты участвуешь!" if added else "Ты уже участвуешь!",
        show_alert=True
    )


async def end_giveaway(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        await update.effective_message.reply_text(
            "Только для администраторов."
        )
        return

    chat_id = update.effective_chat.id

    with db() as con:
        row = con.execute(
            "SELECT active FROM giveaways WHERE chat_id=?",
            (chat_id,)
        ).fetchone()

    if not row or not row[0]:
        await update.effective_message.reply_text(
            "Активного розыгрыша нет."
        )
        return

    await finish_giveaway(context, chat_id)


async def lucky_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message

    if not await is_admin(update, context):
        await message.reply_text("Только для администраторов.")
        return

    try:
        chance = int(context.args[0])
        if not 1 <= chance <= 5:
            raise ValueError
    except (ValueError, IndexError):
        await message.reply_text(
            "Формат: /lucky 3\nШанс должен быть от 1 до 5."
        )
        return

    chat_id = update.effective_chat.id

    with db() as con:
        con.execute(
            "INSERT OR REPLACE INTO lucky "
            "(chat_id, chance, active) VALUES (?, ?, 1)",
            (chat_id, chance)
        )

    await message.reply_text(
        f"⭐ Lucky Message запущен!\n"
        f"Шанс выигрыша: {chance}%.\n"
        f"Засчитываются только сообщения, оплаченные Stars."
    )


async def lucky_stop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        await update.effective_message.reply_text(
            "Только для администраторов."
        )
        return

    with db() as con:
        con.execute(
            "UPDATE lucky SET active=0 WHERE chat_id=?",
            (update.effective_chat.id,)
        )

    await update.effective_message.reply_text(
        "Lucky Message остановлен."
    )


async def paid_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message

    if not message or not message.from_user:
        return

    stars = message.paid_star_count or 0

    if stars <= 0:
        return

    chat_id = message.chat_id
    user = message.from_user

    with db() as con:
        campaign = con.execute(
            "SELECT chance FROM lucky "
            "WHERE chat_id=? AND active=1",
            (chat_id,)
        ).fetchone()

        if not campaign:
            return

        con.execute(
            "INSERT OR IGNORE INTO paid_messages "
            "(chat_id, message_id) VALUES (?, ?)",
            (chat_id, message.message_id)
        )

        if con.execute("SELECT changes()").fetchone()[0] == 0:
            return

    chance = campaign[0]

    if random.randint(1, 100) <= chance:
        with db() as con:
            con.execute(
                "UPDATE lucky SET active=0 WHERE chat_id=?",
                (chat_id,)
            )

        mention = (
            f'<a href="tg://user?id={user.id}">'
            f'{html.escape(user.full_name)}</a>'
        )

        await message.reply_text(
            f"🍀 <b>LUCKY MESSAGE!</b>\n"
            f"🏆 Победитель: {mention}\n"
            f"Оплаченное сообщение: {stars} ⭐",
            parse_mode=ParseMode.HTML
        )


async def restore_giveaways(application):
    now = datetime.now(timezone.utc).timestamp()

    with db() as con:
        rows = con.execute(
            "SELECT chat_id, ends_at FROM giveaways WHERE active=1"
        ).fetchall()

    for chat_id, ends_at in rows:
        delay = max(1, ends_at - now)

        application.job_queue.run_once(
            giveaway_timer,
            delay,
            data=chat_id,
            name=f"giveaway_{chat_id}"
        )


async def on_startup(application):
    await restore_giveaways(application)


async def error_handler(update, context):
    logging.error(
        "Bot error",
        exc_info=context.error
    )


def main():
    setup_db()

    app = (
        Application.builder()
        .token(TOKEN)
        .post_init(on_startup)
        .build()
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("giveaway", giveaway))
    app.add_handler(CommandHandler("end", end_giveaway))
    app.add_handler(CommandHandler("lucky", lucky_start))
    app.add_handler(CommandHandler("endlucky", lucky_stop))

    app.add_handler(
        CallbackQueryHandler(join, pattern="^join$")
    )

    app.add_handler(
        MessageHandler(filters.ALL, paid_message)
    )

    app.add_error_handler(error_handler)

    base_url = os.environ["RENDER_EXTERNAL_URL"].rstrip("/")
    port = int(os.environ.get("PORT", "10000"))
    path = hashlib.sha256(TOKEN.encode()).hexdigest()

    app.run_webhook(
        listen="0.0.0.0",
        port=port,
        url_path=path,
        webhook_url=f"{base_url}/{path}",
        secret_token=path,
        allowed_updates=Update.ALL_TYPES
    )


if __name__ == "__main__":
    main()
