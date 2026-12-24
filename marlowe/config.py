"""All runtime settings, loaded once from environment variables (and an optional .env file).

Every tunable number lives here so the rest of the code never hard-codes intervals, URLs or
limits. Override any field with an environment variable named ``MARLOWE_<FIELD_NAME>``.
"""

from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Marlowe settings. Defaults are safe for local development."""

    model_config = SettingsConfigDict(env_prefix="MARLOWE_", env_file=".env", extra="ignore")

    data_dir: Path = Path("data")
    log_level: str = "INFO"

    # Scanning
    scan_interval_seconds: int = Field(default=300, gt=0)
    # The focused scan of linked markets: polled often, written in buffered files, and its
    # Polymarket token lookups redone hourly so closed markets drop out.
    focus_interval_seconds: float = Field(default=30.0, gt=0)
    focus_flush_seconds: float = Field(default=600.0, gt=0)
    focus_refresh_seconds: float = Field(default=3600.0, gt=0)
    # The coherence engine prices the newest scans first after each broad scan, at most this
    # many per cycle, so a backlog never holds up the next scan; `marlowe coherence` does all.
    coherence_scans_per_cycle: int = Field(default=12, gt=0)
    # The settled-history dataset (`marlowe history`): events that closed in the last
    # history_days, at most history_events_per_series per series, with hourly quotes from at
    # most history_window_days before each close. Small enough to download beside the scanners
    # in a few hours; widen it once the evaluation shows what it needs.
    history_days: int = Field(default=30, gt=0)
    history_window_days: int = Field(default=14, gt=0, le=365)
    history_events_per_series: int = Field(default=8, gt=0)

    # Market selection. Kalshi tags categories on series; Polymarket uses numeric tag ids
    # (1 = Sports, 2 = Politics, checked via GET /tags/slug/{slug} on 2026-12-21).
    kalshi_categories: list[str] = ["Sports", "Politics", "Elections"]
    polymarket_tag_ids: list[int] = [1, 2]

    # Venue endpoints
    kalshi_base_url: str = "https://api.elections.kalshi.com/trade-api/v2"
    polymarket_gamma_url: str = "https://gamma-api.polymarket.com"
    polymarket_clob_url: str = "https://clob.polymarket.com"

    # Violation flags: net edge per share must beat the buffer at a bundle of at least this
    # many shares. Smaller edges are still recorded, for the funnel.
    flag_buffer_dollars: Decimal = Field(default=Decimal("0.01"), ge=0)
    flag_min_shares: Decimal = Field(default=Decimal("10"), gt=0)

    # Kalshi paging and caching
    kalshi_series_refresh_seconds: float = Field(default=6 * 3600, gt=0)
    kalshi_max_event_pages: int = Field(default=1000, gt=0)

    # Polymarket paging
    polymarket_max_pages_per_tag: int = Field(default=1000, gt=0)

    # Embeddings for candidate search: a small sentence-transformers model run on the CPU.
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_batch_size: int = Field(default=64, gt=0)

    # Candidate pairs: each market's nearest neighbours by embedding, from other events only
    # (same-event links are structural), closing within the gap of each other, and in the same
    # category group. Kalshi files elections apart from politics; Polymarket does not.
    candidate_neighbors: int = Field(default=5, gt=0)
    candidate_min_similarity: float = Field(default=0.6, ge=-1, le=1)
    candidate_max_close_gap_days: int = Field(default=45, ge=0)
    candidate_category_groups: dict[str, str] = {"Elections": "Politics"}

    # Hand labels: a seeded random sample from the front of the candidate queue.
    label_pool_size: int = Field(default=1000, gt=0)
    label_target: int = Field(default=200, gt=0)
    label_seed: int = 7

    # The free local link finder: a zero-shot NLI cross-encoder run on the CPU. A relation
    # needs its entailment (or contradiction) probability at or above the threshold.
    nli_model: str = "cross-encoder/nli-roberta-base"
    nli_batch_size: int = Field(default=16, gt=0)
    nli_threshold: float = Field(default=0.5, gt=0, le=1)

    # Confidence thresholds at which `marlowe report` scores the finder.
    report_thresholds: list[float] = [0.5, 0.7, 0.9]

    # HTTP behaviour: per-venue request budget, timeouts and retry backoff
    http_timeout_seconds: float = Field(default=20.0, gt=0)
    http_max_retries: int = Field(default=5, ge=0)
    http_backoff_base_seconds: float = Field(default=0.5, gt=0)
    http_backoff_max_seconds: float = Field(default=30.0, gt=0)
    # Kalshi answered HTTP 429 at 10 requests/second unauthenticated; 4 ran clean overnight.
    kalshi_requests_per_second: float = Field(default=4.0, gt=0)
    polymarket_requests_per_second: float = Field(default=20.0, gt=0)
    # The focused scan runs as its own process beside the broad scan, so the two budgets add
    # up: 4 + 1 stays well under the 10 per second at which Kalshi started refusing.
    focus_kalshi_requests_per_second: float = Field(default=1.0, gt=0)
    focus_polymarket_requests_per_second: float = Field(default=2.0, gt=0)
    # The history download adds a third Kalshi budget: 4 + 1 + 1 = 6 per second in all.
    history_kalshi_requests_per_second: float = Field(default=1.0, gt=0)

    @property
    def database_path(self) -> Path:
        """Location of the DuckDB database file."""
        return self.data_dir / "marlowe.duckdb"

    @property
    def markets_export_path(self) -> Path:
        """Parquet copy of the markets table, rewritten after every scan."""
        return self.data_dir / "markets.parquet"

    @property
    def labeled_links_path(self) -> Path:
        """Hand-labeled links, written by the research commands for the scanner's checks."""
        return self.data_dir / "labeled_links.parquet"

    @property
    def embeddings_path(self) -> Path:
        """Cache of market embeddings, keyed by market, rules hash and model."""
        return self.data_dir / "embeddings.parquet"

    @property
    def research_database_path(self) -> Path:
        """Candidates, hand labels and model judgements: everything the scanner never writes."""
        return self.data_dir / "research.duckdb"

    @property
    def reports_dir(self) -> Path:
        """Parquet exports of violations and paper trades, for the dashboard."""
        return self.data_dir / "reports"

    @property
    def fair_dir(self) -> Path:
        """Root of the coherence engine's fair prices, one file per scan."""
        return self.data_dir / "fair"

    @property
    def history_dir(self) -> Path:
        """Root of the settled-history dataset: markets and hourly quotes per series."""
        return self.data_dir / "history"

    @property
    def focus_dir(self) -> Path:
        """Root of the focused scan's date-partitioned Parquet files."""
        return self.data_dir / "focus"

    @property
    def snapshots_dir(self) -> Path:
        """Root of the date-partitioned Parquet snapshot files."""
        return self.data_dir / "snapshots"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings, read from the environment on first use."""
    return Settings()
