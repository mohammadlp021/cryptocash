import ccxt
import time
import os
from dotenv import load_dotenv

load_dotenv()

TRADING_MODE = os.getenv("TRADING_MODE", "PAPER").upper()
API_KEY = os.getenv("EXCHANGE_API_KEY", "")
API_SECRET = os.getenv("EXCHANGE_API_SECRET", "")
API_PASSPHRASE = os.getenv("EXCHANGE_API_PASSPHRASE", "")

SYMBOLS = ['BTC/USDT', 'ETH/USDT', 'SOL/USDT']

print("=" * 60)
print("     PRE-FLIGHT SECURITY & INFRASTRUCTURE AUDIT")
print("=" * 60)
print(f"Current Target Mode : {TRADING_MODE}")

# اتصال سبک و متمرکز به کوکوین
exchange = ccxt.kucoin({
    'apiKey': API_KEY,
    'secret': API_SECRET,
    'password': API_PASSPHRASE,
    'enableRateLimit': True,
    'timeout': 15000
})

# ۱. تست مستقیم اتصال سرور (Ping Time)
try:
    start_ping = time.time()
    exchange.fetch_time()
    latency_ms = (time.time() - start_ping) * 1000
    print(f"KuCoin Server Ping  : OK 🟢 (Latency: {latency_ms:.1f} ms)")
except Exception as e:
    print(f"KuCoin Server Ping  : FAILED 🔴 ({e})")
    print("⚠️ اگر از فیلترشکن استفاده می‌کنید، از اتصال فعال و پایدار آن اطمینان حاصل کنید.")
    exit()

# ۲. بازرسی نقدینگی، قیمت زنده و نرخ اسپرد
print("\n[Market Liquidity & Spread Inspection]")
for sym in SYMBOLS:
    try:
        ticker = exchange.fetch_ticker(sym)
        bid = ticker.get('bid')
        ask = ticker.get('ask')

        if bid and ask:
            spread = ((ask - bid) / bid) * 100
            status_icon = "🟢" if spread <= 0.15 else "🔴"
            print(f"{status_icon} {sym:<9} | Bid: ${bid:<10,.2f} | Ask: ${ask:<10,.2f} | Spread: {spread:.3f}%")
        else:
            last = ticker.get('last', 0.0)
            print(f"🟢 {sym:<9} | Price: ${last:<10,.2f} | Ticker Received")
    except Exception as err:
        print(f"🔴 Error reading {sym}: {err}")

# ۳. وضعیت دسترسی امنیتی حساب
print("\n[API Key & Permissions Audit]")
if TRADING_MODE == 'LIVE' and API_KEY and API_SECRET:
    try:
        balance = exchange.fetch_balance()
        usdt_free = balance.get('USDT', {}).get('free', 0.0)
        print("API Authentication  : SUCCESS 🟢")
        print(f"Available Balance   : ${usdt_free:,.2f} USDT")
    except Exception as err:
        print(f"API Authentication  : FAILED 🔴 ({err})")
else:
    print("Security Mode       : Paper Trading (Safe Mode - No Capital at Risk 🛡)")

print("=" * 60)
print("PRE-FLIGHT AUDIT COMPLETE")
print("=" * 60)