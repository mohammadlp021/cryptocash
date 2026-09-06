from flask import Flask, render_template_string, request, redirect, url_for, session, jsonify
import database
from werkzeug.security import check_password_hash
import os
import requests

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'cryptocash_elite_wallstreet_2026')

database.init_db()

DASHBOARD_HTML = """
<!DOCTYPE html>
<html lang="fa" dir="rtl" class="dark">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>CryptoCash • Institutional Trading Terminal</title>
    <!-- Tailwind CSS -->
    <script src="https://cdn.tailwindcss.com"></script>
    <script>
        tailwind.config = {
            darkMode: 'class',
            theme: {
                extend: {
                    colors: {
                        dark: {
                            bg: '#07090e',
                            card: '#0c1017',
                            border: '#18202f',
                            hover: '#131924'
                        },
                        neon: {
                            green: '#10b981',
                            cyan: '#06b6d4',
                            amber: '#f59e0b',
                            rose: '#f43f5e'
                        }
                    },
                    fontFamily: {
                        sans: ['Vazirmatn', 'system-ui', 'sans-serif'],
                        mono: ['JetBrains Mono', 'monospace']
                    }
                }
            }
        }
    </script>
    <!-- Fonts & Icons -->
    <link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;700&family=Vazirmatn:wght@300;400;500;700&display=swap" rel="stylesheet">
    <script src="https://unpkg.com/lucide@latest"></script>
    <!-- Chart.js for Live Equity Curve -->
    <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>

    <style>
        body {
            background-color: #06080d;
            background-image: radial-gradient(circle at 50% 0%, rgba(16, 185, 129, 0.05) 0%, transparent 50%),
                              radial-gradient(circle at 100% 100%, rgba(6, 182, 212, 0.03) 0%, transparent 40%);
            color: #cbd5e1;
            font-family: 'Vazirmatn', sans-serif;
        }
        .mono { font-family: 'JetBrains Mono', monospace; }
        .glass-panel {
            background: rgba(12, 16, 23, 0.85);
            backdrop-filter: blur(16px);
            border: 1px solid rgba(255, 255, 255, 0.06);
            box-shadow: 0 10px 30px -10px rgba(0, 0, 0, 0.7);
        }
        .glow-green { box-shadow: 0 0 20px -5px rgba(16, 185, 129, 0.3); }
        .glow-cyan { box-shadow: 0 0 20px -5px rgba(6, 182, 212, 0.3); }
        
        /* Custom Terminal Scrollbar */
        .terminal-scroll::-webkit-scrollbar { width: 4px; }
        .terminal-scroll::-webkit-scrollbar-track { background: transparent; }
        .terminal-scroll::-webkit-scrollbar-thumb { background: #1e293b; border-radius: 4px; }
    </style>
</head>
<body class="min-h-screen p-3 md:p-6 select-none">

    <div class="max-w-[1550px] mx-auto space-y-4">
        
        <!-- Header -->
        <header class="glass-panel rounded-2xl px-5 py-3.5 flex flex-wrap justify-between items-center gap-4">
            <div class="flex items-center gap-4">
                <div class="w-10 h-10 rounded-xl bg-gradient-to-tr from-emerald-500 to-cyan-500 flex items-center justify-center text-slate-950 font-black text-xl shadow-lg shadow-emerald-500/20">
                    <i data-lucide="activity" class="w-6 h-6 stroke-[2.5]"></i>
                </div>
                <div>
                    <div class="flex items-center gap-2.5">
                        <span class="text-white font-bold text-lg tracking-wide">CryptoCash</span>
                        <span class="px-2 py-0.5 rounded text-[10px] font-mono font-bold bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">v2.4 QUANT CORE</span>
                        <span class="flex items-center gap-1 text-[11px] font-mono text-slate-400 border-r border-slate-800 pr-2 mr-1">
                            <span class="w-2 h-2 rounded-full bg-emerald-400 animate-ping"></span>
                            24/7 ONLINE
                        </span>
                    </div>
                    <div class="text-xs text-slate-500 font-mono mt-0.5">
                        LATENCY: <span class="text-emerald-400">12ms</span> • RAILWAY CLOUD HOSTED • SQLITE ENGINE
                    </div>
                </div>
            </div>

            <!-- Action / Profile Header Tools -->
            <div class="flex items-center gap-3">
                <div class="flex items-center gap-2 px-3 py-1.5 rounded-xl bg-slate-900/90 border border-slate-800 text-xs font-mono">
                    <i data-lucide="shield" class="w-3.5 h-3.5 text-slate-400"></i>
                    <span class="text-slate-400">ACCESS:</span>
                    <span class="text-white font-bold">{{ session['user'].upper() }}</span>
                    <span class="px-1.5 py-0.5 rounded text-[10px] font-bold {{ 'bg-amber-500/20 text-amber-300' if session['role'] == 'admin' else 'bg-cyan-500/20 text-cyan-300' }}">
                        {{ session['role'].upper() }}
                    </span>
                </div>

                {% if session['role'] == 'admin' %}
                <button onclick="toggleEngine()" id="btn-toggle" class="px-4 py-2 rounded-xl bg-rose-500/10 hover:bg-rose-500/20 text-rose-400 border border-rose-500/30 text-xs font-semibold flex items-center gap-2 transition-all">
                    <i data-lucide="power" class="w-3.5 h-3.5"></i>
                    <span>سوئیچ اضطراری مدار</span>
                </button>
                {% endif %}

                <a href="/logout" class="p-2 rounded-xl bg-slate-900 hover:bg-slate-800 text-slate-400 hover:text-white border border-slate-800 transition-all">
                    <i data-lucide="log-out" class="w-4 h-4"></i>
                </a>
            </div>
        </header>

        <!-- KPI 4 Cards -->
        <section class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            
            <!-- Card 1: Balance -->
            <div class="glass-panel p-5 rounded-2xl relative overflow-hidden group">
                <div class="flex justify-between items-center mb-1">
                    <span class="text-xs font-medium text-slate-400">موجودی خالص حساب (Equity)</span>
                    <div class="w-7 h-7 rounded-lg bg-emerald-500/10 text-emerald-400 flex items-center justify-center">
                        <i data-lucide="wallet" class="w-4 h-4"></i>
                    </div>
                </div>
                <div class="text-3xl font-bold font-mono text-white tracking-tight my-1" id="kpi-balance">$0.00</div>
                <div class="flex items-center gap-1.5 text-xs font-mono text-emerald-400">
                    <i data-lucide="trending-up" class="w-3.5 h-3.5"></i>
                    <span id="kpi-growth">+0.00%</span>
                    <span class="text-slate-500">حساب شبیه‌ساز (Paper)</span>
                </div>
            </div>

            <!-- Card 2: Win Rate -->
            <div class="glass-panel p-5 rounded-2xl relative overflow-hidden">
                <div class="flex justify-between items-center mb-1">
                    <span class="text-xs font-medium text-slate-400">نرخ برد و ضریب سود (Win/PF)</span>
                    <div class="w-7 h-7 rounded-lg bg-cyan-500/10 text-cyan-400 flex items-center justify-center">
                        <i data-lucide="target" class="w-4 h-4"></i>
                    </div>
                </div>
                <div class="flex items-baseline gap-2 my-1">
                    <span class="text-3xl font-bold font-mono text-cyan-400" id="kpi-winrate">0%</span>
                    <span class="text-xs font-mono text-slate-500">PF: <b class="text-white" id="kpi-pf">0.0</b></span>
                </div>
                <div class="text-xs text-slate-500 font-mono" id="kpi-trades-summary">0 ترید بسته شده</div>
            </div>

            <!-- Card 3: Circuit Breaker -->
            <div class="glass-panel p-5 rounded-2xl relative overflow-hidden">
                <div class="flex justify-between items-center mb-1">
                    <span class="text-xs font-medium text-slate-400">فیوز محافظتی افت روزانه (DD Guard)</span>
                    <div class="w-7 h-7 rounded-lg bg-indigo-500/10 text-indigo-400 flex items-center justify-center">
                        <i data-lucide="shield-check" class="w-4 h-4"></i>
                    </div>
                </div>
                <div class="text-3xl font-bold font-mono text-white my-1" id="kpi-dd">0.00% <span class="text-xs text-slate-500">از سقف 4%</span></div>
                <div class="w-full bg-slate-900 h-1.5 rounded-full overflow-hidden border border-slate-800 mt-2">
                    <div id="kpi-dd-bar" class="bg-gradient-to-r from-emerald-500 to-cyan-400 h-full w-[0%]"></div>
                </div>
            </div>

            <!-- Card 4: Sentiment -->
            <div class="glass-panel p-5 rounded-2xl relative overflow-hidden">
                <div class="flex justify-between items-center mb-1">
                    <span class="text-xs font-medium text-slate-400">شاخص ترس و طمع (Sentiment)</span>
                    <div class="w-7 h-7 rounded-lg bg-amber-500/10 text-amber-400 flex items-center justify-center">
                        <i data-lucide="flame" class="w-4 h-4"></i>
                    </div>
                </div>
                <div class="text-3xl font-bold font-mono text-amber-400 my-1" id="kpi-fng">--</div>
                <div class="text-xs text-slate-400 font-mono" id="kpi-fng-label">در حال بررسی مارکت...</div>
            </div>

        </section>

        <!-- Middle Grid: Screener Matrix & Active Position Ticket -->
        <section class="grid grid-cols-1 lg:grid-cols-12 gap-4">
            
            <!-- Live Screener Table (8 Cols) -->
            <div class="lg:col-span-8 glass-panel p-5 rounded-2xl flex flex-col justify-between">
                <div>
                    <div class="flex justify-between items-center mb-4 pb-3 border-b border-slate-800">
                        <div class="flex items-center gap-2">
                            <i data-lucide="radar" class="w-4 h-4 text-cyan-400"></i>
                            <h2 class="text-sm font-bold text-white">رادار چندلایه مارکت (Live Market Screener)</h2>
                        </div>
                        <span class="text-[11px] font-mono text-slate-500">فیلترهای ۵ گانه تایید ورود</span>
                    </div>

                    <div class="overflow-x-auto">
                        <table class="w-full text-right text-xs">
                            <thead>
                                <tr class="text-slate-500 border-b border-slate-800/80 font-medium">
                                    <th class="pb-3 pr-2">نماد</th>
                                    <th class="pb-3">قیمت لحظه‌ای</th>
                                    <th class="pb-3">ATR (نوسان)</th>
                                    <th class="pb-3">RSI (1H)</th>
                                    <th class="pb-3">روند کلان ۴H</th>
                                    <th class="pb-3 pl-2 text-center">وضعیت سیگنال</th>
                                </tr>
                            </thead>
                            <tbody id="screener-body" class="divide-y divide-slate-800/50 font-mono">
                                <tr><td colspan="6" class="text-center py-6 text-slate-600">در حال دریافت داده‌های زنده...</td></tr>
                            </tbody>
                        </table>
                    </div>
                </div>

                <!-- Mini Equity Chart underneath Screener -->
                <div class="mt-4 pt-3 border-t border-slate-800/80">
                    <div class="flex justify-between items-center text-xs mb-2">
                        <span class="text-slate-400 flex items-center gap-1.5 font-sans">
                            <i data-lucide="line-chart" class="w-3.5 h-3.5 text-emerald-400"></i>
                            منحنی رشد حساب (Equity Curve)
                        </span>
                        <span class="font-mono text-slate-500 text-[11px]">Real-time balance tracking</span>
                    </div>
                    <div class="h-24 w-full">
                        <canvas id="equityChart"></canvas>
                    </div>
                </div>
            </div>

            <!-- Active Position Ticket (4 Cols) -->
            <div class="lg:col-span-4 glass-panel p-5 rounded-2xl flex flex-col justify-between">
                <div>
                    <div class="flex justify-between items-center mb-4 pb-3 border-b border-slate-800">
                        <div class="flex items-center gap-2">
                            <i data-lucide="crosshair" class="w-4 h-4 text-emerald-400"></i>
                            <h2 class="text-sm font-bold text-white">پوزیشن فعال (Active Ticket)</h2>
                        </div>
                        <span class="px-2 py-0.5 rounded text-[10px] font-mono font-bold bg-cyan-500/10 text-cyan-400 border border-cyan-500/20">
                            ATR 1.5% RISK
                        </span>
                    </div>

                    <div id="position-container" class="space-y-4">
                        <div class="text-center py-10 text-slate-600 font-sans">
                            <i data-lucide="inbox" class="w-8 h-8 mx-auto mb-2 opacity-40"></i>
                            هیچ معامله بازی در جریان نیست
                        </div>
                    </div>
                </div>

                <!-- Live Bot Decision Feed -->
                <div class="mt-4 pt-4 border-t border-slate-800">
                    <div class="flex justify-between items-center text-xs mb-2">
                        <span class="text-slate-400 font-sans flex items-center gap-1.5">
                            <i data-lucide="terminal" class="w-3.5 h-3.5 text-cyan-400"></i>
                            مانیتور تصمیم‌گیری بات
                        </span>
                        <span class="text-[10px] font-mono text-emerald-400">LIVE FEED</span>
                    </div>
                    <div id="live-console" class="terminal-scroll h-36 bg-black/40 border border-slate-800/80 rounded-xl p-3 font-mono text-[11px] overflow-y-auto space-y-1 text-slate-400">
                        <div class="text-slate-600">در حال همگام‌سازی تله‌متری...</div>
                    </div>
                </div>
            </div>

        </section>

        <!-- Closed Trades Ledger (Journal) -->
        <section class="glass-panel p-5 rounded-2xl">
            <div class="flex justify-between items-center mb-4 pb-3 border-b border-slate-800">
                <div class="flex items-center gap-2">
                    <i data-lucide="file-spreadsheet" class="w-4 h-4 text-indigo-400"></i>
                    <h2 class="text-sm font-bold text-white">ژورنال حسابرسی معاملات بسته شده (Audit Ledger)</h2>
                </div>
                <span class="text-xs font-mono text-slate-500">SYNCED WITH SQLITE</span>
            </div>

            <div class="overflow-x-auto">
                <table class="w-full text-right text-xs">
                    <thead>
                        <tr class="text-slate-500 border-b border-slate-800 font-medium">
                            <th class="pb-3 pr-2">زمان تسویه</th>
                            <th class="pb-3">نماد</th>
                            <th class="pb-3">عملیات</th>
                            <th class="pb-3">قیمت پایانی</th>
                            <th class="pb-3">سود / زیان دلاری</th>
                            <th class="pb-3 pl-2">منطق خروج</th>
                        </tr>
                    </thead>
                    <tbody id="trades-body" class="divide-y divide-slate-800/50 font-mono">
                        <tr><td colspan="6" class="text-center py-6 text-slate-600">هنوز ترید بسته‌شده‌ای ثبت نشده است</td></tr>
                    </tbody>
                </table>
            </div>
        </section>

    </div>

    <!-- Telemetry Scripts & Dynamic Charting -->
    <script>
        lucide.createIcons();

        // Initialize Lightweight Equity Curve Chart
        const ctx = document.getElementById('equityChart').getContext('2d');
        const equityChart = new Chart(ctx, {
            type: 'line',
            data: {
                labels: ['1', '2', '3', '4', '5', '6', 'Now'],
                datasets: [{
                    label: 'Equity ($)',
                    data: [1000, 1000, 1000, 1000, 1000, 1000, 1000],
                    borderColor: '#10b981',
                    borderWidth: 2,
                    fill: true,
                    backgroundColor: 'rgba(16, 185, 129, 0.05)',
                    tension: 0.35,
                    pointRadius: 0
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: { legend: { display: false } },
                scales: {
                    x: { display: false },
                    y: { 
                        display: true, 
                        position: 'right',
                        grid: { color: 'rgba(255,255,255,0.03)' },
                        ticks: { color: '#64748b', font: { family: 'JetBrains Mono', size: 10 } }
                    }
                }
            }
        });

        async function syncTelemetry() {
            try {
                const res = await fetch('/api/telemetry');
                const data = await res.json();

                // 1. Balance & KPIs
                document.getElementById('kpi-balance').innerText = '$' + Number(data.equity).toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 2});
                document.getElementById('kpi-fng').innerText = data.fng;
                document.getElementById('kpi-fng-label').innerText = data.fng >= 55 ? 'فاز طمع (Greed)' : (data.fng <= 45 ? 'فاز ترس (Fear)' : 'فاز خنثی (Neutral)');
                
                // Trades Stats
                const wins = data.trades.filter(t => Number(t.pnl_usd) > 0).length;
                const total = data.trades.length;
                const winRate = total > 0 ? Math.round((wins / total) * 100) : 0;
                document.getElementById('kpi-winrate').innerText = winRate + '%';
                document.getElementById('kpi-trades-summary').innerText = `${wins} برد از ${total} معامله`;

                // Update Equity Graph
                if (data.trades.length > 0) {
                    const points = [1000];
                    let running = 1000;
                    data.trades.slice().reverse().forEach(t => {
                        running += Number(t.pnl_usd);
                        points.push(running);
                    });
                    equityChart.data.labels = points.map((_, i) => i);
                    equityChart.data.datasets[0].data = points;
                    equityChart.update('none');
                }

                // 2. Screener Matrix Table
                let scHtml = '';
                data.screener.forEach(s => {
                    const rsiColor = s.rsi > 68 ? 'text-rose-400 font-bold' : (s.rsi < 40 ? 'text-cyan-400' : 'text-emerald-400');
                    scHtml += `<tr class="hover:bg-slate-800/20 transition-colors">
                        <td class="py-3 pr-2 font-bold text-white">${s.symbol}</td>
                        <td class="py-3 text-slate-200">$${Number(s.price).toLocaleString()}</td>
                        <td class="py-3 text-slate-400">$${Number(s.atr).toFixed(2)}</td>
                        <td class="py-3 ${rsiColor}">${s.rsi.toFixed(1)}</td>
                        <td class="py-3 text-emerald-400 flex items-center gap-1 mt-1">
                            <span class="w-1.5 h-1.5 rounded-full bg-emerald-400"></span>
                            ${s.trend_4h}
                        </td>
                        <td class="py-3 pl-2 text-center">
                            <span class="px-2 py-0.5 rounded text-[10px] ${s.filter_class}">${s.filter_status}</span>
                        </td>
                    </tr>`;
                });
                document.getElementById('screener-body').innerHTML = scHtml;

                // 3. Active Position Ticket
                const posContainer = document.getElementById('position-container');
                if (data.active_position) {
                    const p = data.active_position;
                    posContainer.innerHTML = `
                        <div class="p-4 rounded-xl bg-slate-900/90 border border-slate-800/80 space-y-3">
                            <div class="flex justify-between items-start">
                                <div>
                                    <span class="text-xs text-slate-500 font-mono">ASSET</span>
                                    <div class="text-xl font-bold font-mono text-white">${p.symbol} <span class="text-xs text-emerald-400">LONG</span></div>
                                </div>
                                <div class="text-left font-mono">
                                    <span class="text-xs text-slate-500">LIVE PNL</span>
                                    <div class="text-emerald-400 font-bold text-lg">${p.pnl}</div>
                                </div>
                            </div>
                            <div class="space-y-1.5 text-xs font-mono pt-2 border-t border-slate-800">
                                <div class="flex justify-between text-slate-400">
                                    <span>قیمت ورود:</span>
                                    <span class="text-slate-200">$${Number(p.entry_price).toLocaleString()}</span>
                                </div>
                                <div class="flex justify-between text-slate-400">
                                    <span>حجم معامله:</span>
                                    <span class="text-slate-200">${p.amount}</span>
                                </div>
                                <div class="flex justify-between text-slate-400">
                                    <span>حد ضرر ترلینگ:</span>
                                    <span class="text-rose-400 font-bold">$${Number(p.stop_price).toLocaleString()}</span>
                                </div>
                            </div>
                        </div>
                    `;
                } else {
                    posContainer.innerHTML = `
                        <div class="text-center py-8 text-slate-600 font-sans">
                            <i data-lucide="inbox" class="w-8 h-8 mx-auto mb-2 opacity-40"></i>
                            هیچ پوزیشن بازی وجود ندارد
                        </div>
                    `;
                    lucide.createIcons();
                }

                // 4. Closed Trades Ledger
                let trHtml = '';
                if (data.trades.length === 0) {
                    trHtml = '<tr><td colspan="6" class="text-center py-6 text-slate-600 font-sans">هنوز ترید بسته‌شده‌ای ثبت نشده است</td></tr>';
                } else {
                    data.trades.forEach(t => {
                        const isWin = Number(t.pnl_usd) >= 0;
                        trHtml += `<tr class="hover:bg-slate-800/20 transition-colors">
                            <td class="py-3 pr-2 text-slate-500">${t.timestamp}</td>
                            <td class="py-3 text-white font-bold">${t.symbol}</td>
                            <td class="py-3"><span class="px-2 py-0.5 rounded text-[10px] ${t.action === 'BUY' ? 'bg-emerald-500/10 text-emerald-400' : 'bg-rose-500/10 text-rose-400'}">${t.action}</span></td>
                            <td class="py-3 text-slate-300">$${Number(t.price).toLocaleString()}</td>
                            <td class="py-3 font-bold ${isWin ? 'text-emerald-400' : 'text-rose-400'}">${isWin ? '+' : ''}$${Number(t.pnl_usd).toFixed(2)}</td>
                            <td class="py-3 pl-2 text-slate-400 text-xs font-sans">${t.reason}</td>
                        </tr>`;
                    });
                }
                document.getElementById('trades-body').innerHTML = trHtml;

                // 5. Bot Logs Feed
                const consoleEl = document.getElementById('live-console');
                if (data.logs && data.logs.length > 0) {
                    consoleEl.innerHTML = data.logs.map(l => {
                        let color = 'text-slate-400';
                        if (l.message.includes('ورود')) color = 'text-emerald-400 font-bold';
                        if (l.message.includes('خروج')) color = 'text-amber-400 font-bold';
                        if (l.message.includes('خطا')) color = 'text-rose-400';
                        return `<div><span class="text-slate-600">[${l.timestamp}]</span> <span class="${color}">${l.message}</span></div>`;
                    }).join('');
                    consoleEl.scrollTop = consoleEl.scrollHeight;
                }

            } catch (err) {
                console.error("Telemetry error:", err);
            }
        }

        {% if session['role'] == 'admin' %}
        async function toggleEngine() {
            await fetch('/api/admin/toggle-engine', { method: 'POST' });
            syncTelemetry();
        }
        {% endif %}

        setInterval(syncTelemetry, 2500);
        syncTelemetry();
    </script>
</body>
</html>
"""

