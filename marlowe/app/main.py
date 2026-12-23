"""Marlowe's dashboard: the markets, the mispricings found in them, and the paper desk's bets.

Run with ``uv run streamlit run marlowe/app/main.py`` from the folder whose ``data/`` the
scanner writes. It reads only the scanner's Parquet exports, so it never blocks the scanner.
"""

from pathlib import Path

import polars as pl
import streamlit as st

from marlowe.app.charts import (
    asks_chart,
    bundle_cost_chart,
    bundle_cost_history,
    funnel_chart,
    returns_chart,
)
from marlowe.app.data import (
    DashboardData,
    desk_totals,
    load_dashboard_data,
    paper_trades,
    price_history,
    trades_table,
)
from marlowe.config import get_settings
from marlowe.evaluate.funnel import funnel
from marlowe.store.reports import ReportPaths

SUBJECTS = {
    "All": None,
    "Hand-labeled cross-venue links": "labeled_link",
    "Venue-marked pairs": "link",
    "Groups of 3+ markets": "group",
}
REFRESH_SECONDS = 60


@st.cache_data(ttl=REFRESH_SECONDS)
def _load(data_dir: str) -> DashboardData:
    root = Path(data_dir)
    return load_dashboard_data(root / "markets.parquet", ReportPaths.under(root / "reports"))


@st.cache_data(ttl=REFRESH_SECONDS)
def _history(snapshots_dir: str, market_ids: tuple[str, ...]) -> pl.DataFrame:
    return price_history(Path(snapshots_dir), list(market_ids))


def _questions(markets: pl.DataFrame) -> dict[str, str]:
    return dict(zip(markets["id"].to_list(), markets["question"].to_list(), strict=True))


def _of_subject(frame: pl.DataFrame, subject: str | None, column: str = "subject") -> pl.DataFrame:
    if subject is None or frame.is_empty():
        return frame
    return frame.filter(pl.col(column) == subject)


def overview(data: DashboardData, subject: str | None) -> None:
    scans = data.checked_scans["scan_ts"].n_unique() if not data.checked_scans.is_empty() else 0
    last = data.checked_scans.select(pl.col("scan_ts").max()).item() if scans else None
    columns = st.columns(4)
    columns[0].metric("Scans checked", f"{scans:,}")
    columns[1].metric("Markets tracked", f"{data.markets.height:,}")
    columns[2].metric("Violation episodes", f"{_of_subject(data.violations, subject).height:,}")
    columns[3].metric("Last scan (UTC)", f"{last:%b %d %H:%M}" if last else "none yet")
    st.subheader("Where apparent edge goes")
    st.caption(
        "Each stage keeps the episodes that pass it: some bundle cost under $1 (seen), still "
        "under $1 after both venues' fees, cleared the 1c buffer at real size (tradable), "
        "still cleared it one scan later at the prices then (entered), not yet resolved (open)."
    )
    if data.violations.is_empty():
        st.info("No violations exported yet: the scanner writes them after each round of checks.")
        return
    trades = _of_subject(data.trades, subject)
    st.altair_chart(funnel_chart(funnel(_of_subject(data.violations, subject), trades)))


def desk(data: DashboardData, subject: str | None, benchmark: float) -> None:
    trades = paper_trades(_of_subject(data.trades, subject))
    totals = desk_totals(trades)
    columns = st.columns(4)
    columns[0].metric("Flagged chances", f"{totals['flagged chances']:.0f}")
    columns[1].metric("Entered a scan later", f"{totals['entered a scan later']:.0f}")
    columns[2].metric("Capital locked", f"${totals['capital $']:,.2f}")
    columns[3].metric("Guaranteed profit", f"${totals['guaranteed profit $']:,.2f}")
    table = trades_table(trades, _questions(data.markets))
    if table.is_empty():
        st.info("The paper desk has not entered any trades yet.")
        return
    st.subheader("Locked-in return per year, against cash")
    st.caption(
        "Profit is guaranteed at entry if the link holds; the money is locked until the last "
        "leg's market resolves, so what matters is return per year, not per trade."
    )
    st.altair_chart(returns_chart(table, benchmark))
    st.dataframe(
        table,
        column_config={
            "capital $": st.column_config.NumberColumn(format="$%.2f"),
            "profit $": st.column_config.NumberColumn(format="$%.2f"),
            "return": st.column_config.NumberColumn(format="percent"),
            "per year": st.column_config.NumberColumn(format="percent"),
            "days locked": st.column_config.NumberColumn(format="%.0f"),
        },
        hide_index=True,
    )


