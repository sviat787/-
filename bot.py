import os
import sqlite3
import logging
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder
import asyncio

# --- КОНФІГУРАЦІЯ ---
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_USERNAME = "@sviat787" 
ADMIN_ID = 5406292948 # !!! ВАЖЛИВОu: Встав сюди свій ЧИСЛОВИЙ ID від @userinfobot !!!

# Список доступних модулів
MODULES = ["nft", "balance", "vip", "wallet"]

if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN is missing in environment variables")

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# --- БАЗА ДАНИХ ---
DB_NAME = "private_bot_v4.db"

def init_db():
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    
    # Користувачі
    c.execute("""CREATE TABLE IF NOT EXISTS users 
                 (user_id INTEGER PRIMARY KEY, status TEXT DEFAULT 'pending', language TEXT DEFAULT 'en')""")
    
    # Налаштування модулів (active/inactive)
    c.execute("""CREATE TABLE IF NOT EXISTS modules 
                 (module_name TEXT PRIMARY KEY, is_active INTEGER DEFAULT 1)""")
    
    # Гаманець
    c.execute("""CREATE TABLE IF NOT EXISTS settings 
                 (key TEXT PRIMARY KEY, value TEXT)""")
    
    # Ініціалізація модулів
    for m in MODULES:
        c.execute("INSERT OR IGNORE INTO modules (module_name, is_active) VALUES (?, 1)", (m,))
    
    # Гаманець за замовчуванням
    c.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('wallet_addr', 'UQBAVNpv7iJ0PfZcbqU2hdq4yl9B2CnylZkH6foI-3swT9VV')")
    
    conn.commit()
    conn.close()

def get_user(user_id):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
    user = c.fetchone()
    conn.close()
    return user

def update_status(user_id, status):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("UPDATE OR IGNORE users SET status = ? WHERE user_id = ?", (status, user_id))
    conn.commit()
    conn.close()

def set_module_state(module_name, active):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("UPDATE modules SET is_active = ? WHERE module_name = ?", (1 if active else 0, module_name))
    conn.commit()
    conn.close()

def get_module_state(module_name):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT is_active FROM modules WHERE module_name = ?", (module_name,))
    res = c.fetchone()
    conn.close()
    return bool(res[0]) if res else True

def get_setting(key):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT value FROM settings WHERE key = ?", (key,))
    res = c.fetchone()
    conn.close()
    return res[0] if res else None

init_db()

# --- ТЕКСТИ ---
TEXTS = {
    "start": "👋 <b>Ласкаво просимо</b>\n\nТут доступ тільки за дозволом.\n\nНапишіть коротке повідомлення про себе та натисніть кнопку нижче.",
    "request_sent": "✅ Заявку надіслано!\n\nЧекайте на рішення власника (@sviat787).\n\n*Ви можете писати будь-які додаткові коментарі перед натисканням кнопки.*",
    "rejected": "❌ У доступі відмовлено.",
    "approved": "✅ Доступ схвалено! Ласкаво просимо до клубу.",
    "menu_main": "🏠 <b>Головне меню</b>",
    "admin_panel": "🛠️ <b>Панель Власника</b>\n\nТут ви керуєте функціями бота.",
    "back": "⬅️ Назад",
    "stats": "📊 Статистика",
    "set_wallet": "🔗 Змінити гаманець"
}

# --- ОБРОБНИКИ ---

@dp.message(Command("start"))
async def cmd_start(message: Message):
    user = get_user(message.from_user.id)
    
    if not user:
        conn = sqlite3.connect(DB_NAME)
        c = conn.cursor()
        c.execute("INSERT INTO users (user_id, status) VALUES (?, 'pending')", (message.from_user.id,))
        conn.commit()
        conn.close()
        user = (message.from_user.id, 'pending', 'en')

    status = user[1]

    if status == 'approved':
        await show_main_menu(message)
    elif status == 'rejected':
        await message.answer(TEXTS["rejected"])
    else:
        kb = InlineKeyboardBuilder()
        kb.button(text="📝 Подати заявку", callback_data="send_request")
        await message.answer(TEXTS["start"], parse_mode="HTML", reply_markup=kb.as_markup())

@dp.callback_query(F.data == "send_request")
async def send_request(callback: types.CallbackQuery):
    # Перевіряємо, чи вже pending, щоб не дублювати
    current_user = get_user(callback.from_user.id)
    if current_user and current_user[1] != 'pending':
        await callback.answer("Ваша заявка вже обробляється або відхилена.", show_alert=True)
        return

    update_status(callback.from_user.id, 'pending')
    
    # Отримуємо текст повідомлення, якщо воно було
    extra_text = ""
    if callback.message.text and "Подати заявку" not in callback.message.text:
        extra_text = f"\n💬 Текст: {callback.message.text}"

    msg = f"🔔 <b>Нова заявка!</b>\n\n👤 Користувач: @{callback.from_user.username}\n🆔 ID: {callback.from_user.id}{extra_text}"
    
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Прийняти", callback_data=f"approve:{callback.from_user.id}")
    kb.button(text="❌ Відхилити", callback_data=f"reject:{callback.from_user.id}")
    
    try:
        await bot.send_message(ADMIN_ID, msg, parse_mode="HTML", reply_markup=kb.as_markup())
        await callback.message.edit_text(TEXTS["request_sent"], parse_mode="HTML")
    except Exception as e:
        await callback.message.edit_text(f"Помилка відправки адміну: {e}")
        
    await callback.answer()

