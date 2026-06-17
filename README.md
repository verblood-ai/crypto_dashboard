# Aptos Dashboard

Flask-дашборд для `aptos_auto_earn`, который читает метрики из DuckDB, а курс APT/USDT берет из публичного API.

## Что изменилось

- Дашборд теперь **Aptos-only**.
- Legacy логика `auto_crypto_earn` (EVM) выключена из пользовательского пути.
- Главная страница `/` показывает только Aptos-метрики.
- Legacy endpoint'ы `/api/update` и `/api/faucet-state` отключены (404).

## Источник данных

- Источник метрик: `METRICS_DB_PATH` (DuckDB).
- В Docker по умолчанию: `/app/metrics/metrics.duckdb`.
- Хостовый путь по умолчанию через volume:
  `/root/projects/aptos_auto_earn/data/metrics.duckdb`.

Курс APT/USDT берется из публичного Binance API без ключа:
- Endpoint: `https://api.binance.com/api/v3/ticker/price?symbol=APTUSDT`
- В приложении используется in-memory TTL-кэш (по умолчанию 45 секунд), чтобы не вызывать API на каждый запрос.
- При недоступности/ошибке источника API возвращается совместимый JSON с `rate: null`, `status: "unavailable"`, понятным `message` и заполненным `source`.

## API

- `GET /health` — health check + путь к базе.
- `GET /api/balances` — текущие балансы по сети/токену, total APT и total USD.
- `GET /api/history?days=30|90|365` — история баланса (APT и USD), только разрешенные периоды.
- `GET /api/stats?days=30|90|365` — агрегированная статистика за период.
- `GET /api/transactions` — последние транзакции из Aptos таблицы `transactions`.
- `GET /api/status` — статусы модулей по `faucet_claims/activity_runs/airdrops_found/dex_swaps`.
- `GET /api/faucet` — актуальный faucet summary.
- `GET /api/apt-rate` — текущий APT/USDT из внешнего публичного источника (с TTL-кэшем).

Если `days` не входит в `30/90/365`, применяется fallback на `30` и в ответе приходит `days_meta` с пояснением.

## Запуск в Docker

```bash
cd /root/projects/crypto_dashboard
docker compose up -d --build
```

Проверка:

```bash
curl -s http://localhost:9999/health
curl -s "http://localhost:9999/api/history?days=90"
```

Остановка:

```bash
docker compose down
```

## Локальный запуск без Docker

```bash
cd /root/projects/crypto_dashboard
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export METRICS_DB_PATH=/root/projects/aptos_auto_earn/data/metrics.duckdb
python3 app.py
```

## Переменные окружения

- `METRICS_DB_PATH` — путь к DuckDB метрикам (read-only).
- `FLASK_ENV` — стандартная переменная Flask (`production` в compose).
- `APT_RATE_SYMBOL` — торговая пара для источника курса (по умолчанию `APTUSDT`).
- `APT_RATE_SOURCE_URL` — URL публичного API курса (по умолчанию Binance ticker price для `APT_RATE_SYMBOL`).
- `APT_RATE_TIMEOUT_SECONDS` — таймаут запроса к источнику курса в секундах (по умолчанию `5`).
- `APT_RATE_CACHE_TTL_SECONDS` — TTL-кэша курса в секундах (по умолчанию `45`).

## Примечания

- UI больше не содержит ссылок/кнопок для EVM/legacy-потока.
- Все пользовательские метрики и графики построены вокруг APT.