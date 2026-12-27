"""
Сохранение результатов парсинга цен: PostgreSQL + CSV в каталог output/.

Заменяет запись в Zabbix. Подключение к БД берётся из переменных окружения
или из файла .env в корне проекта (см. .env.example):

    PRICES_DB_HOST      — адрес сервера БД (по умолчанию 192.168.1.54)
    PRICES_DB_PORT      — порт (по умолчанию 5432)
    PRICES_DB_NAME      — имя БД (по умолчанию prices)
    PRICES_DB_USER      — пользователь (по умолчанию prices)
    PRICES_DB_PASSWORD  — пароль

Каждый запуск получает один collected_at (UTC) и пишет снимок:
  - строки в таблицу price_snapshots;
  - CSV-файл output/<source>_<YYYYMMDD-HHMMSS>.csv.

Схема БД: db/init.sql (таблица price_snapshots, вьюха latest_prices).
"""
import csv
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from loguru import logger

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = PROJECT_ROOT / "output"

DEFAULT_CONFIG = {
    "host": "192.168.1.54",
    "port": 5432,
    "dbname": "prices",
    "user": "prices",
    "password": "",
}

CSV_COLUMNS = [
    "collected_at",
    "source",
    "name",
    "price",
    "price_per_unit",
    "unit",
    "quantity",
    "url",
    "extra",
]

_UNIT_PATTERNS = (
    ("kg", re.compile(r"(?:кг\b|кг\.|килограмм)", re.IGNORECASE)),
    ("l", re.compile(r"(?:литр|л\b|л\.)", re.IGNORECASE)),
    ("pcs", re.compile(r"(?:штук|шт\b|шт\.)", re.IGNORECASE)),
)


def load_dotenv(path=None):
    """Минимальный загрузчик .env: KEY=VALUE, без перезаписи уже заданных переменных."""
    env_path = Path(path) if path else PROJECT_ROOT / ".env"
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def get_db_config():
    load_dotenv()
    return {
        "host": os.environ.get("PRICES_DB_HOST", DEFAULT_CONFIG["host"]),
        "port": int(os.environ.get("PRICES_DB_PORT", DEFAULT_CONFIG["port"])),
        "dbname": os.environ.get("PRICES_DB_NAME", DEFAULT_CONFIG["dbname"]),
        "user": os.environ.get("PRICES_DB_USER", DEFAULT_CONFIG["user"]),
        "password": os.environ.get("PRICES_DB_PASSWORD", DEFAULT_CONFIG["password"]),
    }


def _to_float(value):
    if value is None or value == "":
        return None
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


def _detect_unit(name):
    if not name:
        return None
    for unit, pattern in _UNIT_PATTERNS:
        if pattern.search(name):
            return unit
    return None


def product_to_row(product, source, collected_at):
    """ProductsElement -> строка для БД/CSV."""
    monitoring = {}
    try:
        monitoring = product.get_monitoring_value() or {}
    except Exception as err:  # защита от неполных наследников ProductsElement
        logger.warning(f"[DB] Не удалось получить monitoring-значения для [{product.get_name()}]: {err}")

    price = _to_float(monitoring.get("price"))
    price_per_unit = _to_float(monitoring.get("price_for_kg"))
    if price is None and price_per_unit is None:
        price = _to_float(product.get_price())

    quantity = monitoring.get("quantity")
    if quantity is None and hasattr(product, "get_quantity"):
        try:
            quantity = product.get_quantity()
        except Exception:
            quantity = None

    extra = {
        key: value
        for key, value in monitoring.items()
        if key not in ("price", "price_for_kg", "quantity")
    }

    return {
        "collected_at": collected_at,
        "source": source,
        "name": product.get_name(),
        "price": price,
        "price_per_unit": price_per_unit,
        "unit": _detect_unit(product.get_name()),
        "quantity": _to_float(quantity),
        "url": product.get_url(),
        "extra": extra,
    }


class PricesDb:
    def __init__(self, config=None, output_dir=None):
        self.config = get_db_config()
        if config:
            self.config.update(config)
        self.output_dir = Path(output_dir) if output_dir else OUTPUT_DIR
        self._conn = None

    def connect(self):
        import psycopg2

        self._conn = psycopg2.connect(**self.config)
        self._conn.autocommit = False
        return self._conn

    @property
    def conn(self):
        if self._conn is None or self._conn.closed:
            self.connect()
        return self._conn

    def close(self):
        if self._conn is not None and not self._conn.closed:
            self._conn.close()
        self._conn = None

    def export_csv(self, rows, source, collected_at):
        self.output_dir.mkdir(parents=True, exist_ok=True)
        stamp = collected_at.strftime("%Y%m%d-%H%M%S")
        safe_source = re.sub(r"[^A-Za-z0-9_.-]+", "_", source)
        path = self.output_dir / f"{safe_source}_{stamp}.csv"
        with open(path, "w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=CSV_COLUMNS)
            writer.writeheader()
            for row in rows:
                csv_row = dict(row)
                csv_row["collected_at"] = collected_at.isoformat()
                csv_row["extra"] = json.dumps(row["extra"], ensure_ascii=False, default=str)
                writer.writerow(csv_row)
        return path

    def save_rows(self, rows):
        from psycopg2.extras import execute_values

        sql = """
            INSERT INTO price_snapshots
                (collected_at, source, name, price, price_per_unit, unit, quantity, url, extra)
            VALUES %s
            ON CONFLICT (source, name, collected_at) DO UPDATE SET
                price = EXCLUDED.price,
                price_per_unit = EXCLUDED.price_per_unit,
                unit = EXCLUDED.unit,
                quantity = EXCLUDED.quantity,
                url = EXCLUDED.url,
                extra = EXCLUDED.extra
        """
        values = [
            (
                row["collected_at"],
                row["source"],
                row["name"],
                row["price"],
                row["price_per_unit"],
                row["unit"],
                row["quantity"],
                row["url"],
                json.dumps(row["extra"], ensure_ascii=False, default=str),
            )
            for row in rows
        ]
        with self.conn.cursor() as cursor:
            execute_values(cursor, sql, values, page_size=500)
        self.conn.commit()
        return len(values)

    def save_products(self, products, source, collected_at=None):
        """Сохраняет Products в БД и CSV. Возвращает (количество строк, путь к CSV)."""
        collected_at = collected_at or datetime.now(timezone.utc)
        rows = [
            product_to_row(products[name], source, collected_at)
            for name in products.keys()
        ]
        csv_path = self.export_csv(rows, source, collected_at)
        if rows:
            self.save_rows(rows)
        logger.info(
            f"[DB] Сохранено [{len(rows)} шт] source=[{source}] "
            f"в БД [{self.config['host']}:{self.config['port']}/{self.config['dbname']}] "
            f"и CSV [{csv_path}]"
        )
        return len(rows), csv_path


def save_products_to_storage(products, source):
    """Точка входа для парсеров: записать товары в БД и output/*.csv."""
    storage = PricesDb()
    try:
        return storage.save_products(products, source)
    finally:
        storage.close()


if __name__ == "__main__":
    from ProductsElements.Products import Products
    from ProductsElements.ProductsElement import ProductsElement
    from ProductsElements.ProductsElementWithQuantity import ProductsElementWithQuantity

    demo = Products()
    demo.append(ProductsElementWithQuantity("Песок сухой 25 кг", 349.5, "https://example.test/1", 12))
    demo.append(ProductsElement("Цемент М500 50кг", 520.0, "https://example.test/2"))
    count, csv_file = save_products_to_storage(demo, "selftest")
    print(f"Сохранено строк: {count}, CSV: {csv_file}")
