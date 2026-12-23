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
    cap_strike      DOUBLE,
    -- added in schema version 3
    underlying      VARCHAR NOT NULL DEFAULT ''     -- what a ladder's strike measures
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

-- Three or more markets tied by one rule (see links/groups.py). outcomes lists every way the
-- group can resolve: outcomes[s][j] is true when market_ids[j] is Yes in outcome s.
CREATE TABLE IF NOT EXISTS link_groups (
    id            VARCHAR PRIMARY KEY,
    venue         VARCHAR NOT NULL,
    event_id      VARCHAR NOT NULL,
    kind          VARCHAR NOT NULL,   -- exclusive
    market_ids    VARCHAR[] NOT NULL,
    rules_hashes  VARCHAR[] NOT NULL, -- rules versions the evidence was judged against
    outcomes      BOOLEAN[][] NOT NULL,
    evidence      VARCHAR NOT NULL,
    verified      BOOLEAN NOT NULL,
    first_seen_ts TIMESTAMP NOT NULL,
    updated_ts    TIMESTAMP NOT NULL
);

-- One episode of a linked pair or group priced below $1: it starts the first scan it is
-- violated and continues while every following scan still shows it. Edges are micro-dollars;
-- per-share edges are per $1 of guaranteed payout, sizes are micro-shares.
CREATE TABLE IF NOT EXISTS violations (
    id                       VARCHAR PRIMARY KEY,   -- link or group id + first seen time
    link_id                  VARCHAR NOT NULL,      -- a link id, or a group id (see subject)
    first_seen_ts            TIMESTAMP NOT NULL,
    last_seen_ts             TIMESTAMP NOT NULL,
    scans_seen               INTEGER NOT NULL,
    max_gross_edge_per_share BIGINT NOT NULL,      -- before fees
    max_net_edge_per_share   BIGINT NOT NULL,      -- after fees, at the bundle size
    max_net_edge             BIGINT NOT NULL,      -- whole bundle, after fees
    max_size                 BIGINT NOT NULL,
    flagged_scans            INTEGER NOT NULL,     -- scans above the buffer at minimum size
    -- added in schema version 4
    subject                  VARCHAR NOT NULL DEFAULT 'link',  -- link | group | labeled_link
    -- added in schema version 5: the first scan the episode cleared the buffer at real size
    first_flagged_ts         TIMESTAMP
);

-- Scans each checker has processed, so a rerun only checks new ones (and backfills history).
-- The pair and group checks keep separate lists: a checker added later still backfills.
CREATE TABLE IF NOT EXISTS checked_scans (
    scan_ts         TIMESTAMP PRIMARY KEY,
    links_checked   INTEGER NOT NULL,
    violations      INTEGER NOT NULL,
    flagged         INTEGER NOT NULL,
    checked_ts      TIMESTAMP NOT NULL
);

-- The paper desk: one simulated trade per flagged episode, entered one scan after detection
-- at that scan's prices (no lookahead), held to resolution. Status: open, gone (no longer
-- worth entering one scan later), settled, broken (paid less than guaranteed: a wrong link).
CREATE TABLE IF NOT EXISTS paper_trades (
    id                VARCHAR PRIMARY KEY,   -- subject id + detection time
    subject           VARCHAR NOT NULL,      -- link | group | labeled_link
    subject_id        VARCHAR NOT NULL,
    detected_ts       TIMESTAMP NOT NULL,
    entry_ts          TIMESTAMP NOT NULL,
    status            VARCHAR NOT NULL,
    legs              VARCHAR NOT NULL,      -- JSON list of market, outcome, price, shares, cost, fee
    size              BIGINT NOT NULL,       -- micro-shares of guaranteed $1 payout
    cost              BIGINT NOT NULL,
    fees              BIGINT NOT NULL,
    guaranteed_payout BIGINT NOT NULL,
    resolve_by_ts     TIMESTAMP,             -- latest close of the legs' markets
    settled_ts        TIMESTAMP,
    settled_payout    BIGINT
);

CREATE TABLE IF NOT EXISTS checked_labeled_scans (
    scan_ts         TIMESTAMP PRIMARY KEY,
    links_checked   INTEGER NOT NULL,
    violations      INTEGER NOT NULL,
    flagged         INTEGER NOT NULL,
    checked_ts      TIMESTAMP NOT NULL
);

-- What each ledger last checked against. The hand-labeled links change when labels do, and
-- then their ledger starts over, so every scan on disk is checked with the current labels.
CREATE TABLE IF NOT EXISTS ledger_state (
    ledger      VARCHAR PRIMARY KEY,
    fingerprint VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS checked_group_scans (
    scan_ts         TIMESTAMP PRIMARY KEY,
    groups_checked  INTEGER NOT NULL,
    violations      INTEGER NOT NULL,
    flagged         INTEGER NOT NULL,
    checked_ts      TIMESTAMP NOT NULL
);
