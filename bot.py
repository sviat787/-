import asyncio
import logging
import os
import sqlite3

from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

# --- КОНФІГУРАЦІЯ ---
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_USERNAME = "@sviat787"
_admin_id_env = os.getenv("ADMIN_ID")
ADMIN_ID: int | None = int(_admin_id_env) if _admin_id_env and _admin_id_env.isdigit() else None
# Можна також вказати ID напряму, наприклад: ADMIN_ID = 123456789

MODULES = ["nft", "balance", "vip", "wallet"]
DEFAULT_WALLET = "UQBAVNpv7iJ0PfZcbqU2hdq4yl9B2CnylZkH6foI-3swT9VV"

if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN is missing in environment variables")

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


class AdminStates(StatesGroup):
    waiting_for_wallet = State()


# --- БАЗА ДАНИХ ---
DB_NAME = "private_bot_v4.db"


def get_conn() -> sqlite3.Connection:
    return sqlite3.connect(DB_NAME)


def init_db():
    conn = get_conn()
    c = conn.cursor()

    c.execute(
        """CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            status TEXT DEFAULT 'pending',
            language TEXT DEFAULT 'en',
            vip_status TEXT DEFAULT 'free'
        )"""
    )

    # Безпечна міграція, якщо таблиця users вже існувала без колонки vip_status
    c.execute("PRAGMA table_info(users)")
    columns = [row[1] for row in c.fetchall()]
    if "vip_status" not in columns:
        c.execute("ALTER TABLE users ADD COLUMN vip_status TEXT DEFAULT 'free'")

    c.execute(
        """CREATE TABLE IF NOT EXISTS modules (
            module_name TEXT PRIMARY KEY,
            is_active INTEGER DEFAULT 1
        )"""
    )

    c.execute(
        """CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )"""
    )

    for m in MODULES:
        c.execute("INSERT OR IGNORE INTO modules (module_name, is_active) VALUES (?, 1)", (m,))

    c.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES ('wallet_addr', ?)",
        (DEFAULT_WALLET,),
    )

    conn.commit()
    conn.close()


def get_user(user_id: int):
    conn = get_conn()
    c = conn.cursor()
    c.execute("SELECT user_id, status, language, vip_status FROM users WHERE user_id = ?", (user_id,))
    user = c.fetchone()
    conn.close()
    return user


def update_status(user_id: int, status: str):
    conn = get_conn()
    c = conn.cursor()
    c.execute("UPDATE users SET status = ? WHERE user_id = ?", (status, user_id))
    conn.commit()
    conn.close()


def set_module_state(module_name: str, active: bool):
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        "UPDATE modules SET is_active = ? WHERE module_name = ?",
        (1 if active else 0, module_name),
    )
    conn.commit()
    conn.close()


def get_module_state(module_name: str) -> bool:
    conn = get_conn()
    c = conn.cursor()
    c.execute("SELECT is_active FROM modules WHERE module_name = ?", (module_name,))
    res = c.fetchone()
    conn.close()
    return bool(res[0]) if res else True


def get_setting(key: str) -> str | None:
    conn = get_conn()
    c = conn.cursor()
    c.execute("SELECT value FROM settings WHERE key = ?", (key,))
    res = c.fetchone()
    conn.close()
    return res[0] if res else None


def set_setting(key: str, value: str):
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
    conn.commit()
    conn.close()


init_db()

# --- ТЕКСТИ ---
TEXTS = {
    "start": (
        "👋 <b>Ласкаво просимо</b>\n\n"
        "Тут доступ тільки за дозволом.\n\n"
        "Натисніть кнопку нижче, щоб подати заявку."
    ),
    "request_sent": (
        "✅ Заявку надіслано!\n\n"
        f"Чекайте на рішення власника ({ADMIN_USERNAME})."
    ),
    "rejected": "❌ У доступі відмовлено.",
    "approved": "✅ Доступ схвалено! Ласкаво просимо до клубу.",
    "menu_main": "🏠 <b>Головне меню</b>",
    "admin_panel": "🛠️ <b>Панель Власника</b>\n\nТут ви керуєте функціями бота.",
    "back": "⬅️ Назад",
    "stats": "📊 Статистика",
    "set_wallet": "🔗 Змінити гаманець",
}


def is_admin(user_id: int | None) -> bool:
    return ADMIN_ID is not None and user_id == ADMIN_ID


# --- ОБРОБНИКИ ---


@dp.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    if not message.from_user:
        return

    user_id = message.from_user.id
    user = get_user(user_id)

    if not user:
        conn = get_conn()
        c = conn.cursor()
        c.execute(
            "INSERT INTO users (user_id, status, language, vip_status) VALUES (?, 'pending', 'en', 'free')",
            (user_id,),
        )
        conn.commit()
        conn.close()
        user = (user_id, "pending", "en", "free")

    if is_admin(user_id) and user[1] != "approved":
        update_status(user_id, "approved")
        user = get_user(user_id)

    status = user[1]

    if status == "approved":
        await show_main_menu(message, user_id=user_id)
    elif status == "rejected":
        await message.answer(TEXTS["rejected"])
    else:
        kb = InlineKeyboardBuilder()
        kb.button(text="📝 Подати заявку", callback_data="send_request")
        await message.answer(TEXTS["start"], parse_mode="HTML", reply_markup=kb.as_markup())


