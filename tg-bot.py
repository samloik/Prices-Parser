#!/usr/bin/env python3
"""
Telegram-бот Prices-Parser (@hermes_54_price_parser_bot).

Команды:
    /status                       — последние снимки, наличие, расписание
    /prices <слово>               — поиск по последнему снимку (цена за ед., остаток)
    /product <слово>              — карточка товара + график цены/остатка
    /changes [дней]               — изменения цен за период (по умолчанию 1 день)
    /run stok|lm                  — запустить парсер сейчас
    /cancel                       — остановить текущий прогон
    /watch <слово> [порог%]       — подписка на изменение цены/наличия
    /watchlist                    — список подписок
    /unwatch <id>                 — удалить подписку
    /id, /help

Запуск: systemd-юнит prices-parser-bot (user). Токен: ~/.hermes/prices-parser-bot.token
"""
import fcntl
import hashlib
import html
import os
import re
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
from loguru import logger

PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

from Utils.PricesDb import PricesDb, load_dotenv  # noqa: E402

CACHE_DIR = Path.home() / ".cache" / "prices-parser-bot"
TOKEN_FILE = Path(os.environ.get("PRICES_BOT_TOKEN_FILE", Path.home() / ".hermes" / "prices-parser-bot.token"))

SOURCES = {"stok-centr": "Stok-Centr", "leroymerlin": "Lemana Pro"}
SOURCE_ALIASES = {
    "stok": "stok-centr", "stok-centr": "stok-centr", "stock": "stok-centr",
    "lm": "leroymerlin", "leroymerlin": "leroymerlin", "lemanapro": "leroymerlin", "лемана": "leroymerlin",
}
SCRIPTS = {"stok-centr": "run-stok.sh", "leroymerlin": "run.sh"}
SCHEDULE_TEXT = "Lemana Pro — старт 03:00–08:00 (~43 мин), Stok-Centr — 07:00–12:00 (~10 с); случайный сдвиг 0–5 ч"

ACTIVE_JOB = None  # {"proc": Popen, "source": str, "started": datetime}
JOB_LOCK = threading.Lock()


# ----------------------------------------------------------------------------- Telegram

class Telegram:
    def __init__(self, token, proxy_url=""):
        self.base = f"https://api.telegram.org/bot{token}/"
        if proxy_url.startswith("socks5://"):
            proxy_url = "socks5h://" + proxy_url[len("socks5://"):]
        self.session = requests.Session()
        if proxy_url:
            self.session.proxies = {"http": proxy_url, "https": proxy_url}

    def call(self, method, http_timeout=25, **params):
        for attempt in range(1, 4):
            try:
                response = self.session.post(self.base + method, json=params, timeout=http_timeout)
                data = response.json()
                if not data.get("ok"):
                    logger.error(f"Telegram {method}: {data.get('error_code')} {data.get('description')}")
                return data
            except Exception as err:
                logger.warning(f"Telegram {method}: {err} (попытка {attempt})")
                time.sleep(0.7 * attempt)
        return {"ok": False, "description": "network error"}

    @staticmethod
    def _split(text, limit=4000):
        if len(text) <= limit:
            return [text]
        chunks, current = [], ""
        for line in text.split("\n"):
            if len(current) + len(line) + 1 > limit:
                chunks.append(current)
                current = line
            else:
                current = f"{current}\n{line}" if current else line
        if current:
            chunks.append(current)
        return chunks

    def send_text(self, chat_id, text, reply_markup=None):
        for index, chunk in enumerate(self._split(text)):
            params = {"chat_id": chat_id, "text": chunk, "parse_mode": "HTML", "disable_web_page_preview": True}
            if reply_markup and index == 0:
                params["reply_markup"] = reply_markup
            response = self.call("sendMessage", **params)
            if not response.get("ok") and "parse" in str(response.get("description", "")).lower():
                self.call("sendMessage", chat_id=chat_id, text=chunk, disable_web_page_preview=True)

    def send_photo(self, chat_id, path, caption):
        try:
            with open(path, "rb") as file:
                response = self.session.post(
                    self.base + "sendPhoto",
                    data={"chat_id": chat_id, "caption": caption[:1000], "parse_mode": "HTML"},
                    files={"photo": file},
                    timeout=60,
                )
            data = response.json()
            if not data.get("ok"):
                logger.error(f"Telegram sendPhoto: {data.get('description')}")
            return data
        except Exception as err:
            logger.error(f"Telegram sendPhoto: {err}")
            return {"ok": False}


# ----------------------------------------------------------------------------- DB helpers

