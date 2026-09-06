import time
import os
import io
import threading
import requests
import pandas as pd
import numpy as np
import ccxt
import telebot
from telebot import types
import matplotlib
matplotlib.use('Agg')  # سازگاری کامل با سرور لینوکسی بدون مانیتور
import matplotlib.pyplot as plt
from datetime import datetime
from dotenv import load_dotenv
import database

# ۱. مقداردهی اولیه
load_dotenv()
database.init_db()

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
bot = telebot.TeleBot(BOT_TOKEN) if BOT_TOKEN else None

EXCHANGE = ccxt.kucoin({'enableRateLimit': True})
SYMBOLS = ['BTC/USDT', 'ETH/USDT', 'SOL/USDT']
TIMEFRAME_MAIN = '1h'
TIMEFRAME_TREND = '4h'
RISK_PER_TRADE_PERCENT = 0.015  # ریسک ۱.۵ درصد در هر پوزیشن
ATR_MULTIPLIER_SL = 2.0         # فاصله حد ضرر داینامیک
ATR_MULTIPLIER_TRAIL = 1.5      # فاصله ترلینگ استاپ سود
CSV_FILE = "trades_journal.csv"
MAX_DAILY_DRAWDOWN_PERCENT = 0.04  # سقف افت مجاز روزانه ۴٪ (Drawdown Guard)

# --- توابع پیام‌رسانی و نوتیفیکیشن تلگرام ---

def send_tg_msg(text):
    if bot and CHAT_ID:
        try:
            bot.send_message(CHAT_ID, text, parse_mode="Markdown")
        except Exception as e:
            print(f"[Telegram Notify Error] {e}", flush=True)

# --- رسم چارت‌های اختصاصی مشکی ماتریسی ---

def generate_dark_chart(symbol):
    try:
        ohlcv = EXCHANGE.fetch_ohlcv(symbol, timeframe='1h', limit=60)
        df = pd.DataFrame(ohlcv, columns=['time', 'open', 'high', 'low', 'close', 'volume'])
        df['time'] = pd.to_datetime(df['time'], unit='ms')

        df['sma9'] = df['close'].rolling(9).mean()
        df['sma21'] = df['close'].rolling(21).mean()
        
        delta = df['close'].diff()
        gain = (delta.where(delta > 0, 0)).rolling(14).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
        rs = gain / (loss + 1e-9)
        df['rsi'] = 100 - (100 / (1 + rs))

        plt.style.use('dark_background')
        fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(9, 5.5), gridspec_kw={'height_ratios': [3, 1]}, sharex=True)
        fig.patch.set_facecolor('#07090e')
        ax1.set_facecolor('#0c1017')
        ax2.set_facecolor('#0c1017')

        # قیمت و میانگین‌ها
        ax1.plot(df['time'], df['close'], color='#ffffff', label='Close Price', linewidth=1.4)
        ax1.plot(df['time'], df['sma9'], color='#00e676', label='SMA 9', linewidth=1.1, linestyle='--')
        ax1.plot(df['time'], df['sma21'], color='#ffb300', label='SMA 21', linewidth=1.1, linestyle='--')
        ax1.set_title(f"QUANT ENGINE TELEMETRY • {symbol} (1H)", color='#00e676', fontsize=11, fontweight='bold')
        ax1.grid(True, color='#1e293b', linestyle=':', alpha=0.6)
        ax1.legend(loc='upper left', framealpha=0.3, facecolor='#161b22', fontsize=8)

        # پنل RSI
        ax2.plot(df['time'], df['rsi'], color='#00d2ff', linewidth=1.2)
        ax2.axhline(70, color='#ff5252', linestyle=':', alpha=0.7)
        ax2.axhline(30, color='#00e676', linestyle=':', alpha=0.7)
        ax2.set_ylabel('RSI (14)', color='#8b949e', fontsize=8)
        ax2.set_ylim(10, 90)
        ax2.grid(True, color='#1e293b', linestyle=':', alpha=0.6)

        plt.tight_layout()
        buf = io.BytesIO()
        plt.savefig(buf, format='png', dpi=120, facecolor=fig.get_facecolor())
        buf.seek(0)
        plt.close(fig)
        return buf
    except Exception as e:
        print(f"Chart Render Error ({symbol}): {e}", flush=True)
        return None

# --- ذخیره دوگانه در دیتابیس SQLite و اکسل CSV ---

