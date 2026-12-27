#!/bin/bash
# Устанавливает Google Chrome в ~/.local/opt/chrome (в домашний каталог, БЕЗ root/sudo).
# Нужен Selenium-парсерам (Lemana Pro / Leroy Merlin) за Qrator.
set -euo pipefail

DEST="$HOME/.local/opt/chrome"
URL="https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb"
TMP="$HOME/.cache/chrome-install"
mkdir -p "$DEST" "$TMP"

echo "Скачиваем Chrome: $URL"
curl -fL --retry 3 -o "$TMP/chrome.deb" "$URL"
echo "Распаковываем в $DEST"
dpkg-deb -x "$TMP/chrome.deb" "$DEST"
rm -f "$TMP/chrome.deb"

BIN="$DEST/opt/google/chrome/google-chrome"
chmod +x "$BIN" || true
echo -n "Установлено: "
"$BIN" --version
