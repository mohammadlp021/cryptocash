import subprocess
import sys
import os
import time

print("🚀 در حال استارت پکیج کامل CryptoCash...", flush=True)

# ۱. اجرای موتور ترید
print("⏳ اجرای تریدر خودکار (live_paper_trader.py)...", flush=True)
subprocess.Popen([sys.executable, "-u", "live_paper_trader.py"], stdout=sys.stdout, stderr=sys.stderr)

# ۲. اجرای شنونده تلگرام
print("⏳ اجرای ربات تلگرام (telegram_bot.py)...", flush=True)
subprocess.Popen([sys.executable, "-u", "telegram_bot.py"], stdout=sys.stdout, stderr=sys.stderr)

time.sleep(2)
print("✅ تمام سرویس‌ها در پس‌زمینه ران شدند. بارگذاری داشبورد وب...", flush=True)

# ۳. اجرای وب‌سرور داشبورد
import dashboard
port = int(os.environ.get('PORT', 8080))
dashboard.app.run(host='0.0.0.0', port=port)