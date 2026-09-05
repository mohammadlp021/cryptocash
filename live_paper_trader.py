import ccxt
import pandas as pd
import numpy as np
import time
import json
import os
import requests
import threading
import csv
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from datetime import datetime, timedelta
from dotenv import load_dotenv

load_dotenv()
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
CHECK_INTERVAL_SECONDS = int(os.getenv("CHECK_INTERVAL", 60))
MAX_POSITIONS = int(os.getenv("MAX_POSITIONS", 3))

TRADING_MODE = os.getenv("TRADING_MODE", "PAPER").upper()
API_KEY = os.getenv("EXCHANGE_API_KEY", "")
API_SECRET = os.getenv("EXCHANGE_API_SECRET", "")
API_PASSPHRASE = os.getenv("EXCHANGE_API_PASSPHRASE", "")

SYMBOLS = ['BTC/USDT', 'ETH/USDT', 'SOL/USDT']
BASE_TIMEFRAME = '1h'
MACRO_TIMEFRAME = '4h'

# پارامترهای مدیریت سرمایه، پله‌های سود و فیلترهای ریسک
MAX_RISK_PER_TRADE_PCT = 0.015
MAX_DAILY_DRAWDOWN_PCT = 0.04   # سقف زیان ۲۴ ساعته (۴٪ کل پورتفوی)
ATR_STOP_MULTIPLIER = 2.0
ATR_TP1_MULTIPLIER = 1.5        # سیو سود پله اول (۵۰٪ حجم)
ATR_TRAIL_TRIGGER = 2.0
ATR_TRAIL_OFFSET = 1.5
MAX_CAPITAL_PER_TRADE_PCT = 0.35
MAX_ALLOWED_SPREAD_PCT = 0.15   # سقف اسپرد مجاز
BTC_DUMP_THRESHOLD_PCT = -1.8   # سقف ریزش ۱ ساعته بیت‌کوین برای وتوی آلت‌کوین‌ها
FEE_RATE = 0.001

WALLET_FILE = 'paper_wallet.json'
JOURNAL_FILE = 'trades_journal.csv'
wallet_lock = threading.Lock()

exchange_config = {'enableRateLimit': True, 'timeout': 15000}
if TRADING_MODE == 'LIVE' and API_KEY and API_SECRET:
    exchange_config.update({
        'apiKey': API_KEY,
        'secret': API_SECRET,
        'password': API_PASSPHRASE
    })
exchange = ccxt.kucoin(exchange_config)

latest_market = {}
fear_and_greed = {"value": 50, "classification": "Neutral"}
last_heartbeat_hour = -1
circuit_breaker_alerted = False

def get_keyboard(trading_enabled=True):
    toggle_text = "⏸ توقف ترید" if trading_enabled else "▶️ فعال‌سازی ترید"
    return {
        "keyboard": [
            [{"text": "📊 وضعیت بازار"}, {"text": "📈 چارت تحلیلی"}],
            [{"text": "💰 موجودی پورتفوی"}, {"text": "📉 شاخص‌های کوانت"}],
            [{"text": "📊 چارت رشد سرمایه"}, {"text": "📁 دانلود ژورنال اکسل"}],
            [{"text": toggle_text}, {"text": "🚨 خروج اضطراری و نقد کردن"}]
        ],
        "resize_keyboard": True
    }

def send_telegram(text, reply_markup=None):
    try:
        url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
        payload = {'chat_id': CHAT_ID, 'text': text, 'parse_mode': 'Markdown'}
        if reply_markup:
            payload['reply_markup'] = json.dumps(reply_markup)
        requests.post(url, data=payload, timeout=10)
    except Exception as e:
        print(f"[Telegram Text Error] {e}")

def send_telegram_photo(photo_path, caption=""):
    try:
        url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
        with open(photo_path, 'rb') as photo:
            payload = {'chat_id': CHAT_ID, 'caption': caption, 'parse_mode': 'Markdown'}
            files = {'photo': photo}
            requests.post(url, data=payload, files=files, timeout=20)
    except Exception as e:
        print(f"[Telegram Photo Error] {e}")

