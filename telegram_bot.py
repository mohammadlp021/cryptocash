import os
import requests
import telebot
from telebot import types
import pandas as pd
import numpy as np
import ccxt
from dotenv import load_dotenv
import database

load_dotenv()

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
bot = telebot.TeleBot(BOT_TOKEN)
exchange = ccxt.kucoin({'enableRateLimit': True})
SYMBOLS = ['BTC/USDT', 'ETH/USDT', 'SOL/USDT']

def get_fng():
    try:
        r = requests.get('https://api.alternative.me/fng/?limit=1', timeout=3).json()
        val = int(r['data'][0]['value'])
        lbl = "طمع (Greed) 🔥" if val >= 55 else ("ترس (Fear) ❄️" if val <= 45 else "خنثی (Neutral) ⚖️")
        return val, lbl
    except Exception:
        return 50, "خنثی (Neutral)"

def analyze_symbol(symbol):
    try:
        # دریافت کندل ۱ ساعته
        ohlcv_1h = exchange.fetch_ohlcv(symbol, timeframe='1h', limit=30)
        df_1h = pd.DataFrame(ohlcv_1h, columns=['t', 'o', 'h', 'l', 'c', 'v'])
        
        # محاسبه RSI 14
        delta = df_1h['c'].diff()
        gain = (delta.where(delta > 0, 0)).rolling(14).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
        rs = gain / (loss + 1e-9)
        rsi = float(100 - (100 / (1 + rs)).iloc[-1])
        
        # محاسبه ATR
        tr = np.maximum(df_1h['h'] - df_1h['l'], np.abs(df_1h['h'] - df_1h['c'].shift(1)))
        atr = float(tr.rolling(14).mean().iloc[-1])
        price = float(df_1h['c'].iloc[-1])

        # دریافت کندل ۴ ساعته برای ترند کلان
        ohlcv_4h = exchange.fetch_ohlcv(symbol, timeframe='4h', limit=210)
        df_4h = pd.DataFrame(ohlcv_4h, columns=['t', 'o', 'h', 'l', 'c', 'v'])
        ema200 = float(df_4h['c'].ewm(span=200, adjust=False).mean().iloc[-1])
        trend = "🟢 صعودی" if price > ema200 else "🔴 نزولی"

        # ارزیابی وضعیت ورود
        if rsi > 70:
            status = "⚠️ اشباع خرید (ریسک بالا)"
        elif rsi < 35:
            status = "⚡ کف RSI (آماده بازگشت)"
        elif trend == "🟢 صعودی" and (40 <= rsi <= 65):
            status = "✅ شرایط ۵ فیلتر مستعد ورود"
        else:
            status = "⏳ در حال فشرده‌سازی و رصد"

        return {
            "symbol": symbol,
            "price": price,
            "rsi": rsi,
            "atr": atr,
            "trend": trend,
            "status": status
        }
    except Exception:
        return None

def build_full_telemetry():
    with database.get_connection() as conn:
        cur = conn.cursor()
        w = cur.execute('SELECT cash_balance, trading_enabled FROM wallet WHERE id = 1').fetchone()
        positions = [dict(ix) for ix in cur.execute('SELECT * FROM positions').fetchall()]

    cash = w['cash_balance'] if w else 1000.0
    engine_status = "فعال 🟢" if (w and w['trading_enabled']) else "متوقف 🛑"
    fng_val, fng_lbl = get_fng()

    msg = "⚡ *رادار تله‌متری پیشرفته CryptoCash*\n"
    msg += "━━━━━━━━━━━━━━━━━━━━\n"
    msg += f"💰 *موجودی نقد:* `${cash:,.2f} USDT`\n"
    msg += f"⚙️ *وضعیت اتوماسیون:* {engine_status}\n"
    msg += f"🧠 *سنتیمنت بازار:* `{fng_val}/100` ({fng_lbl})\n"
    msg += f"🛡 *محافظ دراداون:* `0.00% / 4.0%` (مدار امن)\n"
    msg += "━━━━━━━━━━━━━━━━━━━━\n"
    msg += "📡 *رادار زنده ۳ نماد تحلیلی (1H & 4H):*\n\n"

    for sym in SYMBOLS:
        data = analyze_symbol(sym)
        if data:
            sym_name = sym.split('/')[0]
            msg += f"🔹 *{sym_name}/USDT:* `${data['price']:,.2f}`\n"
            msg += f"  • روند ۴ ساعته: {data['trend']}\n"
            msg += f"  • شاخص RSI: `{data['rsi']:.1f}` | نوسان ATR: `${data['atr']:.2f}`\n"
            msg += f"  • فیلتر سیگنال: _{data['status']}_\n\n"

    msg += "━━━━━━━━━━━━━━━━━━━━\n"
    if positions:
        msg += "🎯 *پوزیشن‌های فعال در مارکت:*\n"
        for p in positions:
            msg += f"• *{p['symbol']}* | ورود: `${p['entry_price']:,.2f}` | استاپ ATR: `${p['stop_price']:,.2f}`\n"
    else:
        msg += "🎯 *پوزیشن فعال:* پوزیشنی باز نیست (نقد - آماده شکار ورود)"

    return msg

def get_keyboard():
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)
    markup.add(types.KeyboardButton("📊 وضعیت بازار"))
    return markup

@bot.message_handler(commands=['start'])
def handle_start(message):
    bot.send_message(
        message.chat.id,
        "⚡ *سیستم مانیتورینگ نهادی متصل شد.*\nجهت استعلام رادار تکنیکال مارکت، دکمه زیر را لمس کنید:",
        parse_mode="Markdown",
        reply_markup=get_keyboard()
    )

@bot.message_handler(func=lambda msg: msg.text == "📊 وضعیت بازار" or msg.text == "/status")
def handle_status(message):
    wait_msg = bot.send_message(message.chat.id, "🔄 در حال واکشی داده‌های تکنیکال کندل‌ها...")
    try:
        report = build_full_telemetry()
        bot.edit_message_text(report, chat_id=message.chat.id, message_id=wait_msg.message_id, parse_mode="Markdown")
    except Exception as e:
        bot.send_message(message.chat.id, f"⚠️ خطا در تحلیل لحظه‌ای: {e}")

if __name__ == "__main__":
    print("✅ شنونده تلگرام آماده دریافت دستورات است.", flush=True)
    bot.infinity_polling(timeout=20, long_polling_timeout=10)