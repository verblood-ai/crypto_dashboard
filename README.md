# Крипто-Дашборд 🚀

Веб-интерфейс для мониторинга автоматического заработка криптовалюты через тестнеты и аирдропы.

## 📋 Обзор

Дашборд предоставляет наглядную визуализацию результатов работы системы `auto_crypto_earn`:
- Текущие балансы по всем сетям
- Общая стоимость портфеля в USD
- История роста баланса
- Статусы модулей и последние транзакции

**Технологии:** Flask + Chart.js + Docker + DuckDB  
**Порт:** 9999  
**Адрес:** http://localhost:9999

**Архитектурное преимущество:** Дашборд читает данные из DuckDB базы, которая монтируется как volume. Основной проект только записывает метрики, не зная о дашборде. Это обеспечивает слабую связность и независимость компонентов.

---

## 🚀 Быстрый старт

### 1. Убедитесь, что основной проект работает

Дашборд получает данные из `/root/projects/auto_crypto_earn/data/`. Убедитесь, что:
- Основной проект (`auto_crypto_earn`) установлен и настроен
- `main.py` периодически создает JSON файлы с данными

### 2. Запуск дашборда

```bash
cd /root/projects/crypto_dashboard
chmod +x start.sh stop.sh
./start.sh
```

### 3. Проверка работы

Откройте в браузере: **http://localhost:9999**

Контейнер должен быть запущен:
```bash
docker ps | grep crypto_dashboard
```

Логи:
```bash
docker logs crypto_dashboard
```

---

## 📊 Функционал

### Главная страница
- **Карточка цели:** прогресс к $10
- **Общий баланс:** суммарная стоимость всех активов в USD
- **Балансы по сетям:** Sepolia, Goerli, BSC Testnet, Monad, Berachain
- **Прибыль:** изменение за день и месяц
- **График истории:** 365 дней (линейный график Chart.js)
- **Круговая диаграмма:** распределение баланса по сетям
- **Таблица транзакций:** последние 20 операций
- **Статус модулей:** faucet, activity, airdrop (последний запуск, успех/ошибка)
- **Кнопка обновления:** принудительное обновление данных

---

## 🔧 Архитектура и интеграция

### Обмен данными

Дашборд использует **Docker volume mount** для чтения DuckDB базы данных из основного проекта. **Нет JSON-файлов для метрик.**

```
Основной проект (auto_crypto_earn)
└── data/
    └── metrics/                    # Директория с DuckDB
        └── metrics.duckdb          # Единственная база метрик

Дашборд (crypto_dashboard)
├── docker-compose.yml
│   └── volumes:
│       - /root/projects/auto_crypto_earn/data/metrics:/app/metrics:ro
│       - ./data:/app/data         # Внутренние данные дашборда
│
└── app.py
    ├── Читает из /app/metrics/metrics.duckdb (DuckDB, read-only)
    ├── Пишет в /app/data/ (кэш, логи дашборда)
    └── Отдает через API endpoints
```

**Архитектурные преимущества:**
- ✅ **DuckDB-only**: Нет промежуточных JSON-файлов для обмена метриками
- ✅ Единый источник истины (single source of truth)
- ✅ Слабосвязанная архитектура (основной проект не знает о дашборде)
- ✅ ACID-транзакции и типизированные данные
- ✅ Сложные запросы (JOIN, агрегации) напрямую в БД
- ✅ Малый размер файла (~2-3 МБ)
- ✅ Не требуется отдельный сервер БД
- ✅ Read-only доступ дашборда — безопасность

### Схема базы данных

Таблицы в `metrics.duckdb`:

