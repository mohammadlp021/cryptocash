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

DASHBOARD_HTML = """
<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>CryptoCash v2.6 - Institutional Quant Cockpit</title>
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
        .logo-icon { background: rgba(0, 245, 160, 0.1); border: 1px solid var(--accent-green); color: var(--accent-green); width: 40px; height: 40px; border-radius: 8px; display: flex; align-items: center; justify-content: center; font-size: 22px; }
        .logo-title { font-size: 20px; font-weight: 800; letter-spacing: 0.5px; }
        .badge { background: #1E2638; color: var(--accent-green); padding: 4px 9px; border-radius: 6px; font-size: 11px; font-weight: 600; border: 1px solid rgba(0,245,160,0.2); }
        
        .top-metrics { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 15px; margin-bottom: 22px; }
        .metric-card { background: var(--card-bg); border: 1px solid var(--border-color); border-radius: 10px; padding: 16px; }
        .metric-title { color: var(--text-secondary); font-size: 12px; margin-bottom: 6px; display: flex; justify-content: space-between; align-items: center; }
        .metric-value { font-size: 26px; font-weight: 700; color: #FFF; font-family: monospace; }
        .metric-sub { font-size: 11px; margin-top: 4px; }

        .main-grid { display: grid; grid-template-columns: 2.2fr 1fr; gap: 18px; margin-bottom: 22px; }
        .card { background: var(--card-bg); border: 1px solid var(--border-color); border-radius: 10px; padding: 18px; margin-bottom: 20px; }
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
        
        .pos-card { background: var(--card-inner); border: 1px solid var(--border-color); border-radius: 8px; padding: 14px; margin-bottom: 10px; }
        .pos-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; font-size: 14px; font-weight: bold; }
        .pos-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; font-size: 11.5px; color: var(--text-secondary); }
        .pos-grid span strong { color: var(--text-primary); }
    </style>
</head>
<body>

    <div class="header">
        <div class="logo-box">
            <div class="logo-icon"><i class="bi bi-shield-check"></i></div>
            <div>
                <div class="logo-title">CryptoCash <span class="badge">v2.6 QUANT CORE</span></div>
                <small style="color: var(--text-secondary); font-size: 11px;">موتور معاملاتی نهادی | مدل کارمزد واقعی، TP دو پله‌ای و فیوز محافظتی پایدار</small>
            </div>
        </div>
        <div style="display: flex; gap: 10px; align-items: center;">
            <button onclick="toggleTrading()" id="circuit-btn" class="btn-action btn-danger">
                <i class="bi bi-power"></i> <span id="circuit-text">سوئیچ اضطراری مدار</span>
            </button>
            <a href="/download-db" class="btn-action"><i class="bi bi-database-down"></i> دانلود مستقیم SQLite</a>
            <span class="badge" style="background: rgba(0, 245, 160, 0.1); border-color: var(--accent-green);">ONLINE 24/7</span>
        </div>
    </div>

    <!-- ۴ کارت شاخص‌های اصلی عملکردی -->
    <div class="top-metrics">
        <div class="metric-card">
            <div class="metric-title">ارزش کل حساب (Equity) <i class="bi bi-wallet2"></i></div>
            <div class="metric-value" id="val-equity">$1,000.00</div>
            <div class="metric-sub" style="color: var(--text-secondary);">موجودی نقد آزاد: <strong id="val-cash" style="color: var(--accent-green);">$1,000.00</strong></div>
        </div>
        <div class="metric-card">
            <div class="metric-title">نرخ برد سود خالص (Net WinRate) <i class="bi bi-trophy"></i></div>
            <div class="metric-value" id="val-winrate">0.0%</div>
            <div class="metric-sub" id="val-trades" style="color: var(--text-secondary);">از ۰ معامله بسته شده</div>
        </div>
        <div class="metric-card">
            <div class="metric-title">فیوز افت روزانه (Daily DD Guard) <i class="bi bi-shield-lock"></i></div>
            <div class="metric-value" id="val-dd" style="color: var(--accent-green);">0.00%</div>
            <div class="metric-sub" style="color: var(--text-secondary);">سقف مجاز پراپ: ۴.۰٪</div>
        </div>
        <div class="metric-card">
            <div class="metric-title">شاخص سنتیمنت (Fear & Greed) <i class="bi bi-fire"></i></div>
            <div class="metric-value" id="val-fng" style="color: var(--accent-yellow);">--</div>
            <div class="metric-sub" style="color: var(--text-secondary);">فاز روانشناسی بازار</div>
        </div>
    </div>

    <div class="main-grid">
        <!-- جدول رادار ۱۰ نماد و امتیاز سیگنال بر مبنای کندل بسته‌شده -->
        <div class="card" style="margin-bottom: 0;">
            <div class="card-header">
                <div class="card-title"><i class="bi bi-radar" style="color: var(--accent-green);"></i> رادار چندلایه مارکت و امتیاز آمادگی ورود (Signal Score 0-5)</div>
                <small style="color: var(--text-secondary);">ارزیابی روی کندل بسته‌شده (iloc[-2])</small>
            </div>
            <div style="overflow-x: auto;">
                <table>
                    <thead>
                        <tr>
                            <th>نماد</th>
                            <th>قیمت لحظه‌ای</th>
                            <th>روند ۴ ساعته</th>
                            <th>RSI</th>
                            <th>نسبت حجم</th>
                            <th>امتیاز آمادگی</th>
                            <th>وضعیت و موانع ورود</th>
                        </tr>
                    </thead>
                    <tbody id="radar-tbody">
                        <tr><td colspan="7" style="text-align: center; color: var(--text-secondary); padding: 25px;">در حال دریافت اطلاعات ۱۰ نماد...</td></tr>
                    </tbody>
                </table>
            </div>
        </div>

        <!-- مانیتور لاگ زنده سیستم -->
        <div class="card" style="margin-bottom: 0;">
            <div class="card-header">
                <div class="card-title"><i class="bi bi-terminal" style="color: var(--accent-cyan);"></i> مانیتورینگ تصمیمات بات (Live Feed)</div>
                <div class="badge" style="color: var(--accent-cyan);">ACTIVE FEED</div>
            </div>
            <div class="live-feed-box" id="live-feed-box">
                <div style="color: var(--text-secondary);">در حال همگام‌سازی لاگ‌های زنده...</div>
            </div>
        </div>
    </div>

    <!-- پوزیشن‌های فعال در حال مدیریت (Active Tickets) -->
    <div class="card">
        <div class="card-header">
            <div class="card-title"><i class="bi bi-ticket-perforated" style="color: var(--accent-green);"></i> پوزیشن‌های فعال در حال مدیریت (Active Tickets)</div>
            <small style="color: var(--text-secondary);">مدیریت دو مرحله‌ای TP1 (خروج ۵۰٪ + ریسک‌فری) و TP2 (تارگت 2R)</small>
        </div>
        <div id="positions-container">
            <div style="text-align: center; color: var(--text-secondary); padding: 20px;">در حال حاضر هیچ پوزیشن بازی وجود ندارد (سیستم در حالت رصد کامل است).</div>
        </div>
    </div>

    <!-- جدول شفاف لاگر NO-TRADE -->
    <div class="card">
        <div class="card-header">
            <div class="card-title"><i class="bi bi-journal-check" style="color: var(--accent-yellow);"></i> آخرین ارزیابی فیلترها (NO-TRADE Logger Snapshot)</div>
            <small style="color: var(--text-secondary);">ثبت پایدار در جدول decisions دیتابیس</small>
        </div>
        <div style="overflow-x: auto;">
            <table>
                <thead>
                    <tr>
                        <th>زمان</th>
                        <th>نماد</th>
                        <th>قیمت لحظه‌ای</th>
                        <th>امتیاز</th>
                        <th>Trend (EMA200)</th>
                        <th>RSI</th>
                        <th>SMA Cross</th>
                        <th>نسبت حجم</th>
                        <th>سنتیمنت</th>
                        <th>فیلترهای ناموفق و مانع ورود</th>
                    </tr>
                </thead>
                <tbody id="decisions-tbody">
                    <tr><td colspan="10" style="text-align: center; color: var(--text-secondary); padding: 20px;">در حال بارگذاری لاگر تصمیمات...</td></tr>
                </tbody>
            </table>
        </div>
    </div>

    <!-- ژورنال حسابرسی معاملات بسته شده با سود خالص و کارمزد -->
    <div class="card">
        <div class="card-header">
            <div class="card-title"><i class="bi bi-receipt" style="color: var(--accent-cyan);"></i> ژورنال حسابرسی ۳۶۰ درجه معاملات بسته شده (Audit Ledger)</div>
            <small style="color: var(--text-secondary);">محاسبه دقیق با کارمزد تیکر کوکوین (0.1%) و لغزش قیمت (Slippage)</small>
        </div>
        <div style="overflow-x: auto;">
            <table>
                <thead>
                    <tr>
                        <th>نماد</th>
                        <th>قیمت ورود</th>
                        <th>قیمت خروج</th>
                        <th>حجم</th>
                        <th>سود ناخالص</th>
                        <th>کل کارمزد</th>
                        <th>سود خالص (Net PnL)</th>
                        <th>بازدهی</th>
                        <th>R:R</th>
                        <th>علت خروج</th>
                        <th>زمان خروج</th>
                    </tr>
                </thead>
                <tbody id="trades-tbody">
                    <tr><td colspan="11" style="text-align: center; color: var(--text-secondary); padding: 20px;">هنوز معامله بسته‌شده‌ای در ژورنال ثبت نشده است.</td></tr>
                </tbody>
            </table>
        </div>
    </div>

    <script>
        function updateTelemetry() {
            fetch('/api/telemetry')
                .then(r => r.json())
                .then(data => {
                    // بروزرسانی کارت‌های بالایی
                    document.getElementById('val-equity').innerText = '$' + Number(data.equity).toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 2});
                    document.getElementById('val-cash').innerText = '$' + Number(data.cash).toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 2});
                    document.getElementById('val-winrate').innerText = data.win_rate + '%';
                    document.getElementById('val-trades').innerText = 'از ' + data.total_trades + ' معامله بسته شده';
                    document.getElementById('val-dd').innerText = Number(data.dd_pct).toFixed(2) + '%';
                    document.getElementById('val-fng').innerText = data.fng;

                    // بروزرسانی دکمه قطع اضطراری مدار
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
                            statusHtml = '<span class="badge" style="background: var(--accent-green); color: #000;">سیگنال قطعی ورود</span>';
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

                    // بروزرسانی پوزیشن‌های باز
                    let posBox = document.getElementById('positions-container');
                    if (data.positions.length === 0) {
                        posBox.innerHTML = '<div style="text-align: center; color: var(--text-secondary); padding: 20px;">در حال حاضر هیچ پوزیشن بازی وجود ندارد (سیستم در حالت رصد کامل است).</div>';
                    } else {
                        let posHtml = '';
                        data.positions.forEach(p => {
                            let tp1Text = p.tp1_hit ? '<span style="color: var(--accent-green);">تاچ شد (استاپ در Break-Even)</span>' : '$' + Number(p.tp1).toLocaleString('en-US', {minimumFractionDigits: 2});
                            posHtml += `
                                <div class="pos-card">
                                    <div class="pos-header">
                                        <span>${p.symbol}</span>
                                        <span class="badge">حجم: ${p.amount.toFixed(4)}</span>
                                    </div>
                                    <div class="pos-grid">
                                        <span>قیمت ورود: <strong>$${Number(p.entry_price).toLocaleString('en-US', {minimumFractionDigits: 2})}</strong></span>
                                        <span>حد ضرر ATR: <strong style="color: var(--accent-red);">$${Number(p.stop_loss).toLocaleString('en-US', {minimumFractionDigits: 2})}</strong></span>
                                        <span>تارگت اول (1R): <strong>${tp1Text}</strong></span>
                                        <span>تارگت دوم (2R): <strong style="color: var(--accent-green);">$${Number(p.tp2).toLocaleString('en-US', {minimumFractionDigits: 2})}</strong></span>
                                        <span>ریسک اولیه معامله: <strong>$${Number(p.risk_amount).toFixed(2)}</strong></span>
                                        <span>زمان ورود: <strong>${p.entry_time.split(' ')[1]}</strong></span>
                                    </div>
                                </div>
                            `;
                        });
                        posBox.innerHTML = posHtml;
                    }

                    // بروزرسانی لاگ زنده سیستم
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

                    // بروزرسانی ژورنال معاملات بسته شده با سود خالص
                    let trHtml = '';
                    data.trades.forEach(t => {
                        let isWin = t.net_pnl > 0;
                        let colorClass = isWin ? 'var(--accent-green)' : 'var(--accent-red)';
                        trHtml += `
                            <tr>
                                <td><strong>${t.symbol}</strong></td>
                                <td>$${Number(t.entry_price).toLocaleString('en-US', {minimumFractionDigits: 2})}</td>
                                <td>$${Number(t.exit_price).toLocaleString('en-US', {minimumFractionDigits: 2})}</td>
                                <td>${Number(t.amount).toFixed(4)}</td>
                                <td>$${Number(t.gross_pnl).toFixed(2)}</td>
                                <td style="color: var(--accent-yellow);">$${Number(t.total_fee).toFixed(2)}</td>
                                <td style="color: ${colorClass}; font-weight: bold;">$${Number(t.net_pnl).toFixed(2)}</td>
                                <td style="color: ${colorClass};">${Number(t.pnl_percent).toFixed(2)}%</td>
                                <td>${t.rr_ratio}R</td>
                                <td><span style="font-size: 11px; color: var(--text-secondary);">${t.exit_reason}</span></td>
                                <td>${t.exit_time.split(' ')[1] || t.exit_time}</td>
                            </tr>
                        `;
                    });
                    if (data.trades.length > 0) {
                        document.getElementById('trades-tbody').innerHTML = trHtml;
                    }
                })
                .catch(err => console.log('Telemetry poll error:', err));
        }

        function toggleTrading() {
            fetch('/api/toggle-trading', { method: 'POST' })
                .then(r => r.json())
                .then(() => updateTelemetry());
        }

        updateTelemetry();
        setInterval(updateTelemetry, 3500);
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

    # ۱. خواندن اطلاعات مالی و وضعیت مدار
    cur.execute('SELECT cash_balance, balance, trading_enabled, daily_start_equity FROM wallet WHERE id = 1')
    w_row = cur.fetchone()
    cash = float(w_row['cash_balance']) if w_row and w_row['cash_balance'] else 1000.0
    equity = float(w_row['balance']) if w_row and w_row['balance'] else 1000.0
    trading_enabled = bool(w_row['trading_enabled']) if w_row else True
    start_eq = float(w_row['daily_start_equity']) if w_row and w_row['daily_start_equity'] else 1000.0

    dd_pct = max(0.0, ((start_eq - equity) / (start_eq + 1e-9)) * 100)

    # ۲. آمار معاملات بر اساس Net PnL
    cur.execute('SELECT * FROM trades ORDER BY id DESC')
    trades = cur.fetchall()
    total_trades = len(trades)
    wins = len([t for t in trades if t['net_pnl'] and t['net_pnl'] > 0])
    win_rate = round((wins / total_trades * 100), 1) if total_trades > 0 else 0.0
    trades_list = [dict(t) for t in trades[:15]]

    # ۳. استخراج پوزیشن‌های باز جاری
    cur.execute('SELECT * FROM positions')
    positions_list = [dict(p) for p in cur.fetchall()]

    # ۴. استخراج وضعیت ۱۰ نماد از جدول decisions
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

    # ۵. استخراج ۲۰ رویداد آخر به عنوان Live Feed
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

    decisions_list = [dict(d) for d in recent_events[:10]]

    conn.close()
    fng = fetch_fng()

    return jsonify({
        'cash': cash,
        'equity': equity,
        'dd_pct': dd_pct,
        'trading_enabled': trading_enabled,
        'total_trades': total_trades,
        'win_rate': win_rate,
        'fng': fng,
        'radar': radar_data,
        'feed': feed_data,
        'positions': positions_list,
        'trades': trades_list,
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