def db_conn():
    return PricesDb().connect()


def ensure_schema():
    conn = db_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS price_watches (
                    id            BIGSERIAL PRIMARY KEY,
                    chat_id       BIGINT      NOT NULL,
                    pattern       TEXT        NOT NULL,
                    threshold_pct NUMERIC(6,2) NOT NULL DEFAULT 5,
                    active        BOOLEAN     NOT NULL DEFAULT true,
                    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
                    last_alert_at TIMESTAMPTZ
                )
                """
            )
        conn.commit()
    finally:
        conn.close()


def fmt_dt(dt):
    return dt.astimezone().strftime("%d.%m %H:%M") if dt else "—"


def fmt_price(value):
    return f"{float(value):.2f}" if value is not None else "—"


def esc(text):
    return html.escape(str(text))


# ----------------------------------------------------------------------------- commands

HELP_TEXT = (
    "🤖 <b>Prices-Parser</b> — цены и остатки стройматериалов\n\n"
    "/status — последние снимки и расписание\n"
    "/prices &lt;слово&gt; — поиск по ценам (или просто напиши слово)\n"
    "/product &lt;слово&gt; — карточка товара и график\n"
    "/changes [дней] — изменения цен за период (по умолчанию 1 день)\n"
    "/run stok|lm — запустить парсер сейчас\n"
    "/cancel — остановить прогон\n"
    "/watch &lt;слово&gt; [порог%] — подписка на цену/наличие\n"
    "/watchlist — мои подписки\n"
    "/unwatch &lt;id&gt; — удалить подписку\n"
    "/id — id чата"
)


def cmd_help(tg, chat_id, args):
    tg.send_text(chat_id, HELP_TEXT)


def cmd_id(tg, chat_id, args):
    tg.send_text(chat_id, f"chat_id: <code>{chat_id}</code>")


def cmd_status(tg, chat_id, args):
    conn = db_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT DISTINCT source FROM price_snapshots ORDER BY source")
            sources = [row[0] for row in cur.fetchall()]
            lines = ["📊 <b>Статус мониторинга</b>"]
            for source in sources:
                cur.execute("SELECT max(collected_at) FROM price_snapshots WHERE source = %s", (source,))
                cur_at = cur.fetchone()[0]
                cur.execute(
                    """
                    SELECT count(*), count(quantity), count(*) FILTER (WHERE quantity > 0)
                    FROM price_snapshots WHERE source = %s AND collected_at = %s
                    """,
                    (source, cur_at),
                )
                rows, with_qty, in_stock = cur.fetchone()
                lines.append(
                    f"\n<b>{esc(SOURCES.get(source, source))}</b>\n"
                    f"Последний снимок: {fmt_dt(cur_at)}\n"
                    f"Позиций: {rows}, с остатком: {with_qty}, в наличии: {in_stock}"
                )
            cur.execute("SELECT count(*) FROM price_watches WHERE active")
            watches = cur.fetchone()[0]
    finally:
        conn.close()

    lines.append(f"\n🕒 Расписание: {esc(SCHEDULE_TEXT)}")
    lines.append(f"🔔 Активных подписок: {watches}")
    job = ACTIVE_JOB
    if job and job["proc"].poll() is None:
        lines.append(f"\n▶️ Идёт прогон: {esc(SOURCES.get(job['source'], job['source']))} (с {fmt_dt(job['started'])})")
    tg.send_text(chat_id, "\n".join(lines))


def cmd_prices(tg, chat_id, args):
    query = " ".join(args).strip()
    if not query:
        tg.send_text(chat_id, "Укажи слово для поиска: <code>/prices цемент</code>")
        return
    pattern = "%" + query.replace("%", "").replace("_", "") + "%"
    conn = db_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM latest_prices WHERE name ILIKE %s", (pattern,))
            total = cur.fetchone()[0]
            cur.execute(
                """
                SELECT source, name, price, price_per_unit, unit, quantity, url
                FROM latest_prices
                WHERE name ILIKE %s
                ORDER BY (quantity > 0) DESC NULLS LAST, COALESCE(price, price_per_unit) NULLS LAST, name
                LIMIT 10
                """,
                (pattern,),
            )
            rows = cur.fetchall()
    finally:
        conn.close()

    if not rows:
        tg.send_text(chat_id, f"Ничего не найдено по «{esc(query)}»")
        return

    lines = [f"🔎 <b>{esc(query)}</b>: найдено {total}" + (" (показаны первые 10)" if total > 10 else "")]
    for source, name, price, price_per_unit, unit, quantity, url in rows:
        qty = f", ост. {int(quantity)}" if quantity is not None else ""
        title = f'<a href="{esc(url)}">{esc(name)}</a>' if url else esc(name)
        main_price = price if price is not None else price_per_unit
        extra = f" ({fmt_price(price_per_unit)} ₽/{esc(unit or 'ед.')})" if price is not None and price_per_unit is not None else ""
        lines.append(f"• [{esc(source)}] {title} — <b>{fmt_price(main_price)}</b> ₽{extra}{qty}")
    lines.append("\nКарточка с графиком: <code>/product " + esc(query) + "</code>")
    tg.send_text(chat_id, "\n".join(lines))


def _render_chart(name, source, rows):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    times = [r[0] for r in rows]
    prices = [r[1] for r in rows]
    quantities = [r[2] for r in rows]

    fig, ax = plt.subplots(figsize=(8, 4), dpi=110)
    ax.plot(times, prices, marker="o", color="#37872D", linewidth=2, label="Цена, ₽")
    ax.set_ylabel("Цена, ₽")
    ax.grid(True, alpha=0.3)
    if any(q is not None for q in quantities):
        ax2 = ax.twinx()
        ax2.plot(times, [q if q is not None else float("nan") for q in quantities],
                 marker="s", color="#3274D9", linewidth=1.5, label="Остаток")
        ax2.set_ylabel("Остаток")
    ax.set_title(f"{name} [{source}]", fontsize=10)
    fig.autofmt_xdate()
    fig.tight_layout()
    path = CACHE_DIR / f"chart_{hashlib.md5(f'{source}:{name}'.encode()).hexdigest()}.png"
    fig.savefig(path)
    plt.close(fig)
    return path


def cmd_product(tg, chat_id, args):
    query = " ".join(args).strip()
    if not query:
        tg.send_text(chat_id, "Укажи товар: <code>/product цемент М500</code>")
        return
    pattern = "%" + query.replace("%", "").replace("_", "") + "%"
    conn = db_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT source, name, price, price_per_unit, unit, quantity, url, collected_at
                FROM latest_prices
                WHERE name ILIKE %s
                ORDER BY (quantity > 0) DESC NULLS LAST, length(name), source
                LIMIT 10
                """,
                (pattern,),
            )
            matches = cur.fetchall()
            if not matches:
                tg.send_text(chat_id, f"Ничего не найдено по «{esc(query)}»")
                return
            source, name, price, price_per_unit, unit, quantity, url, collected_at = matches[0]
            cur.execute(
                """
                SELECT collected_at, COALESCE(price, price_per_unit), quantity
                FROM price_snapshots
                WHERE source = %s AND name = %s
                ORDER BY collected_at
                LIMIT 500
                """,
                (source, name),
            )
            history = cur.fetchall()
    finally:
        conn.close()

    qty = f"{int(quantity)} шт" if quantity is not None else "нет данных"
    main_price = price if price is not None else price_per_unit
    lines = [
        f"📦 <b>{esc(name)}</b>",
        f"Площадка: {esc(SOURCES.get(source, source))}",
        f"Цена: <b>{fmt_price(main_price)}</b> ₽ (за упаковку/шт)",
    ]
    if price is not None and price_per_unit is not None:
        lines.append(f"Цена за ед.: {fmt_price(price_per_unit)} ₽/{esc(unit or 'ед.')}")
    lines += [
        f"Остаток: {qty}",
        f"Обновлено: {fmt_dt(collected_at)}",
        f"История: снимков {len(history)}",
    ]
    if url:
        lines.append(f'<a href="{esc(url)}">Открыть товар</a>')
    if len(matches) > 1:
        lines.append(f"\nЕщё совпадений: {len(matches) - 1} — уточни запрос или <code>/prices {esc(query)}</code>")
    caption = "\n".join(lines)

    if len(history) >= 2:
        try:
            path = _render_chart(name, source, history)
            response = tg.send_photo(chat_id, path, caption)
            if response.get("ok"):
                return
        except Exception as err:
            logger.error(f"График не построен: {err}")
    tg.send_text(chat_id, caption)


