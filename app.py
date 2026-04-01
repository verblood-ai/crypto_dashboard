#!/usr/bin/env python3
"""
Крипто-дашборд для мониторинга заработка
Flask приложение, развернутое в Docker
Читает метрики из DuckDB
"""
import os
import json
import duckdb
from datetime import datetime, timedelta, date
from flask import Flask, render_template, jsonify, send_file
from pathlib import Path

app = Flask(__name__)

# Путь к базе данных (в volume)
DB_PATH = Path('/app/metrics/metrics.duckdb')

def get_db_connection():
    """Возвращает соединение с DuckDB (read-only)"""
    return duckdb.connect(str(DB_PATH), read_only=True)

def get_total_balance_usd(balances_dict):
    """Вычисляет общий баланс в USD"""
    prices = {
        'eth': 3000, 'sepolia': 3000, 'goerli': 3000,
        'bnb': 600, 'bsc_testnet': 600,
        'mon': 0.5, 'monad_testnet': 0.5,
        'bera': 0.8, 'berachain_testnet': 0.8
    }
    total = 0.0
    for network, data in balances_dict.items():
        balance = data.get('balance', 0.0)
        symbol = data.get('symbol', network).lower()
        price = prices.get(symbol, 1.0)
        total += balance * price
    return total

@app.route('/')
def index():
    """Главная страница дашборда"""
    return render_template('index.html')

@app.route('/api/balances')
def api_balances():
    """Текущие балансы по сетям (последний снимок)"""
    conn = get_db_connection()
    result = conn.execute("""
        SELECT network, balance, usd_value
        FROM balances
        WHERE timestamp = (SELECT MAX(timestamp) FROM balances)
    """).fetchall()
    conn.close()

    balances = {}
    total_usd = 0.0
    for network, balance, usd_value in result:
        balances[network] = {'balance': balance, 'usd_value': usd_value}
        total_usd += usd_value

    return jsonify({
        'balances': balances,
        'total_usd': round(total_usd, 2),
        'updated_at': datetime.now().isoformat()
    })

@app.route('/api/history')
def api_history():
    """История total balance за последние 365 дней"""
    conn = get_db_connection()
    result = conn.execute("""
        SELECT date, total_usd
        FROM daily_history
        ORDER BY date
        LIMIT 365
    """).fetchall()
    conn.close()

    history = [{'date': str(d), 'total_usd': usd} for d, usd in result]
    return jsonify({
        'history': history,
        'count': len(history)
    })

@app.route('/api/transactions')
def api_transactions():
    """Последние транзакции (последние 20)"""
    conn = get_db_connection()
    result = conn.execute("""
        SELECT timestamp, tx_hash, network, tx_type, amount, status
        FROM transactions
        ORDER BY timestamp DESC
        LIMIT 20
    """).fetchall()
    conn.close()

    transactions = []
    for ts, tx_hash, network, tx_type, amount, status in result:
        transactions.append({
            'timestamp': ts.isoformat() if ts else None,
            'tx_hash': tx_hash,
            'network': network,
            'type': tx_type,
            'amount': amount,
            'status': status
        })

    return jsonify({
        'transactions': transactions,
        'count': len(transactions)
    })

@app.route('/api/stats')
def api_stats():
    """Статистика: изменение за день и месяц"""
    conn = get_db_connection()
    result = conn.execute("""
        SELECT date, total_usd FROM daily_history
        ORDER BY date
    """).fetchall()
    conn.close()

    if not result:
        return jsonify({
            'daily_change': 0,
            'monthly_change': 0,
            'current_total': 0,
            'updated_at': datetime.now().isoformat()
        })

    # Преобразуем в словарь {date: total_usd}
    history = {d: usd for d, usd in result}

    today = date.today()
    yesterday = today - timedelta(days=1)
    month_ago = today - timedelta(days=30)

    # Получаем значения
    def get_value(d):
        return history.get(d, None)

    today_val = get_value(today)
    if today_val is None and result:
        # Если нет сегодня, берем последнюю доступную
        today_val = result[-1][1]

    yesterday_val = get_value(yesterday)
    month_ago_val = None
    # Ищем ближайшую дату не старше month_ago
    for d in sorted(history.keys(), reverse=True):
        if d <= month_ago:
            month_ago_val = history[d]
            break

    daily_change = (today_val - yesterday_val) if yesterday_val is not None else 0
    monthly_change = (today_val - month_ago_val) if month_ago_val is not None else 0

    return jsonify({
        'daily_change': round(daily_change, 2),
        'monthly_change': round(monthly_change, 2),
        'current_total': round(today_val, 2) if today_val is not None else 0,
        'updated_at': datetime.now().isoformat()
    })

@app.route('/api/status')
def api_status():
    """Статус модулей (последние записи)"""
    conn = get_db_connection()
    # Получаем последний статус по каждому модулю
    result = conn.execute("""
        SELECT module_name, success, details, timestamp
        FROM module_status
        WHERE timestamp = (
            SELECT MAX(timestamp) FROM module_status AS ms2
            WHERE ms2.module_name = module_status.module_name
        )
    """).fetchall()
    conn.close()

    status = {}
    for module, success, details_json, ts in result:
        details = json.loads(details_json) if details_json else {}
        status[module] = {
            'last_run': ts.isoformat() if ts else None,
            'success': bool(success),
            'details': details
        }

    # Гарантируем наличие всех модулей
    for module in ['faucet', 'activity', 'airdrop']:
        if module not in status:
            status[module] = {'last_run': None, 'success': False, 'details': {}}

    return jsonify(status)

@app.route('/api/faucet')
def api_faucet():
    """Детальное состояние faucet (последнее)"""
    conn = get_db_connection()
    result = conn.execute("""
        SELECT network, last_claim, can_claim, successful_faucet,
               failed_faucets_count, total_claims
        FROM faucet_state
        WHERE timestamp = (SELECT MAX(timestamp) FROM faucet_state)
    """).fetchall()
    conn.close()

    faucet_state = {}
    for network, last_claim, can_claim, successful_faucet, failed_count, total_claims in result:
        faucet_state[network] = {
            'last_claim': last_claim.timestamp() if last_claim else 0,
            'last_claim_str': last_claim.isoformat() if last_claim else 'Never',
            'can_claim': bool(can_claim),
            'successful_faucet': successful_faucet,
            'failed_faucets_count': int(failed_count),
            'total_claims': int(total_claims)
        }

    return jsonify(faucet_state)

@app.route('/health')
def health():
    """Health check для мониторинга"""
    try:
        # Проверяем доступность базы
        conn = get_db_connection()
        conn.execute("SELECT 1").fetchall()
        conn.close()
        status = 'healthy'
    except Exception as e:
        status = f'unhealthy: {str(e)}'

    return jsonify({'status': status, 'timestamp': datetime.now().isoformat()})

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=9999, debug=False)
