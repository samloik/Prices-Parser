# Prices-Parser

Парсер цен и остатков стройматериалов (ЦПС, сухие смеси, песок, цемент и т.п.) с сайтов поставщиков
(stok-centr.com, Lemana Pro / Leroy Merlin и др.). Результаты пишутся в PostgreSQL и CSV; Grafana читает БД.

Запись в Zabbix заменена: данные идут в PostgreSQL на `192.168.1.54:5432`, база `prices`,
а также в CSV-файлы в каталоге `output/`.

## Состав

- `Parser/ParserStockCentrWithSession.py` — stok-centr.com (requests, пагинация + API остатков).
- `Parser/ParserLeroyMerlinWithSeleniumPagination.py` — Lemana Pro / Leroy Merlin (Selenium).
- `Parser/Parser*WithSelenium*.py` — остальные площадки (уровень, мир упаковки, мир инструмента и т.д.).
- `ParserAbstract/` — базовые классы стратегий получения страниц (`requests` и Selenium).
- `ProductsElements/` — модель товара (`Products`, `ProductsElement*`).
- `Utils/ProductsUtils.py` — стоп-слова, фильтр по единицам, пересчёт цены за кг/л.
- `Utils/PricesDb.py` — запись результата в PostgreSQL + CSV в `output/`.
- `Utils/ZabbixUtils.py` — старая отправка в Zabbix (в основных сценариях больше не используется).
- `db/init.sql` — схема БД (таблица `price_snapshots`, вьюха `latest_prices`).
- `docker-compose.yml` — PostgreSQL 16 в Docker (`0.0.0.0:5432`).
- `.env.example` — образец конфигурации; рабочий `.env` в git не попадает.
- `scripts/install-chrome.sh` — установка Google Chrome в `~/.local/opt/chrome` без root (нужна для Lemana Pro).

## Подготовка окружения

```bash
# 1. База (один раз)
cp .env.example .env    # и задать надёжный пароль (одинаковый в POSTGRES_PASSWORD и PRICES_DB_PASSWORD)
docker compose up -d
# Данные БД лежат в output/pgdata

# 2. Python-окружение
python3.10 -m venv .venv
.venv/bin/pip install requests beautifulsoup4 lxml loguru psycopg2-binary selenium undetected-chromedriver

# 3. Браузер для Selenium-парсеров (Lemana Pro) — без sudo
./scripts/install-chrome.sh
```

Параметры подключения берутся из переменных окружения или `.env` в корне проекта:
`PRICES_DB_HOST` (по умолчанию `192.168.1.54`), `PRICES_DB_PORT` (5432),
`PRICES_DB_NAME` (`prices`), `PRICES_DB_USER` (`prices`), `PRICES_DB_PASSWORD`.

## Запуск

```bash
./run-stok.sh    # stok-centr -> БД + output/stok-centr_<время>.csv
./run.sh         # Lemana Pro / Leroy Merlin (Selenium) -> БД + output/leroymerlin_<время>.csv
```

`run.sh` запускает браузер через `xvfb-run` (виртуальный дисплей): сайт Лемана ПРО за Qrator,
headless-режим блокируется (403), а с настоящим окном и `undetected-chromedriver` проходит.
Chrome берётся из `~/.local/opt/chrome/...` (или `CHROME_BINARY`), версия определяется автоматически.

### Особенности площадок

- **stok-centr.com**: каталоги — `/magazin/folder/<id>/p/<страница>` (нумерация с 1).
  Текущий раздел ЦПС/смесей: `751542513` («Строительные смеси»), есть также `751543313`
  («ЦЕМЕНТ/ЦПС И СЫПУЧИЕ МАТЕРИАЛЫ»). Остатки — через `POST /-/shop2-api/?cmd=cartAddItem`
  (`hash` из `shop2.init`, `ver_id`, `kind_id` из формы карточки в каталоге, `amount=9999`);
  ответ содержит `errstr` вида «Недостаточно товара "..." на складе : N».
- **habarovsk.lemanapro.ru**: карточки — `[data-qa="product"]`, название — `[data-qa="product-name"]`
  (это же ссылка на товар), цена — `[data-testid="price-block-price"]` (атрибут `value`),
  пагинация — `a[data-qa-pagination-item="right"]`. Остатки — `POST api.lemanapro.ru/.../get-stocks`
  с `x-api-key` и `{"regionCode","productId","unit","currencyKey","preferedStores":[],"source":"Step"}`.

Проверка записи без парсера:

```bash
.venv/bin/python -m Utils.PricesDb    # пишет тестовую позицию source=selftest
```

## Расписание и уведомления

Cron пользователя `alex` (`crontab -l`):
- `0 3 * * *` — `scripts/run-scheduled.sh run.sh` (Lemana Pro, ~43 мин)
- `0 7 * * *` — `scripts/run-scheduled.sh run-stok.sh` (stok-centr, ~10 с)

`scripts/run-scheduled.sh` перед запуском спит случайное число секунд (0..18000, окно 5 часов),
чтобы время прогона каждый день было разным: Lemana Pro стартует в 03:00–08:00, stok-centr — в 07:00–12:00.
Окно меняется переменной `JITTER_MAX_SEC` (например `JITTER_MAX_SEC=3600` — до 1 часа);
`--dry-run` только печатает выбранную задержку.

