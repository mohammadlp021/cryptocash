import subprocess
import sys
import os
import time

print("🚀 در حال راه‌اندازی همه‌جانبه سیستم CryptoCash...", flush=True)

# ۱. اجرای ربات تریدر در یک پردازش مستقل
print("⏳ در حال استارت live_paper_trader.py...", flush=True)
trader_process = subprocess.Popen([sys.executable, "-u", "live_paper_trader.py"])

# ۲. اجرای ربات تلگرام (اگر فایل main.py دارید)
if os.path.exists("main.py"):
    print("⏳ در حال استارت ربات تلگرام (main.py)...", flush=True)
    telegram_process = subprocess.Popen([sys.executable, "-u", "main.py"])

time.sleep(2)
print("✅ تمام ماژول‌های محاسباتی فعال شدند. ورود به داشبورد وب...", flush=True)

# ۳. اجرای داشبورد وب در پردازش اصلی سرور
import dashboard
port = int(os.environ.get('PORT', 8080))
dashboard.app.run(host='0.0.0.0', port=port)