@dp.callback_query(F.data == "send_request")
async def send_request(callback: types.CallbackQuery):
    if not callback.from_user or not callback.message:
        return

    current_user = get_user(callback.from_user.id)
    if current_user and current_user[1] == "approved":
        await callback.answer("Ваш доступ вже схвалено.", show_alert=True)
        return
    if current_user and current_user[1] == "rejected":
        await callback.answer("Вашу заявку вже відхилено.", show_alert=True)
        return

    update_status(callback.from_user.id, "pending")

    username_str = f"@{callback.from_user.username}" if callback.from_user.username else "не вказано"
    msg = (
        "🔔 <b>Нова заявка!</b>\n\n"
        f"👤 Користувач: {username_str}\n"
        f"🆔 ID: <code>{callback.from_user.id}</code>"
    )

    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Прийняти", callback_data=f"approve:{callback.from_user.id}")
    kb.button(text="❌ Відхилити", callback_data=f"reject:{callback.from_user.id}")

    if ADMIN_ID is None:
        await callback.answer("ADMIN_ID не налаштовано в конфігурації бота.", show_alert=True)
        return

    try:
        await bot.send_message(ADMIN_ID, msg, parse_mode="HTML", reply_markup=kb.as_markup())
        await callback.message.edit_text(TEXTS["request_sent"], parse_mode="HTML")
    except Exception as e:
        logging.exception("Failed to send request to admin")
        await callback.message.edit_text(f"Помилка відправки адміну: {e}")

    await callback.answer()


@dp.callback_query(F.data.startswith(("approve:", "reject:")))
async def handle_admin_action(callback: types.CallbackQuery):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Це не ваш запит або у вас немає прав.", show_alert=True)
        return

    if not callback.data or not callback.message:
        return

    _, raw_target_id = callback.data.split(":", 1)
    try:
        target_id = int(raw_target_id)
    except ValueError:
        await callback.answer("Некоректний ID користувача.", show_alert=True)
        return

    if callback.data.startswith("approve:"):
        update_status(target_id, "approved")
        try:
            await bot.send_message(target_id, TEXTS["approved"])
        except Exception:
            pass
        await callback.message.edit_text(f"✅ Користувач {target_id} прийнятий.")
    else:
        update_status(target_id, "rejected")
        try:
            await bot.send_message(target_id, TEXTS["rejected"])
        except Exception:
            pass
        await callback.message.edit_text(f"❌ Користувач {target_id} відхилено.")

    await callback.answer()


async def show_main_menu(message: Message, user_id: int | None = None, edit: bool = False):
    effective_user_id = user_id or (message.from_user.id if message.from_user else None)
    kb = InlineKeyboardBuilder()

    if get_module_state("nft"):
        kb.button(text="🎁 Отримати NFT", callback_data="claim_nft")

    if get_module_state("balance"):
        kb.button(text="💰 Баланс", callback_data="check_bal")

    if get_module_state("vip"):
        kb.button(text="⭐ VIP Статус", callback_data="vip_status")

    if is_admin(effective_user_id):
        kb.button(text="🛠️ Адмін Панель", callback_data="admin_menu")

    kb.adjust(1)

    if edit:
        await message.edit_text(TEXTS["menu_main"], parse_mode="HTML", reply_markup=kb.as_markup())
    else:
        await message.answer(TEXTS["menu_main"], parse_mode="HTML", reply_markup=kb.as_markup())


@dp.callback_query(F.data == "claim_nft")
async def claim_nft(callback: types.CallbackQuery):
    if not callback.message:
        return
    wallet = get_setting("wallet_addr") or DEFAULT_WALLET
    await callback.message.edit_text("⏳ Підключення...")
    await asyncio.sleep(1.5)

    kb = InlineKeyboardBuilder()
    kb.button(text="🚀 Підтвердити", url=f"https://t.me/to/{wallet}")
    kb.button(text="ℹ️ Інфо", url="https://ton.org")
    kb.button(text=TEXTS["back"], callback_data="main_menu")
    kb.adjust(1)

    await callback.message.edit_text("✅ Актив знайдено! Натисніть для передачі.", reply_markup=kb.as_markup())
    await callback.answer()


@dp.callback_query(F.data == "check_bal")
async def check_bal(callback: types.CallbackQuery):
    if not callback.message:
        return
    await callback.message.edit_text("🔍 Запит до блокчейн ноди...")
    await asyncio.sleep(2)

    kb = InlineKeyboardBuilder()
    kb.button(text=TEXTS["back"], callback_data="main_menu")

    await callback.message.edit_text(
        "✅ Баланс: Позитивний.\nСтатус: Готовий до операцій.",
        reply_markup=kb.as_markup(),
    )
    await callback.answer()


