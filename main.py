
import os
import random
import secrets
import hashlib
import logging

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

TOKEN = os.getenv("BOT_TOKEN")

if not TOKEN:
    raise RuntimeError("Не задана переменная BOT_TOKEN")

giveaways = {}
lucky_chances = {}


async def check_admin(update, context):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not message:
        return False, "Не удалось определить чат."

    if chat.type not in ("group", "supergroup"):
        return False, "Команда должна быть отправлена в группе."

    if message.sender_chat and message.sender_chat.id == chat.id:
        return True, "Анонимный администратор."

    if not user:
        return False, "Не удалось определить пользователя."

    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
        return (
            member.status in ("administrator", "creator"),
            f"Ваш статус: {member.status}"
        )
    except Exception as error:
        logger.exception("Admin check failed")
        return False, f"Ошибка: {type(error).__name__}: {error}"


async def checkadmin(update, context):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not message:
        return

    if chat.type not in ("group", "supergroup"):
        await message.reply_text("Отправь команду в группе.")
        return

    if not user:
        await message.reply_text("Не удалось определить пользователя.")
        return

    try:
        member = await context.bot.get_chat_member(chat.id, user.id)

        await message.reply_text(
            "Проверка администратора:\n"
            f"Ваш ID: {user.id}\n"
            f"Чат ID: {chat.id}\n"
            f"Статус: {member.status}"
        )
    except Exception as error:
        await message.reply_text(
            f"Ошибка проверки: {type(error).__name__}: {error}"
        )


async def start(update, context):
    await update.effective_message.reply_text(
        "Привет! Я TricksGiveaway.\n\n"
        "Команды:\n"
        "/checkadmin — проверка администратора\n"
        "/giveaway Приз | Минуты — создать розыгрыш\n"
        "/endgiveaway — завершить розыгрыш\n"
        "/lucky 2 — включить NFT Lucky с шансом 2%\n"
        "/luckystop — выключить Lucky"
    )


async def giveaway_command(update, context):
    message = update.effective_message
    chat = update.effective_chat

    allowed, reason = await check_admin(update, context)

    if not allowed:
        await message.reply_text(
            f"Команда доступна только администраторам группы.\n{reason}"
        )
        return

    raw = message.text.partition(" ")[2].strip()

    if "|" not in raw:
        await message.reply_text("Формат: /giveaway Приз | 5")
        return

    prize, minutes_text = raw.rsplit("|", 1)

    try:
        minutes = int(minutes_text.strip())
    except ValueError:
        await message.reply_text("Укажи время числом.")
        return

    prize = prize.strip()

    if not prize or minutes < 1 or minutes > 10080:
        await message.reply_text("Проверь приз и время.")
        return

    giveaway_id = secrets.token_hex(5)

    giveaways[giveaway_id] = {
        "chat_id": chat.id,
        "prize": prize,
        "participants": set(),
        "active": True,
    }

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "🎉 Участвовать",
                callback_data=f"join:{giveaway_id}"
            )
        ]
    ])

    sent = await message.reply_text(
        f"🎉 РОЗЫГРЫШ НАЧАЛСЯ!\n\n"
        f"Приз: {prize}\n"
        f"Время: {minutes} минут",
        reply_markup=keyboard
    )

    giveaways[giveaway_id]["message_id"] = sent.message_id

    context.job_queue.run_once(
        finish_giveaway_job,
        when=minutes * 60,
        data=giveaway_id,
        name=f"giveaway_{giveaway_id}"
    )


async def join_giveaway(update, context):
    query = update.callback_query
    await query.answer()

    giveaway_id = query.data.split(":", 1)[1]
    giveaway = giveaways.get(giveaway_id)

    if not giveaway or not giveaway["active"]:
        await query.answer("Розыгрыш завершён.", show_alert=True)
        return

    giveaway["participants"].add(query.from_user.id)

    await query.answer(
        "Ты участвуешь в розыгрыше!",
        show_alert=True
    )


async def finish_giveaway_job(context):
    await finish_giveaway(context, context.job.data)


async def finish_giveaway(context, giveaway_id):
    giveaway = giveaways.get(giveaway_id)

    if not giveaway or not giveaway["active"]:
        return

    giveaway["active"] = False
    participants = list(giveaway["participants"])
    chat_id = giveaway["chat_id"]

    try:
        await context.bot.edit_message_reply_markup(
            chat_id=chat_id,
            message_id=giveaway["message_id"],
            reply_markup=None
        )
    except Exception:
        logger.exception("Button removal failed")

    if not participants:
        await context.bot.send_message(
            chat_id,
            f"Розыгрыш завершён. Приз: {giveaway['prize']}\n"
            "Участников нет."
        )
        return

    winner_id = random.choice(participants)

    await context.bot.send_message(
        chat_id,
        f"🏆 РОЗЫГРЫШ ЗАВЕРШЁН!\n\n"
        f"Приз: {giveaway['prize']}\n"
        f"Победитель: <a href=\"tg://user?id={winner_id}\">пользователь</a>\n"
        f"Участников: {len(participants)}",
        parse_mode="HTML"
    )


