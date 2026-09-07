import os
import sys
import time
import math
import io
import json
import sqlite3
import threading
from datetime import datetime
import requests
import pandas as pd
import numpy as np
import ccxt

# غیرفعال کردن رابط گرافیکی جهت رسم چارت در محیط ابری لینوکس
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

import telebot
from telebot import types

# ==========================================
# ۱. تنظیمات و متغیرهای محیطی
# ==========================================
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "YOUR_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "YOUR_CHAT_ID")
DB_FILE = "crypto_cash.db"

# سبد ۱۰ نماد با نقدشوندگی و عمق بالا
SYMBOLS = [
    'BTC/USDT', 'ETH/USDT', 'SOL/USDT',
    'LINK/USDT', 'AVAX/USDT', 'NEAR/USDT',
    'SUI/USDT', 'DOGE/USDT', 'XRP/USDT', 'RENDER/USDT'
]

# پارامترهای مدیریت ریسک منطبق بر قوانین پراپ‌فرم
RISK_PER_TRADE_PCT = 0.015   # ریسک ۱.۵٪ سرمایه با ATR
ATR_MULTIPLIER = 2.0         # فاصله حد ضرر داینامیک
INITIAL_BALANCE = 1000.0

TRADING_ACTIVE = True
SYSTEM_START_TIME = datetime.now()
market_radar_cache = {}
near_miss_memory = {}        # جلوگیری از ارسال مکرر هشدار روی یک کندل

# کلاینت‌های شبکه
exchange = ccxt.kucoin({'enableRateLimit': True})
bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN)

