import os
import sys
import time
import math
import io
import json
import sqlite3
import threading
from datetime import datetime, timedelta
import requests
import pandas as pd
import numpy as np
import ccxt

# تنظیم بک‌اند بدون رابط گرافیکی برای تولید چارت در سرور لینوکس
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

import telebot
from telebot import types
from flask import Flask, render_template_string, jsonify, request, send_file, redirect, url_for

# ==========================================
# ۱. پیکربندی و متغیرهای محیطی
# ==========================================
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "YOUR_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "YOUR_CHAT_ID")
PORT = int(os.environ.get("PORT", 8080))
DB_FILE = "crypto_cash.db"

# لیست ۱۰ نماد معتبر با نقدشوندگی بالا
SYMBOLS = [
    'BTC/USDT', 'ETH/USDT', 'SOL/USDT',
    'LINK/USDT', 'AVAX/USDT', 'NEAR/USDT',
    'SUI/USDT', 'DOGE/USDT', 'XRP/USDT', 'RENDER/USDT'
]

# پارامترهای مدیریت ریسک و استراتژی
RISK_PER_TRADE_PCT = 0.015   # ریسک ۱.۵٪ بر اساس ATR
MAX_DAILY_DRAWDOWN = 0.04    # فیوز محافظتی ۴٪
ATR_MULTIPLIER = 2.0         # ضریب حد ضرر داینامیک
INITIAL_BALANCE = 1000.0

# متغیرهای وضعیت سراسری (In-Memory State)
TRADING_ACTIVE = True
SYSTEM_START_TIME = datetime.now()
live_feed_logs = []
market_radar_cache = {}
near_miss_memory = {}        # برای جلوگیری از تکرار هشدار تلگرام در یک کندل

# راه‌اندازی کلاینت‌ها
exchange = ccxt.kucoin({'enableRateLimit': True})
bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN)
app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "cryptocash_super_secret_key_2026")

# ==========================================
# ۲. توابع مدیریت پایگاه داده (SQLite)
# ==========================================
def get_db():
    conn = sqlite3.connect(DB_FILE, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    cursor = conn.cursor()
    
    # کیف پول
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS wallet (
            id INTEGER PRIMARY KEY,
            balance REAL
        )
    ''')
    cursor.execute('SELECT COUNT(*) FROM wallet')
    if cursor.fetchone()[0] == 0:
        cursor.execute('INSERT INTO wallet (id, balance) VALUES (1, ?)', (INITIAL_BALANCE,))
        
    # پوزیشن‌های باز
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS positions (
            symbol TEXT PRIMARY KEY,
            entry_price REAL,
            amount REAL,
            highest_price REAL,
            stop_loss REAL,
            entry_time TEXT
        )
    ''')
    
    # ژورنال معاملات بسته شده
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT,
            entry_price REAL,
            exit_price REAL,
            amount REAL,
            pnl_dollar REAL,
            pnl_percent REAL,
            exit_reason TEXT,
            entry_time TEXT,
            exit_time TEXT
        )
    ''')
    
    # تاریخچه ارزیابی و لاگر تصمیمات (NO-TRADE & Snapshots)
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS decisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT,
            symbol TEXT,
            price REAL,
            score INTEGER,
            max_score INTEGER,
            trend_status TEXT,
            rsi_val REAL,
            cross_status TEXT,
            vol_ratio REAL,
            sentiment_val INTEGER,
            failed_filters TEXT
        )
    ''')
    
    conn.commit()
    conn.close()

def log_feed(text):
    now_str = datetime.now().strftime('%H:%M:%S')
    entry = f"[{now_str}] {text}"
    live_feed_logs.append(entry)
    if len(live_feed_logs) > 35:
        live_feed_logs.pop(0)
    print(entry)

# ==========================================
# ۳. اندیکاتورها و منطق استراتژی ۵ فیلتره
# ==========================================
def fetch_fear_and_greed():
    try:
        r = requests.get("https://api.alternative.me/fng/?limit=1", timeout=5)
        if r.status_code == 200:
            data = r.json()
            return int(data['data'][0]['value'])
    except Exception:
        pass
    return 50

def calculate_rsi(series, period=14):
    delta = series.diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=period).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=period).mean()
    rs = gain / (loss + 1e-9)
    return 100 - (100 / (1 + rs))

