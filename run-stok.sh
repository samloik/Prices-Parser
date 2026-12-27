#!/bin/bash
# Stok-Centr (requests). Результаты: PostgreSQL 192.168.1.54:5432/prices + output/*.csv
cd "$(dirname "$(readlink -f "$0")")" || exit 1

echo 'Starting SH file - Parsing stok-centr.com site...'
date

START=$(date +%s)
source .venv/bin/activate
python main-stok.py >> ParserStockCentrWithSession.log 2>&1
RC=$?
DURATION=$(( $(date +%s) - START ))

if [ "$RC" -eq 0 ]; then
  python -m Utils.RunReport --source stok-centr --duration "$DURATION" || true
else
  python -m Utils.RunReport --source stok-centr --duration "$DURATION" --fail \
    --error "main-stok.py exit code $RC" || true
fi
exit "$RC"