def cmd_changes(tg, chat_id, args):
    days = 1
    if args:
        try:
            days = max(1, int(args[0]))
        except ValueError:
            tg.send_text(chat_id, "Формат: <code>/changes 7</code> (дней)")
            return
    conn = db_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT DISTINCT source FROM price_snapshots ORDER BY source")
            sources = [row[0] for row in cur.fetchall()]
            lines = [f"📈 <b>Изменения цен за {days} дн.</b>"]
            for source in sources:
                cur.execute("SELECT max(collected_at) FROM price_snapshots WHERE source = %s", (source,))
                cur_at = cur.fetchone()[0]
                if cur_at is None:
                    continue
                cur.execute(
                    """
                    SELECT max(collected_at) FROM price_snapshots
                    WHERE source = %s AND collected_at <= %s - (%s || ' days')::interval
                    """,
                    (source, cur_at, days),
                )
                prev_at = cur.fetchone()[0]
                title = SOURCES.get(source, source)
                if prev_at is None:
                    lines.append(f"\n<b>{esc(title)}</b>: нет снимка старше {days} дн.")
                    continue
                cur.execute(
                    """
                    SELECT c.name, p.price, c.price,
                           round((c.price / p.price - 1) * 100, 1) AS pct
                    FROM (SELECT name, price FROM price_snapshots
                          WHERE source = %s AND collected_at = %s AND price IS NOT NULL) c
                    JOIN (SELECT DISTINCT ON (name) name, price FROM price_snapshots
                          WHERE source = %s AND collected_at = %s AND price IS NOT NULL
                          ORDER BY name, collected_at DESC) p
                      USING (name)
                    WHERE p.price > 0
                      AND abs(c.price / p.price - 1) * 100 >= 1
                    ORDER BY abs(c.price / p.price - 1) DESC
                    LIMIT 10
                    """,
                    (source, cur_at, source, prev_at),
                )
                rows = cur.fetchall()
                lines.append(f"\n<b>{esc(title)}</b> ({fmt_dt(prev_at)} → {fmt_dt(cur_at)}):")
                if not rows:
                    lines.append("  изменений нет")
                for name, old, new, pct in rows:
                    arrow = "📈" if pct > 0 else "📉"
                    lines.append(f"  {arrow} {esc(name)}: {fmt_price(old)} → {fmt_price(new)} ({pct:+.1f}%)")
    finally:
        conn.close()
    tg.send_text(chat_id, "\n".join(lines))


