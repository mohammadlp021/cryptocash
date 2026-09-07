import os
import io
import json
import sqlite3
from datetime import datetime
import requests
import pandas as pd
from flask import Flask, render_template_string, jsonify, request, send_file, redirect, url_for

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "cryptocash_dashboard_secret_2026")

PORT = int(os.environ.get("PORT", 8080))
DB_FILE = "crypto_cash.db"

SYMBOLS = [
    'BTC/USDT', 'ETH/USDT', 'SOL/USDT',
    'LINK/USDT', 'AVAX/USDT', 'NEAR/USDT',
    'SUI/USDT', 'DOGE/USDT', 'XRP/USDT', 'RENDER/USDT'
]

def get_db():
    conn = sqlite3.connect(DB_FILE, timeout=20.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn

def fetch_fng():
    try:
        r = requests.get("https://api.alternative.me/fng/?limit=1", timeout=3)
        if r.status_code == 200:
            return int(r.json()['data'][0]['value'])
    except Exception:
        pass
    return 50

# قالب کامل فرانت‌اند داشبورد سازگار با تم تیره و تله‌متری زنده
DASHBOARD_HTML = """
<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>CryptoCash v2.4 - Quantitative Cockpit</title>
    <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap-icons@1.11.1/font/bootstrap-icons.css" rel="stylesheet">
    <style>
        :root {
            --bg-base: #07090E;
            --card-bg: #0F131C;
            --card-inner: #151B27;
            --border-color: #1E2638;
            --text-primary: #F3F4F6;
            --text-secondary: #94A3B8;
            --accent-green: #00F5A0;
            --accent-yellow: #FACC15;
            --accent-red: #EF4444;
            --accent-cyan: #00D2D3;
        }
        * { box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
        body { background: var(--bg-base); color: var(--text-primary); padding: 18px; line-height: 1.5; }
        
        .header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px; border-bottom: 1px solid var(--border-color); padding-bottom: 14px; }
        .logo-box { display: flex; align-items: center; gap: 12px; }
        .logo-icon { background: rgba(0, 245, 160, 0.1); border: 1px solid var(--accent-green); color: var(--accent-green); width: 38px; height: 38px; border-radius: 8px; display: flex; align-items: center; justify-content: center; font-size: 20px; }
        .logo-title { font-size: 20px; font-weight: 800; letter-spacing: 0.5px; }
        .badge { background: #1E2638; color: var(--accent-green); padding: 4px 9px; border-radius: 6px; font-size: 11px; font-weight: 600; border: 1px solid rgba(0,245,160,0.2); }
        
        .top-metrics { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 15px; margin-bottom: 22px; }
        .metric-card { background: var(--card-bg); border: 1px solid var(--border-color); border-radius: 10px; padding: 16px; position: relative; }
        .metric-title { color: var(--text-secondary); font-size: 12px; margin-bottom: 6px; display: flex; justify-content: space-between; align-items: center; }
        .metric-value { font-size: 26px; font-weight: 700; color: #FFF; font-family: monospace; }
        .metric-sub { font-size: 11px; margin-top: 4px; }

        .main-grid { display: grid; grid-template-columns: 2.2fr 1fr; gap: 18px; margin-bottom: 22px; }
        .card { background: var(--card-bg); border: 1px solid var(--border-color); border-radius: 10px; padding: 18px; }
        .card-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; border-bottom: 1px solid rgba(255,255,255,0.05); padding-bottom: 8px; }
        .card-title { font-size: 14px; font-weight: 700; color: #FFF; display: flex; align-items: center; gap: 8px; }

        table { width: 100%; border-collapse: collapse; font-size: 12px; }
        th, td { text-align: right; padding: 10px 12px; border-bottom: 1px solid rgba(255,255,255,0.05); }
        th { color: var(--text-secondary); font-weight: 600; background: rgba(255,255,255,0.02); }
        tr:hover { background: rgba(255,255,255,0.02); }

        .score-pill { display: inline-flex; align-items: center; gap: 6px; background: #151B27; padding: 3px 8px; border-radius: 12px; border: 1px solid var(--border-color); font-weight: 700; }
        .progress-bar { background: #232D42; width: 45px; height: 6px; border-radius: 3px; overflow: hidden; display: inline-block; vertical-align: middle; }
        .progress-fill { height: 100%; }

        .live-feed-box { background: #05070B; border: 1px solid var(--border-color); border-radius: 8px; padding: 12px; height: 380px; overflow-y: auto; font-family: "JetBrains Mono", Consolas, monospace; font-size: 11.5px; }
        .feed-entry { margin-bottom: 6px; line-height: 1.4; color: #CBD5E1; border-bottom: 1px dashed rgba(255,255,255,0.05); padding-bottom: 4px; }
        .feed-time { color: var(--text-secondary); margin-left: 4px; }

        .btn-action { background: #1E2638; color: #FFF; border: 1px solid #2D3748; padding: 6px 12px; border-radius: 6px; cursor: pointer; text-decoration: none; font-size: 12px; display: inline-flex; align-items: center; gap: 6px; transition: 0.2s; }
        .btn-action:hover { background: #2D3748; }
        .btn-danger { background: rgba(239, 68, 68, 0.15); border-color: var(--accent-red); color: #FCA5A5; }
        .btn-danger:hover { background: var(--accent-red); color: #FFF; }
        
        .tag-pass { color: var(--accent-green); font-weight: 600; }
        .tag-fail { color: var(--accent-red); font-weight: 600; }
        .tag-near { background: rgba(250, 204, 21, 0.15); color: var(--accent-yellow); padding: 2px 6px; border-radius: 4px; border: 1px solid rgba(250, 204, 21, 0.3); font-weight: 700; }
    </style>
</head>
<body>

    <div class="header">
        <div class="logo-box">
            <div class="logo-icon"><i class="bi bi-cpu"></i></div>
            <div>
                <div class="logo-title">CryptoCash <span class="badge">v2.4 QUANT COCKPIT</span></div>
                <small style="color: var(--text-secondary); font-size: 11px;">موتور تریدینگ الگوریتمی سبد ۱۰ نماد نقدشونده</small>
            </div>
        </div>
        <div style="display: flex; gap: 10px; align-items: center;">
            <button onclick="toggleTrading()" id="circuit-btn" class="btn-action btn-danger">
                <i class="bi bi-power"></i> <span id="circuit-text">سوئیچ اضطراری مدار</span>
            </button>
            <a href="/download-db" class="btn-action"><i class="bi bi-download"></i> دانلود دیتابیس SQLite</a>
            <span class="badge" style="background: rgba(0, 245, 160, 0.1); border-color: var(--accent-green);">ONLINE 24/7</span>
        </div>
    </div>

    <!-- ۴ کارت شاخص‌های اصلی -->
    <div class="top-metrics">
        <div class="metric-card">
            <div class="metric-title">موجودی خالص حساب (Equity) <i class="bi bi-wallet2"></i></div>
            <div class="metric-value" id="val-balance">$1,000.00</div>
            <div class="metric-sub" style="color: var(--accent-green);">حساب شبیه‌ساز (Paper Trading)</div>
        </div>
        <div class="metric-card">
            <div class="metric-title">نرخ برد و معاملات <i class="bi bi-crosshair"></i></div>
            <div class="metric-value" id="val-winrate">0.0%</div>
            <div class="metric-sub" id="val-trades" style="color: var(--text-secondary);">از ۰ معامله بسته شده</div>
        </div>
        <div class="metric-card">
            <div class="metric-title">فیوز افت روزانه (DD Guard) <i class="bi bi-shield-lock"></i></div>
            <div class="metric-value" style="color: var(--accent-green);">0.00%</div>
            <div class="metric-sub" style="color: var(--text-secondary);">مدار محافظتی پراپ: ۴٪</div>
        </div>
        <div class="metric-card">
            <div class="metric-title">شاخص سنتیمنت (Fear & Greed) <i class="bi bi-fire"></i></div>
            <div class="metric-value" id="val-fng" style="color: var(--accent-yellow);">--</div>
            <div class="metric-sub" style="color: var(--text-secondary);">فاز روانشناسی بازار</div>
        </div>
    </div>

    <div class="main-grid">
        <!-- رادار زنده ۱۰ نماد و امتیازات سیگنال -->
        <div class="card">
            <div class="card-header">
                <div class="card-title"><i class="bi bi-radar" style="color: var(--accent-green);"></i> رادار چندلایه مارکت و امتیاز آمادگی ورود (Signal Score 0-5)</div>
                <small style="color: var(--text-secondary);">به‌روزرسانی خودکار هر ۵ ثانیه</small>
            </div>
            <div style="overflow-x: auto;">
                <table>
                    <thead>
                        <tr>
                            <th>نماد</th>
                            <th>قیمت لحظه‌ای</th>
                            <th>ترند ۴ ساعته</th>
                            <th>RSI (1H)</th>
                            <th>نسبت حجم</th>
                            <th>امتیاز سیگنال</th>
                            <th>وضعیت و موانع فیلتر</th>
                        </tr>
                    </thead>
                    <tbody id="radar-tbody">
                        <tr><td colspan="7" style="text-align: center; color: var(--text-secondary); padding: 25px;">در حال بارگذاری اطلاعات ۱۰ نماد...</td></tr>
                    </tbody>
                </table>
            </div>
        </div>

        <!-- لاگ زنده تله‌متری سیستم -->
        <div class="card">
            <div class="card-header">
                <div class="card-title"><i class="bi bi-terminal" style="color: var(--accent-cyan);"></i> مانیتورینگ تصمیمات بات (Live Feed)</div>
                <div class="badge" style="color: var(--accent-cyan);">ACTIVE FEED</div>
            </div>
            <div class="live-feed-box" id="live-feed-box">
                <div style="color: var(--text-secondary);">در حال خواندن لاگ‌های زنده هسته...</div>
            </div>
        </div>
    </div>

    <!-- جدول شفاف لاگر NO-TRADE -->
    <div class="card" style="margin-bottom: 22px;">
        <div class="card-header">
            <div class="card-title"><i class="bi bi-journal-check" style="color: var(--accent-yellow);"></i> آخرین وضعیت فیلترها در لحظه ارزیابی (NO-TRADE Logger Snapshot)</div>
            <small style="color: var(--text-secondary);">تاریخچه ثبت‌شده در جدول decisions دیتابیس</small>
        </div>
        <div style="overflow-x: auto;">
            <table>
                <thead>
                    <tr>
                        <th>زمان</th>
                        <th>نماد</th>
                        <th>قیمت</th>
                        <th>امتیاز</th>
                        <th>Trend (EMA200)</th>
                        <th>RSI</th>
                        <th>SMA Cross</th>
                        <th>Vol Ratio</th>
                        <th>سنتیمنت</th>
                        <th>ترمزها و علت رد شدن ورود (Failed Filters)</th>
                    </tr>
                </thead>
                <tbody id="decisions-tbody">
                    <tr><td colspan="10" style="text-align: center; color: var(--text-secondary); padding: 20px;">در حال همگام‌سازی با SQLite...</td></tr>
                </tbody>
            </table>
        </div>
    </div>

    <!-- پوزیشن‌های فعال و ژورنال حسابرسی -->
    <div class="main-grid">
        <div class="card">
            <div class="card-header">
                <div class="card-title"><i class="bi bi-ticket-perforated" style="color: var(--accent-green);"></i> پوزیشن فعال (Active Ticket)</div>
            </div>
            <div id="active-position-box" style="padding: 10px; color: var(--text-secondary); text-align: center;">
                هیچ پوزیشن بازی وجود ندارد (سیستم در حالت پایش کامل مارکت است).
            </div>
        </div>

        <div class="card">
            <div class="card-header">
                <div class="card-title"><i class="bi bi-journal-text"></i> ژورنال حسابرسی بسته شده (Audit Ledger)</div>
            </div>
            <div id="trades-box" style="font-size: 12px; color: var(--text-secondary); text-align: center; padding: 10px;">
                هنوز معامله بسته‌شده‌ای ثبت نشده است.
            </div>
        </div>
    </div>

    <script>
        function updateTelemetry() {
            fetch('/api/telemetry')
                .then(r => r.json())
                .then(data => {
                    // بروزرسانی شاخص‌ها
                    document.getElementById('val-balance').innerText = '$' + Number(data.balance).toLocaleString('en-US', {minimumFractionDigits: 2});
                    document.getElementById('val-winrate').innerText = data.win_rate + '%';
                    document.getElementById('val-trades').innerText = 'از ' + data.total_trades + ' معامله بسته شده';
                    document.getElementById('val-fng').innerText = data.fng;

                    // بروزرسانی دکمه قطع مدار
                    let btn = document.getElementById('circuit-btn');
                    let btnTxt = document.getElementById('circuit-text');
                    if (data.trading_enabled) {
                        btn.className = 'btn-action btn-danger';
                        btnTxt.innerText = 'سوئیچ قطع اضطراری مدار';
                    } else {
                        btn.className = 'btn-action';
                        btn.style.borderColor = 'var(--accent-green)';
                        btnTxt.innerText = 'وصل مجدد معاملات (فعال‌سازی)';
                    }

                    // بروزرسانی رادار ۱۰ نماد
                    let radarHtml = '';
                    data.radar.forEach(item => {
                        let fillPct = (item.score / 5) * 100;
                        let color = item.score >= 4 ? 'var(--accent-green)' : (item.score >= 3 ? 'var(--accent-yellow)' : 'var(--accent-red)');
                        let statusHtml = '';

                        if (item.score === 5) {
                            statusHtml = '<span class="badge" style="background: var(--accent-green); color: #000;">سیگنال قطعی (ورود)</span>';
                        } else if (item.score === 4) {
                            statusHtml = '<span class="tag-near">فرصت Near-Miss (۸۰٪)</span> <span style="font-size:11px; color:#CBD5E1;">مانع: ' + item.failed_filters + '</span>';
                        } else {
                            statusHtml = '<span style="color: var(--text-secondary); font-size: 11px;">مانع: ' + item.failed_filters + '</span>';
                        }

                        radarHtml += `
                            <tr>
                                <td><strong>${item.symbol}</strong></td>
                                <td>$${Number(item.price).toLocaleString('en-US', {minimumFractionDigits: 2})}</td>
                                <td><span class="${item.trend_status === 'PASS' ? 'tag-pass' : 'tag-fail'}">${item.trend_status === 'PASS' ? '● صعودی' : '● نزولی'}</span></td>
                                <td>${item.rsi_val}</td>
                                <td>${item.vol_ratio}x</td>
                                <td>
                                    <div class="score-pill">
                                        <div class="progress-bar"><div class="progress-fill" style="width: ${fillPct}%; background: ${color};"></div></div>
                                        <span>${item.score}/5</span>
                                    </div>
                                </td>
                                <td>${statusHtml}</td>
                            </tr>
                        `;
                    });
                    if (data.radar.length > 0) {
                        document.getElementById('radar-tbody').innerHTML = radarHtml;
                    }

                    // بروزرسانی زنده Live Feed Box
                    let feedBox = document.getElementById('live-feed-box');
                    let feedHtml = '';
                    data.feed.forEach(f => {
                        feedHtml += `<div class="feed-entry"><span class="feed-time">[${f.time}]</span> ${f.text}</div>`;
                    });
                    if (data.feed.length > 0) {
                        feedBox.innerHTML = feedHtml;
                    }

                    // بروزرسانی جدول لاگر تصمیمات
                    let decHtml = '';
                    data.decisions.forEach(d => {
                        decHtml += `
                            <tr>
                                <td>${d.timestamp.split(' ')[1] || d.timestamp}</td>
                                <td><strong>${d.symbol}</strong></td>
                                <td>$${Number(d.price).toLocaleString('en-US', {minimumFractionDigits: 2})}</td>
                                <td><strong>${d.score}/5</strong></td>
                                <td><span class="${d.trend_status === 'PASS' ? 'tag-pass' : 'tag-fail'}">${d.trend_status}</span></td>
                                <td>${d.rsi_val}</td>
                                <td><span class="${d.cross_status === 'PASS' ? 'tag-pass' : 'tag-fail'}">${d.cross_status}</span></td>
                                <td>${d.vol_ratio}x</td>
                                <td>${d.sentiment_val}</td>
                                <td><code style="color: #CBD5E1;">${d.failed_filters}</code></td>
                            </tr>
                        `;
                    });
                    if (data.decisions.length > 0) {
                        document.getElementById('decisions-tbody').innerHTML = decHtml;
                    }
                })
                .catch(err => console.log('Telemetry poll error:', err));
        }

        function toggleTrading() {
            fetch('/api/toggle-trading', { method: 'POST' })
                .then(r => r.json())
                .then(() => updateTelemetry());
        }

        // فراخوانی اولیه و تکرار هر ۳ ثانیه
        updateTelemetry();
        setInterval(updateTelemetry, 3000);
    </script>
</body>
</html>
"""

@app.route('/')
def index():
    return render_template_string(DASHBOARD_HTML)

@app.route('/api/telemetry')
def api_telemetry():
    conn = get_db()
    cur = conn.cursor()

    # ۱. خواندن کیف پول
    cur.execute('SELECT COALESCE(cash_balance, balance, 1000.0) as bal, trading_enabled FROM wallet WHERE id = 1')
    w_row = cur.fetchone()
    balance = float(w_row['bal']) if w_row else 1000.0
    trading_enabled = bool(w_row['trading_enabled']) if w_row else True

    # ۲. آمار معاملات
    cur.execute('SELECT * FROM trades')
    trades = cur.fetchall()
    total_trades = len(trades)
    wins = len([t for t in trades if t['pnl_dollar'] > 0])
    win_rate = round((wins / total_trades * 100), 1) if total_trades > 0 else 0.0

    # ۳. استخراج آخرین وضعیت هر ۱۰ نماد از جدول decisions
    radar_data = []
    for sym in SYMBOLS:
        cur.execute('SELECT * FROM decisions WHERE symbol = ? ORDER BY id DESC LIMIT 1', (sym,))
        row = cur.fetchone()
        if row:
            radar_data.append({
                'symbol': row['symbol'],
                'price': row['price'],
                'score': row['score'],
                'trend_status': row['trend_status'],
                'rsi_val': row['rsi_val'],
                'vol_ratio': row['vol_ratio'],
                'failed_filters': row['failed_filters']
            })

    # ۴. استخراج ۲۰ رویداد آخر به عنوان Live Feed زنده
    cur.execute('SELECT * FROM decisions ORDER BY id DESC LIMIT 20')
    recent_events = cur.fetchall()
    feed_data = []
    for e in recent_events:
        t_str = e['timestamp'].split(' ')[1] if ' ' in e['timestamp'] else e['timestamp']
        pct = int((e['score'] / 5) * 100)
        feed_data.append({
            'time': t_str,
            'text': f"رصد {e['symbol']}: ${e['price']:,.2f} | امتیاز: {e['score']}/5 ({pct}%) | مانع: {e['failed_filters']}"
        })

    # ۵. ده تصمیم آخر برای جدول حسابرسی تصمیمات
    decisions_list = [dict(d) for d in recent_events[:10]]

    conn.close()
    fng = fetch_fng()

    return jsonify({
        'balance': balance,
        'trading_enabled': trading_enabled,
        'total_trades': total_trades,
        'win_rate': win_rate,
        'fng': fng,
        'radar': radar_data,
        'feed': feed_data,
        'decisions': decisions_list
    })

@app.route('/api/toggle-trading', methods=['POST'])
def api_toggle():
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT trading_enabled FROM wallet WHERE id = 1')
    row = cur.fetchone()
    current = row['trading_enabled'] if row else 1
    new_val = 0 if current == 1 else 1
    cur.execute('UPDATE wallet SET trading_enabled = ? WHERE id = 1', (new_val,))
    conn.commit()
    conn.close()
    return jsonify({'status': 'success', 'trading_enabled': bool(new_val)})

@app.route('/download-db')
def download_db():
    if os.path.exists(DB_FILE):
        return send_file(DB_FILE, as_attachment=True, download_name="crypto_cash.db")
    return "Database not found", 404

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=PORT, debug=False)