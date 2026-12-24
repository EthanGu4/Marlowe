-- Marlowe research database: candidate pairs, hand labels and model judgements.
-- Kept apart from marlowe.duckdb so these commands never contend with the scanner for
-- DuckDB's single-writer lock; markets come from the scanner's Parquet export.
-- All timestamps are UTC, stored as TIMESTAMP without a zone; money is integer micro-dollars.
-- Statements must stay idempotent: db.migrate() runs this file on every start.
--
-- A pair is always stored with market_a < market_b (by id), and relations are named from A's
-- side: a_implies_b, b_implies_a, equivalent, excludes, none. Hand labels may also be unsure.

CREATE TABLE IF NOT EXISTS schema_version (
    version    INTEGER PRIMARY KEY,
    applied_ts TIMESTAMP NOT NULL
);

-- Pairs from different events whose question and rules read alike: the link finder's input.
-- Rebuilt by each `marlowe candidates` run.
CREATE TABLE IF NOT EXISTS candidates (
    market_a     VARCHAR NOT NULL,
    market_b     VARCHAR NOT NULL,
    similarity   DOUBLE NOT NULL,     -- cosine similarity of the two embeddings
    cross_venue  BOOLEAN NOT NULL,
    priority     INTEGER NOT NULL,    -- queue position for judging: 1 goes first
    found_ts     TIMESTAMP NOT NULL,
    PRIMARY KEY (market_a, market_b)
);

-- The answer key: relations judged by a person reading both markets' full rules.
CREATE TABLE IF NOT EXISTS labels (
    market_a     VARCHAR NOT NULL,
    market_b     VARCHAR NOT NULL,
    rules_hash_a VARCHAR NOT NULL,    -- the rules the label was made against
    rules_hash_b VARCHAR NOT NULL,
    relation     VARCHAR NOT NULL,
    labeler      VARCHAR NOT NULL,    -- 'human' for now
    note         VARCHAR,
    labeled_ts   TIMESTAMP NOT NULL,
    PRIMARY KEY (market_a, market_b, labeler)
);

-- Judgements from local link classifiers, scored against the hand labels.
CREATE TABLE IF NOT EXISTS model_judgements (
    market_a     VARCHAR NOT NULL,
    market_b     VARCHAR NOT NULL,
    rules_hash_a VARCHAR NOT NULL,
    rules_hash_b VARCHAR NOT NULL,
    model        VARCHAR NOT NULL,
    relation     VARCHAR NOT NULL,
    confidence   DOUBLE NOT NULL,
    judged_ts    TIMESTAMP NOT NULL,
    PRIMARY KEY (market_a, market_b, rules_hash_a, rules_hash_b, model)
);