def _watch_job(proc, source):
    global ACTIVE_JOB
    rc = proc.wait()
    logger.info(f"Прогон {source} завершён, код {rc}")
    with JOB_LOCK:
        ACTIVE_JOB = None


def cmd_run(tg, chat_id, args):
    global ACTIVE_JOB
    if not args:
        tg.send_text(chat_id, "Укажи площадку: <code>/run stok</code> или <code>/run lm</code>")
        return
    source = SOURCE_ALIASES.get(args[0].lower())
    if not source:
        tg.send_text(chat_id, "Не понял площадку. Нужно: <code>/run stok</code> или <code>/run lm</code>")
        return
    with JOB_LOCK:
        if ACTIVE_JOB and ACTIVE_JOB["proc"].poll() is None:
            tg.send_text(chat_id, f"Уже идёт прогон {esc(SOURCES.get(ACTIVE_JOB['source'], ACTIVE_JOB['source']))} — /cancel чтобы остановить")
            return
        script = PROJECT_ROOT / SCRIPTS[source]
        proc = subprocess.Popen(
            [str(script)], cwd=str(PROJECT_ROOT),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )
        ACTIVE_JOB = {"proc": proc, "source": source, "started": datetime.now(timezone.utc)}
    threading.Thread(target=_watch_job, args=(proc, source), daemon=True).start()
    eta = "~43 мин" if source == "leroymerlin" else "~10 с"
    tg.send_text(chat_id, f"▶️ Запущен прогон {esc(SOURCES[source])} ({eta}). Итог придёт сюда же.")


def cmd_cancel(tg, chat_id, args):
    global ACTIVE_JOB
    with JOB_LOCK:
        job = ACTIVE_JOB
        if not job or job["proc"].poll() is not None:
            tg.send_text(chat_id, "Сейчас нет активного прогона")
            return
        try:
            os.killpg(os.getpgid(job["proc"].pid), signal.SIGTERM)
        except Exception as err:
            logger.error(f"Не удалось остановить прогон: {err}")
        ACTIVE_JOB = None
    tg.send_text(chat_id, "⏹ Прогон остановлен")


