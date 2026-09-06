import subprocess
import sys
import os
import time

print("🚀 در حال راه‌اندازی همه‌جانبه سیستم CryptoCash...", flush=True)

# اجرای ربات تریدر و اتصال خروجی به لاگ اصلی
print("⏳ در حال استارت live_paper_trader.py...", flush=True)
trader_process = subprocess.Popen(
    [sys.executable, "-u", "live_paper_trader.py"],
    stdout=sys.stdout,
    stderr=sys.stderr
)

# اجرای ربات تلگرام و اتصال خروجی به لاگ اصلی
if os.path.exists("main.py"):
    print("⏳ در حال استارت ربات تلگرام (main.py)...", flush=True)
    telegram_process = subprocess.Popen(
        [sys.executable, "-u", "main.py"],
        stdout=sys.stdout,
        stderr=sys.stderr
    )

time.sleep(2)
print("✅ ورود به داشبورد وب...", flush=True)

import dashboard
port = int(os.environ.get('PORT', 8080))
dashboard.app.run(host='0.0.0.0', port=port)