def send_telegram_document(file_path, caption=""):
    try:
        url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument"
        with open(file_path, 'rb') as doc:
            payload = {'chat_id': CHAT_ID, 'caption': caption}
            files = {'document': doc}
            requests.post(url, data=payload, files=files, timeout=20)
    except Exception as e:
        print(f"[Telegram Doc Error] {e}")

def init_journal_csv():
    if not os.path.exists(JOURNAL_FILE):
        with open(JOURNAL_FILE, 'w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(['Timestamp', 'Symbol', 'Action', 'Price', 'Amount', 'PnL_USD', 'PnL_Percent', 'Reason', 'ATR', 'Balance_After'])

def log_trade_to_csv(timestamp, symbol, action, price, amount, pnl_usd=0.0, pnl_pct=0.0, reason="", atr=0.0, balance_after=0.0):
    init_journal_csv()
    with open(JOURNAL_FILE, 'a', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow([timestamp, symbol, action, round(price, 4), round(amount, 6), round(pnl_usd, 2), round(pnl_pct, 2), reason, round(atr, 4), round(balance_after, 2)])

def update_fear_and_greed():
    global fear_and_greed
    try:
        res = requests.get("https://api.alternative.me/fng/?limit=1", timeout=8).json()
        data = res['data'][0]
        fear_and_greed = {
            "value": int(data['value']),
            "classification": data['value_classification']
        }
    except Exception:
        pass

def load_wallet():
    with wallet_lock:
        if os.path.exists(WALLET_FILE):
            try:
                with open(WALLET_FILE, 'r') as f:
                    data = json.load(f)
                if 'positions' in data:
                    if 'trading_enabled' not in data:
                        data['trading_enabled'] = True
                    return data
            except:
                pass

        new_wallet = {'cash_balance': 1000.0, 'positions': {}, 'trades_history': [], 'trading_enabled': True}
        save_wallet_internal(new_wallet)
        return new_wallet

def save_wallet_internal(data):
    with open(WALLET_FILE, 'w') as f:
        json.dump(data, f, indent=4)

def save_wallet(data):
    with wallet_lock:
        save_wallet_internal(data)

def get_current_cash(wallet):
    if TRADING_MODE == 'LIVE':
        try:
            balance = exchange.fetch_balance()
            return float(balance.get('USDT', {}).get('free', 0.0))
        except Exception:
            return wallet['cash_balance']
    return wallet['cash_balance']

def is_btc_dumping():
    """وتوی خرید آلت‌کوین‌ها در صورت ریزش شارپ ۱ ساعته بیت‌کوین"""
    try:
        candles = exchange.fetch_ohlcv('BTC/USDT', timeframe='1h', limit=3)
        open_p = candles[-1][1]
        close_p = candles[-1][4]
        drop_pct = ((close_p - open_p) / open_p) * 100
        return drop_pct <= BTC_DUMP_THRESHOLD_PCT
    except Exception:
        return False

def check_24h_drawdown(wallet, total_equity):
    now = datetime.now()
    limit_time = now - timedelta(hours=24)
    pnl_24h = 0.0

    for trade in wallet.get('trades_history', []):
        if trade.get('type') in ['SELL', 'PARTIAL_SELL', 'PANIC_SELL']:
            try:
                t_time = datetime.strptime(trade['time'], "%Y-%m-%d %H:%M:%S")
                if t_time >= limit_time:
                    pnl_24h += trade.get('pnl_usd', 0.0)
            except Exception:
                continue

    max_loss_allowed = total_equity * MAX_DAILY_DRAWDOWN_PCT
    is_tripped = pnl_24h < -max_loss_allowed
    return is_tripped, pnl_24h, max_loss_allowed

def execute_order(action, symbol, amount, price):
    if TRADING_MODE == 'LIVE':
        try:
            precision_amount = exchange.amount_to_precision(symbol, amount)
            if action == 'BUY':
                order = exchange.create_market_buy_order(symbol, precision_amount)
            else:
                order = exchange.create_market_sell_order(symbol, precision_amount)
            return True, order
        except Exception as err:
            print(f"[LIVE ORDER ERROR] {action} {symbol}: {err}")
            return False, str(err)
    return True, {'status': 'simulated', 'price': price, 'amount': amount}

def fetch_indicator_data(symbol, timeframe, limit=200):
    candles = exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
    df = pd.DataFrame(candles, columns=['Timestamp', 'Open', 'High', 'Low', 'Close', 'Volume'])
    df['Timestamp'] = pd.to_datetime(df['Timestamp'], unit='ms')

    df['SMA_9'] = df['Close'].rolling(window=9).mean()
    df['SMA_21'] = df['Close'].rolling(window=21).mean()
    df['EMA_200'] = df['Close'].ewm(span=200, adjust=False).mean()
    df['VOL_SMA_20'] = df['Volume'].rolling(window=20).mean()

    delta = df['Close'].diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
    rs = gain / loss
    df['RSI'] = 100 - (100 / (1 + rs))

    high_low = df['High'] - df['Low']
    high_close = np.abs(df['High'] - df['Close'].shift())
    low_close = np.abs(df['Low'] - df['Close'].shift())
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df['ATR'] = tr.rolling(window=14).mean()
    return df

def generate_chart(symbol):
    df = fetch_indicator_data(symbol, BASE_TIMEFRAME, limit=60).reset_index(drop=True)
    chart_path = f"{symbol.replace('/', '_')}_chart.png"

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 6), gridspec_kw={'height_ratios': [3, 1]})
    plt.style.use('dark_background')

    ax1.plot(df.index, df['Close'], label='Price', color='#ffffff', linewidth=1.5)
    ax1.plot(df.index, df['SMA_9'], label='SMA 9', color='#00e676', linestyle='--')
    ax1.plot(df.index, df['SMA_21'], label='SMA 21', color='#ff5252', linestyle='--')
    ax1.plot(df.index, df['EMA_200'], label='EMA 200', color='#ffd700', linewidth=1.2)
    ax1.set_title(f"{symbol} - 1H Quant Chart (ATR: {round(df['ATR'].iloc[-1], 2)})", fontsize=12, fontweight='bold', color='#ffffff')
    ax1.legend(loc='upper left')
    ax1.grid(True, linestyle=':', alpha=0.3)

    ax2.plot(df.index, df['RSI'], color='#ba68c8', linewidth=1.5, label='RSI (14)')
    ax2.axhline(70, color='#ff5252', linestyle=':', alpha=0.7)
    ax2.axhline(30, color='#00e676', linestyle=':', alpha=0.7)
    ax2.fill_between(df.index, 30, 70, color='#ba68c8', alpha=0.1)
    ax2.set_ylim(10, 90)
    ax2.legend(loc='upper left')
    ax2.grid(True, linestyle=':', alpha=0.3)

    plt.tight_layout()
    plt.savefig(chart_path, dpi=120)
    plt.close()
    return chart_path

