#!/bin/bash
# Stok-Centr (requests). Результаты: PostgreSQL 192.168.1.54:5432/prices + output/*.csv
cd "$(dirname "$(readlink -f "$0")")" || exit 1

echo 'Starting SH file - Parsing stok-centr.com site...'
date

source .venv/bin/activate
python main-stok.py >> ParserStockCentrWithSession.log 2>&1
