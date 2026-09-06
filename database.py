import sqlite3
import os
from werkzeug.security import generate_password_hash

# مسیر پیش‌فرض دیتابیس محلی
DB_PATH = os.environ.get('DB_PATH', 'crypto_cash.db')

def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_connection() as conn:
        cur = conn.cursor()
        
        # جدول کاربران
        cur.execute('''
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL
            )
        ''')
        
        # وضعیت کیف‌پول
        cur.execute('''
            CREATE TABLE IF NOT EXISTS wallet (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                cash_balance REAL NOT NULL,
                trading_enabled INTEGER NOT NULL DEFAULT 1
            )
        ''')
        
        # پوزیشن‌های فعال
        cur.execute('''
            CREATE TABLE IF NOT EXISTS positions (
                symbol TEXT PRIMARY KEY,
                entry_price REAL NOT NULL,
                amount REAL NOT NULL,
                stop_price REAL NOT NULL,
                opened_at TEXT NOT NULL
            )
        ''')
        
        # تاریخچه معاملات
        cur.execute('''
            CREATE TABLE IF NOT EXISTS trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                symbol TEXT NOT NULL,
                action TEXT NOT NULL,
                price REAL NOT NULL,
                pnl_usd REAL DEFAULT 0.0,
                reason TEXT NOT NULL
            )
        ''')
        
        # لاگ‌های لایو ربات
        cur.execute('''
            CREATE TABLE IF NOT EXISTS live_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp DATETIME DEFAULT (datetime('now', 'localtime')),
                level TEXT DEFAULT 'INFO',
                message TEXT NOT NULL
            )
        ''')
        
        # ایجاد کیف‌پول اولیه
        cur.execute('INSERT OR IGNORE INTO wallet (id, cash_balance, trading_enabled) VALUES (1, 1000.0, 1)')
        
        # ایجاد کاربران ادمین و بیننده
        admin_pass = generate_password_hash("admin123")
        viewer_pass = generate_password_hash("viewer123")
        cur.execute('INSERT OR IGNORE INTO users (username, password_hash, role) VALUES (?, ?, ?)', ('admin', admin_pass, 'admin'))
        cur.execute('INSERT OR IGNORE INTO users (username, password_hash, role) VALUES (?, ?, ?)', ('viewer', viewer_pass, 'viewer'))
        
        conn.commit()

def log_event(message, level="INFO"):
    """ثبت لاگ زنده از داخل ربات"""
    try:
        with get_connection() as conn:
            cur = conn.cursor()
            cur.execute('INSERT INTO live_logs (message, level) VALUES (?, ?)', (message, level))
            # تمیزکاری: نگه داشتن حداکثر ۱۰۰ لاگ آخر
            cur.execute('DELETE FROM live_logs WHERE id NOT IN (SELECT id FROM live_logs ORDER BY id DESC LIMIT 100)')
            conn.commit()
    except Exception as e:
        print(f"DB Log Error: {e}")

if __name__ == '__main__':
    init_db()
    print("Database initialized successfully.")