def generate_equity_chart():
    init_journal_csv()
    chart_path = "equity_growth_curve.png"
    try:
        df_journal = pd.read_csv(JOURNAL_FILE)
        closed_trades = df_journal[df_journal['Action'].isin(['SELL', 'PARTIAL_SELL', 'PANIC_SELL'])].copy()
        if len(closed_trades) < 2:
            return None

        closed_trades['Cumulative_PnL'] = closed_trades['PnL_USD'].cumsum()
        closed_trades['Equity'] = 1000.0 + closed_trades['Cumulative_PnL']

        plt.figure(figsize=(9, 4.5))
        plt.style.use('dark_background')
        plt.plot(range(1, len(closed_trades) + 1), closed_trades['Equity'], color='#00e676', marker='o', linewidth=2, label='Equity ($)')
        plt.axhline(1000.0, color='#ff5252', linestyle='--', alpha=0.6, label='Initial Balance')
        plt.title("Portfolio Equity Growth Curve", fontsize=12, fontweight='bold', color='#ffffff')
        plt.grid(True, linestyle=':', alpha=0.3)
        plt.legend()
        plt.tight_layout()
        plt.savefig(chart_path, dpi=120)
        plt.close()
        return chart_path
    except Exception:
        return None

def calculate_performance_metrics():
    wallet = load_wallet()
    history = [t for t in wallet['trades_history'] if t['type'] in ['SELL', 'PARTIAL_SELL', 'PANIC_SELL']]

    if not history:
        return "هنوز هیچ معامله بسته‌شده‌ای برای محاسبه شاخص‌ها وجود ندارد."

    profits = [t['pnl_usd'] for t in history if t['pnl_usd'] > 0]
    losses = [abs(t['pnl_usd']) for t in history if t['pnl_usd'] < 0]

    total_trades = len(history)
    win_trades = len(profits)
    loss_trades = len(losses)
    win_rate = (win_trades / total_trades) * 100 if total_trades > 0 else 0

    gross_profit = sum(profits)
    gross_loss = sum(losses)
    profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else (99.0 if gross_profit > 0 else 0.0)
    avg_win = (gross_profit / win_trades) if win_trades > 0 else 0
    avg_loss = (gross_loss / loss_trades) if loss_trades > 0 else 0
    payoff_ratio = (avg_win / avg_loss) if avg_loss > 0 else 0
    net_pnl = gross_profit - gross_loss

    report = (
        f"📊 *شاخص‌های عملکرد کمی سبد*\n"
        f"⚙️ حالت: `{TRADING_MODE}` | ترس و طمع: `{fear_and_greed['value']} ({fear_and_greed['classification']})`\n\n"
        f"🎯 کل تراکنش‌های ثبت‌شده: `{total_trades}`\n"
        f"🏆 نرخ پیروزی: `{win_rate:.1f}%` ({win_trades} سودآور / {loss_trades} زیان‌ده)\n"
        f"⚖️ ضریب سودآوری (Profit Factor): `{profit_factor:.2f}`\n"
        f"💰 برآیند سود خالص: `${net_pnl:+,.2f}`\n"
        f"🎲 نسبت ریسک به ریوارد واقعی: `{payoff_ratio:.2f}`"
    )
    return report

