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

# تنظیم بک‌اند بدون واسط کاربری جهت رندر چارت در کانتینر ابری لینوکس
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

import telebot
from telebot import types

# ==========================================
# ۱. پیکربندی، متغیرهای مالی و ریسک سازمانی
# ==========================================
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "YOUR_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "YOUR_CHAT_ID")
DB_FILE = "crypto_cash.db"

# سبد ۱۰ نماد با نقدشوندگی بالا
SYMBOLS = [
    'BTC/USDT', 'ETH/USDT', 'SOL/USDT',
    'LINK/USDT', 'AVAX/USDT', 'NEAR/USDT',
    'SUI/USDT', 'DOGE/USDT', 'XRP/USDT', 'RENDER/USDT'
]

# پارامترهای کنترل ریسک و استاندارد چالش‌های پراپ‌فرم
RISK_PER_TRADE_PCT = 0.015       # ریسک ۱.۵٪ اکوئیتی در هر معامله
MAX_PORTFOLIO_HEAT_PCT = 0.030   # سقف ریسک همزمان کل پوزیشن‌های باز (۳.۰٪)
DAILY_DD_LIMIT_PCT = 0.040       # فیوز قفل اضطراری افت روزانه (۴.۰٪)
ATR_MULTIPLIER = 2.0             # ضریب فاصله حد ضرر و تریلینگ ATR
INITIAL_BALANCE = 1000.0

# مدل کارمزد و لغزش قیمت محافظه‌کارانه (KuCoin Model)
TAKER_FEE_RATE = 0.001           # کارمزد تیکر ۰.۱٪
SLIPPAGE_RATE = 0.0005           # لغزش قیمت ۰.۰۵٪ (تخمین واقعی بازار)

# متغیرهای وضعیت درون‌حافظه و مانیتورینگ سلامت
TRADING_ACTIVE = True
SYSTEM_START_TIME = datetime.now()
LAST_CORE_LOOP_TS = datetime.now()
LAST_API_SUCCESS_TS = datetime.now()
LAST_SCAN_TS = datetime.now()
EXCHANGE_ERROR_COUNT = 0
LAST_EXCHANGE_ERROR = "None"

market_radar_cache = {}
near_miss_memory = {}

exchange = ccxt.kucoin({'enableRateLimit': True, 'timeout': 15000})
bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN)

