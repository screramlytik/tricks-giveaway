
import os
import sqlite3
import random
import logging
from datetime import datetime, timedelta, timezone

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, ContextTypes, filters
)

TOKEN = os.getenv("BOT_TOKEN")
DB = "giveaways.db"

logging.basicConfig(level=logging.INFO)
db = sqlite3.connect(DB, check_same_thread=False)
db.execute("""CREATE TABLE IF NOT EXISTS participants (
    chat_id INTEGER, giveaway_id INTEGER, user_id INTEGER,
    PRIMARY KEY(chat_id, giveaway_id, user_id)
)""")
db.execute("""CREATE TABLE IF NOT EXISTS paid_messages (
    chat_id INTEGER, message_id INTEGER,
    PRIMARY KEY(chat_id, message_id)
)""")
db.commit()

giveaways = {}
lucky = {}


async def is_admin(update, context):
    member = await context.bot.get_chat_member(
        update.effective_chat.id, update.effective_user.id
    )
    return member.status in ("administrator", "creator")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🎁 TricksGiveaway готов!\n\n"
        "Добавь меня в группу и выдай права администратора.\n"
        "Команды для администраторов:\n"
        "/giveaway Приз | 60\n"
        "/end — завершить обычный розыгрыш\n"
        "/lucky 3 — шанс выигрыша 3% за платное сообщение\n"
        "/endlucky — остановить Lucky Message"
    )


async def new_giveaway(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        return

    text = " ".join(context.args)
    if "|" not in text:
        await update.message.reply_text(
            "Формат: /giveaway Название приза | минуты\n"
            "Например: /giveaway Telegram Gift | 60"
        )
        return

    prize, minutes = text.rsplit("|", 1)
    try:
        minutes = int(minutes.strip())
        if minutes < 1:
            raise ValueError
    except ValueError:
        await update.message.reply_text("Укажи длительность в минутах.")
        return

    chat_id = update.effective_chat.id
    giveaway_id = update.message.message_id
    end_time = datetime.now(timezone.utc) + timedelta(minutes=minutes)

    giveaways[chat_id] = {
        "id": giveaway_id, "prize": prize.strip(),
        "end": end_time
    }

    keyboard = [[InlineKeyboardButton(
        "🎁 Участвовать", callback_data=f"join:{giveaway_id}"
    )]]

    msg = await update.message.reply_text(
        f"🎉 РОЗЫГРЫШ НАЧАЛСЯ!\n\n"
        f"Приз: {prize.strip()}\n"
        f"Участников: 0\n"
        f"Завершение: {end_time.strftime('%H:%M UTC')}",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )
    giveaways[chat_id]["message_id"] = msg.message_id

    context.job_queue.run_once(
        finish_giveaway, minutes * 60,
        data={"chat_id": chat_id, "giveaway_id": giveaway_id},
        name=f"giveaway_{chat_id}"
    )


async def join_giveaway(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    chat_id = query.message.chat_id
    user_id = query.from_user.id
    giveaway_id = int(query.data.split(":")[1])

    current = giveaways.get(chat_id)
    if not current or current["id"] != giveaway_id:
        await query.answer("Розыгрыш уже завершён.", show_alert=True)
        return

    try:
        db.execute(
            "INSERT INTO participants VALUES (?, ?, ?)",
            (chat_id, giveaway_id, user_id)
        )
        db.commit()
    except sqlite3.IntegrityError:
        await query.answer("Ты уже участвуешь!", show_alert=True)
        return

    count = db.execute(
        "SELECT COUNT(*) FROM participants WHERE chat_id=? AND giveaway_id=?",
        (chat_id, giveaway_id)
    ).fetchone()[0]

    await query.edit_message_text(
        f"🎉 РОЗЫГРЫШ!\n\nПриз: {current['prize']}\n"
        f"Участников: {count}\n"
        f"Завершение: {current['end'].strftime('%H:%M UTC')}",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("🎁 Участвовать", callback_data=f"join:{giveaway_id}")
        ]])
    )


async def finish_giveaway(context: ContextTypes.DEFAULT_TYPE):
    data = context.job.data
    chat_id = data["chat_id"]
    giveaway_id = data["giveaway_id"]
    current = giveaways.get(chat_id)

    if not current or current["id"] != giveaway_id:
        return

    rows = db.execute(
        "SELECT user_id FROM participants WHERE chat_id=? AND giveaway_id=?",
        (chat_id, giveaway_id)
    ).fetchall()

    if rows:
        winner = random.choice(rows)[0]
        result = f"🏆 Победитель: <a href='tg://user?id={winner}'>победитель</a>!"
    else:
        result = "Участников не было — победитель не определён."

    await context.bot.send_message(
        chat_id,
        f"🎊 РОЗЫГРЫШ ЗАВЕРШЁН!\nПриз: {current['prize']}\n{result}",
        parse_mode="HTML"
    )
    giveaways.pop(chat_id, None)


async def end_giveaway(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        return
    chat_id = update.effective_chat.id
    current = giveaways.get(chat_id)
    if not current:
        await update.message.reply_text("Активного розыгрыша нет.")
        return

    for job in context.job_queue.get_jobs_by_name(f"giveaway_{chat_id}"):
        job.schedule_removal()

    await finish_giveaway(
        type("JobContext", (), {"job": type("Job", (), {
            "data": {"chat_id": chat_id, "giveaway_id": current["id"]}
        })()})()
    )


async def start_lucky(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        return
    try:
        chance = int(context.args[0])
        if not 1 <= chance <= 5:
            raise ValueError
    except (ValueError, IndexError):
        await update.message.reply_text("Формат: /lucky 3 (от 1 до 5%)")
        return

    lucky[update.effective_chat.id] = chance
    await update.message.reply_text(
        f"🍀 Lucky Message включён!\n"
        f"Шанс выигрыша за каждое платное сообщение: {chance}%.\n"
        f"Бесплатные сообщения не учитываются."
    )


async def stop_lucky(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        return
    lucky.pop(update.effective_chat.id, None)
    await update.message.reply_text("Lucky Message остановлен.")


async def paid_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    chat_id = update.effective_chat.id
    chance = lucky.get(chat_id)

    if not chance or not message or not message.paid_star_count:
        return

    try:
        db.execute(
            "INSERT INTO paid_messages VALUES (?, ?)",
            (chat_id, message.message_id)
        )
        db.commit()
    except sqlite3.IntegrityError:
        return

    if random.random() < chance / 100:
        lucky.pop(chat_id, None)
        user = message.from_user
        name = user.full_name if user else "Участник"
        await message.reply_text(
            f"🍀🎉 ПОБЕДИТЕЛЬ LUCKY MESSAGE!\n"
            f"{name} выиграл! Поздравляем!"
        )


def main():
    if not TOKEN:
        raise RuntimeError("Добавь BOT_TOKEN в Environment Variables")

    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("giveaway", new_giveaway))
    app.add_handler(CommandHandler("end", end_giveaway))
    app.add_handler(CommandHandler("lucky", start_lucky))
    app.add_handler(CommandHandler("endlucky", stop_lucky))
    app.add_handler(CallbackQueryHandler(join_giveaway, pattern=r"^join:"))
    app.add_handler(MessageHandler(filters.ALL, paid_message))
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
