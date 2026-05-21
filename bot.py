import logging
import os
import re
import asyncio
import threading
from datetime import datetime, timedelta
from http.server import HTTPServer, BaseHTTPRequestHandler
from telegram import Update, ReplyKeyboardRemove
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    ConversationHandler, ContextTypes, filters
)
from apscheduler.schedulers.asyncio import AsyncIOScheduler
import database as db

logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.environ.get("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
ADMIN_IDS = list(map(int, os.environ.get("ADMIN_IDS", "123456789").split(",")))
PORT = int(os.environ.get("PORT", 8080))

(REGISTER_NAME, REGISTER_SURNAME,
 TEST_CODE, TEST_ANSWERS,
 ADMIN_TEST_NAME, ADMIN_TEST_CODE, ADMIN_TEST_ANSWERS, ADMIN_TEST_TIME,
 ADMIN_SET_SESSION_TEST, ADMIN_SET_SESSION_START, ADMIN_SET_SESSION_DURATION) = range(11)

scheduler = AsyncIOScheduler()


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot ishlayapti!")
    def log_message(self, format, *args):
        pass


def run_web_server():
    server = HTTPServer(("0.0.0.0", PORT), HealthHandler)
    server.serve_forever()


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


def parse_answers(text: str) -> list:
    text = text.strip().lower()
    if re.match(r'^(\d+[a-e]\s*)+$', text):
        return [m.group(1) for m in re.finditer(r'\d+([a-e])', text)]
    if re.match(r'^[a-e]+$', text):
        return list(text)
    return []


def calculate_result(user_answers, correct_answers):
    total = len(correct_answers)
    if total == 0:
        return 0, 0, 0
    correct = sum(1 for u, c in zip(user_answers, correct_answers) if u == c)
    wrong = total - correct
    percent = round(correct / total * 100)
    return correct, wrong, percent


def format_result_message(name, surname, test_name, user_answers, correct_answers):
    correct, wrong, percent = calculate_result(user_answers, correct_answers)
    total = len(correct_answers)
    lines = [
        f"📊 <b>Natija: {test_name}</b>",
        f"👤 {surname} {name}", "",
        f"✅ To'g'ri: <b>{correct}/{total}</b>",
        f"❌ Noto'g'ri: <b>{wrong}/{total}</b>",
        f"📈 Foiz: <b>{percent}%</b>", "",
        "━━━━━━━━━━━━━━━━",
    ]
    for i, (u, c) in enumerate(zip(user_answers, correct_answers), 1):
        status = "✅" if u == c else "❌"
        lines.append(f"{status} {i}-savol: Siz: <b>{u.upper()}</b> | To'g'ri: <b>{c.upper()}</b>")
    return "\n".join(lines)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    user = db.get_user(user_id)
    if user:
        await update.message.reply_text(
            f"👋 Xush kelibsiz, <b>{user['surname']} {user['name']}</b>!\n\nTest topshirish uchun /test yuboring.",
            parse_mode="HTML"
        )
        return ConversationHandler.END
    await update.message.reply_text("👋 Salom! Test botiga xush kelibsiz.\n\nIsmingizni kiriting:")
    return REGISTER_NAME


async def register_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['name'] = update.message.text.strip()
    await update.message.reply_text("Familiyangizni kiriting:")
    return REGISTER_SURNAME


async def register_surname(update: Update, context: ContextTypes.DEFAULT_TYPE):
    name = context.user_data['name']
    surname = update.message.text.strip()
    user_id = update.effective_user.id
    username = update.effective_user.username or ""
    db.add_user(user_id, name, surname, username)
    await update.message.reply_text(
        f"✅ Ro'yxatdan o'tdingiz!\n\n👤 <b>{surname} {name}</b>\n\nTest uchun /test yuboring.",
        parse_mode="HTML"
    )
    return ConversationHandler.END


async def test_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not db.get_user(update.effective_user.id):
        await update.message.reply_text("Avval ro'yxatdan o'ting. /start yuboring.")
        return ConversationHandler.END
    await update.message.reply_text("📝 Test kodini kiriting:")
    return TEST_CODE


async def test_code_received(update: Update, context: ContextTypes.DEFAULT_TYPE):
    code = update.message.text.strip()
    test = db.get_test_by_code(code)
    if not test:
        await update.message.reply_text("❌ Kod topilmadi. Qaytadan kiriting yoki /cancel.")
        return TEST_CODE

    session = db.get_active_session(test['id'])
    if session:
        now = datetime.now()
        start_time = datetime.fromisoformat(session['start_time'])
        end_time = datetime.fromisoformat(session['end_time'])
        if now < start_time:
            wait = int((start_time - now).total_seconds() / 60)
            await update.message.reply_text(
                f"⏳ Test hali boshlanmadi.\nBoshlanish: <b>{start_time.strftime('%H:%M')}</b>\n~{wait} daqiqadan so'ng.",
                parse_mode="HTML"
            )
            return ConversationHandler.END
        if now > end_time:
            await update.message.reply_text("❌ Bu test sessiyasi tugagan.")
            return ConversationHandler.END
        context.user_data['session_id'] = session['id']
        context.user_data['time_limit'] = int((end_time - now).total_seconds() / 60)
    else:
        context.user_data['session_id'] = None
        context.user_data['time_limit'] = test['time_limit']

    user_id = update.effective_user.id
    if db.has_attempted(user_id, test['id'], context.user_data.get('session_id')):
        await update.message.reply_text("⚠️ Siz bu testni allaqachon topshirgansiz.")
        return ConversationHandler.END

    context.user_data['test'] = test
    await update.message.reply_text(
        f"📋 <b>{test['name']}</b>\n\n"
        f"📊 Savollar: <b>{test['question_count']}</b> ta\n"
        f"⏱ Vaqt: <b>{context.user_data['time_limit']} daqiqa</b>\n\n"
        f"Javoblarni kiriting:\n• <code>abcdabcafa</code>\n• <code>1a2b3c4d5b</code>",
        parse_mode="HTML"
    )
    return TEST_ANSWERS


async def test_answers_received(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    user = db.get_user(user_id)
    test = context.user_data['test']
    session_id = context.user_data.get('session_id')
    correct_answers = list(test['answers'].lower())
    user_answers = parse_answers(update.message.text)

    if not user_answers:
        await update.message.reply_text(
            "❌ Format noto'g'ri.\nMasalan: <code>abcdabcafa</code> yoki <code>1a2b3c4d5b</code>",
            parse_mode="HTML"
        )
        return TEST_ANSWERS
    if len(user_answers) != len(correct_answers):
        await update.message.reply_text(
            f"❌ Javoblar soni noto'g'ri.\nKerakli: <b>{len(correct_answers)}</b> ta\n"
            f"Kiritilgan: <b>{len(user_answers)}</b> ta\n\nQaytadan kiriting:",
            parse_mode="HTML"
        )
        return TEST_ANSWERS

    correct, wrong, percent = calculate_result(user_answers, correct_answers)
    db.save_result(user_id, test['id'], session_id, "".join(user_answers), correct, wrong, percent)
    await update.message.reply_text(
        format_result_message(user['name'], user['surname'], test['name'], user_answers, correct_answers),
        parse_mode="HTML"
    )
    for admin_id in ADMIN_IDS:
        try:
            await context.bot.send_message(
                admin_id,
                f"🔔 Yangi natija!\n👤 {user['surname']} {user['name']}\n"
                f"📋 {test['name']}\n✅ {correct}/{test['question_count']} — {percent}%"
            )
        except Exception:
            pass
    return ConversationHandler.END


async def admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("❌ Siz admin emassiz.")
        return
    await update.message.reply_text(
        "🛠 <b>Admin Panel</b>\n\n"
        "/addtest — Yangi test qo'shish\n"
        "/mytests — Barcha testlar\n"
        "/rating — Reyting\n"
        "/testresults — Natijalar\n"
        "/setsession — Sessiya yaratish\n"
        "/users — Foydalanuvchilar",
        parse_mode="HTML"
    )


async def add_test_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return ConversationHandler.END
    await update.message.reply_text("📝 Test nomini kiriting:")
    return ADMIN_TEST_NAME

async def add_test_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['new_test_name'] = update.message.text.strip()
    await update.message.reply_text("🔑 Test kodi (masalan: <code>MATH2024</code>):", parse_mode="HTML")
    return ADMIN_TEST_CODE

async def add_test_code(update: Update, context: ContextTypes.DEFAULT_TYPE):
    code = update.message.text.strip().upper()
    if db.get_test_by_code(code):
        await update.message.reply_text("❌ Bu kod ishlatilgan. Boshqa kod:")
        return ADMIN_TEST_CODE
    context.user_data['new_test_code'] = code
    await update.message.reply_text("✅ To'g'ri javoblar (masalan: <code>abcdabcd</code>):", parse_mode="HTML")
    return ADMIN_TEST_ANSWERS

async def add_test_answers(update: Update, context: ContextTypes.DEFAULT_TYPE):
    answers = update.message.text.strip().lower()
    if not re.match(r'^[a-e]+$', answers):
        await update.message.reply_text("❌ Faqat a,b,c,d,e harflar. Qaytadan:")
        return ADMIN_TEST_ANSWERS
    context.user_data['new_test_answers'] = answers
    await update.message.reply_text("⏱ Vaqt (daqiqada, masalan: <code>60</code>):", parse_mode="HTML")
    return ADMIN_TEST_TIME

async def add_test_time(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        time_limit = int(update.message.text.strip())
    except ValueError:
        await update.message.reply_text("❌ Raqam kiriting. Masalan: 60")
        return ADMIN_TEST_TIME
    name = context.user_data['new_test_name']
    code = context.user_data['new_test_code']
    answers = context.user_data['new_test_answers']
    db.add_test(name, code, answers, time_limit, update.effective_user.id)
    await update.message.reply_text(
        f"✅ <b>Test qo'shildi!</b>\n\n📋 {name}\n🔑 <code>{code}</code>\n"
        f"📊 {len(answers)} savol | ⏱ {time_limit} daqiqa",
        parse_mode="HTML"
    )
    return ConversationHandler.END


async def my_tests(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    tests = db.get_all_tests()
    if not tests:
        await update.message.reply_text("Hech qanday test yo'q.")
        return
    lines = ["📋 <b>Barcha testlar:</b>\n"]
    for t in tests:
        lines.append(f"• <b>{t['name']}</b>\n  🔑 <code>{t['code']}</code> | {t['question_count']} savol | {t['time_limit']} daq\n")
    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


async def rating(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    tests = db.get_all_tests()
    if not tests:
        await update.message.reply_text("Testlar yo'q.")
        return
    args = context.args
    selected_tests = [db.get_test_by_code(args[0].upper())] if args else tests
    for test in selected_tests:
        if not test:
            continue
        results = db.get_test_results(test['id'])
        if not results:
            await update.message.reply_text(f"📊 <b>{test['name']}</b> — natija yo'q.", parse_mode="HTML")
            continue
        lines = [f"🏆 <b>Reyting: {test['name']}</b>\n"]
        for i, r in enumerate(results, 1):
            medal = ["🥇", "🥈", "🥉"][i-1] if i <= 3 else f"{i}."
            lines.append(f"{medal} {r['surname']} {r['name']} — <b>{r['correct']}/{test['question_count']}</b> ({r['percent']}%)")
        await update.message.reply_text("\n".join(lines), parse_mode="HTML")


async def test_results(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    tests = db.get_all_tests()
    if not tests:
        await update.message.reply_text("Testlar yo'q.")
        return
    lines = []
    for test in tests:
        results = db.get_test_results(test['id'])
        lines.append(f"📋 <b>{test['name']}</b> — {len(results)} ta natija")
        for r in results[:10]:
            lines.append(f"  • {r['surname']} {r['name']}: {r['correct']}/{test['question_count']} ({r['percent']}%) — {r['submitted_at'][:16]}")
        if len(results) > 10:
            lines.append(f"  ... va yana {len(results)-10} ta")
        lines.append("")
    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


async def users_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    users = db.get_all_users()
    lines = [f"👥 <b>Foydalanuvchilar: {len(users)} ta</b>\n"]
    for u in users:
        lines.append(f"• {u['surname']} {u['name']} (@{u['username'] or '—'})")
    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


async def set_session_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return ConversationHandler.END
    tests = db.get_all_tests()
    if not tests:
        await update.message.reply_text("Avval test qo'shing /addtest")
        return ConversationHandler.END
    lines = ["Qaysi test uchun sessiya?\n"]
    for t in tests:
        lines.append(f"• <code>{t['code']}</code> — {t['name']}")
    lines.append("\nTest kodini kiriting:")
    await update.message.reply_text("\n".join(lines), parse_mode="HTML")
    return ADMIN_SET_SESSION_TEST

async def set_session_test(update: Update, context: ContextTypes.DEFAULT_TYPE):
    code = update.message.text.strip().upper()
    test = db.get_test_by_code(code)
    if not test:
        await update.message.reply_text("❌ Kod topilmadi. Qaytadan:")
        return ADMIN_SET_SESSION_TEST
    context.user_data['session_test'] = test
    await update.message.reply_text("📅 Boshlanish vaqti (masalan: <code>2024-12-25 09:00</code>):", parse_mode="HTML")
    return ADMIN_SET_SESSION_START

async def set_session_time(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        start_time = datetime.strptime(update.message.text.strip(), "%Y-%m-%d %H:%M")
    except ValueError:
        await update.message.reply_text("❌ Format: <code>2024-12-25 09:00</code>", parse_mode="HTML")
        return ADMIN_SET_SESSION_START
    context.user_data['session_start'] = start_time
    await update.message.reply_text("⏱ Davomiylik (daqiqada, masalan: <code>60</code>):", parse_mode="HTML")
    return ADMIN_SET_SESSION_DURATION

async def set_session_duration(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        duration = int(update.message.text.strip())
    except ValueError:
        await update.message.reply_text("❌ Raqam kiriting. Masalan: 60")
        return ADMIN_SET_SESSION_DURATION
    test = context.user_data['session_test']
    start_time = context.user_data['session_start']
    end_time = start_time + timedelta(minutes=duration)
    session_id = db.create_session(test['id'], start_time, end_time)
    await update.message.reply_text(
        f"✅ <b>Sessiya yaratildi!</b>\n\n📋 {test['name']}\n🔑 <code>{test['code']}</code>\n"
        f"🕐 {start_time.strftime('%Y-%m-%d %H:%M')} → {end_time.strftime('%H:%M')}\n⏱ {duration} daqiqa",
        parse_mode="HTML"
    )

    async def notify_users():
        users = db.get_all_users()
        for user in users:
            try:
                await context.bot.send_message(
                    user['chat_id'],
                    f"🔔 <b>Test boshlanmoqda!</b>\n\n📋 {test['name']}\n"
                    f"🔑 Kod: <code>{test['code']}</code>\n⏱ {duration} daqiqa\n\nHoziroq /test yuboring!",
                    parse_mode="HTML"
                )
            except Exception:
                pass

    scheduler.add_job(notify_users, 'date', run_date=start_time, id=f"session_{session_id}")
    return ConversationHandler.END


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    await update.message.reply_text("❌ Bekor qilindi.", reply_markup=ReplyKeyboardRemove())
    return ConversationHandler.END


async def post_init(application):
    scheduler.start()
    logger.info("Scheduler ishga tushdi ✅")


def main():
    db.init_db()

    web_thread = threading.Thread(target=run_web_server, daemon=True)
    web_thread.start()
    logger.info(f"Web server port {PORT} da ishga tushdi")

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .build()
    )

    reg_conv = ConversationHandler(
        entry_points=[CommandHandler("start", start)],
        states={
            REGISTER_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, register_name)],
            REGISTER_SURNAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, register_surname)],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
        allow_reentry=True
    )
    test_conv = ConversationHandler(
        entry_points=[CommandHandler("test", test_start)],
        states={
            TEST_CODE: [MessageHandler(filters.TEXT & ~filters.COMMAND, test_code_received)],
            TEST_ANSWERS: [MessageHandler(filters.TEXT & ~filters.COMMAND, test_answers_received)],
        },
        fallbacks=[CommandHandler("cancel", cancel)]
    )
    addtest_conv = ConversationHandler(
        entry_points=[CommandHandler("addtest", add_test_start)],
        states={
            ADMIN_TEST_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_test_name)],
            ADMIN_TEST_CODE: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_test_code)],
            ADMIN_TEST_ANSWERS: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_test_answers)],
            ADMIN_TEST_TIME: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_test_time)],
        },
        fallbacks=[CommandHandler("cancel", cancel)]
    )
    session_conv = ConversationHandler(
        entry_points=[CommandHandler("setsession", set_session_start)],
        states={
            ADMIN_SET_SESSION_TEST: [MessageHandler(filters.TEXT & ~filters.COMMAND, set_session_test)],
            ADMIN_SET_SESSION_START: [MessageHandler(filters.TEXT & ~filters.COMMAND, set_session_time)],
            ADMIN_SET_SESSION_DURATION: [MessageHandler(filters.TEXT & ~filters.COMMAND, set_session_duration)],
        },
        fallbacks=[CommandHandler("cancel", cancel)]
    )

    app.add_handler(reg_conv)
    app.add_handler(test_conv)
    app.add_handler(addtest_conv)
    app.add_handler(session_conv)
    app.add_handler(CommandHandler("admin", admin_panel))
    app.add_handler(CommandHandler("mytests", my_tests))
    app.add_handler(CommandHandler("rating", rating))
    app.add_handler(CommandHandler("testresults", test_results))
    app.add_handler(CommandHandler("users", users_list))

    logger.info("Bot ishga tushdi ✅")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
   # asyncio.run()
    asyncio.run(main())