# ==========================================
# ۲. مدیریت پایگاه داده SQLite با مایگریشن خودکار
# ==========================================
def get_db():
    conn = sqlite3.connect(DB_FILE, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn

def ensure_column(cursor, table_name, column_name, col_type):
    """بررسی و افزودن خودکار ستون در صورت عدم وجود جهت جلوگیری از ارور دیتابیس"""
    cursor.execute(f"PRAGMA table_info({table_name})")
    columns = [row[1] for row in cursor.fetchall()]
    if column_name not in columns:
        cursor.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {col_type}")

def init_db():
    global TRADING_ACTIVE
    conn = get_db()
    cursor = conn.cursor()

    # ۱. جدول وضعیت مالی و قفل مدار
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS wallet (
            id INTEGER PRIMARY KEY,
            cash_balance REAL,
            balance REAL,
            trading_enabled INTEGER DEFAULT 1,
            daily_start_equity REAL DEFAULT 1000.0,
            last_daily_reset TEXT,
            dd_breached INTEGER DEFAULT 0
        )
    ''')
    ensure_column(cursor, 'wallet', 'cash_balance', 'REAL DEFAULT 1000.0')
    ensure_column(cursor, 'wallet', 'balance', 'REAL DEFAULT 1000.0')
    ensure_column(cursor, 'wallet', 'trading_enabled', 'INTEGER DEFAULT 1')
    ensure_column(cursor, 'wallet', 'daily_start_equity', 'REAL DEFAULT 1000.0')
    ensure_column(cursor, 'wallet', 'last_daily_reset', 'TEXT')
    ensure_column(cursor, 'wallet', 'dd_breached', 'INTEGER DEFAULT 0')

    cursor.execute('SELECT COUNT(*) FROM wallet WHERE id = 1')
    if cursor.fetchone()[0] == 0:
        today_str = datetime.now().strftime('%Y-%m-%d')
        cursor.execute('''
            INSERT INTO wallet (id, cash_balance, balance, trading_enabled, daily_start_equity, last_daily_reset, dd_breached)
            VALUES (1, ?, ?, 1, ?, ?, 0)
        ''', (INITIAL_BALANCE, INITIAL_BALANCE, INITIAL_BALANCE, today_str))
    else:
        # بازیابی وضعیت فعال بودن از دیتابیس بعد از ری‌استارت سرور
        cursor.execute('SELECT trading_enabled FROM wallet WHERE id = 1')
        TRADING_ACTIVE = bool(cursor.fetchone()['trading_enabled'])

    # ۲. جدول پوزیشن‌های باز با جزئیات لغزش و کارمزد ورود
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS positions (
            symbol TEXT PRIMARY KEY,
            entry_price REAL,
            expected_entry_price REAL,
            amount REAL,
            initial_amount REAL,
            highest_price REAL,
            stop_loss REAL,
            tp1 REAL,
            tp2 REAL,
            tp1_hit INTEGER DEFAULT 0,
            atr REAL,
            risk_amount REAL,
            score INTEGER,
            rsi REAL,
            vol_ratio REAL,
            fng INTEGER,
            entry_fee REAL,
            entry_slippage REAL,
            entry_time TEXT,
            candle_timestamp TEXT
        )
    ''')
    for col, ctype in [
        ('expected_entry_price', 'REAL'), ('initial_amount', 'REAL'), ('tp1', 'REAL'),
        ('tp2', 'REAL'), ('tp1_hit', 'INTEGER DEFAULT 0'), ('atr', 'REAL'),
        ('risk_amount', 'REAL'), ('score', 'INTEGER'), ('rsi', 'REAL'),
        ('vol_ratio', 'REAL'), ('fng', 'INTEGER'), ('entry_fee', 'REAL'),
        ('entry_slippage', 'REAL'), ('candle_timestamp', 'TEXT')
    ]:
        ensure_column(cursor, 'positions', col, ctype)

    # ۳. جدول ژورنال حسابرسی ۳۶۰ درجه معاملات
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT,
            entry_price REAL,
            exit_price REAL,
            expected_exit_price REAL,
            amount REAL,
            gross_pnl REAL,
            net_pnl REAL,
            pnl_percent REAL,
            entry_fee REAL,
            exit_fee REAL,
            total_fee REAL,
            slippage_usd REAL,
            exit_reason TEXT,
            entry_time TEXT,
            exit_time TEXT,
            risk_amount REAL,
            rr_ratio REAL,
            score INTEGER,
            rsi REAL,
            atr REAL,
            vol_ratio REAL,
            fng INTEGER
        )
    ''')
    for col, ctype in [
        ('expected_exit_price', 'REAL'), ('gross_pnl', 'REAL'), ('net_pnl', 'REAL'),
        ('entry_fee', 'REAL'), ('exit_fee', 'REAL'), ('total_fee', 'REAL'),
        ('slippage_usd', 'REAL'), ('risk_amount', 'REAL'), ('rr_ratio', 'REAL'),
        ('score', 'INTEGER'), ('rsi', 'REAL'), ('atr', 'REAL'),
        ('vol_ratio', 'REAL'), ('fng', 'INTEGER')
    ]:
        ensure_column(cursor, 'trades', col, ctype)

    # ۴. جدول سابقه تصمیمات و لاگر NO-TRADE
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

    # ۵. جدول اسنپ‌شات‌های دوره‌ای اکوئیتی
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS equity_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT,
            cash_balance REAL,
            position_value REAL,
            equity REAL,
            unrealized_pnl REAL,
            realized_pnl REAL
        )
    ''')

    # ۶. جدول نگهداری کندل‌های تریدشده جهت جلوگیری از ورود تکراری پس از ری‌استارت
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS traded_candles (
            symbol TEXT PRIMARY KEY,
            candle_timestamp TEXT
        )
    ''')

    conn.commit()
    conn.close()

def log_event(text):
    now_str = datetime.now().strftime('%H:%M:%S')
    print(f"[{now_str}] {text}", flush=True)

# ==========================================
# ۳. توابع ریاضی اندیکاتورها و سنتیمنت
# ==========================================
def fetch_fear_and_greed():
    try:
        r = requests.get("https://api.alternative.me/fng/?limit=1", timeout=4)
        if r.status_code == 200:
            return int(r.json()['data'][0]['value'])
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

# ==========================================
# ۴. مدیریت مالی زنده، فیوز افت و محافظت ریسک کل
# ==========================================
def update_financials_and_guard():
    """
    استعلام قیمت زنده صرافی برای پوزیشن‌ها، محاسبه اکوئیتی دقیق و فعال‌سازی فیوز ۴٪
    """
    global TRADING_ACTIVE, LAST_API_SUCCESS_TS, EXCHANGE_ERROR_COUNT, LAST_EXCHANGE_ERROR
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute('SELECT cash_balance, daily_start_equity, last_daily_reset, trading_enabled, dd_breached FROM wallet WHERE id = 1')
    w_row = cursor.fetchone()
    cash_balance = float(w_row['cash_balance'])
    daily_start_equity = float(w_row['daily_start_equity'])
    last_daily_reset = w_row['last_daily_reset']
    circuit_enabled = bool(w_row['trading_enabled'])
    dd_breached = bool(w_row['dd_breached'])

    # استخراج پوزیشن‌های باز
    cursor.execute('SELECT * FROM positions')
    positions = cursor.fetchall()

    position_value = 0.0
    unrealized_gross = 0.0
    total_open_risk = 0.0

    for pos in positions:
        sym = pos['symbol']
        amt = pos['amount']
        entry_p = pos['entry_price']
        total_open_risk += float(pos['risk_amount'] if pos['risk_amount'] else 0.0)

        # استعلام قیمت تازه و زنده از صرافی کوکوین جهت ارزیابی واقعی ارزش دارایی
        try:
            ticker = exchange.fetch_ticker(sym)
            live_price = float(ticker['last'])
            LAST_API_SUCCESS_TS = datetime.now()
        except Exception as e:
            EXCHANGE_ERROR_COUNT += 1
            LAST_EXCHANGE_ERROR = str(e)
            live_price = market_radar_cache.get(sym, {}).get('price', entry_p)

        pos_val = amt * live_price
        position_value += pos_val
        unrealized_gross += (live_price - entry_p) * amt

    current_equity = cash_balance + position_value

    # بررسی فرارسیدن روز جدید تقویمی و ریست ایمن فیوز
    today_str = datetime.now().strftime('%Y-%m-%d')
    if last_daily_reset != today_str:
        daily_start_equity = current_equity
        last_daily_reset = today_str
        dd_breached = False
        circuit_enabled = True
        cursor.execute('''
            UPDATE wallet SET 
                daily_start_equity = ?, 
                last_daily_reset = ?, 
                trading_enabled = 1,
                dd_breached = 0 
            WHERE id = 1
        ''', (daily_start_equity, today_str))
        log_event(f"🌅 چرخه روز جدید: مبنای افت روزانه روی ${daily_start_equity:,.2f} ریست شد.")

    # سنجش میزان افت روزانه جاری بر اساس اکوئیتی زنده
    current_loss = daily_start_equity - current_equity
    dd_ratio = current_loss / (daily_start_equity + 1e-9)

    if dd_ratio >= DAILY_DD_LIMIT_PCT:
        if not dd_breached:
            dd_breached = True
            circuit_enabled = False
            TRADING_ACTIVE = False
            cursor.execute('UPDATE wallet SET trading_enabled = 0, dd_breached = 1 WHERE id = 1')
            alert_msg = (
                f"🚨 *هشدار حیاتی: فیوز محافظتی افت روزانه (Daily DD Guard) قفل شد!*\n"
                f"میزان افت روزانه به *{dd_ratio*100:.2f}%* رسید (سقف مجاز پراپ: ۴.۰٪).\n"
                f"مبنای شروع روز: `${daily_start_equity:,.2f}` | اکوئیتی فعلی: `${current_equity:,.2f}`\n"
                f"⛔️ تمام ورودهای جدید تا روز کاری بعد متوقف شدند.\n"
                f"پوزیشن‌های باز توسط ربات مدیریت خواهند شد."
            )
            send_telegram(alert_msg)
            log_event(f"🚨 مدار افت روزانه قفل شد: DD = {dd_ratio*100:.2f}%")
    else:
        TRADING_ACTIVE = circuit_enabled

    # همگام‌سازی ارزش کل حساب
    cursor.execute('UPDATE wallet SET balance = ? WHERE id = 1', (current_equity,))

    # ثبت اسنپ‌شات دوره‌ای دارایی
    cursor.execute('SELECT SUM(net_pnl) as tot_net FROM trades')
    net_row = cursor.fetchone()
    realized_net = float(net_row['tot_net']) if net_row and net_row['tot_net'] else 0.0

    cursor.execute('''
        INSERT INTO equity_snapshots (timestamp, cash_balance, position_value, equity, unrealized_pnl, realized_pnl)
        VALUES (?, ?, ?, ?, ?, ?)
    ''', (datetime.now().strftime('%Y-%m-%d %H:%M:%S'), cash_balance, position_value, current_equity, unrealized_gross, realized_net))

    conn.commit()
    conn.close()

    return {
        'cash': cash_balance,
        'position_value': position_value,
        'equity': current_equity,
        'dd_pct': max(0.0, dd_ratio * 100),
        'total_open_risk': total_open_risk,
        'max_allowed_risk': current_equity * MAX_PORTFOLIO_HEAT_PCT
    }

# ==========================================
# ۵. موتور کوانت ارزیابی کندل کاملاً بسته‌شده
# ==========================================
def evaluate_symbol(symbol, fng_index):
    global LAST_API_SUCCESS_TS, EXCHANGE_ERROR_COUNT, LAST_EXCHANGE_ERROR
    try:
        # ۱. روند ماژور ۴ ساعته بر اساس کندل بسته‌شده (iloc[-2])
        ohlcv_4h = exchange.fetch_ohlcv(symbol, timeframe='4h', limit=210)
        LAST_API_SUCCESS_TS = datetime.now()
        df_4h = pd.DataFrame(ohlcv_4h, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
        df_4h['ema200'] = df_4h['close'].ewm(span=200, adjust=False).mean()
        closed_4h = df_4h.iloc[-2]
        trend_ok = bool(closed_4h['close'] > closed_4h['ema200'])

        # ۲. فیلترهای ۱ ساعته
        ohlcv_1h = exchange.fetch_ohlcv(symbol, timeframe='1h', limit=50)
        LAST_API_SUCCESS_TS = datetime.now()
        df_1h = pd.DataFrame(ohlcv_1h, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
        df_1h['rsi'] = calculate_rsi(df_1h['close'], 14)
        df_1h['sma9'] = df_1h['close'].rolling(9).mean()
        df_1h['sma21'] = df_1h['close'].rolling(21).mean()
        df_1h['vol_ma20'] = df_1h['volume'].rolling(20).mean()
        df_1h['atr'] = calculate_atr(df_1h, 14)

        live_candle = df_1h.iloc[-1]
        closed_candle = df_1h.iloc[-2]
        prev_closed_candle = df_1h.iloc[-3]

        live_price = float(live_candle['close'])
        closed_price = float(closed_candle['close'])
        candle_time_id = str(closed_candle['timestamp'])

        rsi_closed = float(closed_candle['rsi']) if not math.isnan(closed_candle['rsi']) else 50.0
        prev_rsi_closed = float(prev_closed_candle['rsi']) if not math.isnan(prev_closed_candle['rsi']) else 50.0
        atr_val = float(closed_candle['atr']) if not math.isnan(closed_candle['atr']) else (closed_price * 0.02)
        vol_ratio = float(closed_candle['volume'] / (closed_candle['vol_ma20'] + 1e-9))

        # استراتژی پولبک و محدوده ایمن RSI
        rsi_bounce = (prev_rsi_closed < 40.0 and rsi_closed >= 40.0)
        rsi_trend_safe = (40.0 <= rsi_closed <= 68.0)
        rsi_ok = bool((rsi_bounce or rsi_trend_safe) and (rsi_closed <= 68.0))

        cross_ok = bool((prev_closed_candle['sma9'] <= prev_closed_candle['sma21']) and (closed_candle['sma9'] > closed_candle['sma21']))
        vol_ok = bool(vol_ratio >= 1.10)
        sentiment_ok = bool(fng_index >= 25)

        score = 0
        failed_filters = []

        if trend_ok: score += 1
        else: failed_filters.append("Trend4H")

        if rsi_ok: score += 1
        else: failed_filters.append(f"RSI({rsi_closed:.1f})")

        if cross_ok: score += 1
        else: failed_filters.append("SMACross")

        if vol_ok: score += 1
        else: failed_filters.append(f"Vol({vol_ratio:.2f}x)")

        if sentiment_ok: score += 1
        else: failed_filters.append(f"F&G({fng_index})")

        failed_str = ", ".join(failed_filters) if failed_filters else "PERFECT (5/5)"

        # ثبت در decisions جهت نمایش در داشبورد و فانل فرصت‌ها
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
            symbol, live_price, score, 5,
            "PASS" if trend_ok else "FAIL",
            round(rsi_closed, 2),
            "PASS" if cross_ok else "FAIL",
            round(vol_ratio, 2),
            fng_index,
            failed_str
        ))
        conn.commit()
        conn.close()

        res = {
            'symbol': symbol,
            'price': live_price,
            'closed_price': closed_price,
            'candle_id': candle_time_id,
            'atr': atr_val,
            'rsi': round(rsi_closed, 1),
            'trend': "صعودی" if trend_ok else "نزولی",
            'score': score,
            'vol_ratio': round(vol_ratio, 2),
            'failed_filters': failed_str,
            'full_signal': bool(score == 5)
        }
        market_radar_cache[symbol] = res
        return res

    except Exception as e:
        EXCHANGE_ERROR_COUNT += 1
        LAST_EXCHANGE_ERROR = str(e)
        log_event(f"خطای صرافی در ارزیابی {symbol}: {e}")
        return None

# ==========================================
# ۶. اجرای سفارش با کارمزد و اسلیپیج واقعی
# ==========================================
def execute_buy(symbol, expected_price, atr, candle_id, score, rsi, vol_ratio, fng, equity, total_open_risk):
    global TRADING_ACTIVE
    if not TRADING_ACTIVE:
        return

    conn = get_db()
    cursor = conn.cursor()

    # ۱. جلوگیری از ورود تکراری روی همان کندل در دیتابیس پایدار
    cursor.execute('SELECT candle_timestamp FROM traded_candles WHERE symbol = ?', (symbol,))
    last_candle_row = cursor.fetchone()
    if last_candle_row and last_candle_row['candle_timestamp'] == candle_id:
        conn.close()
        return

    # ۲. بررسی سقف تعداد پوزیشن همزمان (حداکثر ۳ پوزیشن)
    cursor.execute('SELECT COUNT(*) FROM positions')
    if cursor.fetchone()[0] >= 3:
        conn.close()
        return

    # ۳. کنترل ریسک تجمیعی پورتفولیو (Portfolio Heat Guard - Max 3.0%)
    risk_usd = equity * RISK_PER_TRADE_PCT
    if (total_open_risk + risk_usd) > (equity * MAX_PORTFOLIO_HEAT_PCT):
        log_event(f"⚠️ رد ورود به {symbol}: مجموع ریسک باز از سقف مجاز ۳.۰٪ پورتفولیو عبور می‌کند.")
        conn.close()
        return

    cursor.execute('SELECT cash_balance FROM wallet WHERE id = 1')
    cash_balance = cursor.fetchone()['cash_balance']

    # ۴. مدل‌سازی لغزش قیمت محافظه‌کارانه (خرید کمی بالاتر از قیمت مورد انتظار انجام می‌شود)
    actual_entry_price = expected_price * (1.0 + SLIPPAGE_RATE)
    slippage_cost_usd = (actual_entry_price - expected_price)

    sl_distance = atr * ATR_MULTIPLIER
    if sl_distance <= 0:
        sl_distance = actual_entry_price * 0.02

    amount = risk_usd / sl_distance
    gross_cost = amount * actual_entry_price

    # محاسبه کارمزد ورود (KuCoin Taker Fee)
    entry_fee = gross_cost * TAKER_FEE_RATE
    total_required_cash = gross_cost + entry_fee

    if total_required_cash > cash_balance:
        amount = (cash_balance * 0.98) / actual_entry_price
        gross_cost = amount * actual_entry_price
        entry_fee = gross_cost * TAKER_FEE_RATE
        total_required_cash = gross_cost + entry_fee

    initial_sl = actual_entry_price - sl_distance
    tp1 = actual_entry_price + sl_distance
    tp2 = actual_entry_price + (sl_distance * 2.0)
    now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    cursor.execute('''
        INSERT INTO positions (
            symbol, entry_price, expected_entry_price, amount, initial_amount, highest_price,
            stop_loss, tp1, tp2, tp1_hit, atr, risk_amount,
            score, rsi, vol_ratio, fng, entry_fee, entry_slippage,
            entry_time, candle_timestamp
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (
        symbol, actual_entry_price, expected_price, amount, amount, actual_entry_price,
        initial_sl, tp1, tp2, atr, risk_usd,
        score, rsi, vol_ratio, fng, entry_fee, slippage_cost_usd * amount,
        now_str, candle_id
    ))

    # کسر مبلغ خرید به همراه کارمزد از نقدینگی
    cursor.execute('UPDATE wallet SET cash_balance = cash_balance - ? WHERE id = 1', (total_required_cash,))

    # ثبت قفل کندل تریدشده در دیتابیس
    cursor.execute('''
        INSERT INTO traded_candles (symbol, candle_timestamp) VALUES (?, ?)
        ON CONFLICT(symbol) DO UPDATE SET candle_timestamp = excluded.candle_timestamp
    ''', (symbol, candle_id))

    conn.commit()
    conn.close()

    msg = (
        f"🚀 *ورود دقیق با مدل Slippage و Fee*\n"
        f"نماد: `{symbol}`\n"
        f"قیمت مورد انتظار: `${expected_price:,.2f}`\n"
        f"قیمت اجرای واقعی: `${actual_entry_price:,.2f}` (+0.05% Slippage)\n"
        f"حجم: `{amount:.4f}` | کارمزد ورود: `${entry_fee:.2f}`\n"
        f"حد ضرر داینامیک (ATR): `${initial_sl:,.2f}`\n"
        f"🎯 تارگت اول: `${tp1:,.2f}` (1R) | 🏆 تارگت دوم: `${tp2:,.2f}` (2R)\n"
        f"ریسک خالص معامله: `${risk_usd:.2f}` (1.5%)"
    )
    send_telegram(msg)
    log_event(f"🎯 پوزیشن باز شد: {symbol} در ${actual_entry_price:,.2f} (کارمزد: ${entry_fee:.2f})")