def emergency_close_all():
    wallet = load_wallet()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    if len(wallet['positions']) == 0:
        return "هیچ پوزیشن بازی وجود ندارد."

    summary = f"🚨 *گزارش خروج اضطراری ({TRADING_MODE}):*\n\n"
    for symbol, pos in list(wallet['positions'].items()):
        curr_price = exchange.fetch_ticker(symbol)['last']
        execute_order('SELL', symbol, pos['amount'], curr_price)

        proceeds = (pos['amount'] * curr_price) * (1 - FEE_RATE)
        pnl = proceeds - (pos['amount'] * pos['entry_price'])
        pnl_pct = ((curr_price - pos['entry_price']) / pos['entry_price']) * 100
        wallet['cash_balance'] += proceeds

        wallet['trades_history'].append({
            'symbol': symbol,
            'type': 'PANIC_SELL',
            'time': now_str,
            'price': curr_price,
            'pnl_usd': pnl,
            'reason': 'Emergency Panic Button'
        })
        log_trade_to_csv(now_str, symbol, 'PANIC_SELL', curr_price, pos['amount'], pnl, pnl_pct, 'Emergency Panic', pos.get('entry_atr', 0), wallet['cash_balance'])
        summary += f"• `{symbol}` در `${curr_price:,.2f}` نقد شد (سود/زیان: `${pnl:+,.2f}`)\n"

    wallet['positions'].clear()
    save_wallet(wallet)
    summary += f"\n💵 کل نقدینگی: `${wallet['cash_balance']:,.2f}`"
    return summary

