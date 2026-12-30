"""
Отчёт о прогоне парсера в Telegram: итоги, скачки цен, ошибки запуска.

Запускается из run.sh / run-stok.sh после парсера (и из cron):
    python -m Utils.RunReport --source stok-centr --duration 42
    python -m Utils.RunReport --source leroymerlin --duration 2600 --fail

Настройки (в .env или окружении):
    TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, TELEGRAM_PROXY (socks5://...)
    ALERT_PRICE_CHANGE_PCT — порог изменения цены за прогон, % (по умолчанию 5)
"""
import argparse
import os
from datetime import datetime

import requests
from loguru import logger

from Utils.PricesDb import PricesDb, load_dotenv

SOURCE_TITLES = {
    "leroymerlin": "Lemana Pro",
    "stok-centr": "Stok-Centr",
}


def fmt_duration(seconds):
    if seconds is None:
        return ""
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} с"
    return f"{seconds // 60} мин {seconds % 60} с"


def fmt_dt(dt):
    return dt.astimezone().strftime("%d.%m %H:%M") if dt else "—"


def send_telegram(text, chat_id=None):
    load_dotenv()
    tokens = [os.environ.get("TELEGRAM_BOT_TOKEN", ""), os.environ.get("TELEGRAM_FALLBACK_BOT_TOKEN", "")]
    tokens = [token for token in tokens if token]
    chat_id = str(chat_id or os.environ.get("TELEGRAM_CHAT_ID", ""))
    proxy = os.environ.get("TELEGRAM_PROXY", "")
    if not tokens or not chat_id:
        logger.warning("Telegram не настроен (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID) — сообщение не отправлено")
        return False
    if proxy.startswith("socks5://"):
        proxy = "socks5h://" + proxy[len("socks5://"):]
    proxies = {"http": proxy, "https": proxy} if proxy else None

    chunks = [text[start:start + 4000] for start in range(0, len(text), 4000)]
    for index, token in enumerate(tokens):
        try:
            for chunk in chunks:
                response = requests.post(
                    f"https://api.telegram.org/bot{token}/sendMessage",
                    json={"chat_id": chat_id, "text": chunk, "disable_web_page_preview": True},
                    proxies=proxies,
                    timeout=30,
                )
                data = response.json()
                if not data.get("ok"):
                    raise RuntimeError(f"{data.get('error_code')} {data.get('description')}")
            return True
        except Exception as err:
            if index + 1 < len(tokens):
                logger.warning(f"Отправка через бота #{index + 1} не удалась ({err}) — пробую запасного бота")
            else:
                logger.error(f"Не удалось отправить сообщение в Telegram: {err}")
    return False


def build_report(source, duration=None, threshold=5.0, failed=False, error_text=""):
    title = SOURCE_TITLES.get(source, source)
    now = datetime.now().astimezone()
    lines = []

    db = PricesDb()
    try:
        conn = db.conn
        with conn.cursor() as cur:
            if failed:
                cur.execute("SELECT max(collected_at) FROM price_snapshots WHERE source = %s", (source,))
                last_ok = cur.fetchone()[0]
                lines.append(f"❌ {title}: прогон завершился с ошибкой")
                lines.append(f"Время: {fmt_dt(now)}" + (f", длительность {fmt_duration(duration)}" if duration else ""))
                lines.append(f"Последний успешный снимок: {fmt_dt(last_ok)}")
                if error_text:
                    lines.append(f"Ошибка: {error_text[:500]}")
                return "\n".join(lines)

            cur.execute("SELECT max(collected_at) FROM price_snapshots WHERE source = %s", (source,))
            cur_at = cur.fetchone()[0]
            if cur_at is None:
                lines.append(f"⚠️ {title}: в БД нет снимков")
                return "\n".join(lines)

            cur.execute(
                """
                SELECT count(*),
                       count(quantity),
                       count(*) FILTER (WHERE quantity > 0),
                       min(price), max(price),
                       min(price_per_unit), max(price_per_unit)
                FROM price_snapshots
                WHERE source = %s AND collected_at = %s
                """,
                (source, cur_at),
            )
            rows, with_qty, in_stock, min_price, max_price, min_unit_price, max_unit_price = cur.fetchone()

            cur.execute(
                "SELECT max(collected_at) FROM price_snapshots WHERE source = %s AND collected_at < %s",
                (source, cur_at),
            )
            prev_at = cur.fetchone()[0]

            changes = []
            if prev_at is not None:
                cur.execute(
                    """
                    SELECT c.name, p.price, c.price,
                           round((c.price / p.price - 1) * 100, 1) AS pct
                    FROM (SELECT name, price FROM price_snapshots
                          WHERE source = %s AND collected_at = %s AND price IS NOT NULL) c
                    JOIN (SELECT DISTINCT ON (name) name, price
                          FROM price_snapshots
                          WHERE source = %s AND collected_at = %s AND price IS NOT NULL
                          ORDER BY name, collected_at DESC) p
                      USING (name)
                    WHERE p.price > 0
                      AND abs(c.price / p.price - 1) * 100 >= %s
                    ORDER BY abs(c.price / p.price - 1) DESC
                    LIMIT 10
                    """,
                    (source, cur_at, source, prev_at, threshold),
                )
                changes = cur.fetchall()

        icon = "✅" if rows > 0 else "⚠️"
        lines.append(f"{icon} {title}: прогон завершён")
        lines.append(f"Время: {fmt_dt(cur_at)}" + (f", длительность {fmt_duration(duration)}" if duration else ""))
        lines.append(f"Позиций: {rows}, с остатком: {with_qty}, в наличии: {in_stock}")
        if min_price is not None:
            lines.append(f"Цена за упаковку/шт: {min_price:.2f} — {max_price:.2f} ₽")
        elif min_unit_price is not None:
            lines.append(f"Цена за ед.: {min_unit_price:.2f} — {max_unit_price:.2f} ₽")
        if rows == 0:
            lines.append("⚠️ 0 позиций — проверь парсер/сайт")
        if prev_at is None:
            lines.append(f"Сравнение цен: предыдущего снимка нет ({threshold:g}% порог)")
        elif changes:
            lines.append(f"Изменения цен ≥{threshold:g}% ({fmt_dt(prev_at)} → {fmt_dt(cur_at)}): {len(changes)}")
            for name, old, new, pct in changes:
                arrow = "📈" if pct > 0 else "📉"
                lines.append(f"{arrow} {name}: {old:.2f} → {new:.2f} ({pct:+.1f}%)")
        else:
            lines.append(f"Изменений цен ≥{threshold:g}% нет")
    finally:
        db.close()

    return "\n".join(lines)


