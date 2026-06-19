"""
ربات سگ‌بازی گروهی تلگرام
ساخته شده با python-telegram-bot نسخه ۲۱

نحوه‌ی کار:
- اعضای گروه با گفتن "هاپ هاپ" یا "واق واق" (هر ۶۰ ثانیه یک‌بار) امتیاز می‌گیرن
- هر ۲۰ دقیقه یک استخوان توی گروه پیدا میشه، اولین نفر که دکمه رو بزنه می‌بردش
- استخوان رو میشه به سگ داد بخوره (لول میره) یا فروخت (امتیاز میگیری)
- ربات فقط توی گروه‌های با حداقل ۱۰ عضو فعال میشه
"""

import logging
import os
import random
import sqlite3
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ChatMemberHandler,
    ContextTypes,
    filters,
)

# ==================== تنظیمات قابل تغییر ====================
BOT_TOKEN = os.environ.get("BOT_TOKEN", "PUT-YOUR-TOKEN-HERE")  # توکن از Environment Variable خونده میشه

MIN_GROUP_MEMBERS = 10                      # حداقل عضو گروه برای فعال شدن
BARK_COOLDOWN_SECONDS = 60                  # فاصله‌ی مجاز بین هر پارس
BONE_INTERVAL_SECONDS = 20 * 60             # هر چند وقت یک استخوان ظاهر شه

# توکن‌های مجاز برای "صدا زدن سگ". پیام باید فقط از این کلمات تشکیل شده باشه
# (مثلا "هاپ هاپ" قبوله ولی "واقعا خوبه" قبول نمیشه چون "واقعا" توکن جداست)
BARK_TOKENS = {"هاپ", "واق", "وق", "پاپی"}

BARK_POINTS = 1
SELL_POINTS_RANGE = (5, 15)                 # امتیاز فروش استخوان (تصادفی)
XP_PER_LEVEL = 50                            # تجربه‌ی لازم برای لول‌آپ سگ