Оба скрипта в конце сами вызывают `Utils/RunReport.py`: отправляют в Telegram итог прогона
(источник, время, длительность, число позиций/в наличии, диапазон цен), список изменений цен
≥ `ALERT_PRICE_CHANGE_PCT` (по умолчанию 5%) относительно предыдущего снимка, а при падении
парсера — сообщение `❌ ... прогон завершился с ошибкой`. Вывод скриптов пишется в `cron.log`
(логи парсеров — `parsing_lerua.log` / `out-lerua-class.log` и `ParserStockCentrWithSession.log`).

Настройки в `.env`: `TELEGRAM_BOT_TOKEN` (бот проекта `@hermes_54_price_parser_bot`),
`TELEGRAM_CHAT_ID`, `TELEGRAM_PROXY` (socks5), `ALERT_PRICE_CHANGE_PCT`;
`TELEGRAM_FALLBACK_BOT_TOKEN` — запасной бот (Hermes), используется, если основной не может
доставить сообщение (например, пользователь ещё не нажал `/start` в боте проекта).
Проверка без отправки:

```bash
.venv/bin/python -m Utils.RunReport --source stok-centr --duration 42 --dry-run
.venv/bin/python -m Utils.RunReport --source leroymerlin --fail --dry-run
```

## Telegram-бот

Бот `@hermes_54_price_parser_bot` (`tg-bot.py`, systemd user-юнит `prices-parser-bot`, venv `.venv-bot`):
- токен — `~/.hermes/prices-parser-bot.token` (mode 600, в git не идёт); доступ только для `TELEGRAM_CHAT_ID`;
- long polling через `TELEGRAM_PROXY`; один экземпляр (flock на `~/.cache/prices-parser-bot/bot.lock`);
- команды: `/status`, `/prices <слово>`, `/product <слово>` (карточка + график matplotlib),
  `/changes [дней]`, `/run stok|lm`, `/cancel`, `/watch <слово> [порог%]`, `/watchlist`,
  `/unwatch <id>`, `/id`, `/help`; просто текст = поиск по ценам.

Подписки `/watch` хранятся в таблице `price_watches`; `Utils/RunReport.py` после каждого прогона
проверяет их и присылает алерт при скачке цены выше порога или смене наличия (0 ↔ есть).

```bash
systemctl --user status prices-parser-bot
journalctl --user -u prices-parser-bot -n 20
```

## Схема БД

`price_snapshots` — история; один запуск парсера = один `collected_at` (UTC) для всех его позиций.

| поле | смысл |
|---|---|
| `collected_at` | время сбора, UTC |
| `source` | площадка: `stok-centr`, `leroymerlin`, ... |
| `name` | наименование товара с сайта |
| `price` | цена как на сайте — за упаковку/шт (исходная цена товара) |
| `price_per_unit` | расчётная цена за кг/л (`price / вес из названия`); для старых снимков до 30.12.2026 `price` пуст, а в `price_per_unit` лежала только цена за кг |
| `unit` | `kg` / `l` / `pcs` (определяется по названию) |
| `quantity` | остаток (если собирается) |
| `url` | ссылка на товар |
| `extra` | прочие мониторинговые поля (JSONB) |

`latest_prices` — последние известные цены по каждой паре `source` + `name`.

## Grafana

Grafana поднимается в том же `docker-compose.yml` (сервис `grafana`, образ `grafana/grafana-oss:11.4.0`):
- URL: `http://192.168.1.54:3001` (порт контейнера 3000 проброшен на 0.0.0.0:3001)
- Логин: `GF_ADMIN_USER` из `.env` (по умолчанию `alex`), пароль: `GF_ADMIN_PASSWORD` из `.env`
- Данные Grafana — в volume `grafana-data`
- Provisioning: `grafana/provisioning/` (datasource `prices-pg` + папка `Prices`), дашборд —
  `grafana/dashboards/prices.json` («Цены и остатки»: 4 stat-панели, графики цены товара (за упаковку/шт),
  цены за кг/л и остатков, таблица текущих цен с обеими ценами и изменением за сутки, bar gauge изменения цены).
- Переменные дашборда: `Площадка` (`source`) и `Товар` (`product`, мультивыбор со «Все»).

```bash
docker compose up -d          # поднимет и prices-db, и prices-grafana
docker logs prices-grafana --tail 20
```

Ручное подключение другого datasource: PostgreSQL, Host `192.168.1.54:5432`, Database `prices`,
User / Password: из `.env`, SSL mode `disable`, Version 16+.

Примеры запросов (панель Time series — колонки `time`, `value`, `metric`):

```sql
-- Цена за кг по выбранному товару
SELECT collected_at AS time, price_per_unit AS value, name AS metric
FROM price_snapshots
WHERE source = 'stok-centr'
  AND $__timeFilter(collected_at)
ORDER BY collected_at;

-- Текущие цены (таблица)
SELECT name, price, price_per_unit, unit, quantity, collected_at
FROM latest_prices
WHERE source = 'stok-centr'
ORDER BY price_per_unit DESC;

-- Изменение цены за сутки, %
SELECT name,
       min(price_per_unit) AS min_price,
       max(price_per_unit) AS max_price,
       round((max(price_per_unit) / NULLIF(min(price_per_unit), 0) - 1) * 100, 1) AS delta_pct
FROM price_snapshots
WHERE source = 'stok-centr' AND $__timeFilter(collected_at)
GROUP BY name
HAVING count(*) > 1
ORDER BY abs(round((max(price_per_unit) / NULLIF(min(price_per_unit), 0) - 1) * 100, 1)) DESC;
```
