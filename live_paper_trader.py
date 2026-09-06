import time
import os
import requests
import pandas as pd
import numpy as np
import ccxt
from datetime import datetime
import database

# مقداردهی اولیه پایگاه داده محلی
database.init_db()

# پیکربندی مارکت
EXCHANGE = ccxt.kucoin({'enableRateLimit': True})
SYMBOLS = ['BTC/USDT', 'ETH/USDT', 'SOL/USDT']
TIMEFRAME_MAIN = '1h'
TIMEFRAME_TREND = '4h'
RISK_PER_TRADE_PERCENT = 0.015  # ریسک ۱.۵ درصد در هر معامله
ATR_MULTIPLIER_SL = 2.0         # فاصله حد ضرر اولیه (2x ATR)
ATR_MULTIPLIER_TRAIL = 1.5      # فاصله ترلینگ استاپ سود

# --- توابع کمکی دیتابیس ---

def get_wallet():
    with database.get_connection() as conn:
        row = conn.cursor().execute('SELECT cash_balance, trading_enabled FROM wallet WHERE id = 1').fetchone()
        return float(row['cash_balance']), bool(row['trading_enabled'])

def update_cash(new_balance):
    with database.get_connection() as conn:
        conn.cursor().execute('UPDATE wallet SET cash_balance = ? WHERE id = 1', (new_balance,))
        conn.commit()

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

# --- توابع تحلیل تکنیکال و سنتیمنت ---

def get_fear_and_greed():
    try:
        res = requests.get('https://api.alternative.me/fng/?limit=1', timeout=5).json()
        val = int(res['data'][0]['value'])
        return val
    except Exception:
        return 50  # حالت خنثی در صورت قطعی اینترنت

def calculate_indicators(df):
    # RSI (14)
    delta = df['close'].diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
    rs = gain / (loss + 1e-9)
    df['rsi'] = 100 - (100 / (1 + rs))

    # مووینگ‌ها
    df['sma9'] = df['close'].rolling(window=9).mean()
    df['sma21'] = df['close'].rolling(window=21).mean()
    df['vol_ma20'] = df['volume'].rolling(window=20).mean()

    # True Range & ATR (14)
    high_low = df['high'] - df['low']
    high_close = np.abs(df['high'] - df['close'].shift())
    low_close = np.abs(df['low'] - df['close'].shift())
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df['atr'] = tr.rolling(window=14).mean()
    return df

def fetch_data(symbol, timeframe, limit=100):
    ohlcv = EXCHANGE.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
    df = pd.DataFrame(ohlcv, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
    return df

# --- هسته اصلی استراتژی ۵ فیلتره ---

def check_market_cycle():
    cash, enabled = get_wallet()
    if not enabled:
        database.log_event("سوئیچ ربات در حالت متوقف (Pause) قرار دارد.", level="WARN")
        return

    fng = get_fear_and_greed()
    open_positions = get_open_positions()

    for symbol in SYMBOLS:
        try:
            # ۱. دریافت داده تایم‌فریم اصلی (۱ ساعت) و روند کلان (۴ ساعت)
            df_1h = fetch_data(symbol, TIMEFRAME_MAIN, limit=50)
            df_1h = calculate_indicators(df_1h)
            
            df_4h = fetch_data(symbol, TIMEFRAME_TREND, limit=210)
            df_4h['ema200'] = df_4h['close'].ewm(span=200, adjust=False).mean()

            last_1h = df_1h.iloc[-1]
            prev_1h = df_1h.iloc[-2]
            last_4h = df_4h.iloc[-1]

            current_price = float(last_1h['close'])
            current_atr = float(last_1h['atr'])
            current_rsi = float(last_1h['rsi'])

            # ۲. بررسی مدیریت پوزیشن‌های باز (خروج با حد ضرر یا ترلینگ استاپ)
            if symbol in open_positions:
                pos = open_positions[symbol]
                entry_price = float(pos['entry_price'])
                amount = float(pos['amount'])
                stop_price = float(pos['stop_price'])

                # آپدیت ترلینگ استاپ پویا
                new_trailing_sl = current_price - (current_atr * ATR_MULTIPLIER_TRAIL)
                if new_trailing_sl > stop_price:
                    save_position(symbol, entry_price, amount, new_trailing_sl)
                    stop_price = new_trailing_sl

                # بررسی تریگر حد ضرر / سود
                if current_price <= stop_price:
                    pnl_usd = (current_price - entry_price) * amount
                    new_cash = cash + (amount * current_price)
                    update_cash(new_cash)
                    close_position_db(symbol)

                    reason = "Trailing Stop" if pnl_usd > 0 else "Hard ATR SL"
                    record_trade_db(symbol, "SELL", current_price, pnl_usd, reason)
                    log_msg = f"🔴 خروج از {symbol} در ${current_price:,.2f} | سود/زیان: ${pnl_usd:+.2f} ({reason})"
                    database.log_event(log_msg, level="TRADE")
                continue

            # ۳. بررسی شرایط ورود ۵ گانه (تنها در صورتی که پوزیشن بازی روی این ارز نباشد)
            trend_ok = last_4h['close'] > last_4h['ema200']
            rsi_ok = 40.0 <= current_rsi <= 68.0
            cross_ok = (prev_1h['sma9'] <= prev_1h['sma21']) and (last_1h['sma9'] > last_1h['sma21'])
            vol_ok = last_1h['volume'] > (last_1h['vol_ma20'] * 1.1)
            sentiment_ok = fng >= 25  # عدم ورود در ترس شدید بازاری

            # ۴. ورود به معامله در صورت تایید هر ۵ فیلتر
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

                        entry_msg = f"🚀 ورود به {symbol}: قیمت ${current_price:,.2f} | استاپ: ${stop_loss_price:,.2f} | حجم: {position_size:.4f}"
                        database.log_event(entry_msg, level="TRADE")
            else:
                # ثبت لاگ بررسی وضعیت بدون شلوغ‌کاری دیتابیس
                status_note = f"رصد {symbol}: قیمت ${current_price:,.2f} | RSI: {current_rsi:.1f} | ترند ۴H: {'صعودی' if trend_ok else 'نزولی'}"
                database.log_event(status_note, level="INFO")

        except Exception as err:
            database.log_event(f"خطای پردازش {symbol}: {str(err)}", level="ERROR")

def main():
    database.log_event("موتور معاملاتی CryptoCash با دیتابیس محلی با موفقیت راه‌اندازی شد.", level="SYSTEM")
    while True:
        try:
            check_market_cycle()
        except Exception as e:
            database.log_event(f"خطای سراسری لوپ: {str(e)}", level="CRITICAL")
        time.sleep(60)  # اسکن هر ۶۰ ثانیه یک‌بار

if __name__ == '__main__':
    main()