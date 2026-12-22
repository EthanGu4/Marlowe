-- Marlowe DuckDB schema. All timestamps are UTC, stored as TIMESTAMP without a zone.
-- Money columns are integer micro-dollars; size columns are integer micro-shares.
-- Statements must stay idempotent: db.migrate() runs this file on every start.
-- This file is always the latest schema. A change to an existing table also needs a step in
-- db.MIGRATIONS so older databases catch up; new columns go at the end of their table.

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
    updated_ts    TIMESTAMP NOT NULL,
    -- added in schema version 2
    outcome_label   VARCHAR NOT NULL DEFAULT '',   -- what sets this market apart in its event
    exclusive_event BOOLEAN NOT NULL DEFAULT false, -- venue says at most one market is Yes
    strike_type     VARCHAR,                        -- ladder markets only, see StrikeType
    floor_strike    DOUBLE,
    cap_strike      DOUBLE
);

-- A claimed rule between two markets. For "implies", market_a implies market_b; for
-- "excludes", the pair is unordered with market_a < market_b. Only verified links may reach
-- the paper desk.
CREATE TABLE IF NOT EXISTS links (
    id            VARCHAR PRIMARY KEY,
    market_a      VARCHAR NOT NULL,
    market_b      VARCHAR NOT NULL,
    relation      VARCHAR NOT NULL,   -- implies | excludes
    source        VARCHAR NOT NULL,   -- structural (later: llm, model, human)
    confidence    DOUBLE NOT NULL,
    evidence      VARCHAR NOT NULL,
    verified      BOOLEAN NOT NULL,
    rules_hash_a  VARCHAR NOT NULL,   -- rules versions the evidence was judged against
    rules_hash_b  VARCHAR NOT NULL,
    first_seen_ts TIMESTAMP NOT NULL,
    updated_ts    TIMESTAMP NOT NULL
);