DB_PATH = "dogbot.db"
# ===============================================================

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("dogbot")


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_conn()
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER,
            chat_id INTEGER,
            username TEXT,
            score INTEGER DEFAULT 0,
            last_bark REAL DEFAULT 0,
            dog_level INTEGER DEFAULT 1,
            dog_xp INTEGER DEFAULT 0,
            bones INTEGER DEFAULT 0,
            PRIMARY KEY (user_id, chat_id)
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS groups (
            chat_id INTEGER PRIMARY KEY,
            active INTEGER DEFAULT 1
        )
    """)
    conn.commit()
    conn.close()


def get_user(user_id, chat_id, username):
    conn = get_conn()
    row = conn.execute(
        "SELECT * FROM users WHERE user_id=? AND chat_id=?", (user_id, chat_id)
    ).fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO users (user_id, chat_id, username) VALUES (?,?,?)",
            (user_id, chat_id, username),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM users WHERE user_id=? AND chat_id=?", (user_id, chat_id)
        ).fetchone()
    conn.close()
    return row


def update_user(user_id, chat_id, **fields):
    conn = get_conn()
    sets = ", ".join(f"{k}=?" for k in fields)
    values = list(fields.values()) + [user_id, chat_id]
    conn.execute(f"UPDATE users SET {sets} WHERE user_id=? AND chat_id=?", values)
    conn.commit()
    conn.close()


# ==================== تشخیص پارس کردن ====================
async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.message is None or update.message.text is None:
        return
    if update.effective_chat.type not in ("group", "supergroup"):
        return

    text = update.message.text.strip()
    tokens = text.split()
    if not tokens or not all(t in BARK_TOKENS for t in tokens):
        return

    user = update.effective_user
    chat_id = update.effective_chat.id
    row = get_user(user.id, chat_id, user.username or user.first_name)

    now = time.time()
    if now - row["last_bark"] < BARK_COOLDOWN_SECONDS:
        remaining = int(BARK_COOLDOWN_SECONDS - (now - row["last_bark"]))
        await update.message.reply_text(
            f"یکم صبر کن سگت خسته نشه 🐶 ({remaining} ثانیه دیگه دوباره پارس کن)"
        )
        return

    new_score = row["score"] + BARK_POINTS
    update_user(user.id, chat_id, score=new_score, last_bark=now)
    await update.message.reply_text(f"هاپ هاپ! 🐕 یک امتیاز گرفتی. امتیاز کل: {new_score}")


# ==================== رویداد استخوان ====================
async def spawn_bone(context: ContextTypes.DEFAULT_TYPE):
    chat_id = context.job.chat_id
    keyboard = InlineKeyboardMarkup(
        [[InlineKeyboardButton("🦴 برداشتن استخوان", callback_data="grab_bone")]]
    )
    await context.bot.send_message(
        chat_id=chat_id,
        text="یک استخوان توی گروه پیدا شد! 🦴 کی اول می‌گیره؟",
        reply_markup=keyboard,
    )


async def grab_bone(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    chat_id = update.effective_chat.id
    user = update.effective_user
    await query.answer()

    try:
        await query.edit_message_text(f"🦴 استخوان رو {user.first_name} برداشت!")
    except Exception:
        pass

    row = get_user(user.id, chat_id, user.username or user.first_name)
    update_user(user.id, chat_id, bones=row["bones"] + 1)

    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("🍖 بده به سگ بخوره", callback_data="eat_bone"),
        InlineKeyboardButton("💰 بفروش", callback_data="sell_bone"),
    ]])
    await context.bot.send_message(
        chat_id=chat_id,
        text=f"{user.first_name} چیکار می‌کنی با استخوان؟",
        reply_markup=keyboard,
    )


async def handle_bone_decision(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user = update.effective_user
    chat_id = update.effective_chat.id
    await query.answer()

    row = get_user(user.id, chat_id, user.username or user.first_name)
    if row["bones"] <= 0:
        await query.edit_message_text("دیگه استخوانی نداری که ازش استفاده کنی 🐾")
        return

    if query.data == "eat_bone":
        new_xp = row["dog_xp"] + 20
        new_level = row["dog_level"]
        leveled_up = False
        if new_xp >= XP_PER_LEVEL:
            new_xp -= XP_PER_LEVEL
            new_level += 1
            leveled_up = True
        update_user(user.id, chat_id, bones=row["bones"] - 1, dog_xp=new_xp, dog_level=new_level)
        msg = f"سگ {user.first_name} استخوان رو خورد و خوشحال شد! 🐶"
        if leveled_up:
            msg += f"\nسگت لول رفت! حالا لول {new_level} هست 🎉"
        await query.edit_message_text(msg)

    elif query.data == "sell_bone":
        reward = random.randint(*SELL_POINTS_RANGE)
        update_user(user.id, chat_id, bones=row["bones"] - 1, score=row["score"] + reward)
        await query.edit_message_text(f"استخوان رو فروختی و {reward} امتیاز گرفتی! 💰")


async def callback_router(update: Update, context: ContextTypes.DEFAULT_TYPE):
    data = update.callback_query.data
    if data == "grab_bone":
        await grab_bone(update, context)
    elif data in ("eat_bone", "sell_bone"):
        await handle_bone_decision(update, context)


# ==================== اضافه شدن ربات به گروه ====================
async def on_bot_added(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_member = update.my_chat_member
    if chat_member.new_chat_member.status not in ("member", "administrator"):
        return

    chat = chat_member.chat
    if chat.type not in ("group", "supergroup"):
        return

    member_count = await context.bot.get_chat_member_count(chat.id)
    if member_count < MIN_GROUP_MEMBERS:
        await context.bot.send_message(
            chat.id,
            f"این گروه کمتر از {MIN_GROUP_MEMBERS} عضو داره، من اینجا فعال نمیشم.\n"
            f"وقتی گروه بزرگ‌تر شد با دستور /activate دوباره فعالم کن.",
        )
        await context.bot.leave_chat(chat.id)
        return

    conn = get_conn()
    conn.execute("INSERT OR REPLACE INTO groups (chat_id, active) VALUES (?, 1)", (chat.id,))
    conn.commit()
    conn.close()

    context.job_queue.run_repeating(
        spawn_bone, interval=BONE_INTERVAL_SECONDS, first=BONE_INTERVAL_SECONDS,
        chat_id=chat.id, name=f"bone_{chat.id}",
    )
    await context.bot.send_message(
        chat.id,
        "سلام! 🐕 من ربات سگ‌بازی هستم.\n"
        f"با گفتن «هاپ هاپ» یا «واق واق» (هر {BARK_COOLDOWN_SECONDS} ثانیه یک‌بار) امتیاز بگیرید.\n"
        f"هر {BONE_INTERVAL_SECONDS // 60} دقیقه یک استخوان توی گروه پیدا میشه!\n"
        "برای جدول امتیازات: /score",
    )


# ==================== فعال‌سازی دستی ====================
async def manual_activate(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat.type not in ("group", "supergroup"):
        await update.message.reply_text("این دستور فقط توی گروه کار می‌کنه.")
        return

    member_count = await context.bot.get_chat_member_count(chat.id)
    if member_count < MIN_GROUP_MEMBERS:
        await update.message.reply_text(f"هنوز کمتر از {MIN_GROUP_MEMBERS} عضو دارید.")
        return

    jobs = context.job_queue.get_jobs_by_name(f"bone_{chat.id}")
    if not jobs:
        context.job_queue.run_repeating(
            spawn_bone, interval=BONE_INTERVAL_SECONDS, first=BONE_INTERVAL_SECONDS,
            chat_id=chat.id, name=f"bone_{chat.id}",
        )
    await update.message.reply_text("فعال شد! 🐶")


# ==================== جدول امتیازات ====================
async def leaderboard(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    conn = get_conn()
    rows = conn.execute(
        "SELECT username, score, dog_level FROM users WHERE chat_id=? ORDER BY score DESC LIMIT 10",
        (chat_id,),
    ).fetchall()
    conn.close()

    if not rows:
        await update.message.reply_text("هنوز کسی امتیازی نگرفته!")
        return

    text = "🏆 جدول امتیازات گروه:\n\n"
    for i, r in enumerate(rows, start=1):
        name = r["username"] or "بی‌نام"
        text += f"{i}. {name} — {r['score']} امتیاز (سگ لول {r['dog_level']})\n"
    await update.message.reply_text(text)


# ==================== وضعیت سگ شخصی ====================
async def my_dog(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat_id = update.effective_chat.id
    row = get_user(user.id, chat_id, user.username or user.first_name)
    await update.message.reply_text(
        f"🐶 سگ تو:\nلول: {row['dog_level']}\nتجربه: {row['dog_xp']}/{XP_PER_LEVEL}\n"
        f"امتیاز کل: {row['score']}\nاستخوان‌های موجود: {row['bones']}"
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🐕 راهنمای ربات سگ‌بازی:\n\n"
        "- بگو «هاپ هاپ» یا «واق واق» (هر ۶۰ ثانیه یک‌بار) تا امتیاز بگیری\n"
        "- هر ۲۰ دقیقه یک استخوان توی گروه پیدا میشه، روی دکمه‌ش بزن تا برداریش\n"
        "- استخوان رو می‌تونی بدی سگت بخوره (لول میره) یا بفروشی (امتیاز میگیری)\n\n"
        "دستورات:\n"
        "/score - جدول امتیازات گروه\n"
        "/mydog - وضعیت سگ تو\n"
        "/activate - فعال کردن ربات بعد از رسیدن گروه به ۱۰ عضو"
    )


def main():
    init_db()
    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", help_command))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("score", leaderboard))
    app.add_handler(CommandHandler("mydog", my_dog))
    app.add_handler(CommandHandler("activate", manual_activate))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.add_handler(CallbackQueryHandler(callback_router))
    app.add_handler(ChatMemberHandler(on_bot_added, ChatMemberHandler.MY_CHAT_MEMBER))

    log.info("ربات روشن شد...")
    app.run_polling()


if __name__ == "__main__":
    main()
