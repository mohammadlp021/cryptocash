import subprocess
import time
import sys
import os
import requests
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

TARGET_SCRIPT = "live_paper_trader.py"

def notify(message):
    try:
        url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
        payload = {'chat_id': CHAT_ID, 'text': message, 'parse_mode': 'Markdown'}
        requests.post(url, data=payload, timeout=10)
    except Exception as e:
        print(f"[Watchdog Notify Error] {e}")

def run_guardian():
    print("=" * 55)
    print("   WATCHDOG PROCESS GUARDIAN ONLINE")
    print(f"   Monitoring target: {TARGET_SCRIPT}")
    print("=" * 55)

    notify("🛡 *پروسه ناظر (Watchdog) فعال شد.* ربات تحت سیستم بازیابی خودکار ۲۴/۷ قرار گرفت.")

    while True:
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        print(f"[{now_str}] Launching trading engine...")

        # اجرای اسکریپت اصلی به عنوان زیرپروسه
        process = subprocess.Popen([sys.executable, TARGET_SCRIPT])
        return_code = process.wait()

        # اگر پروسه با کدی غیر از خروج معمولی بسته شود (یعنی کرش کند)
        crash_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        alert = (
            f"⚠️ *هشدار سقوط غیرمنتظره هسته ترید!*\n\n"
            f"کد خطا: `{return_code}`\n"
            f"زمان وقوع: `{crash_time}`\n"
            f"🔄 سیستم واچ‌داگ در حال ری‌استارت خودکار هسته طی ۵ ثانیه آینده..."
        )
        print(f"\n[ALERT] Target script stopped with code {return_code}. Auto-recovering in 5s...\n")
        notify(alert)

        time.sleep(5)

if __name__ == "__main__":
    run_guardian()