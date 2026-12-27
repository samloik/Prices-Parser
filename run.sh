#!/bin/bash
# Leroy Merlin / Lemana Pro (Selenium). Результаты: PostgreSQL 192.168.1.54:5432/prices + output/*.csv
cd "$(dirname "$(readlink -f "$0")")" || exit 1

echo 'Kill all Chrome and Chromedriver processes...'
pkill -f chrome
pkill -f chromedriver
echo 'Starting SH file...'
date

source .venv/bin/activate
# Chrome работает с настоящим окном (headless Qrator блокирует) -> виртуальный дисплей Xvfb
xvfb-run -a -s "-screen 0 1440x900x24" python main.py >> parsing_lerua.log 2>&1