```sql
-- Текущие балансы по сетям
CREATE TABLE balances (
    network VARCHAR PRIMARY KEY,
    symbol VARCHAR,
    balance DOUBLE,
    updated_at TIMESTAMP
);

-- История балансов (ежедневные снимки)
CREATE TABLE daily_history (
    date DATE PRIMARY KEY,
    total_usd DOUBLE,
    balances_json JSON
);

-- Состояние faucet (последние попытки, cooldown)
CREATE TABLE faucet_state (
    network VARCHAR PRIMARY KEY,
    last_attempt TIMESTAMP,
    next_eligible TIMESTAMP,
    success_count INTEGER,
    fail_count INTEGER,
    last_error VARCHAR
);

-- Статусы модулей
CREATE TABLE module_status (
    module VARCHAR PRIMARY KEY,
    last_run TIMESTAMP,
    status VARCHAR,  -- 'success', 'error', 'running'
    error_message VARCHAR,
    run_duration_seconds INTEGER
);

-- Транзакции
CREATE TABLE transactions (
    tx_hash VARCHAR PRIMARY KEY,
    network VARCHAR,
    from_address VARCHAR,
    to_address VARCHAR,
    value DOUBLE,
    symbol VARCHAR,
    timestamp TIMESTAMP,
    block_number INTEGER
);
```

### API Endpoints

| Endpoint | Метод | Описание |
|----------|-------|----------|
| `/` | GET | Главная страница с графиками |
| `/api/balances` | GET | Текущие балансы по сетям + total USD (из DuckDB) |
| `/api/history` | GET | История total balance (365 дней, из DuckDB) |
| `/api/transactions` | GET | Последние 20 транзакций (из DuckDB) |
| `/api/stats` | GET | Прибыль за день/месяц (вычисляется из истории) |
| `/api/status` | GET | Статусы модулей (faucet, activity, airdrop, из DuckDB) |
| `/api/faucet-state` | GET | Состояние faucet (cooldown, статистика) |
| `/api/update` | POST | Принудительное обновление (вызывается из main.py) |
| `/health` | GET | Health check для мониторинга |

### Автоматическое обновление

После каждого цикла `main.py` (оркестратор) вызывает:
```python
# В src/main.py
response = requests.post('http://localhost:9999/api/update', timeout=5)
```

Это мгновенно обновляет данные в интерфейсе без перезагрузки страницы.

---

## 🐳 Docker

### Конфигурация

- **Base image:** `python:3.11-slim` (легковесный)
- **WSGI сервер:** Gunicorn (21.2.0) с 1 воркером
- **Port:** 9999 (маппится на хост)
- **Restart policy:** `unless-stopped` (автозапуск после ребута)

### Volume mounts

1. **`/root/projects/auto_crypto_earn/data` → `/app/shared_data`** (read-only)
   - Данные от основного проекта
   - Дашборд только читает, не изменяет

2. **`./data` → `/app/data`** (read-write)
   - Внутренние данные дашборда (кэш, логи)

### Управление

```bash
# Запуск
./start.sh

# Остановка
./stop.sh

# Перезапуск
docker compose restart

# Просмотр логов
docker logs -f crypto_dashboard

# Проверка статуса
docker ps | grep crypto_dashboard
```

---

## 🔒 Безопасность

- ✅ Доступ только с localhost (порт не проброшен наружу)
- ✅ Никаких секретов в коде или контейнере
- ✅ Только чтение данных из основного проекта
- ✅ Изолированная среда Docker
- ✅ Health check эндпоинт для мониторинга

**Важно:** Не пробрасывайте порт 9999 на внешний интерфейс без дополнительной аутентификации!

---

## 🛠 Разработка

### Запуск без Docker (для разработки)

```bash
cd /root/projects/crypto_dashboard
pip install -r requirements.txt
python3 app.py
```

Приложение будет доступно на http://localhost:9999 в режиме debug (если `debug=True` в коде).

### Структура проекта