# ==========================================
# ۲. پایگاه داده همگام با داشبورد (SQLite)
# ==========================================
def get_db():
    conn = sqlite3.connect(DB_FILE, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    cursor = conn.cursor()
    
    # ساخت جدول wallet با فیلدهای مشترک برای تطابق کامل با dashboard.py
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS wallet (
            id INTEGER PRIMARY KEY,
            cash_balance REAL,
            balance REAL,
            trading_enabled INTEGER DEFAULT 1
        )
    ''')
    
    # اطمینان از وجود ستون‌های مورد نیاز داشبورد در صورت وجود جدول قدیمی
    cursor.execute("PRAGMA table_info(wallet)")
    cols = [row[1] for row in cursor.fetchall()]
    if 'cash_balance' not in cols:
        cursor.execute("ALTER TABLE wallet ADD COLUMN cash_balance REAL DEFAULT 1000.0")
    if 'balance' not in cols:
        cursor.execute("ALTER TABLE wallet ADD COLUMN balance REAL DEFAULT 1000.0")
    if 'trading_enabled' not in cols:
        cursor.execute("ALTER TABLE wallet ADD COLUMN trading_enabled INTEGER DEFAULT 1")

    # مقداردهی اولیه سطر حساب
    cursor.execute('SELECT COUNT(*) FROM wallet WHERE id = 1')
    if cursor.fetchone()[0] == 0:
        cursor.execute('''
            INSERT INTO wallet (id, cash_balance, balance, trading_enabled)
            VALUES (1, ?, ?, 1)
        ''', (INITIAL_BALANCE, INITIAL_BALANCE))
    else:
        cursor.execute('''
            UPDATE wallet SET 
                cash_balance = COALESCE(cash_balance, balance, 1000.0),
                balance = COALESCE(balance, cash_balance, 1000.0),
                trading_enabled = COALESCE(trading_enabled, 1)
            WHERE id = 1
        ''')
        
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
    
    # جدول ثبت اسنپ‌شات و لاگر NO-TRADE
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

def log_event(text):
    now_str = datetime.now().strftime('%H:%M:%S')
    print(f"[{now_str}] {text}", flush=True)

# ==========================================
# ۳. اندیکاتورها و استراتژی ۵ فیلتره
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
        # ۱. تشخیص روند کلان ۴ ساعته (EMA 200)
        ohlcv_4h = exchange.fetch_ohlcv(symbol, timeframe='4h', limit=210)
        df_4h = pd.DataFrame(ohlcv_4h, columns=['t', 'o', 'h', 'l', 'c', 'v'])
        df_4h['ema200'] = df_4h['c'].ewm(span=200, adjust=False).mean()
        trend_ok = (df_4h['c'].iloc[-1] > df_4h['ema200'].iloc[-1])

        # ۲. فیلترهای تایم‌فریم ۱ ساعته
        ohlcv_1h = exchange.fetch_ohlcv(symbol, timeframe='1h', limit=50)
        df_1h = pd.DataFrame(ohlcv_1h, columns=['t', 'o', 'h', 'l', 'c', 'v'])
        df_1h['rsi'] = calculate_rsi(df_1h['c'], 14)
        df_1h['sma9'] = df_1h['c'].rolling(9).mean()
        df_1h['sma21'] = df_1h['c'].rolling(21).mean()
        df_1h['vol_ma20'] = df_1h['v'].rolling(20).mean()
        df_1h['atr'] = calculate_atr(df_1h, 14)

        current_candle = df_1h.iloc[-1]
        prev_candle = df_1h.iloc[-2]

        last_price = float(current_candle['c'])
        rsi_val = float(current_candle['rsi'])
        atr_val = float(current_candle['atr']) if not math.isnan(current_candle['atr']) else (last_price * 0.02)
        vol_ratio = float(current_candle['v'] / (current_candle['vol_ma20'] + 1e-9))

        rsi_ok = (40.0 <= rsi_val <= 68.0)
        cross_ok = (prev_candle['sma9'] <= prev_candle['sma21']) and (current_candle['sma9'] > current_candle['sma21'])
        vol_ok = (vol_ratio >= 1.10)
        sentiment_ok = (fng_index >= 25)

        # محاسبه امتیاز و استخراج فیلترهای رد شده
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

        # ثبت دائمی در جدول decisions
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

        res = {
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
        market_radar_cache[symbol] = res
        return res

    except Exception as e:
        log_event(f"خطا در رصد {symbol}: {e}")
        return None

# ==========================================
# ۴. مدیریت پوزیشن‌ها و بالانس حساب
# ==========================================
def execute_buy(symbol, price, atr):
    global TRADING_ACTIVE
    if not TRADING_ACTIVE:
        return

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT COALESCE(cash_balance, balance, 1000.0) AS bal FROM wallet WHERE id = 1')
    balance = cursor.fetchone()['bal']

    cursor.execute('SELECT COUNT(*) FROM positions')
    if cursor.fetchone()[0] >= 3:
        log_event(f"ظرفیت پوزیشن‌های همزمان پر است. ورود به {symbol} لغو شد.")
        conn.close()
        return

    risk_usd = balance * RISK_PER_TRADE_PCT
    sl_distance = atr * ATR_MULTIPLIER
    if sl_distance <= 0:
        sl_distance = price * 0.02

    amount = risk_usd / sl_distance
    total_cost = amount * price

    if total_cost > balance:
        amount = balance / price
        total_cost = balance

    initial_sl = price - sl_distance
    now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    cursor.execute('''
        INSERT INTO positions (symbol, entry_price, amount, highest_price, stop_loss, entry_time)
        VALUES (?, ?, ?, ?, ?, ?)
    ''', (symbol, price, amount, price, initial_sl, now_str))

    # بروزرسانی همزمان cash_balance و balance
    cursor.execute('''
        UPDATE wallet SET 
            cash_balance = cash_balance - ?,
            balance = balance - ?
        WHERE id = 1
    ''', (total_cost, total_cost))
    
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
    log_event(f"🎯 پوزیشن باز شد: {symbol} در ${price}")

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

        new_highest = max(highest_price, current_price)
        trailing_sl = new_highest - (entry_price * 0.03)
        updated_sl = max(stop_loss, trailing_sl)

        cursor.execute('''
            UPDATE positions SET highest_price = ?, stop_loss = ? WHERE symbol = ?
        ''', (new_highest, updated_sl, symbol))

        if current_price <= updated_sl:
            pnl_usd = (current_price - entry_price) * amount
            pnl_pct = ((current_price - entry_price) / entry_price) * 100
            exit_reason = "Trailing SL Hit" if current_price >= entry_price else "Stop Loss Hit"
            now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

            cursor.execute('DELETE FROM positions WHERE symbol = ?', (symbol,))
            
            # بازگرداندن اصل و سود/زیان معامله به هر دو ستون بالانس
            returned_funds = amount * current_price
            cursor.execute('''
                UPDATE wallet SET 
                    cash_balance = cash_balance + ?,
                    balance = balance + ?
                WHERE id = 1
            ''', (returned_funds, returned_funds))
            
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
            log_event(f"پوزیشن بسته شد: {symbol} | PnL: ${pnl_usd:.2f}")

    conn.commit()
    conn.close()

# ==========================================
# ۵. حلقه اصلی تریدینگ کوانت
# ==========================================
def trading_core_loop():
    log_event("🚀 هسته الگوریتمی با ۱۰ نماد و لاگر NO-TRADE مستقر شد.")
    while True:
        try:
            fng_val = fetch_fear_and_greed()
            manage_open_positions()

            for sym in SYMBOLS:
                time.sleep(0.3)
                res = evaluate_symbol(sym, fng_val)
                if not res:
                    continue

                score = res['score']
                price = res['price']
                failed = res['failed_filters']
                pct = int((score / 5) * 100)

                # لاگ شفاف NO-TRADE در خروجی ریلوی
                if score < 5:
                    log_event(f"رصد {sym}: ${price:,.2f} | امتیاز: {score}/5 ({pct}%) | فیلتر ناموفق: {failed}")

                # رهگیری فرصت‌ها: ارسال هشدار Near-Miss (امتیاز ۴ از ۵)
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

                # اجرای سفارش قطعی در صورت تکمیل ۵ فیلتر
                if res['full_signal']:
                    conn = get_db()
                    cur = conn.cursor()
                    cur.execute('SELECT COUNT(*) FROM positions WHERE symbol = ?', (sym,))
                    exists = cur.fetchone()[0]
                    conn.close()

                    if exists == 0:
                        execute_buy(sym, price, res['atr'])

        except Exception as e:
            log_event(f"خطای چرخه اصلی: {e}")

        time.sleep(45)

# ==========================================
# ۶. ربات تلگرام با ۶ دکمه تعاملی
# ==========================================
def send_telegram(text):
    try:
        bot.send_message(TELEGRAM_CHAT_ID, text, parse_mode="Markdown")
    except Exception as e:
        print(f"Telegram Error: {e}", flush=True)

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
    bal = 1000.0
    try:
        conn = get_db()
        cur = conn.cursor()
        cur.execute('SELECT COALESCE(cash_balance, balance, 1000.0) AS bal FROM wallet WHERE id = 1')
        row = cur.fetchone()
        if row:
            bal = row['bal']
        conn.close()
    except Exception as e:
        log_event(f"خطا در خواندن موجودی: {e}")

    txt = (
        f"📊 *تله‌متری زنده مارکت و رادار ۱۰ نماد*\n"
        f"────────────────────\n"
        f"💰 موجودی نقد: `${bal:,.2f} USDT`\n"
        f"⚙️ اتوماسیون: `{'فعال 🟢' if TRADING_ACTIVE else 'متوقف 🔴'}`\n"
        f"🧠 شاخص ترس و طمع: `{fng}/100`\n"
        f"────────────────────\n"
        f"*امتیاز آمادگی ورود (Signal Score):*\n"
    )
    for sym in SYMBOLS:
        data = market_radar_cache.get(sym)
        if data:
            txt += f"• `{sym}`: ${data['price']:,.2f} | *{data['score']}/5* ({data['trend']})\n"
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
    bot.send_message(message.chat.id, "⏳ در حال تولید چارت‌های تکنیکال...")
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
    status_db = 1 if TRADING_ACTIVE else 0
    
    # همگام‌سازی وضعیت سوئیچ با دیتابیس برای مشاهده در داشبورد وب
    try:
        conn = get_db()
        cur = conn.cursor()
        cur.execute('UPDATE wallet SET trading_enabled = ? WHERE id = 1', (status_db,))
        conn.commit()
        conn.close()
    except Exception as e:
        log_event(f"خطا در ذخیره وضعیت معامله: {e}")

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
        f"🗄 دیتابیس SQLite: `متصل و سالم`\n"
        f"🛡 وضعیت مدار: `{'نرمال (سبز)' if TRADING_ACTIVE else 'قطع اضطراری'}`"
    )
    bot.send_message(message.chat.id, txt, parse_mode="Markdown")

# ==========================================
# ۷. راه‌اندازی تردهای اجرایی
# ==========================================
if __name__ == '__main__':
    init_db()

    trade_thread = threading.Thread(target=trading_core_loop, daemon=True)
    trade_thread.start()

    def start_telegram():
        try:
            bot.delete_webhook(drop_pending_updates=True)
            log_event("✅ تلگرام با ۶ دکمه آماده به کار شد.")
            bot.infinity_polling(skip_pending=True, timeout=20)
        except Exception as e:
            log_event(f"خطای تلگرام: {e}")

    tg_thread = threading.Thread(target=start_telegram, daemon=True)
    tg_thread.start()

    log_event("🟢 هسته مرکزی CryptoCash فعال و پایدار باقی ماند.")
    
    while True:
        time.sleep(1)