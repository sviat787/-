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
from dotenv import load_dotenv
from telethon import TelegramClient
from telethon.tl.functions.account import ReportPeerRequest
from telethon.tl.types import (
    InputReportReasonChildAbuse,
    InputReportReasonOther,
    InputReportReasonPornography,
    InputReportReasonSpam,
    InputReportReasonViolence,
)

load_dotenv()

# --- КОНФІГУРАЦІЯ ---
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_USERNAME = "@sviat787"
_admin_id_env = os.getenv("ADMIN_ID")
OWNER_ID: int = (
    int(_admin_id_env) if _admin_id_env and _admin_id_env.isdigit() else 5406292948
)

MODULES = ["nft", "balance", "vip", "wallet"]
DEFAULT_WALLET = "UQBAVNpv7iJ0PfZcbqU2hdq4yl9B2CnylZkH6foI-3swT9VV"
SESSION_NAME = "reporter_session"

REPORT_REASONS = {
    "spam": InputReportReasonSpam(),
    "violence": InputReportReasonViolence(),
    "porn": InputReportReasonPornography(),
    "child_abuse": InputReportReasonChildAbuse(),
    "other": InputReportReasonOther(),
}

if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN is missing in environment variables")

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


class AdminStates(StatesGroup):
    waiting_for_wallet = State()
    waiting_for_new_admin = State()
    waiting_for_remove_admin = State()
    waiting_for_api_id = State()
    waiting_for_api_hash = State()
    waiting_for_mtproto_target = State()
    waiting_for_mtproto_comment = State()