async def endgiveaway(update, context):
    message = update.effective_message
    chat = update.effective_chat

    allowed, reason = await check_admin(update, context)

    if not allowed:
        await message.reply_text(
            f"Команда доступна только администраторам группы.\n{reason}"
        )
        return

    active = [
        gid for gid, giveaway in giveaways.items()
        if giveaway["chat_id"] == chat.id and giveaway["active"]
    ]

    if not active:
        await message.reply_text("Активных розыгрышей нет.")
        return

    giveaway_id = active[-1]

    for job in context.job_queue.get_jobs_by_name(
        f"giveaway_{giveaway_id}"
    ):
        job.schedule_removal()

    await finish_giveaway(context, giveaway_id)


async def lucky_start(update, context):
    message = update.effective_message
    chat = update.effective_chat

    allowed, reason = await check_admin(update, context)

    if not allowed:
        await message.reply_text(
            f"Команда доступна только администраторам группы.\n{reason}"
        )
        return

    if not context.args:
        await message.reply_text(
            "Укажи шанс от 1 до 5.\nПример: /lucky 2"
        )
        return

    try:
        chance = int(context.args[0])
    except ValueError:
        chance = 0

    if chance < 1 or chance > 5:
        await message.reply_text("Шанс должен быть от 1 до 5.")
        return

    lucky_chances[chat.id] = chance

    await message.reply_text(
        "💎 PREMIUM NFT LUCKY\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        "✨ Розыгрыш NFT активирован!\n\n"
        "🎁 Каждое платное сообщение за Telegram Stars "
        "даёт шанс на победу.\n\n"
        f"🏆 Шанс выиграть NFT: {chance}%\n\n"
        "🍀 Испытай удачу. Возможно, следующий NFT "
        "достанется именно тебе!\n"
        "━━━━━━━━━━━━━━━━━━"
    )


async def lucky_stop(update, context):
    message = update.effective_message
    chat = update.effective_chat

    allowed, reason = await check_admin(update, context)

    if not allowed:
        await message.reply_text(
            f"Команда доступна только администраторам группы.\n{reason}"
        )
        return

    lucky_chances.pop(chat.id, None)

    await message.reply_text(
        "💎 PREMIUM NFT LUCKY\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "⛔ Розыгрыш временно остановлен.\n"
        "━━━━━━━━━━━━━━━━━━"
    )


async def paid_message(update, context):
    message = update.effective_message
    chat = update.effective_chat

    if not message or not chat:
        return

    chance = lucky_chances.get(chat.id)

    if not chance:
        return

    paid_stars = getattr(message, "paid_star_count", 0) or 0

    if paid_stars <= 0:
        return

    user = message.from_user

    if not user or user.is_bot:
        return

    if random.randint(1, 100) <= chance:
        await message.reply_text(
            "👑 PREMIUM NFT WINNER\n"
            "━━━━━━━━━━━━━━━━━━\n\n"
            "🎉 НЕВЕРОЯТНО! У НАС ПОБЕДИТЕЛЬ!\n\n"
            f"💎 Победитель: {user.mention_html()}\n"
            f"⭐ Оплачено: {paid_stars} Stars\n\n"
            "🏆 Удача выбрала тебя!\n"
            "🎁 Твой NFT-приз ждёт тебя!\n\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "✨ CONGRATULATIONS!",
            parse_mode="HTML"
        )


def main():
    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("checkadmin", checkadmin))

    app.add_handler(CommandHandler("giveaway", giveaway_command))
    app.add_handler(CommandHandler("endgiveaway", endgiveaway))

    app.add_handler(CommandHandler("lucky", lucky_start))
    app.add_handler(CommandHandler("luckystart", lucky_start))
    app.add_handler(CommandHandler("luckystop", lucky_stop))

    app.add_handler(
        CallbackQueryHandler(join_giveaway, pattern=r"^join:")
    )

    app.add_handler(
        MessageHandler(filters.ALL, paid_message),
        group=1
    )

    render_url = os.getenv("RENDER_EXTERNAL_URL")
    port = int(os.getenv("PORT", "10000"))

    if render_url:
        webhook_path = hashlib.sha256(
            TOKEN.encode()
        ).hexdigest()

        app.run_webhook(
            listen="0.0.0.0",
            port=port,
            url_path=webhook_path,
            webhook_url=f"{render_url.rstrip('/')}/{webhook_path}",
            secret_token=webhook_path,
            allowed_updates=Update.ALL_TYPES,
        )
    else:
        app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