def trading_loop():
    global latest_market, last_heartbeat_hour, circuit_breaker_alerted
    wallet = load_wallet()
    init_journal_csv()
    mode_text = "🟢 لایو واقعی" if TRADING_MODE == 'LIVE' else "🧪 شبیه‌ساز مجازی"
    send_telegram(f"🏛 *هسته معامله‌گری فول‌آپشن با محافظ دامپ BTC فعال شد.*\nحالت: *{mode_text}*", get_keyboard(wallet.get('trading_enabled', True)))

    while True:
        try:
            now = datetime.now()
            now_str = now.strftime("%Y-%m-%d %H:%M:%S")
            wallet = load_wallet()
            update_fear_and_greed()

            if now.hour % 4 == 0 and now.hour != last_heartbeat_hour:
                last_heartbeat_hour = now.hour
                send_telegram(f"💓 *ضربان قلب*\nساعت: `{now_str}` | ترس و طمع: `{fear_and_greed['value']} ({fear_and_greed['classification']})`\nوضعیت: آنلاین 🟢")

            current_cash = get_current_cash(wallet)
            positions_value = sum(pos['amount'] * exchange.fetch_ticker(s)['last'] for s, pos in wallet['positions'].items())
            total_equity = current_cash + positions_value

            # بررسی فیوز قطع‌کننده زیان روزانه (Circuit Breaker)
            cb_tripped, pnl_24h, max_loss = check_24h_drawdown(wallet, total_equity)
            if cb_tripped and not circuit_breaker_alerted:
                circuit_breaker_alerted = True
                cb_msg = (
                    f"🛑 *هشدار فعال‌سازی فیوز افت سرمایه (Circuit Breaker)!*\n\n"
                    f"زیان ۲۴ ساعت اخیر: `${pnl_24h:,.2f}` (سقف مجاز: `${max_loss:,.2f}`)\n"
                    f"⛔️ سیستم جهت حفظ اصل سرمایه، ورود به تمام معاملات جدید را موقتاً مسدود کرد."
                )
                send_telegram(cb_msg)
            elif not cb_tripped:
                circuit_breaker_alerted = False

            for symbol in SYMBOLS:
                df_1h = fetch_indicator_data(symbol, BASE_TIMEFRAME)
                curr_1h = df_1h.iloc[-1]
                prev_1h = df_1h.iloc[-2]
                current_price = exchange.fetch_ticker(symbol)['last']
                current_atr = curr_1h['ATR']

                df_4h = fetch_indicator_data(symbol, MACRO_TIMEFRAME)
                curr_4h = df_4h.iloc[-1]
                trend_4h_bullish = curr_4h['Close'] > curr_4h['EMA_200']

                latest_market[symbol] = {
                    'price': current_price,
                    'rsi': curr_1h['RSI'],
                    'atr': current_atr,
                    'trend_4h': "صعودی 🟢" if trend_4h_bullish else "نزولی 🔴",
                    'volume_spike': curr_1h['Volume'] > curr_1h['VOL_SMA_20'] * 1.1,
                    'updated': now_str
                }

                # ۱. مدیریت خروج پوزیشن باز موجود
                if symbol in wallet['positions']:
                    pos = wallet['positions'][symbol]
                    entry_p = pos['entry_price']
                    entry_atr = pos.get('entry_atr', current_atr)

                    if current_price > pos['highest_price']:
                        pos['highest_price'] = current_price
                        save_wallet(wallet)

                    pnl_pct = ((current_price - entry_p) / entry_p) * 100

                    # سیو سود پله اول (TP1) و ریسک‌فری به نقطه سر‌به‌سر
                    tp1_target = entry_p + (entry_atr * ATR_TP1_MULTIPLIER)
                    if not pos.get('tp1_hit', False) and current_price >= tp1_target:
                        half_amount = pos['amount'] * 0.5
                        execute_order('SELL', symbol, half_amount, current_price)

                        proceeds = (half_amount * current_price) * (1 - FEE_RATE)
                        cost_basis = half_amount * entry_p
                        pnl_usd = proceeds - cost_basis

                        wallet['cash_balance'] += proceeds
                        pos['amount'] -= half_amount
                        pos['tp1_hit'] = True
                        pos['stop_price'] = entry_p
                        save_wallet(wallet)

                        wallet['trades_history'].append({
                            'symbol': symbol,
                            'type': 'PARTIAL_SELL',
                            'time': now_str,
                            'price': current_price,
                            'pnl_usd': pnl_usd,
                            'pnl_pct': pnl_pct,
                            'reason': 'TP1 Scale-Out (50%) + Break-Even'
                        })
                        log_trade_to_csv(now_str, symbol, 'PARTIAL_SELL', current_price, half_amount, pnl_usd, pnl_pct, 'TP1 Scale-Out', entry_atr, wallet['cash_balance'])

                        tp1_msg = (
                            f"🎯 *تارگت اول (TP1) تاچ شد - سیو سود ۵۰٪*\n\n"
                            f"💎 نماد: `{symbol}`\n"
                            f"💵 قیمت فروش: `${current_price:,.2f}`\n"
                            f"📊 سود شناسایی‌شده: `${pnl_usd:+,.2f}` ({pnl_pct:+.2f}%)\n"
                            f"🛡 *حد ضرر باقی‌مانده به نقطه ورود ({entry_p:,.2f}$) منتقل شد (ریسک صفر)*\n"
                            f"💼 موجودی نقد: `${wallet['cash_balance']:,.2f}`"
                        )
                        send_telegram(tp1_msg)

                    # خروج حجم باقی‌مانده
                    exit_triggered = False
                    reason = ""

                    trail_activation_price = entry_p + (entry_atr * ATR_TRAIL_TRIGGER)
                    if pos['highest_price'] >= trail_activation_price:
                        trail_stop_level = pos['highest_price'] - (entry_atr * ATR_TRAIL_OFFSET)
                        if current_price <= trail_stop_level:
                            exit_triggered = True
                            reason = "ATR Trailing Stop"

                    active_stop = pos.get('stop_price', entry_p - (entry_atr * ATR_STOP_MULTIPLIER))
                    if current_price <= active_stop:
                        exit_triggered = True
                        reason = "Break-Even Exit" if pos.get('tp1_hit', False) else "ATR Dynamic Hard SL"

                    if exit_triggered:
                        remaining_amount = pos['amount']
                        execute_order('SELL', symbol, remaining_amount, current_price)
                        proceeds = (remaining_amount * current_price) * (1 - FEE_RATE)
                        cost_basis = remaining_amount * entry_p
                        pnl_usd = proceeds - cost_basis

                        wallet['cash_balance'] += proceeds
                        wallet['trades_history'].append({
                            'symbol': symbol,
                            'type': 'SELL',
                            'time': now_str,
                            'price': current_price,
                            'pnl_usd': pnl_usd,
                            'pnl_pct': pnl_pct,
                            'reason': reason
                        })
                        log_trade_to_csv(now_str, symbol, 'SELL', current_price, remaining_amount, pnl_usd, pnl_pct, reason, entry_atr, wallet['cash_balance'])
                        del wallet['positions'][symbol]
                        save_wallet(wallet)

                        icon = "🟢" if pnl_usd >= 0 else "🔴"
                        exit_msg = (
                            f"{icon} *معامله {symbol} به‌طور کامل بسته شد ({TRADING_MODE})*\n\n"
                            f"مکانیزم خروج: {reason}\n"
                            f"💵 قیمت خروج: `${current_price:,.2f}`\n"
                            f"📊 بازدهی نهایی: `${pnl_usd:+,.2f}` ({pnl_pct:+.2f}%)\n"
                            f"💼 کل نقدینگی سبد: `${wallet['cash_balance']:,.2f}`"
                        )
                        chart_file = generate_chart(symbol)
                        send_telegram_photo(chart_file, caption=exit_msg)

                # ۲. ورود به معامله جدید با تمام تأییدیه‌ها
                elif wallet.get('trading_enabled', True) and not cb_tripped:
                    active_count = len(wallet['positions'])
                    sentiment_safe = fear_and_greed['value'] >= 25
                    btc_crashing = is_btc_dumping() if symbol != 'BTC/USDT' else False

                    if active_count < MAX_POSITIONS and current_cash > 15 and sentiment_safe and not btc_crashing:
                        cross_up_1h = (prev_1h['SMA_9'] <= prev_1h['SMA_21']) and (curr_1h['SMA_9'] > curr_1h['SMA_21'])
                        uptrend_1h = curr_1h['Close'] > curr_1h['EMA_200']
                        safe_rsi = (curr_1h['RSI'] > 40) and (curr_1h['RSI'] < 68)
                        volume_confirmed = curr_1h['Volume'] > (curr_1h['VOL_SMA_20'] * 1.1)

                        ticker = exchange.fetch_ticker(symbol)
                        spread_pct = ((ticker['ask'] - ticker['bid']) / ticker['bid']) * 100
                        spread_safe = spread_pct <= MAX_ALLOWED_SPREAD_PCT

                        if cross_up_1h and uptrend_1h and trend_4h_bullish and safe_rsi and volume_confirmed and spread_safe:
                            risk_dollars = total_equity * MAX_RISK_PER_TRADE_PCT
                            stop_distance = current_atr * ATR_STOP_MULTIPLIER

                            calculated_amount = risk_dollars / stop_distance
                            required_cash = (calculated_amount * current_price) * (1 + FEE_RATE)

                            max_allowed_cash = total_equity * MAX_CAPITAL_PER_TRADE_PCT
                            final_cost = min(required_cash, max_allowed_cash, current_cash * 0.95)
                            final_amount = (final_cost * (1 - FEE_RATE)) / current_price

                            stop_price = current_price - stop_distance

                            success, _ = execute_order('BUY', symbol, final_amount, current_price)
                            if success:
                                wallet['positions'][symbol] = {
                                    'amount': final_amount,
                                    'entry_price': current_price,
                                    'highest_price': current_price,
                                    'entry_atr': current_atr,
                                    'stop_price': stop_price,
                                    'tp1_hit': False,
                                    'opened_at': now_str
                                }
                                wallet['cash_balance'] -= final_cost
                                wallet['trades_history'].append({
                                    'symbol': symbol,
                                    'type': 'BUY',
                                    'time': now_str,
                                    'price': current_price,
                                    'amount': final_amount,
                                    'risk_usd': risk_dollars
                                })
                                log_trade_to_csv(now_str, symbol, 'BUY', current_price, final_amount, 0.0, 0.0, 'Dynamic Entry', current_atr, wallet['cash_balance'])
                                save_wallet(wallet)

                                buy_msg = (
                                    f"🏛 *ورود بر اساس نوسان و مدیریت پله‌ای ({TRADING_MODE})*\n\n"
                                    f"💎 نماد: `{symbol}`\n"
                                    f"💵 قیمت ورود: `${current_price:,.2f}`\n"
                                    f"📦 حجم: `{final_amount:.4f}`\n"
                                    f"🎯 تارگت سیو سود (TP1): `${(current_price + (current_atr * ATR_TP1_MULTIPLIER)):,.2f}`\n"
                                    f"🛑 حد ضرر اولیه: `${stop_price:,.2f}`\n"
                                    f"🛡 ریسک تعریف‌شده: `${risk_dollars:,.2f}`"
                                )
                                chart_file = generate_chart(symbol)
                                send_telegram_photo(chart_file, caption=buy_msg)

        except Exception as e:
            time.sleep(10)

        time.sleep(CHECK_INTERVAL_SECONDS)

