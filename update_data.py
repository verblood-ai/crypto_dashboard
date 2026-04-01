#!/usr/bin/env python3
"""
Скрипт обновления данных для дашборда
Вызывается из основного проекта (auto_crypto_earn) после каждого цикла
"""
import json
import sys
from pathlib import Path
from datetime import datetime

# Пути (volume shared между контейнерами)
DASHBOARD_DATA = Path('/app/data')
SHARED_DATA = Path('/app/shared_data')  # Общие данные от основного проекта

def load_json(filepath, default=None):
    """Загружает JSON файл"""
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default or {}

def save_json(data, filepath):
    """Сохраняет JSON файл"""
    filepath.parent.mkdir(parents=True, exist_ok=True)
    with open(filepath, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

def update_balances():
    """Обновляет балансы из данных основного проекта"""
    # Основной проект должен писать балансы в shared_data/balances.json
    source_file = SHARED_DATA / 'balances.json'
    target_file = DASHBOARD_DATA / 'balances.json'

    if source_file.exists():
        balances = load_json(source_file)
        save_json(balances, target_file)
        return balances
    else:
        # Если файла нет, создаем заглушку
        stub = {
            'total_usd': 0.0,
            'balances': {},
            'updated_at': datetime.now().isoformat()
        }
        save_json(stub, target_file)
        return stub

def update_transactions():
    """Обновляет транзакции из данных основного проекта"""
    source_file = SHARED_DATA / 'transactions.json'
    target_file = DASHBOARD_DATA / 'transactions.json'

    if source_file.exists():
        transactions = load_json(source_file, [])
        save_json(transactions, target_file)

def update_status():
    """Обновляет статус модулей"""
    source_file = SHARED_DATA / 'status.json'
    target_file = DASHBOARD_DATA / 'status.json'

    if source_file.exists():
        status = load_json(source_file)
        save_json(status, target_file)

def update_history():
    """Обновляет историю total balance (ежедневно)"""
    history_file = DASHBOARD_DATA / 'history.json'
    history = load_json(history_file, [])

    # Получаем текущий total balance
    balances_file = DASHBOARD_DATA / 'balances.json'
    if balances_file.exists():
        balances = load_json(balances_file)
        total_usd = balances.get('total_usd', 0)

        # Добавляем запись за сегодня
        today = datetime.now().date().isoformat()
        # Проверяем, есть ли уже запись за сегодня
        if not any(entry.get('date') == today for entry in history):
            history.append({
                'date': today,
                'total_usd': total_usd
            })
            # Оставляем только последние 365 дней
            if len(history) > 365:
                history = history[-365:]
            save_json(history, history_file)

def main():
    """Основная функция"""
    try:
        update_balances()
        update_transactions()
        update_status()
        update_history()
        print(f"[{datetime.now().isoformat()}] Dashboard data updated successfully")
        return 0
    except Exception as e:
        print(f"Error updating dashboard data: {e}")
        return 1

if __name__ == '__main__':
    sys.exit(main())