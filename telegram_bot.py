import os
import requests
import telebot
from telebot import types
from dotenv import load_dotenv
import database

load_dotenv()

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
ALLOWED_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

if not BOT_TOKEN:
    print("❌ خطای توکن: متغیر TELEGRAM_BOT_TOKEN در محیط یافت نشد!", flush=True)

bot = telebot.TeleBot(BOT_TOKEN)

def get_fng():
    try:
        r = requests.get('https://api.alternative.me/fng/?limit=1', timeout=4).json()
        val = int(r['data'][0]['value'])
        classification = r['data'][0]['value_classification']
        return val, classification
    except:
        return 50, "Neutral"

def build_status_report():
    # ۱. موجودی و وضعیت
    with database.get_connection() as conn:
        cur = conn.cursor()
        w = cur.execute('SELECT cash_balance, trading_enabled FROM wallet WHERE id = 1').fetchone()
        positions = [dict(ix) for ix in cur.execute('SELECT * FROM positions').fetchall()]
    
    cash = w['cash_balance'] if w else 0.0
    status_text = "فعال 🟢" if (w and w['trading_enabled']) else "متوقف 🛑"
    fng_val, fng_class = get_fng()

    # ۲. ساخت متن گزارش
    msg = f"📊 *گزارش زنده تله‌متری سیستم CryptoCash*\n\n"
    msg += f"💰 *موجودی نقد:* `${cash:,.2f} USDT`\n"
    msg += f"⚙️ *وضعیت موتور:* {status_text}\n"
    msg += f"🧠 *شاخص ترس و طمع:* `{fng_val}/100` ({fng_class})\n"
    msg += "━━━━━━━━━━━━━━━━━━━\n"

    # ۳. پوزیشن‌های باز
    if not positions:
        msg += "🎯 *پوزیشن‌های فعال:* هیچ پوزیشن بازی وجود ندارد.\n"
    else:
        msg += "🎯 *پوزیشن‌های فعال در مارکت:*\n"
        for p in positions:
            msg += f"• *{p['symbol']}* | ورود: `${p['entry_price']:,.2f}` | استاپ: `${p['stop_price']:,.2f}`\n"

    msg += "━━━━━━━━━━━━━━━━━━━\n"
    msg += "📡 *استراتژی ۵ فیلتره:* پایش ۱H و ۴H روی BTC ، ETH و SOL فعال است."
    return msg

def get_keyboard():
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    btn_status = types.KeyboardButton("📊 وضعیت بازار")
    markup.add(btn_status)
    return markup

@bot.message_handler(commands=['start'])
def handle_start(message):
    bot.send_message(
        message.chat.id,
        "⚡ *سیستم مانیتورینگ تلگرام فعال شد.*\nبرای دریافت آخرین وضعیت پورتفوی و مارکت دکمه زیر را لمس کنید:",
        parse_mode="Markdown",
        reply_markup=get_keyboard()
    )

@bot.message_handler(func=lambda msg: msg.text == "📊 وضعیت بازار" or msg.text == "/status")
def handle_market_status(message):
    report = build_status_report()
    bot.send_message(message.chat.id, report, parse_mode="Markdown", reply_markup=get_keyboard())

def main():
    print("✅ شنونده تلگرام (Telegram Polling Listener) با موفقیت روشن شد.", flush=True)
    bot.infinity_polling(timeout=20, long_polling_timeout=10)

if __name__ == "__main__":
    main()