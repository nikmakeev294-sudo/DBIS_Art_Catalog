#!/usr/bin/env bash
# Демонстрація відмовостійкості: кластер переживає падіння одного «сервера» (A–D) без втрати даних.
# Запуск з кореня проєкту:  ./scripts/failover_demo.sh B 20000
set -euo pipefail
X=${1:-B}; N=${2:-20000}
cd "$(dirname "$0")/.."; DC="docker compose -f infra/docker-compose.yml"
SVC=$($DC config --services | grep "^srv$X-" | tr '\n' ' ')       # імена СЕРВІСІВ (а не контейнерів із префіксом проєкту)

echo "== 0) вихідний стан реплік"; ./scripts/rs_status.sh
echo "== 1) фоновий запис $N документів у шардовану колекцію failover_probe"
python -m scripts.failover_writer "$N" & W=$!
sleep 5
echo "== 2) ВИМИКАЄМО сервер $X: $SVC"; $DC stop $SVC
sleep 20
echo "== 3) стан реплік після падіння (мають бути нові PRIMARY на вцілілих вузлах):"; ./scripts/rs_status.sh
echo "== 4) вмикаємо сервер $X назад"; $DC start $SVC
wait $W
echo "== 5) чекаємо, поки вузли повернуться в SECONDARY і наздоженуть дані"
for _ in $(seq 1 60); do
  out=$(./scripts/rs_status.sh)
  if ! grep -Eq "NO_RESPONSE|not reachable|STARTUP|RECOVERING|UNKNOWN|DOWN" <<<"$out"; then break; fi; sleep 3
done
echo "$out"
echo "== 6) перевірка втрат та розподілу по шардах"; python -m scripts.verify_no_loss "$N"
