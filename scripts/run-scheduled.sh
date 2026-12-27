#!/bin/bash
# Запуск парсера по расписанию со случайным сдвигом — чтобы время каждый день отличалось.
# Окно сдвига по умолчанию 5 часов (0..18000 секунд), можно переопределить JITTER_MAX_SEC.
# Использование: scripts/run-scheduled.sh run.sh [--dry-run]
cd "$(dirname "$(readlink -f "$0")")/.." || exit 1

SCRIPT="${1:?Укажи скрипт: run.sh или run-stok.sh}"
MAX_JITTER_SEC="${JITTER_MAX_SEC:-18000}"
DELAY=$(( RANDOM % (MAX_JITTER_SEC + 1) ))

echo "$(date '+%F %T') scheduled: $SCRIPT, задержка ${DELAY}s (~$((DELAY / 60)) мин, окно $((MAX_JITTER_SEC / 3600)) ч)"

if [ "${2:-}" = "--dry-run" ]; then
  exit 0
fi

sleep "$DELAY"
exec "./$SCRIPT"