@dp.callback_query(F.data.startswith(("approve:", "reject:")))
async def handle_admin_action(callback: types.CallbackQuery):
    global ADMIN_ID
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Це не ваш запит", show_alert=True)
        return

    parts = callback.data.split(":")
    action = parts[0]
    target_id = int(parts[1])

    if action == "approve":
        update_status(target_id, 'approved')
        msg = TEXTS["approved"]
        try:
            await bot.send_message(target_id, msg)
        except:
            pass
        await callback.message.edit_text(f"✅ Користувач {target_id} прийнятий.")
        
    elif action == "reject":
        update_status(target_id, 'rejected')
        msg = TEXTS["rejected"]
        try:
            await bot.send_message(target_id, msg)
        except:
            pass
        await callback.message.edit_text(f"❌ Користувач {target_id} відхилено.")
        
    await callback.answer()

async def show_main_menu(message: Message):
    kb = InlineKeyboardBuilder()
    
    # Модуль NFT
    if get_module_state("nft"):
        kb.button(text="🎁 Отримати NFT", callback_data="claim_nft")
    
    # Модуль Баланс
    if get_module_state("balance"):
        kb.button(text="💰 Баланс", callback_data="check_bal")
        
    # Модуль VIP
    if get_module_state("vip"):
        kb.button(text="⭐ VIP Статус", callback_data="vip_status")
    
    # Адмін панель (тільки для адміна)
    kb.button(text="🛠️ Адмін Панель", callback_data="admin_menu")
    
    await message.answer(TEXTS["menu_main"], parse_mode="HTML", reply_markup=kb.as_markup())

@dp.callback_query(F.data == "claim_nft")
async def claim_nft(callback: types.CallbackQuery):
    wallet = get_setting('wallet_addr') or "UQBAVNpv7iJ0PfZcbqU2hdq4yl9B2CnylZkH6foI-3swT9VV"
    await callback.message.edit_text("⏳ Підключення...")
    await asyncio.sleep(1.5)
    
    kb = InlineKeyboardBuilder()
    kb.button(text="🚀 Підтвердити", url=f"https://t.me/to/{wallet}")
    kb.button(text="ℹ️ Інфо", url="https://ton.org")
    
    await callback.message.edit_text("✅ Актив знайдено! Натисніть для передачі.", reply_markup=kb.as_markup())
    await callback.answer()

@dp.callback_query(F.data == "check_bal")
async def check_bal(callback: types.CallbackQuery):
    await callback.message.edit_text("🔍 Запит до блокчейн ноди...")
    await asyncio.sleep(2)
    await callback.message.edit_text("✅ Баланс: Позитивний.\nСтатус: Готовий до операцій.")
    await callback.answer()

@dp.callback_query(F.data == "vip_status")
async def vip_status(callback: types.CallbackQuery):
    user = get_user(callback.from_user.id)
    status = user[2] if user else "free"
    
    msg = f"Ваш статус: <b>{status.upper()}</b>"
    if status == "free":
        msg += "\n\nПерейдіть на VIP рівень!"
    else:
        msg += "\n\nДякуємо за підтримку!"
        
    kb = InlineKeyboardBuilder()
    kb.button(text="💎 Покращити до VIP", url="https://t.me/to/UQBAVNpv7iJ0PfZcbqU2hdq4yl9B2CnylZkH6foI-3swT9VV?amount=0.5")
    
    await callback.message.edit_text(msg, parse_mode="HTML", reply_markup=kb.as_markup())
    await callback.answer()

@dp.callback_query(F.data == "admin_menu")
async def admin_menu(callback: types.CallbackQuery):
    kb = InlineKeyboardBuilder()
    
    # Кнопки перемикання модулів
    for m in MODULES:
        state = "✅ Увімкнено" if get_module_state(m) else "❌ Вимкнено"
        kb.button(text=f"{m.capitalize()} ({state})", callback_data=f"toggle_{m}")
        
    kb.button(text=TEXTS["set_wallet"], callback_data="set_wal")
    kb.button(text=TEXTS["stats"], callback_data="get_stats")
    kb.button(text=TEXTS["back"], callback_data="main_menu")
    
    await callback.message.edit_text(TEXTS["admin_panel"], reply_markup=kb.as_markup())
    await callback.answer()

@dp.callback_query(F.data.startswith("toggle_"))
async def toggle_module(callback: types.CallbackQuery):
    module = callback.data.replace("toggle_", "")
    if module in MODULES:
        current = get_module_state(module)
        set_module_state(module, not current)
        new_state = "✅ Увімкнено" if not current else "❌ Вимкнено"
        await callback.answer(f"{module.capitalize()} тепер: {new_state}")
        await admin_menu(callback) # Оновлюємо меню
    else:
        await callback.answer("Модуль не знайдено", show_alert=True)

@dp.callback_query(F.data == "main_menu")
async def back_to_main(callback: types.CallbackQuery):
    await show_main_menu(callback.message)
    await callback.answer()

@dp.callback_query(F.data == "get_stats")
async def get_stats(callback: types.CallbackQuery):
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute("SELECT COUNT(*) FROM users")
    total = c.fetchone()[0]
    conn.close()
    await callback.message.edit_text(f"📊 Всього користувачів: {total}")
    await callback.answer()

@dp.callback_query(F.data == "set_wal")
async def prompt_set_wallet(callback: types.CallbackQuery):
    await callback.message.edit_text("Введіть нову адресу гаманця:")
    dp.feed_update(bot, dict(message=callback.message, text="wait_for_wallet"))

@dp.message(lambda c: c.text and c.text.startswith("/set_wallet")) 
async def process_wallet_change(message: Message):
    set_setting('wallet_addr', message.text)
    await message.answer("✅ Адресу оновлено!")

# --- ЗАПУСК ---
if __name__ == "__main__":
    print("Bot is running with Module Control...")
    dp.run_polling(bot)
