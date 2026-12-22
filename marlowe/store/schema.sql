-- Marlowe DuckDB schema. All timestamps are UTC, stored as TIMESTAMP without a zone.
-- Money columns are integer micro-dollars; size columns are integer micro-shares.
-- Statements must stay idempotent: db.migrate() runs this file on every start.

CREATE TABLE IF NOT EXISTS schema_version (
    version    INTEGER PRIMARY KEY,
    applied_ts TIMESTAMP NOT NULL
);

CREATE TABLE IF NOT EXISTS markets (
    id            VARCHAR PRIMARY KEY,   -- "<venue>:<venue market id>"
    venue         VARCHAR NOT NULL,
    event_id      VARCHAR NOT NULL,
    event_title   VARCHAR NOT NULL,
    question      VARCHAR NOT NULL,
    rules_text    VARCHAR NOT NULL,
    rules_hash    VARCHAR NOT NULL,      -- sha256 of rules_text; a change invalidates links
    category      VARCHAR NOT NULL,
    close_ts      TIMESTAMP NOT NULL,
    status        VARCHAR NOT NULL,
    result        VARCHAR,
    fee_rate      DECIMAL(12, 6) NOT NULL,  -- venue's own fee parameter, see checks/fees.py
    first_seen_ts TIMESTAMP NOT NULL,
    updated_ts    TIMESTAMP NOT NULL
);