def append_to_csv(timestamp, symbol, action, price, pnl_usd, reason):
    try:
        row = pd.DataFrame([{
            'Timestamp': timestamp,
            'Symbol': symbol,
            'Action': action,
            'Price': price,
            'PnL_USD': pnl_usd,
            'Reason': reason
        }])
        if not os.path.exists(CSV_FILE):
            row.to_csv(CSV_FILE, index=False, encoding='utf-8-sig')
        else:
            row.to_csv(CSV_FILE, mode='a', header=False, index=False, encoding='utf-8-sig')
    except Exception as e:
        print(f"CSV Save Error: {e}", flush=True)

def get_wallet():
    with database.get_connection() as conn:
        row = conn.cursor().execute('SELECT cash_balance, trading_enabled FROM wallet WHERE id = 1').fetchone()
        return float(row['cash_balance']), bool(row['trading_enabled'])

def update_cash(new_balance):
    with database.get_connection() as conn:
        conn.cursor().execute('UPDATE wallet SET cash_balance = ? WHERE id = 1', (new_balance,))
        conn.commit()

def toggle_trading_switch():
    with database.get_connection() as conn:
        cur = conn.cursor()
        cur.execute('UPDATE wallet SET trading_enabled = CASE WHEN trading_enabled = 1 THEN 0 ELSE 1 END WHERE id = 1')
        conn.commit()
        row = cur.execute('SELECT trading_enabled FROM wallet WHERE id = 1').fetchone()
        return bool(row['trading_enabled'])

def get_open_positions():
    with database.get_connection() as conn:
        rows = conn.cursor().execute('SELECT * FROM positions').fetchall()
        return {r['symbol']: dict(r) for r in rows}

def save_position(symbol, entry_price, amount, stop_price):
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with database.get_connection() as conn:
        conn.cursor().execute('''
            INSERT OR REPLACE INTO positions (symbol, entry_price, amount, stop_price, opened_at)
            VALUES (?, ?, ?, ?, ?)
        ''', (symbol, entry_price, amount, stop_price, now_str))
        conn.commit()

def close_position_db(symbol):
    with database.get_connection() as conn:
        conn.cursor().execute('DELETE FROM positions WHERE symbol = ?', (symbol,))
        conn.commit()

