-- История цен и остатков (вместо Zabbix).
-- Один запуск парсера = один collected_at (UTC) для всех позиций источника.

CREATE TABLE IF NOT EXISTS price_snapshots (
    id             BIGSERIAL PRIMARY KEY,
    collected_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    source         TEXT        NOT NULL,
    name           TEXT        NOT NULL,
    price          NUMERIC(14, 2),
    price_per_unit NUMERIC(14, 2),
    unit           TEXT,
    quantity       NUMERIC(14, 2),
    url            TEXT,
    extra          JSONB       NOT NULL DEFAULT '{}'::jsonb
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_price_snapshots_run
    ON price_snapshots (source, name, collected_at);

CREATE INDEX IF NOT EXISTS idx_price_snapshots_source_name_time
    ON price_snapshots (source, name, collected_at DESC);

CREATE INDEX IF NOT EXISTS idx_price_snapshots_time
    ON price_snapshots (collected_at DESC);

-- Последние известные значения по каждому товару каждого источника.
CREATE OR REPLACE VIEW latest_prices AS
SELECT DISTINCT ON (source, name) *
FROM price_snapshots
ORDER BY source, name, collected_at DESC;

-- Подписки Telegram-бота (/watch): алерты по скачку цены или смене наличия.
CREATE TABLE IF NOT EXISTS price_watches (
    id            BIGSERIAL PRIMARY KEY,
    chat_id       BIGINT       NOT NULL,
    pattern       TEXT         NOT NULL,
    threshold_pct NUMERIC(6,2) NOT NULL DEFAULT 5,
    active        BOOLEAN      NOT NULL DEFAULT true,
    created_at    TIMESTAMPTZ  NOT NULL DEFAULT now(),
    last_alert_at TIMESTAMPTZ
);