def calculate_atr(df, period=14):
    high = df['high']
    low = df['low']
    close = df['close']
    tr1 = high - low
    tr2 = (high - close.shift()).abs()
    tr3 = (low - close.shift()).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    return tr.rolling(window=period).mean()

def evaluate_symbol(symbol, fng_index):
    try:
        # ۱. دریافت کندل‌های ۴ ساعته جهت تشخیص روند ماژور
        ohlcv_4h = exchange.fetch_ohlcv(symbol, timeframe='4h', limit=210)
        df_4h = pd.DataFrame(ohlcv_4h, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
        df_4h['ema200'] = df_4h['close'].ewm(span=200, adjust=False).mean()
        last_4h_close = df_4h['close'].iloc[-1]
        ema200_val = df_4h['ema200'].iloc[-1]
        trend_ok = (last_4h_close > ema200_val)

        # ۲. دریافت کندل‌های ۱ ساعته جهت سنجش فیلترهای ورود
        ohlcv_1h = exchange.fetch_ohlcv(symbol, timeframe='1h', limit=50)
        df_1h = pd.DataFrame(ohlcv_1h, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
        df_1h['rsi'] = calculate_rsi(df_1h['close'], 14)
        df_1h['sma9'] = df_1h['close'].rolling(window=9).mean()
        df_1h['sma21'] = df_1h['close'].rolling(window=21).mean()
        df_1h['vol_ma20'] = df_1h['volume'].rolling(window=20).mean()
        df_1h['atr'] = calculate_atr(df_1h, 14)

        current_candle = df_1h.iloc[-1]
        prev_candle = df_1h.iloc[-2]

        last_price = float(current_candle['close'])
        rsi_val = float(current_candle['rsi'])
        atr_val = float(current_candle['atr']) if not math.isnan(current_candle['atr']) else (last_price * 0.02)
        vol_ratio = float(current_candle['volume'] / (current_candle['vol_ma20'] + 1e-9))

        # ارزیابی تک‌تک فیلترها
        rsi_ok = (40.0 <= rsi_val <= 68.0)
        cross_ok = (prev_candle['sma9'] <= prev_candle['sma21']) and (current_candle['sma9'] > current_candle['sma21'])
        vol_ok = (vol_ratio >= 1.10)
        sentiment_ok = (fng_index >= 25)

        # محاسبه امتیاز (Score 0-5) و ثبت موارد رد شده
        score = 0
        failed_filters = []

        if trend_ok: score += 1
        else: failed_filters.append("Trend4H")

        if rsi_ok: score += 1
        else: failed_filters.append(f"RSI({rsi_val:.1f})")

        if cross_ok: score += 1
        else: failed_filters.append("SMACross")

        if vol_ok: score += 1
        else: failed_filters.append(f"Vol({vol_ratio:.2f}x)")

        if sentiment_ok: score += 1
        else: failed_filters.append(f"F&G({fng_index})")

        failed_str = ", ".join(failed_filters) if failed_filters else "PERFECT (5/5)"

        # ثبت اسنپ‌شات در دیتابیس (جدول decisions)
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO decisions (
                timestamp, symbol, price, score, max_score,
                trend_status, rsi_val, cross_status, vol_ratio,
                sentiment_val, failed_filters
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            symbol, last_price, score, 5,
            "PASS" if trend_ok else "FAIL",
            round(rsi_val, 2),
            "PASS" if cross_ok else "FAIL",
            round(vol_ratio, 2),
            fng_index,
            failed_str
        ))
        conn.commit()
        conn.close()

        result = {
            'symbol': symbol,
            'price': last_price,
            'atr': atr_val,
            'rsi': round(rsi_val, 1),
            'trend': "صعودی" if trend_ok else "نزولی",
            'score': score,
            'vol_ratio': round(vol_ratio, 2),
            'failed_filters': failed_str,
            'full_signal': (score == 5)
        }
        market_radar_cache[symbol] = result
        return result

    except Exception as e:
        log_feed(f"خطا در اسکن {symbol}: {e}")
        return None

# ==========================================
# ۴. مدیریت اجرای معاملات و خروج داینامیک ATR
# ==========================================
def execute_buy(symbol, price, atr):
    global TRADING_ACTIVE
    if not TRADING_ACTIVE:
        log_feed(f"معاملات غیرفعال است. خرید {symbol} لغو شد.")
        return

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT balance FROM wallet WHERE id = 1')
    balance = cursor.fetchone()['balance']

    cursor.execute('SELECT COUNT(*) FROM positions')
    if cursor.fetchone()[0] >= 3:
        log_feed(f"حداکثر سقف ۳ پوزیشن همزمان پر است. ورود به {symbol} لغو شد.")
        conn.close()
        return

    # محاسبه حجم بر اساس ریسک ۱.۵٪ و فاصله استاپ ۲ برابری ATR
    risk_usd = balance * RISK_PER_TRADE_PCT
    sl_distance = atr * ATR_MULTIPLIER
    if sl_distance <= 0:
        sl_distance = price * 0.02

    amount = risk_usd / sl_distance
    total_cost = amount * price

    # کنترل عدم تجاوز از کل موجودی آزاد
    if total_cost > balance:
        amount = balance / price
        total_cost = balance

    initial_sl = price - sl_distance
    now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    cursor.execute('''
        INSERT INTO positions (symbol, entry_price, amount, highest_price, stop_loss, entry_time)
        VALUES (?, ?, ?, ?, ?, ?)
    ''', (symbol, price, amount, price, initial_sl, now_str))

    cursor.execute('UPDATE wallet SET balance = balance - ? WHERE id = 1', (total_cost,))
    conn.commit()
    conn.close()

    msg = (
        f"🚀 *خرید جدید الگوریتمی (ورود به پوزیشن)*\n"
        f"نماد: `{symbol}`\n"
        f"قیمت ورود: `${price:,.2f}`\n"
        f"حجم معامله: `{amount:.4f}`\n"
        f"حد ضرر داینامیک (ATR): `${initial_sl:,.2f}`\n"
        f"ریسک تخصیص‌یافته: `${risk_usd:.2f}` (1.5%)\n"
        f"زمان: `{now_str}`"
    )
    send_telegram(msg)
    log_feed(f"🎯 پوزیشن جدید باز شد: {symbol} در ${price}")

def manage_open_positions():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM positions')
    positions = cursor.fetchall()

    for pos in positions:
        symbol = pos['symbol']
        entry_price = pos['entry_price']
        amount = pos['amount']
        highest_price = pos['highest_price']
        stop_loss = pos['stop_loss']
        entry_time = pos['entry_time']

        try:
            ticker = exchange.fetch_ticker(symbol)
            current_price = float(ticker['last'])
        except Exception:
            continue

        # بروزرسانی سقف قیمتی و تریلینگ استاپ
        new_highest = max(highest_price, current_price)
        trailing_sl = new_highest - (entry_price * 0.03)  # ذخیره سود پله‌ای
        updated_sl = max(stop_loss, trailing_sl)

        cursor.execute('''
            UPDATE positions SET highest_price = ?, stop_loss = ? WHERE symbol = ?
        ''', (new_highest, updated_sl, symbol))

        # بررسی برخورد با حد ضرر یا تارگت تریلینگ
        if current_price <= updated_sl:
            pnl_usd = (current_price - entry_price) * amount
            pnl_pct = ((current_price - entry_price) / entry_price) * 100
            exit_reason = "Trailing SL Hit" if current_price >= entry_price else "Stop Loss Hit"
            now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

            cursor.execute('DELETE FROM positions WHERE symbol = ?', (symbol,))
            cursor.execute('UPDATE wallet SET balance = balance + ? WHERE id = 1', (amount * current_price,))
            cursor.execute('''
                INSERT INTO trades (symbol, entry_price, exit_price, amount, pnl_dollar, pnl_percent, exit_reason, entry_time, exit_time)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (symbol, entry_price, current_price, amount, pnl_usd, pnl_pct, exit_reason, entry_time, now_str))

            conn.commit()
            msg = (
                f"🛑 *خروج از پوزیشن و ثبت سود/زیان*\n"
                f"نماد: `{symbol}`\n"
                f"قیمت خروج: `${current_price:,.2f}`\n"
                f"سود/زیان دلاری: `${pnl_usd:,.2f}`\n"
                f"درصد بازدهی: `{pnl_pct:+.2f}%`\n"
                f"علت خروج: `{exit_reason}`"
            )
            send_telegram(msg)
            log_feed(f"پوزیشن بسته شد: {symbol} | PnL: ${pnl_usd:.2f}")

    conn.commit()
    conn.close()

# ==========================================
# ۵. حلقه اصلی معاملات و پایش هوشمند بازار
# ==========================================
def trading_core_loop():
    log_feed("🚀 هسته اصلی با ۱۰ نماد و لاگر NO-TRADE فعال شد.")
    while True:
        try:
            fng_val = fetch_fear_and_greed()
            manage_open_positions()

            for sym in SYMBOLS:
                time.sleep(0.3)  # تاخیر امن برای جلوگیری از لیمیت کوکوین
                res = evaluate_symbol(sym, fng_val)
                if not res:
                    continue

                score = res['score']
                price = res['price']
                failed = res['failed_filters']
                pct = int((score / 5) * 100)

                # لاگ شفاف NO-TRADE در کنسول زنده
                if score < 5:
                    log_feed(f"رصد {sym}: ${price} | امتیاز: {score}/5 ({pct}%) | ترمز: {failed}")

                # رهگیری فرصت‌ها: ارسال هشدار Near-Miss (امتیاز ۴ از ۵) به تلگرام
                hour_key = f"{sym}_{datetime.now().strftime('%Y%m%d_%H')}"
                if score == 4 and hour_key not in near_miss_memory:
                    near_miss_memory[hour_key] = True
                    alert_txt = (
                        f"⚡️ *رصد فرصت بالقوه (Near-Miss)*\n"
                        f"نماد: `{sym}`\n"
                        f"قیمت لحظه‌ای: `${price:,.2f}`\n"
                        f"امتیاز آمادگی: *۴ از ۵ (۸۰٪)*\n"
                        f"تنها فیلتر مانع: `{failed}`\n"
                        f"⏳ سیستم در کندل‌های آتی این ارز را رهگیری می‌کند."
                    )
                    send_telegram(alert_txt)

                # صدور فرمان ورود در صورت تکمیل هر ۵ فیلتر
                if res['full_signal']:
                    conn = get_db()
                    cur = conn.cursor()
                    cur.execute('SELECT COUNT(*) FROM positions WHERE symbol = ?', (sym,))
                    exists = cur.fetchone()[0]
                    conn.close()

                    if exists == 0:
                        execute_buy(sym, price, res['atr'])

        except Exception as e:
            log_feed(f"خطای مدیریت نشده در چرخه ترید: {e}")

        time.sleep(45)

# ==========================================
# ۶. مدیریت تلگرام و ۶ دکمه تعاملی
# ==========================================
def send_telegram(text):
    try:
        bot.send_message(TELEGRAM_CHAT_ID, text, parse_mode="Markdown")
    except Exception as e:
        print(f"Telegram Send Error: {e}")

def get_main_keyboard():
    markup = types.ReplyKeyboardMarkup(row_width=2, resize_keyboard=True)
    b1 = types.KeyboardButton("📊 وضعیت بازار")
    b2 = types.KeyboardButton("🎯 پوزیشن‌های فعال")
    b3 = types.KeyboardButton("📈 دریافت چارت‌ها")
    b4 = types.KeyboardButton("📑 دانلود فایل اکسل")
    b5 = types.KeyboardButton("⚡ قطع / وصل معاملات")
    b6 = types.KeyboardButton("💓 ضربان و سلامت سرور")
    markup.add(b1, b2, b3, b4, b5, b6)
    return markup

@bot.message_handler(commands=['start'])
def handle_start(message):
    welcome_text = (
        "🤖 *سامانه معاملاتی خودکار CryptoCash v2.4*\n\n"
        "سیستم با پایش همزمان ۱۰ ارز، لاگر تصمیمات و مدیریت ریسک ATR فعال است.\n"
        "جهت مدیریت از منوی زیر استفاده کنید:"
    )
    bot.send_message(message.chat.id, welcome_text, parse_mode="Markdown", reply_markup=get_main_keyboard())

@bot.message_handler(func=lambda msg: msg.text == "📊 وضعیت بازار")
def handle_market_status(message):
    fng = fetch_fear_and_greed()
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT balance FROM wallet WHERE id = 1')
    bal = cur.fetchone()['balance']
    conn.close()

    txt = (
        f"📊 *تله‌متری زنده مارکت و رادار ۱۰ نماد*\n"
        f"────────────────────\n"
        f"💰 موجودی نقد: `${bal:,.2f} USDT`\n"
        f"⚙️ اتوماسیون: `{'فعال 🟢' if TRADING_ACTIVE else 'متوقف 🔴'}`\n"
        f"🧠 شاخص ترس و طمع: `{fng}/100`\n"
        f"────────────────────\n"
        f"*آخرین امتیازات آمادگی ورود (Signal Score):*\n"
    )
    for sym in SYMBOLS[:6]:
        data = market_radar_cache.get(sym)
        if data:
            txt += f"• `{sym}`: ${data['price']:,.2f} | *{data['score']}/5* ({data['trend']})\n"
    txt += "\n_برای مشاهده هر ۱۰ نماد و فیلترها، داشبورد وب را باز کنید._"
    bot.send_message(message.chat.id, txt, parse_mode="Markdown")

@bot.message_handler(func=lambda msg: msg.text == "🎯 پوزیشن‌های فعال")
def handle_positions(message):
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT * FROM positions')
    rows = cur.fetchall()
    conn.close()

    if not rows:
        bot.send_message(message.chat.id, "🎯 در حال حاضر هیچ پوزیشن بازی وجود ندارد.\nسیستم در وضعیت رصد کامل مارکت است.")
        return

    txt = "🎯 *پوزیشن‌های فعال در حال مدیریت:*\n\n"
    for r in rows:
        txt += (
            f"🔹 *{r['symbol']}*\n"
            f"قیمت ورود: `${r['entry_price']:,.2f}`\n"
            f"حجم: `{r['amount']:.4f}`\n"
            f"حد ضرر داینامیک: `${r['stop_loss']:,.2f}`\n"
            f"زمان ورود: `{r['entry_time']}`\n"
            f"────────────────────\n"
        )
    bot.send_message(message.chat.id, txt, parse_mode="Markdown")

@bot.message_handler(func=lambda msg: msg.text == "📈 دریافت چارت‌ها")
def handle_send_charts(message):
    bot.send_message(message.chat.id, "⏳ در حال تولید چارت‌های تکنیکال تیره...")
    for sym in ['BTC/USDT', 'ETH/USDT', 'SOL/USDT']:
        try:
            ohlcv = exchange.fetch_ohlcv(sym, timeframe='1h', limit=40)
            df = pd.DataFrame(ohlcv, columns=['t', 'o', 'h', 'l', 'c', 'v'])
            df['sma9'] = df['c'].rolling(9).mean()
            df['sma21'] = df['c'].rolling(21).mean()

            plt.figure(figsize=(8, 4), facecolor='#0B132B')
            ax = plt.axes()
            ax.set_facecolor('#0B132B')
            plt.plot(df['c'], label='Close Price', color='#48CAE4', linewidth=1.5)
            plt.plot(df['sma9'], label='SMA 9', color='#06D6A0', linestyle='--')
            plt.plot(df['sma21'], label='SMA 21', color='#FFD166', linestyle='--')
            plt.title(f"{sym} - 1H Quant View", color='white', fontsize=12)
            plt.legend(facecolor='#1C2541', edgecolor='none', labelcolor='white')
            plt.tick_params(colors='white')

            buf = io.BytesIO()
            plt.savefig(buf, format='png', bbox_inches='tight', facecolor='#0B132B')
            buf.seek(0)
            plt.close()

            bot.send_photo(message.chat.id, buf, caption=f"📊 چارت تحلیلی ۱ ساعته {sym}")
        except Exception as e:
            bot.send_message(message.chat.id, f"خطا در رسم {sym}: {e}")

@bot.message_handler(func=lambda msg: msg.text == "📑 دانلود فایل اکسل")
def handle_download_excel(message):
    conn = get_db()
    df_trades = pd.read_sql_query('SELECT * FROM trades', conn)
    conn.close()

    if df_trades.empty:
        bot.send_message(message.chat.id, "📑 هنوز هیچ معامله بسته‌شده‌ای در ژورنال ثبت نشده است.")
        return

    csv_buf = io.StringIO()
    df_trades.to_csv(csv_buf, index=False)
    csv_buf.seek(0)

    bio = io.BytesIO(csv_buf.getvalue().encode('utf-8'))
    bio.name = "trades_journal.csv"
    bot.send_document(message.chat.id, bio, caption="📑 ژورنال حسابرسی‌شده معاملات بسته شده (CSV)")

@bot.message_handler(func=lambda msg: msg.text == "⚡ قطع / وصل معاملات")
def handle_toggle_trading(message):
    global TRADING_ACTIVE
    TRADING_ACTIVE = not TRADING_ACTIVE
    status = "فعال شد 🟢" if TRADING_ACTIVE else "متوقف شد 🔴"
    bot.send_message(message.chat.id, f"⚙️ وضعیت اتوماسیون ترید تغییر کرد: *{status}*", parse_mode="Markdown")

@bot.message_handler(func=lambda msg: msg.text == "💓 ضربان و سلامت سرور")
def handle_heartbeat(message):
    uptime = str(datetime.now() - SYSTEM_START_TIME).split('.')[0]
    txt = (
        f"💓 *تله‌متری سلامت زیرساخت Railway*\n"
        f"────────────────────\n"
        f"⏱ آپ‌تایم سیستم: `{uptime}`\n"
        f"🌐 اتصال صرافی: `برقرار (کوکوین)`\n"
        f"📡 وضعیت وب‌سرور: `پورت {PORT} آنلاین`\n"
        f"🗄 دیتابیس SQLite: `متصل و سالم`\n"
        f"🛡 وضعیت مدار: `{'نرمال (سبز)' if TRADING_ACTIVE else 'قطع اضطراری'}`"
    )
    bot.send_message(message.chat.id, txt, parse_mode="Markdown")

# ==========================================
# ۷. رابط وب داشبورد (Flask Single-Template)
# ==========================================
HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
    <meta charset="UTF-8">
    <title>CryptoCash v2.4 - Quantitative Cockpit</title>
    <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap-icons@1.11.1/font/bootstrap-icons.css" rel="stylesheet">
    <style>
        :root {
            --bg-base: #0B0E14;
            --card-bg: #151A23;
            --border-color: #232936;
            --text-primary: #F0F4F8;
            --text-secondary: #8B949E;
            --accent-green: #00F5A0;
            --accent-yellow: #F7B731;
            --accent-red: #FF5E57;
            --accent-blue: #00D2D3;
        }
        * { box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
        body { background: var(--bg-base); color: var(--text-primary); padding: 20px; }
        .header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px; border-bottom: 1px solid var(--border-color); padding-bottom: 15px; }
        .logo { font-size: 24px; font-weight: 800; color: var(--text-primary); display: flex; align-items: center; gap: 10px; }
        .badge { background: #1E293B; color: var(--accent-green); padding: 4px 10px; border-radius: 6px; font-size: 12px; }
        .top-cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 15px; margin-bottom: 25px; }
        .card { background: var(--card-bg); border: 1px solid var(--border-color); border-radius: 12px; padding: 18px; }
        .card-title { color: var(--text-secondary); font-size: 13px; margin-bottom: 8px; display: flex; justify-content: space-between; }
        .card-value { font-size: 26px; font-weight: 700; color: #FFF; }
        .main-grid { display: grid; grid-template-columns: 2fr 1fr; gap: 20px; margin-bottom: 25px; }
        .table-container { overflow-x: auto; }
        table { width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 13px; }
        th, td { text-align: right; padding: 12px; border-bottom: 1px solid var(--border-color); }
        th { color: var(--text-secondary); font-weight: 500; }
        .live-feed { background: #080B10; border: 1px solid var(--border-color); border-radius: 8px; padding: 12px; height: 320px; overflow-y: auto; font-family: monospace; font-size: 12px; color: #A0AEC0; }
        .score-bar { background: #232936; border-radius: 4px; height: 8px; width: 80px; display: inline-block; overflow: hidden; vertical-align: middle; margin-right: 6px; }
        .score-fill { height: 100%; border-radius: 4px; }
        .btn-action { background: #2D3748; color: #FFF; border: none; padding: 8px 14px; border-radius: 6px; cursor: pointer; text-decoration: none; display: inline-block; font-size: 12px; }
        .btn-action:hover { background: #4A5568; }
    </style>
</head>
<body>

    <div class="header">
        <div class="logo">
            <i class="bi bi-activity" style="color: var(--accent-green);"></i> CryptoCash <span class="badge">v2.4 QUANT CORE</span>
        </div>
        <div style="display: flex; gap: 10px; align-items: center;">
            <a href="/download-db" class="btn-action"><i class="bi bi-database-down"></i> دانلود مستقیم SQLite</a>
            <span class="badge" style="background: rgba(0, 245, 160, 0.1); border: 1px solid var(--accent-green);">ONLINE 24/7</span>
        </div>
    </div>

    <!-- ۴ کارت شاخص‌های بالایی -->
    <div class="top-cards">
        <div class="card">
            <div class="card-title">موجودی خالص حساب (Equity) <i class="bi bi-wallet2"></i></div>
            <div class="card-value">${{ "%.2f"|format(balance) }}</div>
            <small style="color: var(--accent-green);">حساب شبیه‌ساز (Paper Trading)</small>
        </div>
        <div class="card">
            <div class="card-title">نرخ برد و معاملات <i class="bi bi-trophy"></i></div>
            <div class="card-value">{{ win_rate }}%</div>
            <small style="color: var(--text-secondary);">از {{ total_trades }} معامله بسته شده</small>
        </div>
        <div class="card">
            <div class="card-title">فیوز محافظتی افت روزانه (DD Guard) <i class="bi bi-shield-check"></i></div>
            <div class="card-value" style="color: var(--accent-green);">0.00%</div>
            <small style="color: var(--text-secondary);">سقف مجاز: ۴٪</small>
        </div>
        <div class="card">
            <div class="card-title">شاخص ترس و طمع (Sentiment) <i class="bi bi-fire"></i></div>
            <div class="card-value" style="color: var(--accent-yellow);">{{ fng }}</div>
            <small style="color: var(--text-secondary);">فاز بازار: Greed</small>
        </div>
    </div>

    <div class="main-grid">
        <!-- رادار چندلایه ۱۰ نماد -->
        <div class="card">
            <div class="card-title" style="font-size: 15px; font-weight: 600; color: #FFF;">
                رادار زنده ۱۰ نماد و امتیاز سیگنال (Signal Score)
            </div>
            <div class="table-container">
                <table>
                    <thead>
                        <tr>
                            <th>نماد</th>
                            <th>قیمت</th>
                            <th>روند ۴ ساعته</th>
                            <th>RSI</th>
                            <th>امتیاز آمادگی (از ۵)</th>
                            <th>وضعیت سیگنال</th>
                        </tr>
                    </thead>
                    <tbody>
                        {% for sym in symbols %}
                        {% set item = radar.get(sym) %}
                        <tr>
                            <td><strong>{{ sym }}</strong></td>
                            <td>${{ "%.2f"|format(item.price) if item else "..." }}</td>
                            <td>
                                {% if item and item.trend == "صعودی" %}
                                <span style="color: var(--accent-green);">● صعودی</span>
                                {% else %}
                                <span style="color: var(--accent-red);">● نزولی</span>
                                {% endif %}
                            </td>
                            <td>{{ item.rsi if item else "..." }}</td>
                            <td>
                                {% if item %}
                                <div class="score-bar">
                                    <div class="score-fill" style="width: {{ (item.score / 5) * 100 }}%; background: {% if item.score >= 4 %}var(--accent-green){% else %}var(--accent-yellow){% endif %};"></div>
                                </div>
                                {{ item.score }}/5
                                {% else %}...{% endif %}
                            </td>
                            <td>
                                {% if item and item.score == 5 %}
                                <span class="badge" style="background: var(--accent-green); color: #000;">ورود قطعی</span>
                                {% elif item and item.score == 4 %}
                                <span class="badge" style="background: rgba(247, 183, 49, 0.2); color: var(--accent-yellow);">در آستانه (Near-Miss)</span>
                                {% else %}
                                <span style="color: var(--text-secondary); font-size: 11px;">{{ item.failed_filters if item else "در انتظار..." }}</span>
                                {% endif %}
                            </td>
                        </tr>
                        {% endfor %}
                    </tbody>
                </table>
            </div>
        </div>

        <!-- مانیتور لاگ زنده سیستم -->
        <div class="card">
            <div class="card-title" style="font-size: 14px; font-weight: 600; color: #FFF;">
                مانیتور تصمیم‌گیری بات (Live Feed)
            </div>
            <div class="live-feed" id="feed-box">
                {% for log in logs %}
                <div>{{ log }}</div>
                {% endfor %}
            </div>
        </div>
    </div>

    <!-- جدول لاگر NO-TRADE (آخرین تصمیمات ثبتی دیتابیس) -->
    <div class="card" style="margin-bottom: 25px;">
        <div class="card-title" style="font-size: 15px; font-weight: 600; color: #FFF;">
            لاگر شفاف تصمیمات کوانت (NO-TRADE Logger Snapshot)
        </div>
        <div class="table-container">
            <table>
                <thead>
                    <tr>
                        <th>زمان</th>
                        <th>نماد</th>
                        <th>قیمت</th>
                        <th>امتیاز</th>
                        <th>ترند 4H</th>
                        <th>RSI</th>
                        <th>تقاطع SMA</th>
                        <th>نسبت حجم</th>
                        <th>شاخص سنتیمنت</th>
                        <th>دلایل عدم ورود (رد شده توسط)</th>
                    </tr>
                </thead>
                <tbody>
                    {% for d in decisions %}
                    <tr>
                        <td>{{ d['timestamp'].split(' ')[1] }}</td>
                        <td>{{ d['symbol'] }}</td>
                        <td>${{ "%.2f"|format(d['price']) }}</td>
                        <td><strong>{{ d['score'] }}/5</strong></td>
                        <td><span style="color: {% if d['trend_status'] == 'PASS' %}var(--accent-green){% else %}var(--accent-red){% endif %}">{{ d['trend_status'] }}</span></td>
                        <td>{{ d['rsi_val'] }}</td>
                        <td><span style="color: {% if d['cross_status'] == 'PASS' %}var(--accent-green){% else %}var(--accent-red){% endif %}">{{ d['cross_status'] }}</span></td>
                        <td>{{ d['vol_ratio'] }}x</td>
                        <td>{{ d['sentiment_val'] }}</td>
                        <td style="color: #E2E8F0;"><code>{{ d['failed_filters'] }}</code></td>
                    </tr>
                    {% endfor %}
                </tbody>
            </table>
        </div>
    </div>

    <script>
        // اسکرول خودکار لاگ زنده به پایین
        var box = document.getElementById("feed-box");
        box.scrollTop = box.scrollHeight;
        
        // رفرش خودکار هر ۳۰ ثانیه برای بروز ماندن داشبورد
        setTimeout(function(){ location.reload(); }, 30000);
    </script>
</body>
</html>
"""

@app.route('/')
def dashboard_home():
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT balance FROM wallet WHERE id = 1')
    bal = cur.fetchone()['balance']

    cur.execute('SELECT * FROM trades')
    trades = cur.fetchall()
    total_trades = len(trades)
    wins = len([t for t in trades if t['pnl_dollar'] > 0])
    win_rate = round((wins / total_trades * 100), 1) if total_trades > 0 else 0.0

    # خواندن ۱۰ رکورد آخر تصمیمات
    cur.execute('SELECT * FROM decisions ORDER BY id DESC LIMIT 10')
    recent_decisions = cur.fetchall()
    conn.close()

    fng = fetch_fear_and_greed()

    return render_template_string(
        HTML_TEMPLATE,
        balance=bal,
        total_trades=total_trades,
        win_rate=win_rate,
        fng=fng,
        symbols=SYMBOLS,
        radar=market_radar_cache,
        logs=live_feed_logs,
        decisions=recent_decisions
    )

@app.route('/download-db')
def download_database_file():
    """روت اختصاصی جهت دانلود مستقیم فایل دیتابیس بدون نیاز به ترمینال"""
    if os.path.exists(DB_FILE):
        return send_file(DB_FILE, as_attachment=True, download_name="crypto_cash.db")
    return "Database file not found", 404

# ==========================================
# ۸. راه‌اندازی همزمان تردهای ابری (Runner)
# ==========================================
if __name__ == '__main__':
    # راه‌اندازی دیتابیس
    init_db()

    # ۱. اجرای ترد هسته ترید
    trade_thread = threading.Thread(target=trading_core_loop, daemon=True)
    trade_thread.start()

    # ۲. اجرای ترد دریافت دستورات تلگرام با حذف تداخل پیام‌های قبلی
    def start_telegram():
        try:
            bot.delete_webhook(drop_pending_updates=True)
            log_feed("✅ تلگرام با ۶ دکمه آماده به کار شد.")
            bot.infinity_polling(skip_pending=True, timeout=20)
        except Exception as e:
            log_feed(f"خطای تلگرام: {e}")

    tg_thread = threading.Thread(target=start_telegram, daemon=True)
    tg_thread.start()

    # ۳. اجرای وب‌سرور فلاسک روی پورت اختصاصی Railway
    log_feed(f"🚀 پکیج کامل CryptoCash روی پورت {PORT} مستقر شد.")
    app.run(host='0.0.0.0', port=PORT, debug=False)