class UserStates(StatesGroup):
    waiting_for_complaint = State()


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
            username TEXT,
            status TEXT DEFAULT 'pending',
            language TEXT DEFAULT 'en',
            vip_status TEXT DEFAULT 'free'
        )"""
    )

    c.execute("PRAGMA table_info(users)")
    columns = [row[1] for row in c.fetchall()]
    if "vip_status" not in columns:
        c.execute("ALTER TABLE users ADD COLUMN vip_status TEXT DEFAULT 'free'")
    if "username" not in columns:
        c.execute("ALTER TABLE users ADD COLUMN username TEXT")

    c.execute(
        """CREATE TABLE IF NOT EXISTS admins (
            user_id INTEGER PRIMARY KEY,
            role TEXT DEFAULT 'admin'
        )"""
    )

    c.execute(
        "INSERT OR IGNORE INTO admins (user_id, role) VALUES (?, 'owner')",
        (OWNER_ID,),
    )

    c.execute(
        """CREATE TABLE IF NOT EXISTS complaints (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reporter_id INTEGER NOT NULL,
            reporter_username TEXT,
            reason TEXT NOT NULL,
            status TEXT DEFAULT 'open',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )"""
    )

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
    c.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('api_id', '')")
    c.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('api_hash', '')")

    conn.commit()
    conn.close()


def upsert_user(user: types.User | None, default_status: str = "pending"):
    if not user:
        return
    username = f"@{user.username}" if user.username else None
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        """INSERT INTO users (user_id, username, status, language, vip_status)
           VALUES (?, ?, ?, 'en', 'free')
           ON CONFLICT(user_id) DO UPDATE SET
               username = COALESCE(excluded.username, users.username)""",
        (user.id, username, default_status),
    )
    conn.commit()
    conn.close()


def get_user(user_id: int):
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        "SELECT user_id, username, status, language, vip_status FROM users WHERE user_id = ?",
        (user_id,),
    )
    user = c.fetchone()
    conn.close()
    return user


def get_all_users():
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        "SELECT user_id, username, status, vip_status FROM users ORDER BY rowid DESC"
    )
    rows = c.fetchall()
    conn.close()
    return rows


def update_status(user_id: int, status: str):
    conn = get_conn()
    c = conn.cursor()
    c.execute("UPDATE users SET status = ? WHERE user_id = ?", (status, user_id))
    conn.commit()
    conn.close()


def is_owner(user_id: int | None) -> bool:
    return user_id is not None and user_id == OWNER_ID


def is_admin(user_id: int | None) -> bool:
    if user_id is None:
        return False
    if user_id == OWNER_ID:
        return True
    conn = get_conn()
    c = conn.cursor()
    c.execute("SELECT 1 FROM admins WHERE user_id = ?", (user_id,))
    res = c.fetchone()
    conn.close()
    return res is not None


def add_admin(user_id: int):
    conn = get_conn()
    c = conn.cursor()
    c.execute("INSERT OR IGNORE INTO admins (user_id, role) VALUES (?, 'admin')", (user_id,))
    c.execute(
        """INSERT INTO users (user_id, status, language, vip_status)
           VALUES (?, 'approved', 'en', 'free')
           ON CONFLICT(user_id) DO UPDATE SET status = 'approved'""",
        (user_id,),
    )
    conn.commit()
    conn.close()


def remove_admin(user_id: int) -> bool:
    if user_id == OWNER_ID:
        return False
    conn = get_conn()
    c = conn.cursor()
    c.execute("DELETE FROM admins WHERE user_id = ? AND role != 'owner'", (user_id,))
    deleted = c.rowcount > 0
    conn.commit()
    conn.close()
    return deleted


def get_all_admins():
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        """SELECT a.user_id, a.role, u.username
           FROM admins a
           LEFT JOIN users u ON a.user_id = u.user_id
           ORDER BY CASE WHEN a.role = 'owner' THEN 0 ELSE 1 END, a.user_id"""
    )
    rows = c.fetchall()
    conn.close()
    return rows


def add_complaint(reporter_id: int, reporter_username: str | None, reason: str) -> int:
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        "INSERT INTO complaints (reporter_id, reporter_username, reason, status) VALUES (?, ?, ?, 'open')",
        (reporter_id, reporter_username, reason),
    )
    complaint_id = c.lastrowid
    conn.commit()
    conn.close()
    return complaint_id


def get_complaints(limit: int = 15):
    conn = get_conn()
    c = conn.cursor()
    c.execute(
        "SELECT id, reporter_id, reporter_username, reason, status, created_at FROM complaints ORDER BY id DESC LIMIT ?",
        (limit,),
    )
    rows = c.fetchall()
    conn.close()
    return rows


def close_complaint(complaint_id: int):
    conn = get_conn()
    c = conn.cursor()
    c.execute("UPDATE complaints SET status = 'closed' WHERE id = ?", (complaint_id,))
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


def get_api_credentials() -> tuple[int, str]:
    api_id = get_setting("api_id")
    api_hash = get_setting("api_hash")
    if not api_id or not api_id.isdigit() or not api_hash:
        raise ValueError("Спочатку задай коректні API_ID та API_HASH у налаштуваннях бота.")
    return int(api_id), api_hash


async def send_telethon_report(
    target_user: str | int,
    reason_key: str = "spam",
    comment: str = "",
) -> bool:
    """Відправляє репорт на реального користувача/чат через MTProto Telethon."""
    api_id, api_hash = get_api_credentials()
    reason = REPORT_REASONS.get(reason_key, InputReportReasonOther())

    async with TelegramClient(SESSION_NAME, api_id, api_hash) as client:
        peer = await client.get_entity(target_user)
        result = await client(
            ReportPeerRequest(
                peer=peer,
                reason=reason,
                message=comment,
            )
        )
        return bool(result)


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


# --- ОБРОБНИКИ ---


@dp.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    if not message.from_user:
        return

    user_id = message.from_user.id
    existing = get_user(user_id)
    initial_status = existing[2] if existing else ("approved" if is_admin(user_id) else "pending")
    upsert_user(message.from_user, default_status=initial_status)

    if is_admin(user_id):
        update_status(user_id, "approved")

    user = get_user(user_id)
    status = user[2] if user else "pending"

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

    upsert_user(callback.from_user, default_status="pending")
    current_user = get_user(callback.from_user.id)

    if current_user and current_user[2] == "approved":
        await callback.answer("Ваш доступ вже схвалено.", show_alert=True)
        return
    if current_user and current_user[2] == "rejected":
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

    try:
        await bot.send_message(OWNER_ID, msg, parse_mode="HTML", reply_markup=kb.as_markup())
        await callback.message.edit_text(TEXTS["request_sent"], parse_mode="HTML")
    except Exception as e:
        logging.exception("Failed to send request to owner")
        await callback.message.edit_text(f"Помилка відправки власнику: {e}")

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

    kb.button(text="🚨 Подати скаргу", callback_data="file_complaint")

    if is_admin(effective_user_id):
        kb.button(text="🛠️ Адмін Панель", callback_data="admin_menu")

    kb.adjust(1)

    if edit:
        await message.edit_text(TEXTS["menu_main"], parse_mode="HTML", reply_markup=kb.as_markup())
    else:
        await message.answer(TEXTS["menu_main"], parse_mode="HTML", reply_markup=kb.as_markup())


# --- СКАРГИ КОРИСТУВАЧІВ ---


@dp.callback_query(F.data == "file_complaint")
async def start_complaint(callback: types.CallbackQuery, state: FSMContext):
    if not callback.message:
        return
    await state.set_state(UserStates.waiting_for_complaint)
    kb = InlineKeyboardBuilder()
    kb.button(text=TEXTS["back"], callback_data="main_menu")
    await callback.message.edit_text(
        "🚨 <b>Подання скарги</b>\n\nНапишіть текст скарги (або вкажіть ID/нікейм користувача та суть проблеми):",
        parse_mode="HTML",
        reply_markup=kb.as_markup(),
    )
    await callback.answer()


@dp.message(UserStates.waiting_for_complaint)
async def process_complaint(message: Message, state: FSMContext):
    if not message.from_user:
        return
    reason = (message.text or "").strip()
    if not reason:
        await message.answer("Напишіть скаргу текстом.")
        return

    uname = f"@{message.from_user.username}" if message.from_user.username else "не вказано"
    complaint_id = add_complaint(message.from_user.id, uname, reason)
    await state.clear()

    await message.answer(f"✅ Скаргу #{complaint_id} надіслано власнику та адміністраторам.")

    admin_text = (
        f"🚨 <b>Нова скарга #{complaint_id}</b>\n\n"
        f"👤 Від кого: {uname} (<code>{message.from_user.id}</code>)\n"
        f"📝 Текст: {reason}"
    )
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Закрити скаргу", callback_data=f"close_complaint:{complaint_id}")

    for uid, _, _ in get_all_admins():
        try:
            await bot.send_message(uid, admin_text, parse_mode="HTML", reply_markup=kb.as_markup())
        except Exception:
            pass


@dp.callback_query(F.data == "view_complaints")
async def view_complaints(callback: types.CallbackQuery):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    if not callback.message:
        return

    rows = get_complaints(limit=15)
    if not rows:
        text = "🚨 <b>Скарги</b>\n\nСкарг поки немає."
    else:
        lines = ["🚨 <b>Останні скарги:</b>\n"]
        for cid, rep_id, rep_uname, reason, st, dt in rows:
            mark = "🟢" if st == "open" else "⚪"
            u_str = rep_uname or "без @"
            lines.append(
                f"{mark} <b>#{cid}</b> [{st}] від <code>{rep_id}</code> ({u_str}) — <i>{dt}</i>\n"
                f"   └ {reason}"
            )
        text = "\n".join(lines)

    kb = InlineKeyboardBuilder()
    kb.button(text=TEXTS["back"], callback_data="admin_menu")
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=kb.as_markup())
    await callback.answer()


@dp.callback_query(F.data.startswith("close_complaint:"))
async def handle_close_complaint(callback: types.CallbackQuery):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    if not callback.data or not callback.message:
        return

    try:
        cid = int(callback.data.split(":", 1)[1])
    except ValueError:
        await callback.answer("Некоректний ID скарги.", show_alert=True)
        return

    close_complaint(cid)
    await callback.answer(f"Скаргу #{cid} закрито.")
    await callback.message.edit_text(f"✅ Скаргу #{cid} закрито адміністратором.")


# --- ВІДПРАВКА РЕПОРТУ ЧЕРЕЗ TELETHON ---


@dp.callback_query(F.data == "mtproto_report_start")
async def mtproto_report_start(callback: types.CallbackQuery, state: FSMContext):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    if not callback.message:
        return

    await state.set_state(AdminStates.waiting_for_mtproto_target)
    await callback.message.edit_text(
        "⚡ <b>Репорт через Telethon</b>\n\n"
        "Введіть <code>@username</code> або числовий <code>ID</code> користувача/чату:",
        parse_mode="HTML",
    )
    await callback.answer()


@dp.message(AdminStates.waiting_for_mtproto_target)
async def mtproto_receive_target(message: Message, state: FSMContext):
    if not message.from_user or not is_admin(message.from_user.id):
        return
    raw_target = (message.text or "").strip()
    if not raw_target:
        await message.answer("Вкажіть @username або числовий ID.")
        return

    target: str | int = int(raw_target) if raw_target.isdigit() else raw_target
    await state.update_data(mtproto_target=target)

    kb = InlineKeyboardBuilder()
    for code, label in [
        ("spam", "Спам"),
        ("violence", "Насильство"),
        ("porn", "Контент 18+"),
        ("child_abuse", "Child Abuse"),
        ("other", "Інше"),
    ]:
        kb.button(text=label, callback_data=f"mtproto_reason:{code}")
    kb.adjust(2)

    await message.answer(
        f"Ціль: <code>{target}</code>\nОберіть причину репорту:",
        parse_mode="HTML",
        reply_markup=kb.as_markup(),
    )


@dp.callback_query(F.data.startswith("mtproto_reason:"))
async def mtproto_choose_reason(callback: types.CallbackQuery, state: FSMContext):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    if not callback.data or not callback.message:
        return

    reason_key = callback.data.split(":", 1)[1]
    await state.update_data(mtproto_reason=reason_key)
    await state.set_state(AdminStates.waiting_for_mtproto_comment)
    await callback.message.edit_text(
        f"Обрано причину: <code>{reason_key}</code>\n"
        "Напишіть коментар до репорту (або <code>-</code>, щоб залишити порожнім):",
        parse_mode="HTML",
    )
    await callback.answer()


@dp.message(AdminStates.waiting_for_mtproto_comment)
async def mtproto_execute_report(message: Message, state: FSMContext):
    if not message.from_user or not is_admin(message.from_user.id):
        return
    comment_raw = (message.text or "").strip()
    comment = "" if comment_raw in ("", "-") else comment_raw

    data = await state.get_data()
    target = data.get("mtproto_target")
    reason_key = data.get("mtproto_reason", "other")
    await state.clear()

    if not target:
        await message.answer("Не вказано ціль репорту.")
        return

    status_msg = await message.answer("⏳ Відправляю репорт через Telethon...")
    try:
        ok = await send_telethon_report(
            target_user=target,
            reason_key=reason_key,
            comment=comment,
        )
        if ok:
            await status_msg.edit_text(
                f"✅ Репорт відправлено на <code>{target}</code> (причина: <code>{reason_key}</code>).",
                parse_mode="HTML",
            )
        else:
            await status_msg.edit_text("⚠️ Telegram повернув статус False.")
    except Exception as exc:
        logging.exception("Telethon report failed")
        await status_msg.edit_text(
            f"❌ Помилка під час відправки репорту: <code>{exc}</code>",
            parse_mode="HTML",
        )


# --- МОДУЛІ КОРИСТУВАЧА ---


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
    vip_level = user[4] if user and len(user) > 4 and user[4] else "free"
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


# --- АДМІН-ПАНЕЛЬ, API_ID / API_HASH, АДМІНИ ТА КОРИСТУВАЧІ ---


@dp.callback_query(F.data == "admin_menu")
async def admin_menu(callback: types.CallbackQuery):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    if not callback.message:
        return

    api_id = get_setting("api_id") or "не задано"
    api_hash = get_setting("api_hash") or "не задано"

    kb = InlineKeyboardBuilder()
    for m in MODULES:
        state = "✅ Увімкнено" if get_module_state(m) else "❌ Вимкнено"
        kb.button(text=f"{m.capitalize()} ({state})", callback_data=f"toggle_{m}")

    kb.button(text="⚡ Репорт через Telethon", callback_data="mtproto_report_start")
    kb.button(text="🚨 Скарги", callback_data="view_complaints")
    kb.button(text="👥 Хто користується", callback_data="list_users")
    kb.button(text="🛡️ Адміни", callback_data="manage_admins")
    kb.button(text="🔑 Вставити API_ID", callback_data="set_api_id")
    kb.button(text="🔐 Вставити API_HASH", callback_data="set_api_hash")
    kb.button(text=TEXTS["set_wallet"], callback_data="set_wal")
    kb.button(text=TEXTS["stats"], callback_data="get_stats")
    kb.button(text=TEXTS["back"], callback_data="main_menu")
    kb.adjust(1)

    panel_text = (
        f"{TEXTS['admin_panel']}\n\n"
        f"🔑 <b>API_ID:</b> <code>{api_id}</code>\n"
        f"🔐 <b>API_HASH:</b> <code>{api_hash}</code>"
    )
    await callback.message.edit_text(panel_text, parse_mode="HTML", reply_markup=kb.as_markup())
    await callback.answer()


@dp.callback_query(F.data == "set_api_id")
async def prompt_api_id(callback: types.CallbackQuery, state: FSMContext):
    if not callback.from_user or not is_owner(callback.from_user.id):
        await callback.answer("Змінювати API ключі може лише власник.", show_alert=True)
        return
    if not callback.message:
        return

    await state.set_state(AdminStates.waiting_for_api_id)
    await callback.message.edit_text("Введіть числовий <b>API_ID</b>:", parse_mode="HTML")
    await callback.answer()


@dp.message(AdminStates.waiting_for_api_id)
async def process_api_id(message: Message, state: FSMContext):
    if not message.from_user or not is_owner(message.from_user.id):
        return
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer("API_ID має містити лише цифри. Спробуйте ще раз:")
        return

    set_setting("api_id", raw)
    await state.clear()
    await message.answer(f"✅ <b>API_ID</b> збережено: <code>{raw}</code>", parse_mode="HTML")


@dp.callback_query(F.data == "set_api_hash")
async def prompt_api_hash(callback: types.CallbackQuery, state: FSMContext):
    if not callback.from_user or not is_owner(callback.from_user.id):
        await callback.answer("Змінювати API ключі може лише власник.", show_alert=True)
        return
    if not callback.message:
        return

    await state.set_state(AdminStates.waiting_for_api_hash)
    await callback.message.edit_text("Введіть <b>API_HASH</b>:", parse_mode="HTML")
    await callback.answer()


@dp.message(AdminStates.waiting_for_api_hash)
async def process_api_hash(message: Message, state: FSMContext):
    if not message.from_user or not is_owner(message.from_user.id):
        return
    raw = (message.text or "").strip()
    if len(raw) < 10:
        await message.answer("API_HASH виглядає закоротким. Спробуйте ще раз:")
        return

    set_setting("api_hash", raw)
    await state.clear()
    await message.answer("✅ <b>API_HASH</b> збережено в базі даних.", parse_mode="HTML")


@dp.message(Command("setapi"))
async def cmd_set_api(message: Message):
    if not message.from_user or not is_owner(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) < 3 or not parts[1].isdigit():
        await message.answer(
            "Використання: <code>/setapi API_ID API_HASH</code>",
            parse_mode="HTML",
        )
        return

    api_id_val = parts[1].strip()
    api_hash_val = parts[2].strip()
    set_setting("api_id", api_id_val)
    set_setting("api_hash", api_hash_val)
    await message.answer(
        f"✅ Збережено!\n<b>API_ID:</b> <code>{api_id_val}</code>\n<b>API_HASH:</b> <code>{api_hash_val}</code>",
        parse_mode="HTML",
    )


@dp.callback_query(F.data == "list_users")
async def list_users(callback: types.CallbackQuery):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    if not callback.message:
        return

    users = get_all_users()
    if not users:
        text = "👥 <b>Користувачі бота</b>\n\nСписок поки порожній."
    else:
        lines = ["👥 <b>Користувачі бота (останні 30):</b>\n"]
        for uid, uname, status, vip in users[:30]:
            u_str = uname or "без @"
            role_tag = " [OWNER]" if is_owner(uid) else (" [ADMIN]" if is_admin(uid) else "")
            lines.append(f"• <code>{uid}</code> ({u_str}) — <b>{status}</b>, VIP: <code>{vip}</code>{role_tag}")
        if len(users) > 30:
            lines.append(f"\n<i>Показано 30 із {len(users)}.</i>")
        text = "\n".join(lines)

    kb = InlineKeyboardBuilder()
    kb.button(text=TEXTS["back"], callback_data="admin_menu")

    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=kb.as_markup())
    await callback.answer()


@dp.callback_query(F.data == "manage_admins")
async def manage_admins(callback: types.CallbackQuery):
    if not callback.from_user or not is_admin(callback.from_user.id):
        await callback.answer("Доступ заборонено.", show_alert=True)
        return
    if not callback.message:
        return

    admins = get_all_admins()
    lines = ["🛡️ <b>Список адміністраторів:</b>\n"]
    for uid, role, uname in admins:
        u_str = uname or "без @"
        badge = "👑 Власник" if role == "owner" else "🛡️ Адмін"
        lines.append(f"• {badge}: <code>{uid}</code> ({u_str})")

    kb = InlineKeyboardBuilder()
    if is_owner(callback.from_user.id):
        kb.button(text="➕ Призначити адміна", callback_data="add_admin_prompt")
        kb.button(text="➖ Зняти адміна", callback_data="remove_admin_prompt")
    kb.button(text=TEXTS["back"], callback_data="admin_menu")
    kb.adjust(1)

    await callback.message.edit_text("\n".join(lines), parse_mode="HTML", reply_markup=kb.as_markup())
    await callback.answer()


@dp.callback_query(F.data == "add_admin_prompt")
async def add_admin_prompt(callback: types.CallbackQuery, state: FSMContext):
    if not callback.from_user or not is_owner(callback.from_user.id):
        await callback.answer("Призначати адмінів може лише власник.", show_alert=True)
        return
    if not callback.message:
        return

    await state.set_state(AdminStates.waiting_for_new_admin)
    await callback.message.edit_text("Введіть числовий Telegram ID нового адміна:")
    await callback.answer()


@dp.message(AdminStates.waiting_for_new_admin)
async def process_new_admin(message: Message, state: FSMContext):
    if not message.from_user or not is_owner(message.from_user.id):
        return
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer("ID має бути числом. Спробуйте ще раз:")
        return

    new_admin_id = int(raw)
    add_admin(new_admin_id)
    await state.clear()
    await message.answer(f"✅ Користувача <code>{new_admin_id}</code> призначено адміном.", parse_mode="HTML")


@dp.callback_query(F.data == "remove_admin_prompt")
async def remove_admin_prompt(callback: types.CallbackQuery, state: FSMContext):
    if not callback.from_user or not is_owner(callback.from_user.id):
        await callback.answer("Знімати адмінів може лише власник.", show_alert=True)
        return
    if not callback.message:
        return

    await state.set_state(AdminStates.waiting_for_remove_admin)
    await callback.message.edit_text("Введіть числовий Telegram ID адміна, якого потрібно зняти:")
    await callback.answer()


@dp.message(AdminStates.waiting_for_remove_admin)
async def process_remove_admin(message: Message, state: FSMContext):
    if not message.from_user or not is_owner(message.from_user.id):
        return
    raw = (message.text or "").strip()
    if not raw.isdigit():
        await message.answer("ID має бути числом. Спробуйте ще раз:")
        return

    target_id = int(raw)
    if remove_admin(target_id):
        await state.clear()
        await message.answer(f"🗑️ Адміна <code>{target_id}</code> знято.", parse_mode="HTML")
    else:
        await state.clear()
        await message.answer("Не вдалося зняти (можливо, це власник або ID не в списку адмінів).")


@dp.message(Command("addadmin"))
async def cmd_add_admin(message: Message):
    if not message.from_user or not is_owner(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip().isdigit():
        await message.answer("Використання: <code>/addadmin USER_ID</code>", parse_mode="HTML")
        return
    new_id = int(parts[1].strip())
    add_admin(new_id)
    await message.answer(f"✅ Користувача <code>{new_id}</code> додано до адмінів.", parse_mode="HTML")


@dp.message(Command("deladmin"))
async def cmd_del_admin(message: Message):
    if not message.from_user or not is_owner(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip().isdigit():
        await message.answer("Використання: <code>/deladmin USER_ID</code>", parse_mode="HTML")
        return
    target_id = int(parts[1].strip())
    if remove_admin(target_id):
        await message.answer(f"🗑️ Адміна <code>{target_id}</code> видалено.", parse_mode="HTML")
    else:
        await message.answer("Неможливо видалити власника або запис не знайдено.")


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
    c.execute("SELECT COUNT(*) FROM users WHERE status = 'approved'")
    approved_cnt = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM complaints WHERE status = 'open'")
    open_complaints = c.fetchone()[0]
    conn.close()

    kb = InlineKeyboardBuilder()
    kb.button(text=TEXTS["back"], callback_data="admin_menu")

    await callback.message.edit_text(
        f"📊 Всього користувачів: {total}\n✅ Схвалено: {approved_cnt}\n🚨 Відкритих скарг: {open_complaints}",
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
    print("Bot is running with Module Control & Telethon Reporter...")
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