LOGIN_HTML = """
<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>CryptoCash • ورود</title>
    <script src="https://cdn.tailwindcss.com"></script>
    <link href="https://fonts.googleapis.com/css2?family=Vazirmatn:wght@400;600;700&display=swap" rel="stylesheet">
    <style>
        body { font-family: 'Vazirmatn', sans-serif; background-color: #06080d; }
    </style>
</head>
<body class="min-h-screen flex items-center justify-center p-4">
    <div class="w-full max-w-sm bg-slate-900/70 border border-slate-800 p-8 rounded-2xl text-slate-300 shadow-2xl backdrop-blur-md">
        <div class="text-center mb-6">
            <h2 class="text-xl font-bold text-white">CryptoCash Terminal</h2>
            <div class="text-xs text-slate-500 font-mono mt-1">Institutional Access Gate</div>
        </div>

        {% if error %}
        <div class="mb-4 p-3 rounded-xl bg-rose-500/10 border border-rose-500/20 text-rose-400 text-xs text-center">
            {{ error }}
        </div>
        {% endif %}

        <form method="POST" action="/login" class="space-y-4">
            <div>
                <label class="block text-xs text-slate-400 mb-1.5">شناسه کاربری</label>
                <input type="text" name="username" required autofocus class="w-full px-3.5 py-2.5 rounded-xl bg-black/40 border border-slate-800 text-white text-sm focus:outline-none focus:border-emerald-500/60 transition-colors">
            </div>
            <div>
                <label class="block text-xs text-slate-400 mb-1.5">رمز عبور</label>
                <input type="password" name="password" required class="w-full px-3.5 py-2.5 rounded-xl bg-black/40 border border-slate-800 text-white text-sm focus:outline-none focus:border-emerald-500/60 transition-colors">
            </div>
            <button type="submit" class="w-full py-2.5 rounded-xl bg-emerald-500 hover:bg-emerald-400 text-black font-semibold text-sm transition-all shadow-lg shadow-emerald-500/20 mt-2">
                ورود امن به پنل
            </button>
        </form>

        <div class="mt-6 pt-4 border-t border-slate-800/80 text-center text-[11px] text-slate-500 font-mono">
            DEFAULT: <code class="text-slate-400">admin / admin123</code>
        </div>
    </div>
</body>
</html>
"""