def _pair_legs(row: dict[str, object]) -> list[tuple[str, str]]:
    """The two legs a link buys: B Yes and A No if A implies B, both Nos if they exclude."""
    a, b = str(row["market_a"]), str(row["market_b"])
    return [(b, "yes"), (a, "no")] if row["relation"] == "implies" else [(a, "no"), (b, "no")]


def mispricings(data: DashboardData, subject: str | None, snapshots_dir: Path) -> None:
    episodes = _of_subject(data.violations, subject)
    if episodes.is_empty():
        st.info("No violation episodes yet.")
        return
    flagged_only = st.toggle("Only episodes that were tradable after fees", value=True)
    if flagged_only:
        episodes = episodes.filter(pl.col("flagged_scans") > 0)
    questions = _questions(data.markets)
    table = (
        episodes.filter(pl.col("market_a").is_not_null())
        .with_columns(
            pl.col("market_a").replace_strict(questions, default=pl.col("market_a")).alias("A"),
            pl.col("market_b").replace_strict(questions, default=pl.col("market_b")).alias("B"),
            (pl.col("max_net_edge_per_share") / 1e4).alias("best net c per $1"),
            (pl.col("max_net_edge") / 1e6).alias("best net $"),
            (pl.col("max_size") / 1e6).alias("size"),
        )
        .sort("max_net_edge", descending=True)
    )
    if table.is_empty():
        st.info("No pair episodes match. Groups are listed under the venue-marked view.")
        return
    shown = ["A", "relation", "B", "first_seen_ts", "last_seen_ts", "scans_seen"]
    shown += ["flagged_scans", "best net c per $1", "best net $", "size", "subject"]
    st.dataframe(table.select(shown), hide_index=True)
    labels = [f"{row['A'][:60]}  /  {row['B'][:60]}" for row in table.iter_rows(named=True)]
    choice = st.selectbox("Look at one episode", range(len(labels)), format_func=labels.__getitem__)
    row = table.row(choice, named=True)
    legs = _pair_legs(row)
    history = _history(str(snapshots_dir), tuple(sorted({row["market_a"], row["market_b"]})))
    st.markdown(
        "**Bundle:** "
        + " + ".join(f"{outcome.upper()} on {questions.get(m, m)}" for m, outcome in legs)
    )
    st.altair_chart(bundle_cost_chart(bundle_cost_history(history, legs)))
    names = {row["market_a"]: f"A: {row['A'][:70]}", row["market_b"]: f"B: {row['B'][:70]}"}
    st.altair_chart(asks_chart(history, names))


def markets(data: DashboardData, snapshots_dir: Path) -> None:
    query = st.text_input("Search markets by question", placeholder="e.g. Lutnick, Fed, Lakers")
    if not query:
        st.caption(f"{data.markets.height:,} markets in the last export.")
        return
    needle = query.lower()  # plain text, not a regex, so any input is safe
    found = data.markets.filter(
        pl.col("question").str.to_lowercase().str.contains(needle, literal=True)
    )
    st.caption(f"{found.height:,} markets match; showing the first 200.")
    found = found.head(200)
    st.dataframe(found.select("venue", "question", "category", "close_ts"), hide_index=True)
    if found.is_empty():
        return
    rows = list(found.iter_rows(named=True))
    pick = st.selectbox(
        "Price history", range(len(rows)), format_func=lambda i: rows[i]["question"]
    )
    market = rows[pick]
    history = _history(str(snapshots_dir), (market["id"],))
    if history.is_empty():
        st.info("No snapshots for this market yet.")
        return
    st.altair_chart(asks_chart(history, {market["id"]: market["question"][:80]}))


def main() -> None:
    st.set_page_config(page_title="Marlowe", layout="wide")
    settings = get_settings()
    st.title("Marlowe")
    st.caption(
        "Linked prediction markets on Kalshi and Polymarket, the mispricings between them, "
        "and what a paper trader entering one scan late would have locked in."
    )
    with st.sidebar:
        data_dir = st.text_input("Data folder", str(settings.data_dir.resolve()))
        subject = SUBJECTS[st.radio("Links", list(SUBJECTS))]
        benchmark = (
            st.number_input(
                "Cash return per year, for comparison (%)",
                0.0,
                20.0,
                4.0,
                0.25,
                help="Set this to the current yield on short-term Treasury bills.",
            )
            / 100
        )
        st.caption(f"Refreshes from the scanner's exports every {REFRESH_SECONDS}s.")
    data = _load(data_dir)
    snapshots_dir = Path(data_dir) / "snapshots"
    tabs = st.tabs(["Overview", "Paper desk", "Mispricings", "Markets"])
    with tabs[0]:
        overview(data, subject)
    with tabs[1]:
        desk(data, subject, benchmark)
    with tabs[2]:
        mispricings(data, subject, snapshots_dir)
    with tabs[3]:
        markets(data, snapshots_dir)


main()
