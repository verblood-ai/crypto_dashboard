#!/bin/bash
# Запуск крипто-дашборда

cd /root/projects/crypto_dashboard

# Сборка и запуск контейнера
docker compose up -d --build

# Проверка статуса
sleep 2
docker compose ps

echo "Дашборд запущен на http://localhost:9999"
echo "Для просмотра логов: docker compose logs -f"
echo "Для остановки: docker compose down"