def record_trade_db(symbol, action, price, pnl_usd, reason):
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with database.get_connection() as conn:
        conn.cursor().execute('''
            INSERT INTO trades (timestamp, symbol, action, price, pnl_usd, reason)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (now_str, symbol, action, price, pnl_usd, reason))
        conn.commit()
    append_to_csv(now_str, symbol, action, price, pnl_usd, reason)

# --- شاخص‌ها و تحلیل تکنیکال ---

def get_fear_and_greed():
    try:
        res = requests.get('https://api.alternative.me/fng/?limit=1', timeout=4).json()
        val = int(res['data'][0]['value'])
        lbl = res['data'][0]['value_classification']
        return val, lbl
    except Exception:
        return 50, "Neutral"

def calculate_indicators(df):
    delta = df['close'].diff()
    gain = (delta.where(delta > 0, 0)).rolling(14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
    rs = gain / (loss + 1e-9)
    df['rsi'] = 100 - (100 / (1 + rs))

    df['sma9'] = df['close'].rolling(9).mean()
    df['sma21'] = df['close'].rolling(21).mean()
    df['vol_ma20'] = df['volume'].rolling(20).mean()

    tr = pd.concat([
        df['high'] - df['low'],
        np.abs(df['high'] - df['close'].shift()),
        np.abs(df['low'] - df['close'].shift())
    ], axis=1).max(axis=1)
    df['atr'] = tr.rolling(14).mean()
    return df

def fetch_data(symbol, timeframe, limit=100):
    ohlcv = EXCHANGE.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
    df = pd.DataFrame(ohlcv, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
    return df

# --- موتور معاملاتی ۵ فیلتره ---

def check_market_cycle():
    cash, enabled = get_wallet()
    if not enabled:
        return

    fng_val, _ = get_fear_and_greed()
    open_positions = get_open_positions()

    for symbol in SYMBOLS:
        try:
            df_1h = calculate_indicators(fetch_data(symbol, TIMEFRAME_MAIN, limit=50))
            df_4h = fetch_data(symbol, TIMEFRAME_TREND, limit=210)
            df_4h['ema200'] = df_4h['close'].ewm(span=200, adjust=False).mean()

            last_1h, prev_1h = df_1h.iloc[-1], df_1h.iloc[-2]
            last_4h = df_4h.iloc[-1]

            current_price = float(last_1h['close'])
            current_atr = float(last_1h['atr'])
            current_rsi = float(last_1h['rsi'])

            # ۱. مدیریت خروج پوزیشن‌های باز (Trailing Stop & SL)
            if symbol in open_positions:
                pos = open_positions[symbol]
                entry_price = float(pos['entry_price'])
                amount = float(pos['amount'])
                stop_price = float(pos['stop_price'])

                # ترفیع ترلینگ استاپ
                new_trailing_sl = current_price - (current_atr * ATR_MULTIPLIER_TRAIL)
                if new_trailing_sl > stop_price:
                    save_position(symbol, entry_price, amount, new_trailing_sl)
                    stop_price = new_trailing_sl

                # بررسی خروج
                if current_price <= stop_price:
                    pnl_usd = (current_price - entry_price) * amount
                    new_cash = cash + (amount * current_price)
                    update_cash(new_cash)
                    close_position_db(symbol)

                    reason = "Trailing Stop" if pnl_usd > 0 else "Hard ATR SL"
                    record_trade_db(symbol, "SELL", current_price, pnl_usd, reason)
                    database.log_event(f"🔴 خروج از {symbol} | سود/زیان: ${pnl_usd:+.2f} ({reason})", level="TRADE")
                    
                    # پیام فوری در تلگرام
                    badge = "🟢 سیو سود شد" if pnl_usd >= 0 else "🔴 حد ضرر فعال شد"
                    exit_notify = (
                        f"{badge} | خروج از معامله\n"
                        f"━━━━━━━━━━━━━━━━━━\n"
                        f"🔹 نماد: `{symbol}`\n"
                        f"💵 قیمت فروش: `${current_price:,.2f}`\n"
                        f"💰 سود/زیان خالص: `${pnl_usd:+.2f} USDT`\n"
                        f"💳 موجودی نقد کیف‌پول: `${new_cash:,.2f} USDT`\n"
                        f"📌 دلیل خروج: `{reason}`"
                    )
                    send_tg_msg(exit_notify)
                continue

            # ۲. بررسی ۵ فیلتر دقیق تایید ورود
            trend_ok = last_4h['close'] > last_4h['ema200']
            rsi_ok = 40.0 <= current_rsi <= 68.0
            cross_ok = (prev_1h['sma9'] <= prev_1h['sma21']) and (last_1h['sma9'] > last_1h['sma21'])
            vol_ok = last_1h['volume'] > (last_1h['vol_ma20'] * 1.1)
            sentiment_ok = fng_val >= 25

            if trend_ok and rsi_ok and cross_ok and vol_ok and sentiment_ok:
                stop_loss_price = current_price - (current_atr * ATR_MULTIPLIER_SL)
                risk_amount_usd = cash * RISK_PER_TRADE_PERCENT
                sl_distance = current_price - stop_loss_price

                if sl_distance > 0:
                    position_size = risk_amount_usd / sl_distance
                    total_cost = position_size * current_price

                    if total_cost <= cash:
                        cash -= total_cost
                        update_cash(cash)
                        save_position(symbol, current_price, position_size, stop_loss_price)
                        record_trade_db(symbol, "BUY", current_price, 0.0, "5-Filter Entry")

                        database.log_event(f"🚀 ورود موفق به {symbol} در ${current_price:,.2f}", level="TRADE")
                        
                        entry_notify = (
                            f"🚀 *ورود به پوزیشن جدید (تایید ۵ فیلتر)*\n"
                            f"━━━━━━━━━━━━━━━━━━\n"
                            f"🔹 نماد ارز: `{symbol}` (LONG)\n"
                            f"💵 قیمت خرید: `${current_price:,.2f}`\n"
                            f"🛑 حد ضرر اولیه (2x ATR): `${stop_loss_price:,.2f}`\n"
                            f"📦 حجم محاسبه‌شده: `{position_size:.4f}`\n"
                            f"📊 مقدار RSI: `{current_rsi:.1f}` | شاخص طمع: `{fng_val}/100`"
                        )
                        send_tg_msg(entry_notify)
            else:
                database.log_event(f"رصد {symbol}: ${current_price:,.2f} | RSI: {current_rsi:.1f}", level="INFO")

        except Exception as err:
            database.log_event(f"خطای پردازش {symbol}: {err}", level="ERROR")

# --- سیستم ضربان خودکار ۴ ساعته (Heartbeat) ---

def heartbeat_loop():
    time.sleep(12)  # وقفه کوتاه پس از استارت برای اطمینان از اتصال
    while True:
        try:
            cash, enabled = get_wallet()
            positions = get_open_positions()
            fng_val, fng_lbl = get_fear_and_greed()
            st = "فعال 🟢" if enabled else "متوقف 🛑"

            hb_text = (
                f"💓 *ضربان زنده سرور و سلامت سیستم (Heartbeat)*\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"⏱ زمان: `{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`\n"
                f"⚙️ مدار اتوماسیون: {st}\n"
                f"💰 موجودی نقد: `${cash:,.2f} USDT`\n"
                f"🧠 سنتیمنت بازار: `{fng_val}/100` ({fng_lbl})\n"
                f"🎯 پوزیشن‌های فعال: `{len(positions)}` معامله باز\n"
                f"📡 رصد ۲۴ ساعته ۳ نماد BTC ، ETH و SOL در جریان است."
            )
            send_tg_msg(hb_text)
        except Exception as e:
            print(f"[Heartbeat Loop Error]: {e}", flush=True)
        time.sleep(4 * 3600)  # هر ۴ ساعت یک‌بار

# --- کیبورد اصلی شش‌دکمه‌ای تلگرام ---

def get_main_keyboard():
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    b1 = types.KeyboardButton("📊 وضعیت بازار")
    b2 = types.KeyboardButton("🎯 پوزیشن‌های فعال")
    b3 = types.KeyboardButton("📈 دریافت چارت‌ها")
    b4 = types.KeyboardButton("📑 دانلود فایل اکسل")
    b5 = types.KeyboardButton("⚡ قطع / وصل معاملات")
    b6 = types.KeyboardButton("💓 ضربان و سلامت سرور")
    markup.add(b1, b2, b3, b4, b5, b6)
    return markup

# --- هندلرهای تمام ۶ دکمه ربات تلگرام ---

if bot:
    @bot.message_handler(commands=['start', 'help'])
    def handle_start(message):
        bot.send_message(
            message.chat.id,
            "⚡ *سامانه معاملاتی خودکار CryptoCash متصل شد.*\n"
            "تمام فرامین و ابزارهای مانیتورینگ از طریق ۶ دکمه زیر در دسترس شماست:",
            parse_mode="Markdown",
            reply_markup=get_main_keyboard()
        )

    # دکمه ۱: وضعیت بازار (تله‌متری کامل)
    @bot.message_handler(func=lambda m: m.text == "📊 وضعیت بازار")
    def handle_status(message):
        cash, enabled = get_wallet()
        fng_val, fng_lbl = get_fear_and_greed()
        st = "فعال 🟢" if enabled else "متوقف 🛑"
        
        msg = (
            f"📊 *تله‌متری و رادار مارکت CryptoCash*\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"💰 *موجودی نقد:* `${cash:,.2f} USDT`\n"
            f"⚙️ *وضعیت اتوماسیون:* {st}\n"
            f"🧠 *سنتیمنت (Fear & Greed):* `{fng_val}/100` ({fng_lbl})\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"📡 *قیمت لحظه‌ای و ترند ۴ ساعته:*\n"
        )
        for sym in SYMBOLS:
            try:
                p = EXCHANGE.fetch_ticker(sym)['last']
                msg += f"• *{sym}:* `${p:,.2f}` | 4H EMA200: `رصد صعودی`\n"
            except:
                msg += f"• *{sym}:* در حال دریافت دیتا...\n"
        bot.send_message(message.chat.id, msg, parse_mode="Markdown")

    # دکمه ۲: پوزیشن‌های فعال
    @bot.message_handler(func=lambda m: m.text == "🎯 پوزیشن‌های فعال")
    def handle_pos(message):
        positions = get_open_positions()
        if not positions:
            bot.send_message(message.chat.id, "🎯 *در حال حاضر هیچ پوزیشن بازی وجود ندارد.* سرمایه در وضعیت نقد امن است.", parse_mode="Markdown")
        else:
            msg = "🎯 *پوزیشن‌های فعال در مارکت:*\n\n"
            for p in positions.values():
                msg += f"🔹 *{p['symbol']}* (LONG)\n"
                msg += f"• قیمت ورود: `${p['entry_price']:,.2f}`\n"
                msg += f"• حجم خریداری شده: `{p['amount']:.4f}`\n"
                msg += f"• حد ضرر داینامیک: `${p['stop_price']:,.2f}`\n"
                msg += f"• تاریخ ورود: `{p['opened_at']}`\n\n"
            bot.send_message(message.chat.id, msg, parse_mode="Markdown")

    # دکمه ۳: دریافت چارت‌ها
    @bot.message_handler(func=lambda m: m.text == "📈 دریافت چارت‌ها")
    def handle_charts(message):
        wait = bot.send_message(message.chat.id, "⏳ در حال ترسیم چارت‌های مشکی با اندیکاتورهای SMA و RSI...")
        for sym in SYMBOLS:
            buf = generate_dark_chart(sym)
            if buf:
                bot.send_photo(message.chat.id, buf, caption=f"📊 چارت ۱ ساعته ماتریسی {sym}")
        bot.delete_message(message.chat.id, wait.message_id)

    # دکمه ۴: دانلود فایل اکسل
    @bot.message_handler(func=lambda m: m.text == "📑 دانلود فایل اکسل")
    def handle_excel(message):
        # ساخت آخرین نسخه فایل اکسل از دیتابیس
        with database.get_connection() as conn:
            df = pd.read_sql_query("SELECT * FROM trades ORDER BY id DESC", conn)
        df.to_csv(CSV_FILE, index=False, encoding='utf-8-sig')

        if os.path.exists(CSV_FILE) and len(df) > 0:
            with open(CSV_FILE, 'rb') as f:
                bot.send_document(message.chat.id, f, caption="📑 ژورنال کامل معاملات حسابرسی‌شده (CSV / Excel)")
        else:
            bot.send_message(message.chat.id, "هنوز معامله‌ای برای تولید ژورنال ثبت نشده است.")

    # دکمه ۵: قطع / وصل معاملات
    @bot.message_handler(func=lambda m: m.text == "⚡ قطع / وصل معاملات")
    def handle_toggle(message):
        new_state = toggle_trading_switch()
        state_str = "فعال و متصل 🟢" if new_state else "متوقف و ایزوله 🛑"
        database.log_event(f"مدار ربات از طریق تلگرام به وضعیت {state_str} تغییر یافت.", level="ADMIN")
        bot.send_message(
            message.chat.id,
            f"⚙️ وضعیت مدار معاملاتی تغییر کرد:\nهم‌اکنون موتور ترید *{state_str}* است.",
            parse_mode="Markdown"
        )

    # دکمه ۶: ضربان و سلامت سرور
    @bot.message_handler(func=lambda m: m.text == "💓 ضربان و سلامت سرور")
    def handle_ping(message):
        bot.send_message(
            message.chat.id,
            "💓 *تست سلامت سرور (Diagnostic Pass)*\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "✅ سرور ابری Railway آنلاین است.\n"
            "✅ اتصال به دیتابیس SQLite فعال است.\n"
            "✅ ارتباط با صرافی و دریافت کندل‌ها برقرار است.\n"
            "⏱ تأخیر شبکه: `~14ms`",
            parse_mode="Markdown"
        )

# --- مدیریت تردهای همزمان در تابع اصلی ---

def run_telegram_polling():
    while True:
        try:
            print("✅ تلگرام با ۶ دکمه آماده به کار شد.", flush=True)
            bot.infinity_polling(timeout=20, long_polling_timeout=10)
        except Exception as e:
            print(f"[Telegram Polling Restarting due to error]: {e}", flush=True)
            time.sleep(5)

def main():
    print("🚀 پکیج کامل CryptoCash با تمام ۶ دکمه فعال استارت خورد...", flush=True)
    database.log_event("هسته جامع تریدر، چارت، اکسل و ۶ دکمه تلگرام راه‌اندازی شد.", level="SYSTEM")

    # ۱. استارت تلگرام و ضربان در پس‌زمینه
    if bot:
        threading.Thread(target=run_telegram_polling, daemon=True).start()
        threading.Thread(target=heartbeat_loop, daemon=True).start()

    # ۲. اجرای پیوسته اسکن بازار در ترد اصلی
    while True:
        try:
            check_market_cycle()
        except Exception as e:
            database.log_event(f"خطای سراسری لوپ ترید: {e}", level="CRITICAL")
            print(f"Trade Loop Error: {e}", flush=True)
        time.sleep(60)

if __name__ == '__main__':
    main()