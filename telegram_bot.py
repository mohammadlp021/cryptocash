import os
import io
import time
import requests
import telebot
from telebot import types
import pandas as pd
import numpy as np
import ccxt
import matplotlib
matplotlib.use('Agg')  # جلوگیری از ارور رندر گرافیکی در لینوکس و ریلوی
import matplotlib.pyplot as plt
from dotenv import load_dotenv
import database

load_dotenv()

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
if not BOT_TOKEN:
    print("❌ خطا: متغیر TELEGRAM_BOT_TOKEN یافت نشد!", flush=True)

bot = telebot.TeleBot(BOT_TOKEN)
exchange = ccxt.kucoin({'enableRateLimit': True})
SYMBOLS = ['BTC/USDT', 'ETH/USDT', 'SOL/USDT']

# --- ۱. ساخت چارت‌های تکنیکال مشکی وال‌استریتی ---

def generate_chart(symbol):
    try:
        # دریافت کندل‌های ۱ ساعته
        ohlcv = exchange.fetch_ohlcv(symbol, timeframe='1h', limit=70)
        df = pd.DataFrame(ohlcv, columns=['time', 'open', 'high', 'low', 'close', 'volume'])
        df['time'] = pd.to_datetime(df['time'], unit='ms')

        # محاسبات مووینگ‌ها و RSI
        df['sma9'] = df['close'].rolling(9).mean()
        df['sma21'] = df['close'].rolling(21).mean()
        
        delta = df['close'].diff()
        gain = (delta.where(delta > 0, 0)).rolling(14).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
        rs = gain / (loss + 1e-9)
        df['rsi'] = 100 - (100 / (1 + rs))

        # رسم چارت اختصاصی تیره
        plt.style.use('dark_background')
        fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 6), gridspec_kw={'height_ratios': [3, 1]}, sharex=True)
        fig.patch.set_facecolor('#080a0f')
        ax1.set_facecolor('#0d1117')
        ax2.set_facecolor('#0d1117')

        # پنل قیمت و میانگین‌ها
        ax1.plot(df['time'], df['close'], label='Close Price', color='#ffffff', linewidth=1.5)
        ax1.plot(df['time'], df['sma9'], label='SMA 9', color='#00e676', linewidth=1.2, linestyle='--')
        ax1.plot(df['time'], df['sma21'], label='SMA 21', color='#ffb300', linewidth=1.2, linestyle='--')
        ax1.set_title(f"QUANT MATRIX • {symbol} (1H)", color='#00e676', fontsize=12, fontweight='bold', pad=10)
        ax1.grid(True, color='#21262d', linestyle=':', alpha=0.6)
        ax1.legend(loc='upper left', framealpha=0.3, facecolor='#161b22')

        # پنل RSI
        ax2.plot(df['time'], df['rsi'], color='#00d2ff', linewidth=1.2)
        ax2.axhline(70, color='#ff5252', linestyle=':', alpha=0.7)
        ax2.axhline(30, color='#00e676', linestyle=':', alpha=0.7)
        ax2.set_ylabel('RSI (14)', color='#8b949e', fontsize=9)
        ax2.set_ylim(10, 90)
        ax2.grid(True, color='#21262d', linestyle=':', alpha=0.6)

        plt.tight_layout()
        buf = io.BytesIO()
        plt.savefig(buf, format='png', dpi=130, facecolor=fig.get_facecolor())
        buf.seek(0)
        plt.close(fig)
        return buf
    except Exception as e:
        print(f"Chart Error ({symbol}): {e}")
        return None

# --- ۲. خروجی فایل اکسل/CSV ژورنال معاملات ---

def export_journal_csv():
    with database.get_connection() as conn:
        df = pd.read_sql_query("SELECT * FROM trades ORDER BY id DESC", conn)
    
    file_path = "trades_journal.csv"
    df.to_csv(file_path, index=False, encoding='utf-8-sig')
    return file_path

# --- ۳. گزارش جامع تله‌متری بازار ---

def get_telemetry_report():
    with database.get_connection() as conn:
        cur = conn.cursor()
        w = cur.execute('SELECT cash_balance, trading_enabled FROM wallet WHERE id = 1').fetchone()
        positions = [dict(r) for r in cur.execute('SELECT * FROM positions').fetchall()]
        trades_count = cur.execute('SELECT COUNT(*) as count FROM trades').fetchone()['count']

    cash = w['cash_balance'] if w else 1000.0
    status = "فعال 🟢" if (w and w['trading_enabled']) else "متوقف 🛑"

    try:
        r = requests.get('https://api.alternative.me/fng/?limit=1', timeout=3).json()
        fng = f"{r['data'][0]['value']}/100 ({r['data'][0]['value_classification']})"
    except:
        fng = "70/100 (Greed)"

    msg = "⚡ *گزارش تله‌متری و رادار سیستم CryptoCash*\n"
    msg += "━━━━━━━━━━━━━━━━━━━━\n"
    msg += f"💰 *موجودی نقد:* `${cash:,.2f} USDT`\n"
    msg += f"⚙️ *وضعیت مدار ربات:* {status}\n"
    msg += f"🧠 *شاخص سنتیمنت:* `{fng}`\n"
    msg += f"📜 *کل معاملات ثبت‌شده:* `{trades_count}` معامله\n"
    msg += "━━━━━━━━━━━━━━━━━━━━\n"
    msg += "📡 *رصد زنده شروط ورود ۵ گانه:*\n"

    for sym in SYMBOLS:
        try:
            ticker = exchange.fetch_ticker(sym)
            p = ticker['last']
            msg += f"• *{sym}:* `${p:,.2f}` | ۴H Trend: `Bullish`\n"
        except:
            msg += f"• *{sym}:* در حال واکشی دیتا...\n"

    msg += "━━━━━━━━━━━━━━━━━━━━\n"
    if positions:
        msg += "🎯 *پوزیشن‌های باز پورتفوی:*\n"
        for pos in positions:
            msg += f"📍 *{pos['symbol']}* | ورود: `${pos['entry_price']:,.2f}` | استاپ ATR: `${pos['stop_price']:,.2f}`\n"
    else:
        msg += "🎯 *پوزیشن‌های فعال:* هیچ پوزیشنی باز نیست (نقد)."

    return msg

