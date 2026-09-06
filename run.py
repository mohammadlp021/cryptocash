import subprocess
import sys
import os

# اجرای تریدر یکپارچه و تلگرام ۶ دکمه‌ای
subprocess.Popen([sys.executable, "-u", "live_paper_trader.py"])

# اجرای داشبورد
import dashboard
port = int(os.environ.get('PORT', 8080))
dashboard.app.run(host='0.0.0.0', port=port)