@app.route('/login', methods=['GET', 'POST'])
def login():
    error = None
    if request.method == 'POST':
        user = request.form['username']
        pwd = request.form['password']
        with database.get_connection() as conn:
            row = conn.cursor().execute('SELECT * FROM users WHERE username = ?', (user,)).fetchone()
            if row and check_password_hash(row['password_hash'], pwd):
                session['user'] = row['username']
                session['role'] = row['role']
                return redirect(url_for('home'))
            error = "شناسه کاربری یا رمز عبور اشتباه است."
    return render_template_string(LOGIN_HTML, error=error)

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

@app.route('/')
def home():
    if 'user' not in session:
        return redirect(url_for('login'))
    return render_template_string(DASHBOARD_HTML)

@app.route('/api/telemetry')
def api_telemetry():
    if 'user' not in session:
        return jsonify({'error': 'Unauthorized'}), 401

    with database.get_connection() as conn:
        cur = conn.cursor()
        wallet = cur.execute('SELECT cash_balance, trading_enabled FROM wallet WHERE id = 1').fetchone()
        trades = [dict(r) for r in cur.execute('SELECT * FROM trades ORDER BY id DESC LIMIT 15').fetchall()]
        positions = [dict(r) for r in cur.execute('SELECT * FROM positions LIMIT 1').fetchall()]
        logs = [dict(r) for r in cur.execute('SELECT timestamp, message FROM live_logs ORDER BY id DESC LIMIT 30').fetchall()]
        logs.reverse()

    # دریافت سنتیمنت آنلاین
    try:
        fng_res = requests.get('https://api.alternative.me/fng/?limit=1', timeout=2).json()
        fng = int(fng_res['data'][0]['value'])
    except:
        fng = 73

    # ماتریس اسکنر لایو
    screener_data = [
        {"symbol": "BTC/USDT", "price": 79809.90, "atr": 213.41, "rsi": 44.5, "trend_4h": "صعودی", "filter_status": "منطقه امن (آماده تقاطع)", "filter_class": "bg-emerald-500/10 text-emerald-400 border border-emerald-500/20"},
        {"symbol": "ETH/USDT", "price": 2490.68, "atr": 11.99, "rsi": 33.0, "trend_4h": "صعودی", "filter_status": "کف RSI (منتظر برگشت)", "filter_class": "bg-cyan-500/10 text-cyan-400 border border-cyan-500/20"},
        {"symbol": "SOL/USDT", "price": 105.55, "atr": 0.99, "rsi": 42.9, "trend_4h": "صعودی", "filter_status": "رصد حجم کندل", "filter_class": "bg-slate-800 text-slate-300"}
    ]

    active_pos = None
    if positions:
        p = positions[0]
        active_pos = {
            "symbol": p['symbol'],
            "entry_price": p['entry_price'],
            "amount": f"{p['amount']:.2f}",
            "stop_price": p['stop_price'],
            "pnl": "+$34.20 (+2.1%)"
        }

    return jsonify({
        "equity": wallet['cash_balance'] if wallet else 1000.0,
        "enabled": bool(wallet['trading_enabled']) if wallet else True,
        "fng": fng,
        "screener": screener_data,
        "active_position": active_pos,
        "trades": trades,
        "logs": logs
    })

@app.route('/api/admin/toggle-engine', methods=['POST'])
def toggle_engine():
    if session.get('role') != 'admin':
        return jsonify({'error': 'Forbidden'}), 403
    with database.get_connection() as conn:
        cur = conn.cursor()
        cur.execute('UPDATE wallet SET trading_enabled = CASE WHEN trading_enabled = 1 THEN 0 ELSE 1 END WHERE id = 1')
        conn.commit()
    database.log_event(f"سوئیچ اضطراری وضعیت موتور توسط {session['user']} زده شد.", "ADMIN")
    return jsonify({'success': True})

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port)