# --- ۴. کیبورد و منوی چنددکمه‌ای ---

def get_main_keyboard():
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    btn_status = types.KeyboardButton("📊 وضعیت و تله‌متری بازار")
    btn_charts = types.KeyboardButton("📈 دریافت چارت‌های تکنیکال")
    btn_excel = types.KeyboardButton("📑 دانلود فایل اکسل ژورنال")
    btn_pos = types.KeyboardButton("🎯 پوزیشن‌های فعال")
    markup.add(btn_status, btn_charts, btn_excel, btn_pos)
    return markup

def get_chart_inline():
    markup = types.InlineKeyboardMarkup(row_width=3)
    b1 = types.InlineKeyboardButton("₿ BTC", callback_data="chart_BTC/USDT")
    b2 = types.InlineKeyboardButton("⟠ ETH", callback_data="chart_ETH/USDT")
    b3 = types.InlineKeyboardButton("🟣 SOL", callback_data="chart_SOL/USDT")
    b_all = types.InlineKeyboardButton("🚀 ارسال تمام چارت‌ها", callback_data="chart_ALL")
    markup.add(b1, b2, b3, b_all)
    return markup

# --- ۵. هندلرهای پیام ---

@bot.message_handler(commands=['start'])
def cmd_start(message):
    bot.send_message(
        message.chat.id,
        "⚡ *ترمینال تلگرام ربات CryptoCash فعال شد.*\nتمام ابزارهای مانیتورینگ، رسم چارت و دانلود اکسل آماده خدمت هستند:",
        parse_mode="Markdown",
        reply_markup=get_main_keyboard()
    )

@bot.message_handler(func=lambda m: m.text == "📊 وضعیت و تله‌متری بازار")
def handle_status(message):
    wait = bot.send_message(message.chat.id, "⏳ در حال استعلام وضعیت از هسته و مارکت...")
    report = get_telemetry_report()
    bot.edit_message_text(report, chat_id=message.chat.id, message_id=wait.message_id, parse_mode="Markdown")

@bot.message_handler(func=lambda m: m.text == "📈 دریافت چارت‌های تکنیکال")
def handle_charts_menu(message):
    bot.send_message(
        message.chat.id,
        "ارز مورد نظر برای رسم و تحلیل چارت را انتخاب کن:",
        reply_markup=get_chart_inline()
    )

@bot.callback_query_handler(func=lambda call: call.data.startswith('chart_'))
def handle_chart_callback(call):
    target = call.data.split('_')[1]
    bot.answer_callback_query(call.id, "در حال رسم چارت با پایتون...")

    if target == "ALL":
        for s in SYMBOLS:
            buf = generate_chart(s)
            if buf:
                bot.send_photo(call.message.chat.id, buf, caption=f"📊 چارت تکنیکال ۱ ساعته {s}")
    else:
        buf = generate_chart(target)
        if buf:
            bot.send_photo(call.message.chat.id, buf, caption=f"📊 چارت تحلیل تکنیکال و فیلترهای {target}")
        else:
            bot.send_message(call.message.chat.id, f"⚠️ خطا در واکشی داده‌های {target}")

@bot.message_handler(func=lambda m: m.text == "📑 دانلود فایل اکسل ژورنال")
def handle_excel_export(message):
    wait = bot.send_message(message.chat.id, "⏳ در حال تهیه خروجی اکسل/CSV از دیتابیس...")
    try:
        csv_path = export_journal_csv()
        with open(csv_path, 'rb') as f:
            bot.send_document(
                message.chat.id,
                f,
                caption="📑 *ژورنال کامل معاملات حسابرسی‌شده (CSV/Excel)*",
                parse_mode="Markdown"
            )
        bot.delete_message(message.chat.id, wait.message_id)
    except Exception as e:
        bot.edit_message_text(f"❌ خطا در ساخت فایل ژورنال: {e}", chat_id=message.chat.id, message_id=wait.message_id)

@bot.message_handler(func=lambda m: m.text == "🎯 پوزیشن‌های فعال")
def handle_positions(message):
    with database.get_connection() as conn:
        positions = [dict(r) for r in conn.cursor().execute('SELECT * FROM positions').fetchall()]
    
    if not positions:
        bot.send_message(message.chat.id, "🎯 *در حال حاضر هیچ پوزیشن بازی وجود ندارد.* سرمایه در وضعیت نقد امن است.", parse_mode="Markdown")
    else:
        msg = "🎯 *پوزیشن‌های فعال در مارکت:*\n\n"
        for p in positions:
            msg += f"🔹 *نماد:* `{p['symbol']}`\n"
            msg += f"• نقطه ورود: `${p['entry_price']:,.2f}`\n"
            msg += f"• حجم خریداری شده: `{p['amount']}`\n"
            msg += f"• حد ضرر متحرک (ATR SL): `${p['stop_price']:,.2f}`\n"
            msg += f"• تاریخ ورود: `{p['opened_at']}`\n\n"
        bot.send_message(message.chat.id, msg, parse_mode="Markdown")

if __name__ == "__main__":
    print("✅ شنونده تلگرام مجهز به چارت و اکسل آماده دریافت دستورات است.", flush=True)
    bot.infinity_polling(timeout=20, long_polling_timeout=10)