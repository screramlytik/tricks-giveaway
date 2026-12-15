
import os
import re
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

# Данные хранятся в памяти процесса.
# При перезапуске Render они сбрасываются.
giveaways = {}
lucky_chances = {}


def get_chat_and_user(update):
    return update.effective_chat, update.effective_user


async def check_admin(update, context):
    chat, user = get_chat_and_user(update)
    message = update.effective_message

    if not chat or not message:
        return False, "Не удалось определить чат."

    if chat.type not in ("group", "supergroup"):
        return False, "Команда должна быть отправлена в группе."

    # Анонимный администратор отправляет сообщение от имени группы.
    if message.sender_chat and message.sender_chat.id == chat.id:
        return True, "Анонимный администратор группы."

    if not user:
        return False, "Не удалось определить отправителя."

    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
        is_admin = member.status in ("administrator", "creator")
        return is_admin, f"Ваш статус: {member.status}"

    except Exception as error:
        logger.exception("Admin check failed")
        return False, f"Ошибка Telegram: {type(error).__name__}: {error}"


async def checkadmin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat, user = get_chat_and_user(update)
    message = update.effective_message

    if not chat or not message:
        return

    if chat.type not in ("group", "supergroup"):
        await message.reply_text("Отправь /checkadmin в самой группе.")
        return

    if message.sender_chat and message.sender_chat.id == chat.id:
        await message.reply_text(
            f"Чат ID: {chat.id}\n"
            "Команда отправлена от имени группы."
        )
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
            f"Тип чата: {chat.type}\n"
            f"Статус: {member.status}\n"
            f"Имя: {user.full_name}"
        )

    except Exception as error:
        logger.exception("Diagnostic failed")
        await message.reply_text(
            "Ошибка проверки администратора:\n"
            f"{type(error).__name__}: {error}"
        )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "Привет! Я бот для розыгрышей TricksGiveaway.\n\n"
        "Команды:\n"
        "/checkadmin — проверить права администратора\n"
        "/giveaway Приз | Минуты — создать розыгрыш\n"
        "/endgiveaway — завершить розыгрыш\n"
        "/luckystart 1 — включить Lucky Message с шансом 1%\n"
        "/luckystop — выключить Lucky Message"
    )


async def giveaway_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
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
            "Формат:\n/giveaway Приз | Минуты\n\n"
            "Пример:\n/giveaway 100 Stars | 5"
        )
        return

    raw = message.text.partition(" ")[2].strip()

    if "|" not in raw:
        await message.reply_text(
            "Используй формат:\n/giveaway Приз | 5"
        )
        return

    prize, minutes_text = raw.rsplit("|", 1)
    prize = prize.strip()

    try:
        minutes = int(minutes_text.strip())
    except ValueError:
        await message.reply_text("Время должно быть числом минут.")
        return

    if not prize or minutes < 1 or minutes > 10080:
        await message.reply_text(
            "Укажи приз и время от 1 до 10080 минут."
        )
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
        f"Время: {minutes} мин.\n\n"
        "Нажимай кнопку ниже, чтобы участвовать!",
        reply_markup=keyboard
    )

    giveaways[giveaway_id]["message_id"] = sent.message_id

    context.job_queue.run_once(
        finish_giveaway_job,
        when=minutes * 60,
        data=giveaway_id,
        name=f"giveaway_{giveaway_id}"
    )


async def join_giveaway(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    query = update.callback_query
    await query.answer()

    giveaway_id = query.data.split(":", 1)[1]
    giveaway = giveaways.get(giveaway_id)

    if not giveaway or not giveaway["active"]:
        await query.answer(
            "Этот розыгрыш уже завершён.",
            show_alert=True
        )
        return

    if query.message.chat.id != giveaway["chat_id"]:
        return

    user = query.from_user
    giveaway["participants"].add(user.id)

    await query.answer(
        "Ты участвуешь в розыгрыше!",
        show_alert=True
    )


async def finish_giveaway_job(
    context: ContextTypes.DEFAULT_TYPE
):
    giveaway_id = context.job.data
    await finish_giveaway(context, giveaway_id)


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
        logger.exception("Could not remove giveaway button")

    if not participants:
        await context.bot.send_message(
            chat_id=chat_id,
            text=(
                f"Розыгрыш завершён.\n"
                f"Приз: {giveaway['prize']}\n"
                "Участников нет."
            )
        )
        return

    winner_id = random.choice(participants)

    await context.bot.send_message(
        chat_id=chat_id,
        text=(
            "🏆 РОЗЫГРЫШ ЗАВЕРШЁН!\n\n"
            f"Приз: {giveaway['prize']}\n"
            f"Победитель: <a href=\"tg://user?id={winner_id}\">пользователь</a>\n"
            f"Участников: {len(participants)}\n\n"
            "Поздравляем!"
        ),
        parse_mode="HTML"
    )


async def endgiveaway(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    message = update.effective_message
    chat = update.effective_chat

    allowed, reason = await check_admin(update, context)

    if not allowed:
        await message.reply_text(
            f"Команда доступна только администраторам группы.\n{reason}"
        )
        return

    active = [
        giveaway_id
        for giveaway_id, giveaway in giveaways.items()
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


async def luckystart(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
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
            "Укажи шанс от 1 до 5.\nПример: /luckystart 2"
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
        f"🍀 Lucky Message включён!\n"
        f"Шанс выигрыша: {chance}%\n\n"
        "Засчитываются только сообщения, для которых Telegram "
        "передал информацию об оплате Stars."
    )


async def luckystop(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    message = update.effective_message
    chat = update.effective_chat

    allowed, reason = await check_admin(update, context)

    if not allowed:
        await message.reply_text(
            f"Команда доступна только администраторам группы.\n{reason}"
        )
        return

    lucky_chances.pop(chat.id, None)
    await message.reply_text("Lucky Message выключен.")


async def paid_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    message = update.effective_message
    chat = update.effective_chat

    if not message or not chat:
        return

    chance = lucky_chances.get(chat.id)
    if not chance:
        return

    # Telegram должен передать количество оплаченных Stars.
    paid_stars = getattr(message, "paid_star_count", 0) or 0

    if paid_stars <= 0:
        return

    user = message.from_user
    if not user or user.is_bot:
        return

    if random.randint(1, 100) <= chance:
        await message.reply_text(
            "🍀 ПОБЕДА В LUCKY MESSAGE!\n\n"
            f"Победитель: {user.mention_html()}\n"
            f"Оплачено Stars: {paid_stars}\n\n"
            "Поздравляем!",
            parse_mode="HTML"
        )


def main():
    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("checkadmin", checkadmin))
    app.add_handler(CommandHandler("giveaway", giveaway_command))
    app.add_handler(CommandHandler("endgiveaway", endgiveaway))
    app.add_handler(CommandHandler("luckystart", luckystart))
    app.add_handler(CommandHandler("luckystop", luckystop))

    app.add_handler(
        CallbackQueryHandler(join_giveaway, pattern=r"^join:")
    )

    # Отдельная группа обработчиков для сообщений, включая платные.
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