def telegram_listener():
    last_update_id = 0
    while True:
        try:
            url = f"https://api.telegram.org/bot{BOT_TOKEN}/getUpdates?offset={last_update_id + 1}&timeout=30"
            res = requests.get(url, timeout=35).json()

            for update in res.get('result', []):
                last_update_id = update['update_id']
                message = update.get('message', {})
                sender_id = str(message.get('from', {}).get('id', ''))
                text = message.get('text', '').strip()

                if sender_id != CHAT_ID:
                    continue

                wallet = load_wallet()

                if text in ['/start']:
                    send_telegram("منوی دسترسی سریع ربات فعال شد:", get_keyboard(wallet.get('trading_enabled', True)))

                elif text == '🚨 خروج اضطراری و نقد کردن':
                    report = emergency_close_all()
                    send_telegram(report, get_keyboard(wallet.get('trading_enabled', True)))

                elif text in ['⏸ توقف ترید', '▶️ فعال‌سازی ترید']:
                    current_state = wallet.get('trading_enabled', True)
                    wallet['trading_enabled'] = not current_state
                    save_wallet(wallet)
                    status_text = "فعال شد 🟢" if wallet['trading_enabled'] else "متوقف شد ⏸"
                    send_telegram(f"وضعیت معاملات جدید: *{status_text}*", get_keyboard(wallet['trading_enabled']))

                elif text in ['📉 شاخص‌های کوانت', '/metrics']:
                    metrics_report = calculate_performance_metrics()
                    send_telegram(metrics_report, get_keyboard(wallet.get('trading_enabled', True)))

                elif text in ['📊 چارت رشد سرمایه', '/equity']:
                    chart_file = generate_equity_chart()
                    if chart_file:
                        send_telegram_photo(chart_file, caption="📈 منحنی بازدهی و رشد ارزش سبد دارایی")
                    else:
                        send_telegram("تعداد معاملات بسته‌شده برای رسم نمودار کافی نیست (حداقل ۲ معامله).")

                elif text in ['📁 دانلود ژورنال اکسل', '/journal']:
                    init_journal_csv()
                    send_telegram_document(JOURNAL_FILE, caption="📁 ژورنال کامل معاملات (CSV)")

                elif text in ['📈 چارت تحلیلی', '/chart']:
                    send_telegram("⏳ در حال رسم چارت‌ها...")
                    for s in SYMBOLS:
                        chart_file = generate_chart(s)
                        send_telegram_photo(chart_file, caption=f"📊 چارت تحلیلی `{s}`")

                elif text in ['📊 وضعیت بازار', '/status']:
                    fng_icon = "🟢" if fear_and_greed['value'] >= 50 else ("🟡" if fear_and_greed['value'] >= 25 else "🔴")
                    cb_status = "قطع 🛑" if circuit_breaker_alerted else "متصل و فعال 🟢"
                    btc_dump_status = "خطر ریزش ⚠️" if is_btc_dumping() else "عادی 🟢"

                    reply = (
                        f"📊 *رصد بازار و سپرهای دفاعی ({TRADING_MODE}):*\n"
                        f"🧠 شاخص ترس و طمع: {fng_icon} `{fear_and_greed['value']}/100` ({fear_and_greed['classification']})\n"
                        f"🛡 وضعیت مدار زیان: {cb_status}\n"
                        f"⚡️ وضعیت مومنتوم بیت‌کوین: {btc_dump_status}\n"
                        f"──────────────────\n"
                    )
                    for sym in SYMBOLS:
                        data = latest_market.get(sym, {})
                        price = data.get('price', 0.0)
                        atr = data.get('atr', 0.0)
                        rsi = data.get('rsi', 0.0)
                        t4h = data.get('trend_4h', 'نامشخص')

                        pos_info = "⚪️ آزاد"
                        if sym in wallet['positions']:
                            pos_item = wallet['positions'][sym]
                            ent_p = pos_item['entry_price']
                            pnl = ((price - ent_p) / ent_p) * 100
                            scale_status = " (TP1 تاچ شد 🛡)" if pos_item.get('tp1_hit', False) else ""
                            pos_info = f"🟢 در پوزیشن ({pnl:+.2f}%){scale_status}"

                        reply += (
                            f"*{sym}*\n"
                            f"• قیمت: `${price:,.2f}` | ATR: `${atr:,.2f}`\n"
                            f"• ترند ۴H: {t4h} | RSI: `{rsi:.1f}`\n"
                            f"• وضعیت پورتفوی: {pos_info}\n"
                            f"──────────────────\n"
                        )
                    send_telegram(reply, get_keyboard(wallet.get('trading_enabled', True)))

                elif text in ['💰 موجودی پورتفوی', '/balance']:
                    cash = get_current_cash(wallet)
                    pos_val = sum(p['amount'] * latest_market.get(s, {}).get('price', p['entry_price']) for s, p in wallet['positions'].items())
                    total_equity = cash + pos_val
                    reply = (
                        f"🏛 *وضعیت ارزش دارایی کل سبد ({TRADING_MODE}):*\n\n"
                        f"💰 ارزش کل پورتفوی: `${total_equity:,.2f}`\n"
                        f"💵 نقدینگی در دسترس: `${cash:,.2f}`\n"
                        f"🪙 ارزش سرمایه درگیر: `${pos_val:,.2f}`\n"
                        f"🎯 پوزیشن‌های فعال: `{len(wallet['positions'])}/{MAX_POSITIONS}`"
                    )
                    send_telegram(reply, get_keyboard(wallet.get('trading_enabled', True)))

        except Exception:
            time.sleep(2)

if __name__ == "__main__":
    t_trading = threading.Thread(target=trading_loop, daemon=True)
    t_trading.start()
    telegram_listener()