# ==========================================
# ۷. مدیریت پوزیشن‌ها و محاسبه Net PnL در خروج
# ==========================================
def manage_open_positions():
    global LAST_API_SUCCESS_TS, EXCHANGE_ERROR_COUNT, LAST_EXCHANGE_ERROR
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM positions')
    positions = cursor.fetchall()

    for pos in positions:
        symbol = pos['symbol']
        entry_price = pos['entry_price']
        amount = pos['amount']
        initial_amount = pos['initial_amount'] if pos['initial_amount'] else amount
        highest_price = pos['highest_price']
        stop_loss = pos['stop_loss']
        tp1 = pos['tp1']
        tp2 = pos['tp2']
        tp1_hit = bool(pos['tp1_hit'])
        atr = pos['atr']
        risk_amount = pos['risk_amount']
        entry_fee_total = pos['entry_fee'] if pos['entry_fee'] else 0.0

        try:
            ticker = exchange.fetch_ticker(symbol)
            live_market_price = float(ticker['last'])
            LAST_API_SUCCESS_TS = datetime.now()
        except Exception as e:
            EXCHANGE_ERROR_COUNT += 1
            LAST_EXCHANGE_ERROR = str(e)
            continue

        new_highest = max(highest_price, live_market_price)
        atr_trailing = new_highest - (atr * ATR_MULTIPLIER)
        new_sl = max(stop_loss, atr_trailing)

        # مرحله اول: تارگت اول (TP1 - خروج ۵۰٪ + ریسک‌فری)
        if not tp1_hit and live_market_price >= tp1:
            close_qty = amount * 0.5
            remaining_qty = amount - close_qty

            actual_exit_price = live_market_price * (1.0 - SLIPPAGE_RATE)
            exit_fee = (close_qty * actual_exit_price) * TAKER_FEE_RATE
            allocated_entry_fee = entry_fee_total * 0.5
            total_fees = allocated_entry_fee + exit_fee

            gross_pnl = (actual_exit_price - entry_price) * close_qty
            net_pnl = gross_pnl - total_fees
            net_pct = (net_pnl / ((entry_price * close_qty) + 1e-9)) * 100
            returned_funds = (close_qty * actual_exit_price) - exit_fee

            new_sl = max(new_sl, entry_price)  # انتقال استاپ به نقطه ورود
            now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

            cursor.execute('UPDATE wallet SET cash_balance = cash_balance + ? WHERE id = 1', (returned_funds,))
            cursor.execute('''
                INSERT INTO trades (
                    symbol, entry_price, exit_price, expected_exit_price, amount,
                    gross_pnl, net_pnl, pnl_percent, entry_fee, exit_fee, total_fee,
                    slippage_usd, exit_reason, entry_time, exit_time,
                    risk_amount, rr_ratio, score, rsi, atr, vol_ratio, fng
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                symbol, entry_price, actual_exit_price, live_market_price, close_qty,
                gross_pnl, net_pnl, net_pct, allocated_entry_fee, exit_fee, total_fees,
                (live_market_price - actual_exit_price) * close_qty,
                "TP1 Hit (50% Partial Close & Free-Risk)", pos['entry_time'], now_str,
                risk_amount, 1.0, pos['score'], pos['rsi'], pos['atr'], pos['vol_ratio'], pos['fng']
            ))

            cursor.execute('''
                UPDATE positions SET
                    amount = ?,
                    highest_price = ?,
                    stop_loss = ?,
                    tp1_hit = 1,
                    entry_fee = ?
                WHERE symbol = ?
            ''', (remaining_qty, new_highest, new_sl, entry_fee_total - allocated_entry_fee, symbol))
            conn.commit()

            msg = (
                f"🎯 *تارگت اول (TP1) تاچ شد!*\n"
                f"نماد: `{symbol}`\n"
                f"قیمت خروج: `${actual_exit_price:,.2f}`\n"
                f"سود خالص (Net PnL): `+${net_pnl:.2f}` ({net_pct:+.2f}%)\n"
                f"مجموع کارمزد کسر شده: `${total_fees:.2f}`\n"
                f"🛡 استاپ مابقی پوزیشن روی نقطه ورود قفل شد (کاملاً بدون ریسک)."
            )
            send_telegram(msg)
            log_event(f"🎯 TP1 تاچ شد: {symbol} | سود خالص: +${net_pnl:.2f}")
            amount = remaining_qty
            tp1_hit = True

        # مرحله دوم: تارگت دوم (TP2)
        if live_market_price >= tp2:
            actual_exit_price = live_market_price * (1.0 - SLIPPAGE_RATE)
            exit_fee = (amount * actual_exit_price) * TAKER_FEE_RATE
            allocated_entry_fee = pos['entry_fee'] if pos['entry_fee'] else 0.0
            total_fees = allocated_entry_fee + exit_fee

            gross_pnl = (actual_exit_price - entry_price) * amount
            net_pnl = gross_pnl - total_fees
            net_pct = (net_pnl / ((entry_price * amount) + 1e-9)) * 100
            returned_funds = (amount * actual_exit_price) - exit_fee
            now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

            cursor.execute('DELETE FROM positions WHERE symbol = ?', (symbol,))
            cursor.execute('UPDATE wallet SET cash_balance = cash_balance + ? WHERE id = 1', (returned_funds,))
            cursor.execute('''
                INSERT INTO trades (
                    symbol, entry_price, exit_price, expected_exit_price, amount,
                    gross_pnl, net_pnl, pnl_percent, entry_fee, exit_fee, total_fee,
                    slippage_usd, exit_reason, entry_time, exit_time,
                    risk_amount, rr_ratio, score, rsi, atr, vol_ratio, fng
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                symbol, entry_price, actual_exit_price, live_market_price, amount,
                gross_pnl, net_pnl, net_pct, allocated_entry_fee, exit_fee, total_fees,
                (live_market_price - actual_exit_price) * amount,
                "TP2 Hit (Full 2R Target)", pos['entry_time'], now_str,
                risk_amount, 2.0, pos['score'], pos['rsi'], pos['atr'], pos['vol_ratio'], pos['fng']
            ))
            conn.commit()

            msg = (
                f"🏆 *تارگت دوم (TP2) محقق شد!*\n"
                f"نماد: `{symbol}`\n"
                f"قیمت خروج: `${actual_exit_price:,.2f}`\n"
                f"سود خالص این بخش: `+${net_pnl:.2f}` ({net_pct:+.2f}%)\n"
                f"کل پوزیشن با حداکثر بازدهی بسته شد."
            )
            send_telegram(msg)
            log_event(f"🏆 TP2 کامل شد: {symbol} | سود خالص: +${net_pnl:.2f}")
            continue

        # مرحله سوم: حد ضرر یا تریلینگ استاپ داینامیک ATR
        if live_market_price <= new_sl:
            actual_exit_price = live_market_price * (1.0 - SLIPPAGE_RATE)
            exit_fee = (amount * actual_exit_price) * TAKER_FEE_RATE
            allocated_entry_fee = pos['entry_fee'] if pos['entry_fee'] else 0.0
            total_fees = allocated_entry_fee + exit_fee

            gross_pnl = (actual_exit_price - entry_price) * amount
            net_pnl = gross_pnl - total_fees
            net_pct = (net_pnl / ((entry_price * amount) + 1e-9)) * 100
            returned_funds = (amount * actual_exit_price) - exit_fee
            now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

            if tp1_hit:
                exit_reason = "Break-Even / Trailing ATR Exit"
            elif actual_exit_price >= entry_price:
                exit_reason = "Trailing ATR Stop Hit (Profit)"
            else:
                exit_reason = "Initial ATR Stop Hit (Loss)"

            cursor.execute('DELETE FROM positions WHERE symbol = ?', (symbol,))
            cursor.execute('UPDATE wallet SET cash_balance = cash_balance + ? WHERE id = 1', (returned_funds,))
            cursor.execute('''
                INSERT INTO trades (
                    symbol, entry_price, exit_price, expected_exit_price, amount,
                    gross_pnl, net_pnl, pnl_percent, entry_fee, exit_fee, total_fee,
                    slippage_usd, exit_reason, entry_time, exit_time,
                    risk_amount, rr_ratio, score, rsi, atr, vol_ratio, fng
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                symbol, entry_price, actual_exit_price, live_market_price, amount,
                gross_pnl, net_pnl, net_pct, allocated_entry_fee, exit_fee, total_fees,
                (live_market_price - actual_exit_price) * amount,
                exit_reason, pos['entry_time'], now_str,
                risk_amount, round(net_pnl / (risk_amount + 1e-9), 2),
                pos['score'], pos['rsi'], pos['atr'], pos['vol_ratio'], pos['fng']
            ))
            conn.commit()

            msg = (
                f"🛑 *خروج از معامله و تسویه حساب*\n"
                f"نماد: `{symbol}` | علت: `{exit_reason}`\n"
                f"قیمت خروج: `${actual_exit_price:,.2f}`\n"
                f"سود/زیان خالص (پس از کارمزد): `${net_pnl:+.2f}` ({net_pct:+.2f}%)\n"
                f"کارمزد کل معامله: `${total_fees:.2f}`"
            )
            send_telegram(msg)
            log_event(f"🛑 خروج: {symbol} | Net PnL: ${net_pnl:.2f} | کارمزد: ${total_fees:.2f}")
            continue

        cursor.execute('UPDATE positions SET highest_price = ?, stop_loss = ? WHERE symbol = ?', (new_highest, new_sl, symbol))

    conn.commit()
    conn.close()

# ==========================================
# ۸. چرخه اصلی اجرای الگوریتم (Core Loop)
# ==========================================
def trading_core_loop():
    global LAST_CORE_LOOP_TS, LAST_SCAN_TS
    log_event("🚀 هسته الگوریتمی نسخه ۲.۶ (سازمانی و منطبق بر پراپ‌فرم) مستقر شد.")
    while True:
        LAST_CORE_LOOP_TS = datetime.now()
        try:
            # ۱. بروزرسانی محاسبات مالی با قیمت زنده و کنترل فیوز افت
            fin = update_financials_and_guard()
            equity = fin['equity']
            total_open_risk = fin['total_open_risk']

            # ۲. مدیریت پوزیشن‌های باز
            manage_open_positions()

            # ۳. دریافت وضعیت شاخص روانشناسی بازار
            fng_val = fetch_fear_and_greed()

            # ۴. پایش ۱۰ ارز روی کندل کاملاً بسته‌شده (iloc[-2])
            for sym in SYMBOLS:
                time.sleep(0.35)
                res = evaluate_symbol(sym, fng_val)
                if not res:
                    continue

                score = res['score']
                live_p = res['price']
                failed = res['failed_filters']
                pct = int((score / 5) * 100)

                # لاگ شفاف NO-TRADE
                if score < 5:
                    log_event(f"رصد {sym}: ${live_p:,.2f} | امتیاز: {score}/5 ({pct}%) | ترمز: {failed}")

                # ارسال هشدار فرصت بالقوه (Near-Miss 4/5)
                hour_key = f"{sym}_{datetime.now().strftime('%Y%m%d_%H')}"
                if score == 4 and hour_key not in near_miss_memory:
                    near_miss_memory[hour_key] = True
                    alert_txt = (
                        f"⚡️ *رصد فرصت بالقوه (Near-Miss)*\n"
                        f"نماد: `{sym}` | کندل بسته‌شده ۱ ساعته\n"
                        f"قیمت: `${live_p:,.2f}`\n"
                        f"امتیاز آمادگی: *۴ از ۵ (۸۰٪)*\n"
                        f"تنها فیلتر مانع: `{failed}`\n"
                        f"⏳ سیستم در انتظار کندل بعدی است."
                    )
                    send_telegram(alert_txt)

                # ورود به معامله در صورت تکمیل ۵ فیلتر
                if res['full_signal'] and TRADING_ACTIVE:
                    conn = get_db()
                    cur = conn.cursor()
                    cur.execute('SELECT COUNT(*) FROM positions WHERE symbol = ?', (sym,))
                    exists = cur.fetchone()[0]
                    conn.close()

                    if exists == 0:
                        execute_buy(
                            symbol=sym,
                            expected_price=res['closed_price'],
                            atr=res['atr'],
                            candle_id=res['candle_id'],
                            score=res['score'],
                            rsi=res['rsi'],
                            vol_ratio=res['vol_ratio'],
                            fng=fng_val,
                            equity=equity,
                            total_open_risk=total_open_risk
                        )

            LAST_SCAN_TS = datetime.now()

        except Exception as e:
            log_event(f"خطای مدیریت نشده در چرخه ترید: {e}")

        time.sleep(40)

# ==========================================
# ۹. ربات تلگرام با تله‌متری سلامت زنده
# ==========================================
def send_telegram(text):
    try:
        bot.send_message(TELEGRAM_CHAT_ID, text, parse_mode="Markdown")
    except Exception as e:
        print(f"Telegram Warning: {e}", flush=True)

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
        "🤖 *سامانه معاملاتی خودکار CryptoCash v2.6*\n\n"
        "سیستم با کارمزد واقعی، شبیه‌سازی Slippage، فیوز ضد قفل افت روزانه، کنترل ریسک پورتفولیو و استراتژی TP1/TP2 فعال است.\n"
        "جهت نظارت از منوی زیر استفاده کنید:"
    )
    bot.send_message(message.chat.id, welcome_text, parse_mode="Markdown", reply_markup=get_main_keyboard())

@bot.message_handler(func=lambda msg: msg.text == "📊 وضعیت بازار")
def handle_market_status(message):
    fng = fetch_fear_and_greed()
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT cash_balance, balance, trading_enabled, daily_start_equity FROM wallet WHERE id = 1')
    w = cur.fetchone()
    cash = w['cash_balance'] if w else 1000.0
    equity = w['balance'] if w else 1000.0
    enabled = bool(w['trading_enabled']) if w else True
    start_eq = w['daily_start_equity'] if w else 1000.0
    conn.close()

    dd_current = max(0.0, ((start_eq - equity) / start_eq) * 100)

    txt = (
        f"📊 *تله‌متری دارایی و رادار ۱۰ نماد*\n"
        f"────────────────────\n"
        f"💎 ارزش کل حساب (Equity): `${equity:,.2f}`\n"
        f"💰 موجودی نقد آزاد: `${cash:,.2f}`\n"
        f"🛡 وضعیت افت روزانه: `{dd_current:.2f}%` از سقف ۴.۰٪\n"
        f"⚙️ مدار اتوماسیون: `{'فعال 🟢' if enabled else 'قطع محافظتی 🔴'}`\n"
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
        bot.send_message(message.chat.id, "🎯 در حال حاضر هیچ پوزیشن بازی وجود ندارد.\nسیستم در حال پایش کندل‌های بسته‌شده است.")
        return

    txt = "🎯 *پوزیشن‌های فعال در حال مدیریت:*\n\n"
    for r in rows:
        tp1_state = "محقق شد (Free-Risk)" if r['tp1_hit'] else f"${r['tp1']:,.2f}"
        txt += (
            f"🔹 *{r['symbol']}*\n"
            f"قیمت ورود موثر: `${r['entry_price']:,.2f}`\n"
            f"حجم باقیمانده: `{r['amount']:.4f}`\n"
            f"حد ضرر داینامیک: `${r['stop_loss']:,.2f}`\n"
            f"تارگت اول (1R): `{tp1_state}`\n"
            f"تارگت دوم (2R): `${r['tp2']:,.2f}`\n"
            f"ریسک اولیه: `${r['risk_amount']:.2f}`\n"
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
            df = pd.DataFrame(ohlcv, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
            df['sma9'] = df['close'].rolling(9).mean()
            df['sma21'] = df['close'].rolling(21).mean()

            plt.figure(figsize=(8, 4), facecolor='#0B132B')
            ax = plt.axes()
            ax.set_facecolor('#0B132B')
            plt.plot(df['close'], label='Close Price', color='#48CAE4', linewidth=1.5)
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
    bio.name = "trades_institutional_ledger.csv"
    bot.send_document(message.chat.id, bio, caption="📑 ژورنال حسابرسی ۳۶۰ درجه معاملات (با Fee و Slippage)")

@bot.message_handler(func=lambda msg: msg.text == "⚡ قطع / وصل معاملات")
def handle_toggle_trading(message):
    global TRADING_ACTIVE
    TRADING_ACTIVE = not TRADING_ACTIVE
    status_db = 1 if TRADING_ACTIVE else 0
    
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
    sec_since_loop = int((datetime.now() - LAST_CORE_LOOP_TS).total_seconds())
    sec_since_api = int((datetime.now() - LAST_API_SUCCESS_TS).total_seconds())
    sec_since_scan = int((datetime.now() - LAST_SCAN_TS).total_seconds())

    db_size = "0 KB"
    if os.path.exists(DB_FILE):
        db_size = f"{os.path.getsize(DB_FILE) / 1024:.1f} KB"

    txt = (
        f"💓 *تله‌متری تشخیصی زیرساخت سازمانی*\n"
        f"────────────────────\n"
        f"⏱ آپ‌تایم کانتینر: `{uptime}`\n"
        f"🔄 آخرین اجرای Core Loop: `{sec_since_loop} ثانیه پیش`\n"
        f"📡 آخرین استعلام KuCoin API: `{sec_since_api} ثانیه پیش`\n"
        f"🛰 آخرین اسکن ۱۰ نماد: `{sec_since_scan} ثانیه پیش`\n"
        f"⚠️ خطاهای اخیر صرافی: `{EXCHANGE_ERROR_COUNT}` بار\n"
        f"🗄 دیتابیس SQLite: `متصل و پایدار ({db_size})`\n"
        f"🛡 وضعیت مدار محافظتی: `{'فعال (سبز)' if TRADING_ACTIVE else 'قطع اضطراری'}`\n"
        f"⚙️ آخرین خطای ثبت‌شده: `{LAST_EXCHANGE_ERROR[:40]}`"
    )
    bot.send_message(message.chat.id, txt, parse_mode="Markdown")

# ==========================================
# ۱۰. راه‌اندازی تردهای اجرایی
# ==========================================
if __name__ == '__main__':
    init_db()

    trade_thread = threading.Thread(target=trading_core_loop, daemon=True)
    trade_thread.start()

    def start_telegram_service():
        log_event("✅ سرویس تلگرام راه‌اندازی شد.")
        while True:
            try:
                bot.delete_webhook(drop_pending_updates=True)
                bot.infinity_polling(skip_pending=True, timeout=20, long_polling_timeout=20)
            except Exception as e:
                log_event(f"⚠️ تداخل تلگرام (تلاش مجدد در ۵ ثانیه): {e}")
                time.sleep(5)

    tg_thread = threading.Thread(target=start_telegram_service, daemon=True)
    tg_thread.start()

    log_event("🟢 هسته مرکزی CryptoCash v2.6 فعال و پایدار باقی ماند.")
    
    while True:
        time.sleep(1)