```
crypto_dashboard/
├── app.py                 # Flask приложение (основной код)
├── update_data.py         # Скрипт обновления данных (не используется, логика в app.py)
├── Dockerfile             # Сборка образа
├── docker-compose.yml     # Оркестрация контейнеров
├── requirements.txt       # Python зависимости
├── start.sh               # Запуск контейнера
├── stop.sh                # Остановка контейнера
├── README.md              # Эта документация
├── templates/
│   └── index.html         # HTML + Chart.js + JavaScript
├── static/
│   └── style.css          # Стили (минималистичная темная тема)
├── data/                  # Volume для хранения кэша дашборда (создается автоматически)
└── .dockerignore          # Игнорируемые файлы при сборке
```

### Frontend (templates/index.html)

- **Chart.js** для графиков
- **Fetch API** для получения данных
- **Автообновление** каждые 60 секунд (опционально)
- **Кнопка ручного обновления**
- **Адаптивный дизайн** (работает на мобильных)

---

## 📈 Логика работы

### Расчет total USD

```python
prices = {
    'eth': 3000,    # Примерная цена ETH
    'bnb': 600,     # Примерная цена BNB
    'mon': 0.5,     # Примерная цена MON
    'bera': 0.8,    # Примерная цена BERA
    'usdt': 1.0
}
total = sum(balance * prices[symbol] for each network)
```

**Примечание:** В реальном проекте можно интегрировать CoinGecko API для актуальных цен.

### История баланса

- Данные сохраняются **раз в день** (если есть изменения)
- Хранится **365 дней**
- При отсутствии данных за сегодня используется последняя доступная запись

### Прибыль

- **Daily change:** `today_total - yesterday_total`
- **Monthly change:** `today_total - 30_days_ago_total`

---

## 🎯 Цель проекта

Дашборд отслеживает прогресс к цели в **$10**. Когда `total_usd >= 10`, на интерфейсе появится уведомление о достижении цели.

---

## 🐛 Устранение неполадок

### Дашборд не запускается

```bash
# Проверить логи
docker logs crypto_dashboard

# Проверить, что volume доступен
ls -la /root/projects/auto_crypto_earn/data

# Пересобрать образ
docker compose build --no-cache
docker compose up -d
```

### Нет данных на графиках

1. Убедитесь, что основной проект работает и создал DuckDB базу:
   ```bash
   ls -la /root/projects/auto_crypto_earn/data/metrics.duckdb
   ```
2. Проверьте, что база содержит данные:
   ```bash
   python3 -c "import duckdb; conn = duckdb.connect('/root/projects/auto_crypto_earn/data/metrics.duckdb'); print(conn.execute('SELECT COUNT(*) FROM balances').fetchone())"
   ```
3. Проверьте права на папку:
   ```bash
   chmod -R 755 /root/projects/auto_crypto_earn/data
   ```
4. Перезапустите дашборд:
   ```bash
   ./stop.sh && ./start.sh
   ```

### Ошибка 403/404 на /api/*

Проверьте, что контейнер запущен и слушает порт 9999:
```bash
docker exec crypto_dashboard curl -s http://localhost:9999/health
```

### Volume не монтируется

Убедитесь, что пути существуют:
```bash
ls -ld /root/projects/auto_crypto_earn/data
ls -ld /root/projects/crypto_dashboard/data
```

---

## 📝 Известные ограничения

1. **Цены фиксированные** — используются примерные цены, не актуальные
2. **История 365 дней** — если проект работает дольше, старые данные удаляются
3. **Нет аутентификации** — доступ только через localhost
4. **Нет кэширования** — каждый запрос читает файлы с диска (для локального использования нормально)

---

## 🔄 Обновление дашборда

### Обновление кода

1. Внесите изменения в код
2. Пересоберите образ:
   ```bash
   docker compose build
   ```
3. Перезапустите:
   ```bash
   docker compose down
   docker compose up -d
   ```

### Обновление зависимостей

Измените `requirements.txt`, затем:
```bash
docker compose build --no-cache
docker compose up -d
```

---

## 📄 Лицензия

Проект создан в образовательных целях. Используйте на свой страх и риск.

---

**Версия:** 1.0  
**Дата:** 2026-03-31  
**Автор:** nanobot 🐈