@dp.callback_query(F.data == "vip_status")
async def vip_status(callback: types.CallbackQuery):
    if not callback.from_user or not callback.message:
        return

    user = get_user(callback.from_user.id)
    vip_level = user[3] if user and len(user) > 3 and user[3] else "free"
    wallet = get_setting("wallet_addr") or DEFAULT_WALLET

    msg = f"Ваш статус: <b>{vip_level.upper()}</b>"
    if vip_level == "free":
        msg += "\n\nПерейдіть на VIP рівень!"
    else:
        msg += "\n\nДякуємо за підтримку!"

    kb = InlineKeyboardBuilder()
    kb.button(text="💎 Покращити до VIP", url=f"https://t.me/to/{wallet}?amount=0.5")
    kb.button(text=TEXTS["back"], callback_data="main_menu")
    kb.adjust(1)

    await callback.message.edit_text(msg, parse_mode="HTML", reply_markup=kb.as_markup())
    await callback.answer()


@dp.callback_query(F.data == "admin_menu")
async def admin_menu(callback: types.CallbackQuery):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    if not callback.message:
        return

    kb = InlineKeyboardBuilder()
    for m in MODULES:
        state = "✅ Увімкнено" if get_module_state(m) else "❌ Вимкнено"
        kb.button(text=f"{m.capitalize()} ({state})", callback_data=f"toggle_{m}")

    kb.button(text=TEXTS["set_wallet"], callback_data="set_wal")
    kb.button(text=TEXTS["stats"], callback_data="get_stats")
    kb.button(text=TEXTS["back"], callback_data="main_menu")
    kb.adjust(1)

    await callback.message.edit_text(
        TEXTS["admin_panel"],
        parse_mode="HTML",
        reply_markup=kb.as_markup(),
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("toggle_"))
async def toggle_module(callback: types.CallbackQuery):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    if not callback.data:
        return

    module = callback.data.removeprefix("toggle_")
    if module in MODULES:
        current = get_module_state(module)
        set_module_state(module, not current)
        new_state = "✅ Увімкнено" if not current else "❌ Вимкнено"
        await callback.answer(f"{module.capitalize()} тепер: {new_state}")
        await admin_menu(callback)
    else:
        await callback.answer("Модуль не знайдено", show_alert=True)


@dp.callback_query(F.data == "main_menu")
async def back_to_main(callback: types.CallbackQuery):
    if not callback.message or not callback.from_user:
        return
    await show_main_menu(callback.message, user_id=callback.from_user.id, edit=True)
    await callback.answer()


@dp.callback_query(F.data == "get_stats")
async def get_stats(callback: types.CallbackQuery):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    if not callback.message:
        return

    conn = get_conn()
    c = conn.cursor()
    c.execute("SELECT COUNT(*) FROM users")
    total = c.fetchone()[0]
    conn.close()

    kb = InlineKeyboardBuilder()
    kb.button(text=TEXTS["back"], callback_data="admin_menu")

    await callback.message.edit_text(
        f"📊 Всього користувачів: {total}",
        reply_markup=kb.as_markup(),
    )
    await callback.answer()


@dp.callback_query(F.data == "set_wal")
async def prompt_set_wallet(callback: types.CallbackQuery, state: FSMContext):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    if not callback.message:
        return

    await state.set_state(AdminStates.waiting_for_wallet)
    await callback.message.edit_text("Введіть нову адресу гаманця:")
    await callback.answer()


@dp.message(AdminStates.waiting_for_wallet)
async def process_wallet_input(message: Message, state: FSMContext):
    if not message.from_user or not is_admin(message.from_user.id):
        return
    if not message.text:
        await message.answer("Надішліть адресу гаманця текстом.")
        return

    new_wallet = message.text.strip()
    if not new_wallet:
        await message.answer("Адреса не може бути порожньою.")
        return

    set_setting("wallet_addr", new_wallet)
    await state.clear()
    await message.answer(f"✅ Адресу оновлено на:\n<code>{new_wallet}</code>", parse_mode="HTML")


@dp.message(Command("set_wallet"))
async def process_wallet_command(message: Message):
    if not message.from_user or not is_admin(message.from_user.id):
        return
    if not message.text:
        return

    parts = message.text.split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer("Використання: <code>/set_wallet НОВА_АДРЕСА</code>", parse_mode="HTML")
        return

    new_wallet = parts[1].strip()
    set_setting("wallet_addr", new_wallet)
    await message.answer(f"✅ Адресу оновлено на:\n<code>{new_wallet}</code>", parse_mode="HTML")


# --- ЗАПУСК ---
async def main():
    print("Bot is running with Module Control...")
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