def check_watches(source, cur_at):
    """Проверка подписок /watch после прогона: скачок цены выше порога или смена наличия."""
    db = PricesDb()
    try:
        conn = db.conn
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, chat_id, pattern, threshold_pct
                FROM price_watches
                WHERE active AND (last_alert_at IS NULL OR last_alert_at < %s)
                """,
                (cur_at,),
            )
            watches = cur.fetchall()
        if not watches:
            return

        for watch_id, chat_id, pattern, watch_threshold in watches:
            like = "%" + pattern.replace("%", "").replace("_", "") + "%"
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT name, price, quantity FROM price_snapshots "
                    "WHERE source = %s AND collected_at = %s AND name ILIKE %s",
                    (source, cur_at, like),
                )
                current = cur.fetchall()
                cur.execute(
                    "SELECT max(collected_at) FROM price_snapshots WHERE source = %s AND collected_at < %s",
                    (source, cur_at),
                )
                prev_at = cur.fetchone()[0]
                previous = {}
                if prev_at is not None:
                    cur.execute(
                        "SELECT name, price, quantity FROM price_snapshots "
                        "WHERE source = %s AND collected_at = %s AND name ILIKE %s",
                        (source, prev_at, like),
                    )
                    previous = {row[0]: (row[1], row[2]) for row in cur.fetchall()}

            alerts = []
            for name, price, quantity in current:
                old_price, old_quantity = previous.get(name, (None, None))
                if old_price and old_price > 0 and price:
                    pct = round((price / old_price - 1) * 100, 1)
                    if abs(pct) >= float(watch_threshold):
                        arrow = "📈" if pct > 0 else "📉"
                        alerts.append(f"{arrow} {name}: {old_price:.2f} → {price:.2f} ({pct:+.1f}%)")
                if old_quantity is not None and quantity is not None:
                    if old_quantity == 0 and quantity > 0:
                        alerts.append(f"🟢 {name}: появился в наличии (0 → {int(quantity)})")
                    elif old_quantity > 0 and quantity == 0:
                        alerts.append(f"🔴 {name}: закончился (было {int(old_quantity)})")

            with conn.cursor() as cur:
                cur.execute("UPDATE price_watches SET last_alert_at = %s WHERE id = %s", (cur_at, watch_id))
            conn.commit()

            if alerts:
                text = f"🔔 Подписка «{pattern}» [{SOURCE_TITLES.get(source, source)}]\n" + "\n".join(alerts[:15])
                if len(alerts) > 15:
                    text += f"\n…и ещё {len(alerts) - 15}"
                send_telegram(text, chat_id=chat_id)
    except Exception as err:
        logger.warning(f"Проверка подписок не выполнена: {err}")
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser(description="Отчёт о прогоне парсера в Telegram")
    parser.add_argument("--source", required=True, help="source в price_snapshots: stok-centr, leroymerlin")
    parser.add_argument("--duration", type=int, default=None, help="длительность прогона, секунд")
    parser.add_argument("--threshold", type=float, default=None, help="порог изменения цены, %")
    parser.add_argument("--fail", action="store_true", help="прогон завершился с ошибкой")
    parser.add_argument("--error", default="", help="текст ошибки для --fail")
    parser.add_argument("--dry-run", action="store_true", help="не отправлять, напечатать сообщение")
    args = parser.parse_args()

    load_dotenv()
    threshold = args.threshold
    if threshold is None:
        try:
            threshold = float(os.environ.get("ALERT_PRICE_CHANGE_PCT", "5"))
        except ValueError:
            threshold = 5.0

    text = build_report(args.source, args.duration, threshold, args.fail, args.error)
    print(text)
    if args.dry_run:
        return
    try:
        if send_telegram(text):
            logger.info("Отчёт отправлен в Telegram")
    except Exception as err:
        logger.error(f"Не удалось отправить отчёт в Telegram: {err}")
    if not args.fail:
        db = PricesDb()
        try:
            with db.conn.cursor() as cur:
                cur.execute("SELECT max(collected_at) FROM price_snapshots WHERE source = %s", (args.source,))
                latest_at = cur.fetchone()[0]
        finally:
            db.close()
        if latest_at is not None:
            check_watches(args.source, latest_at)


if __name__ == "__main__":
    main()