def cmd_watch(tg, chat_id, args):
    tokens = list(args)
    threshold = 5.0
    if len(tokens) > 1 and re.fullmatch(r"\d+(?:[.,]\d+)?", tokens[-1]):
        threshold = float(tokens[-1].replace(",", "."))
        tokens = tokens[:-1]
    pattern = " ".join(tokens).strip()
    if not pattern:
        tg.send_text(chat_id, "Формат: <code>/watch цемент М500 3</code> (порог % необязателен, по умолчанию 5)")
        return
    conn = db_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO price_watches (chat_id, pattern, threshold_pct) VALUES (%s, %s, %s) RETURNING id",
                (chat_id, pattern, threshold),
            )
            watch_id = cur.fetchone()[0]
        conn.commit()
    finally:
        conn.close()
    tg.send_text(
        chat_id,
        f"🔔 Подписка #{watch_id}: «{esc(pattern)}», порог {threshold:g}%.\n"
        "Бот напишет при изменении цены или наличии (0 ↔ есть) после прогона.",
    )


def cmd_watchlist(tg, chat_id, args):
    conn = db_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, pattern, threshold_pct, active FROM price_watches WHERE chat_id = %s ORDER BY id",
                (chat_id,),
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    if not rows:
        tg.send_text(chat_id, "Подписок нет. Добавить: <code>/watch цемент 3</code>")
        return
    lines = ["🔔 <b>Подписки</b>"]
    for watch_id, pattern, threshold, active in rows:
        status = "" if active else " (выкл)"
        lines.append(f"#{watch_id} — «{esc(pattern)}», порог {float(threshold):g}%{status}")
    lines.append("\nУдалить: <code>/unwatch &lt;id&gt;</code>")
    tg.send_text(chat_id, "\n".join(lines))


def cmd_unwatch(tg, chat_id, args):
    if not args or not args[0].lstrip("#").isdigit():
        tg.send_text(chat_id, "Формат: <code>/unwatch 3</code>")
        return
    watch_id = int(args[0].lstrip("#"))
    conn = db_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM price_watches WHERE id = %s AND chat_id = %s RETURNING id", (watch_id, chat_id))
            deleted = cur.fetchone()
        conn.commit()
    finally:
        conn.close()
    tg.send_text(chat_id, f"Подписка #{watch_id} удалена" if deleted else f"Подписка #{watch_id} не найдена")


COMMANDS = {
    "/start": cmd_help,
    "/help": cmd_help,
    "/id": cmd_id,
    "/status": cmd_status,
    "/prices": cmd_prices,
    "/product": cmd_product,
    "/changes": cmd_changes,
    "/run": cmd_run,
    "/cancel": cmd_cancel,
    "/watch": cmd_watch,
    "/watchlist": cmd_watchlist,
    "/unwatch": cmd_unwatch,
}


def handle_update(tg, update, allowed_chat_id):
    message = update.get("message") or {}
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    text = (message.get("text") or "").strip()
    logger.info(f"update: chat={chat_id} from={(message.get('from') or {}).get('id')} text={text[:80]!r}")
    if not chat_id or not text:
        return
    if allowed_chat_id and chat_id != allowed_chat_id:
        logger.warning(f"Доступ запрещён для chat_id={chat_id}")
        return
    if text.startswith("/"):
        parts = text.split()
        command = parts[0].split("@")[0].lower()
        args = parts[1:]
        handler = COMMANDS.get(command)
        if handler is None:
            tg.send_text(chat_id, f"Не знаю команду {esc(command)}. /help — список.")
            return
        handler(tg, chat_id, args)
    else:
        cmd_prices(tg, chat_id, text.split())


def poll_loop(tg, allowed_chat_id):
    offset = None
    while True:
        params = {"timeout": 50, "allowed_updates": ["message"]}
        if offset is not None:
            params["offset"] = offset
        response = tg.call("getUpdates", http_timeout=70, **params)
        if not response.get("ok"):
            time.sleep(5)
            continue
        for update in response.get("result", []):
            offset = update["update_id"] + 1
            try:
                handle_update(tg, update, allowed_chat_id)
            except Exception as err:
                logger.exception(f"Ошибка обработки update: {err}")


def main():
    load_dotenv()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    lock = open(CACHE_DIR / "bot.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        logger.error("Бот уже запущен (lock занят) — выхожу")
        return

    token = TOKEN_FILE.read_text(encoding="utf-8").strip()
    proxy = os.environ.get("TELEGRAM_PROXY", "")
    allowed_chat_id = int(os.environ.get("TELEGRAM_CHAT_ID", "0") or 0)
    ensure_schema()

    tg = Telegram(token, proxy)
    me = tg.call("getMe")
    if not me.get("ok"):
        logger.error(f"getMe не удался: {me}")
        return
    logger.info(f"бот @{me['result'].get('username')} запущен (allowed chat_id={allowed_chat_id})")
    poll_loop(tg, allowed_chat_id)


if __name__ == "__main__":
    main()
