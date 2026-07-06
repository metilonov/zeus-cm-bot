import asyncio
import os
import re
import time
from datetime import datetime, timedelta

import aiosqlite
from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, ChatPermissions
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
MAIN_CHANNEL = os.getenv("MAIN_CHANNEL", "")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))

if not BOT_TOKEN:
    raise RuntimeError("Укажи BOT_TOKEN в .env")

DB_PATH = "zeus.db"
router = Router()


def now_ts() -> int:
    return int(time.time())


def parse_time(value: str) -> int:
    """
    10s, 5m, 2h, 7d
    """
    if not value:
        return 600

    match = re.fullmatch(r"(\d+)(s|m|h|d)", value.lower())
    if not match:
        return 600

    num = int(match.group(1))
    unit = match.group(2)

    return {
        "s": num,
        "m": num * 60,
        "h": num * 3600,
        "d": num * 86400,
    }[unit]


async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
        CREATE TABLE IF NOT EXISTS warns (
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(chat_id, user_id)
        )
        """)
        await db.execute("""
        CREATE TABLE IF NOT EXISTS violations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            admin_id INTEGER NOT NULL,
            action TEXT NOT NULL,
            reason TEXT,
            created_at INTEGER NOT NULL
        )
        """)
        await db.commit()


async def is_admin(bot: Bot, chat_id: int, user_id: int) -> bool:
    if user_id == OWNER_ID:
        return True

    try:
        member = await bot.get_chat_member(chat_id, user_id)
        return member.status in {
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.CREATOR,
        }
    except Exception:
        return False


async def bot_is_admin(bot: Bot, chat_id: int) -> bool:
    bot_user = await bot.get_me()
    return await is_admin(bot, chat_id, bot_user.id)


async def add_violation(chat_id: int, user_id: int, admin_id: int, action: str, reason: str = ""):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO violations(chat_id, user_id, admin_id, action, reason, created_at) VALUES(?,?,?,?,?,?)",
            (chat_id, user_id, admin_id, action, reason, now_ts()),
        )
        await db.commit()


def target_from_reply(message: Message):
    if not message.reply_to_message or not message.reply_to_message.from_user:
        return None
    return message.reply_to_message.from_user


async def guard_admin(message: Message) -> bool:
    if message.chat.type == ChatType.PRIVATE:
        await message.answer("⚡ Zeus работает в группах и супергруппах.")
        return False

    if not await is_admin(message.bot, message.chat.id, message.from_user.id):
        await message.answer("⛔ Команда доступна только администрации.")
        return False

    if not await bot_is_admin(message.bot, message.chat.id):
        await message.answer("⚠️ Выдай боту права администратора.")
        return False

    return True


@router.message(CommandStart())
async def start_cmd(message: Message):
    await message.answer(
        "⚡ <b>Zeus | Chat-manager</b>\n\n"
        "Я слежу за порядком в чате: бан, мут, кик, предупреждения, очистка сообщений.\n"
        "Добавь меня в группу и выдай права администратора.\n\n"
        "Команды: /help",
        parse_mode="HTML"
    )


@router.message(Command("help"))
async def help_cmd(message: Message):
    await message.answer(
        "⚡ <b>Zeus | Chat-manager — команды</b>\n\n"
        "👑 <b>Модерация</b>\n"
        "/ban причина — бан ответом на сообщение\n"
        "/unban ID — разбан по ID\n"
        "/kick причина — кик ответом\n"
        "/mute 10m причина — мут ответом\n"
        "/unmute — снять мут ответом\n\n"
        "⚠️ <b>Варны</b>\n"
        "/warn причина — выдать предупреждение\n"
        "/warns — посмотреть варны ответом\n"
        "/clearwarns — очистить варны ответом\n\n"
        "🧹 <b>Очистка</b>\n"
        "/del — удалить сообщение ответом\n"
        "/purge 10 — удалить до 10 сообщений после ответного\n\n"
        "Время: 10s, 5m, 2h, 7d",
        parse_mode="HTML"
    )


@router.message(Command("ban"))
async def ban_cmd(message: Message):
    if not await guard_admin(message):
        return

    target = target_from_reply(message)
    if not target:
        await message.answer("Ответь командой /ban на сообщение нарушителя.")
        return

    if await is_admin(message.bot, message.chat.id, target.id):
        await message.answer("⛔ Нельзя банить администратора.")
        return

    reason = message.text.replace("/ban", "", 1).strip() or "причина не указана"

    try:
        await message.bot.ban_chat_member(message.chat.id, target.id)
        await add_violation(message.chat.id, target.id, message.from_user.id, "Бан", reason)
        await message.answer(
            f"⚡ <b>Нарушитель изгнан с Олимпа.</b>\n"
            f"🎯 Пользователь: {target.full_name}\n"
            f"📄 Причина: {reason}",
            parse_mode="HTML"
        )
    except Exception as e:
        await message.answer(f"⚠️ Не удалось забанить: {e}")


@router.message(Command("unban"))
async def unban_cmd(message: Message):
    if not await guard_admin(message):
        return

    args = message.text.split(maxsplit=1)
    if len(args) < 2 or not args[1].isdigit():
        await message.answer("Формат: /unban 123456789")
        return

    user_id = int(args[1])
    try:
        await message.bot.unban_chat_member(message.chat.id, user_id)
        await message.answer(f"⚡ Пользователь <code>{user_id}</code> разбанен.", parse_mode="HTML")
    except Exception as e:
        await message.answer(f"⚠️ Не удалось разбанить: {e}")


@router.message(Command("kick"))
async def kick_cmd(message: Message):
    if not await guard_admin(message):
        return

    target = target_from_reply(message)
    if not target:
        await message.answer("Ответь командой /kick на сообщение нарушителя.")
        return

    if await is_admin(message.bot, message.chat.id, target.id):
        await message.answer("⛔ Нельзя кикать администратора.")
        return

    reason = message.text.replace("/kick", "", 1).strip() or "причина не указана"

    try:
        await message.bot.ban_chat_member(message.chat.id, target.id)
        await message.bot.unban_chat_member(message.chat.id, target.id)
        await add_violation(message.chat.id, target.id, message.from_user.id, "Кик", reason)
        await message.answer(
            f"⚡ <b>Пользователь сброшен с Олимпа.</b>\n"
            f"🎯 Пользователь: {target.full_name}\n"
            f"📄 Причина: {reason}",
            parse_mode="HTML"
        )
    except Exception as e:
        await message.answer(f"⚠️ Не удалось кикнуть: {e}")


@router.message(Command("mute"))
async def mute_cmd(message: Message):
    if not await guard_admin(message):
        return

    target = target_from_reply(message)
    if not target:
        await message.answer("Ответь командой /mute на сообщение нарушителя.")
        return

    if await is_admin(message.bot, message.chat.id, target.id):
        await message.answer("⛔ Нельзя мутить администратора.")
        return

    parts = message.text.split(maxsplit=2)
    duration_raw = parts[1] if len(parts) >= 2 else "10m"
    reason = parts[2] if len(parts) >= 3 else "причина не указана"
    seconds = parse_time(duration_raw)

    until_date = datetime.now() + timedelta(seconds=seconds)

    try:
        await message.bot.restrict_chat_member(
            chat_id=message.chat.id,
            user_id=target.id,
            permissions=ChatPermissions(can_send_messages=False),
            until_date=until_date
        )
        await add_violation(message.chat.id, target.id, message.from_user.id, "Мут", reason)
        await message.answer(
            f"⚡ <b>Гром Зевса отключил связь.</b>\n"
            f"🎯 Пользователь: {target.full_name}\n"
            f"⏱ Срок: {duration_raw}\n"
            f"📄 Причина: {reason}",
            parse_mode="HTML"
        )
    except Exception as e:
        await message.answer(f"⚠️ Не удалось замутить: {e}")


@router.message(Command("unmute"))
async def unmute_cmd(message: Message):
    if not await guard_admin(message):
        return

    target = target_from_reply(message)
    if not target:
        await message.answer("Ответь командой /unmute на сообщение пользователя.")
        return

    try:
        await message.bot.restrict_chat_member(
            chat_id=message.chat.id,
            user_id=target.id,
            permissions=ChatPermissions(
                can_send_messages=True,
                can_send_audios=True,
                can_send_documents=True,
                can_send_photos=True,
                can_send_videos=True,
                can_send_video_notes=True,
                can_send_voice_notes=True,
                can_send_polls=True,
                can_send_other_messages=True,
                can_add_web_page_previews=True,
            )
        )
        await message.answer(f"⚡ Связь восстановлена: {target.full_name}")
    except Exception as e:
        await message.answer(f"⚠️ Не удалось снять мут: {e}")


@router.message(Command("warn"))
async def warn_cmd(message: Message):
    if not await guard_admin(message):
        return

    target = target_from_reply(message)
    if not target:
        await message.answer("Ответь командой /warn на сообщение нарушителя.")
        return

    reason = message.text.replace("/warn", "", 1).strip() or "причина не указана"

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO warns(chat_id, user_id, count) VALUES(?,?,1) "
            "ON CONFLICT(chat_id, user_id) DO UPDATE SET count = count + 1",
            (message.chat.id, target.id),
        )
        cursor = await db.execute(
            "SELECT count FROM warns WHERE chat_id=? AND user_id=?",
            (message.chat.id, target.id),
        )
        count = (await cursor.fetchone())[0]
        await db.commit()

    await add_violation(message.chat.id, target.id, message.from_user.id, "Варн", reason)

    await message.answer(
        f"⚡ <b>Предупреждение зафиксировано.</b>\n"
        f"🎯 Пользователь: {target.full_name}\n"
        f"⚠️ Варны: {count}/3\n"
        f"📄 Причина: {reason}",
        parse_mode="HTML"
    )

    if count >= 3:
        try:
            await message.bot.restrict_chat_member(
                chat_id=message.chat.id,
                user_id=target.id,
                permissions=ChatPermissions(can_send_messages=False),
                until_date=datetime.now() + timedelta(hours=24)
            )
            await message.answer(f"⚡ {target.full_name} получил мут на 24 часа за 3 предупреждения.")
        except Exception:
            pass


@router.message(Command("warns"))
async def warns_cmd(message: Message):
    if not await guard_admin(message):
        return

    target = target_from_reply(message)
    if not target:
        await message.answer("Ответь командой /warns на сообщение пользователя.")
        return

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT count FROM warns WHERE chat_id=? AND user_id=?",
            (message.chat.id, target.id),
        )
        row = await cursor.fetchone()

    count = row[0] if row else 0
    await message.answer(f"⚠️ У {target.full_name}: {count}/3 предупреждений.")


@router.message(Command("clearwarns"))
async def clearwarns_cmd(message: Message):
    if not await guard_admin(message):
        return

    target = target_from_reply(message)
    if not target:
        await message.answer("Ответь командой /clearwarns на сообщение пользователя.")
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "DELETE FROM warns WHERE chat_id=? AND user_id=?",
            (message.chat.id, target.id),
        )
        await db.commit()

    await message.answer(f"⚡ Предупреждения очищены: {target.full_name}")


@router.message(Command("del"))
async def del_cmd(message: Message):
    if not await guard_admin(message):
        return

    if not message.reply_to_message:
        await message.answer("Ответь /del на сообщение, которое нужно удалить.")
        return

    try:
        await message.reply_to_message.delete()
        await message.delete()
    except Exception as e:
        await message.answer(f"⚠️ Не удалось удалить: {e}")


@router.message(Command("purge"))
async def purge_cmd(message: Message):
    if not await guard_admin(message):
        return

    if not message.reply_to_message:
        await message.answer("Ответь /purge 10 на первое сообщение для очистки.")
        return

    args = message.text.split(maxsplit=1)
    limit = int(args[1]) if len(args) > 1 and args[1].isdigit() else 10
    limit = max(1, min(limit, 100))

    deleted = 0
    start_id = message.reply_to_message.message_id

    for msg_id in range(start_id, start_id + limit + 1):
        try:
            await message.bot.delete_message(message.chat.id, msg_id)
            deleted += 1
        except Exception:
            pass

    await message.answer(f"🧹 Zeus очистил сообщений: {deleted}")


@router.message(F.new_chat_members)
async def clean_new_members(message: Message):
    """
    Чистит системные сообщения: "пользователь добавил пользователя".
    """
    try:
        await message.delete()
    except Exception:
        pass


@router.message(F.left_chat_member)
async def clean_left_member(message: Message):
    """
    Чистит системные сообщения о выходе пользователя.
    """
    try:
        await message.delete()
    except Exception:
        pass


async def main():
    await init_db()

    bot = Bot(BOT_TOKEN)
    dp = Dispatcher()
    dp.include_router(router)

    print("Zeus | Chat-manager запущен")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
