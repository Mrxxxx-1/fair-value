"""Full price histories for the backtest, and point-in-time views of them.

`fetch_history` / `fetch_index` are the network part: one daily history per symbol
(close, adjusted close, dividends, splits), fetched once and cached. Everything else
is pure. `as_of_raw` and `as_of_market` build the `YfRaw` / `MarketRaw` the live
pipeline consumes, holding only what was known before the as-of date (DATA.md,
"Backtest substitutions", B1-B7).

yfinance's `Close` is split-adjusted to today. The pipeline scales EDGAR share counts
only for splits up to the as-of date (C24), so `as_of_raw` puts prices and dividends
back on the as-of date's share basis (B6): every value is multiplied by the product
of the split ratios after that date. Returns use `Adj Close` ratios, which a constant
factor doesn't change.
"""

import warnings
from datetime import date, timedelta
from pathlib import Path
from typing import cast

import pandas as pd

from fair_value.data.yf import MarketRaw, YfRaw

HISTORY_START = date(2009, 1, 1)  # 6 years of monthly closes before 2016-03-31, with room
DAILY_WINDOW_DAYS = 14  # the live fetch's daily window (yf._windows)
MONTHLY_YEARS = 6  # the live fetch's monthly window
COLUMNS = ("Close", "Adj Close", "Dividends", "Stock Splits")


def _dated(frame: pd.DataFrame) -> pd.DataFrame:
    """The frame indexed by plain dates (yfinance gives tz-aware timestamps)."""
    out = frame.copy()
    out.index = [pd.Timestamp(i).date() for i in out.index]
    return out.sort_index()


def points(history: pd.DataFrame, column: str) -> list[tuple[date, float]]:
    """A column as (date, value) pairs, blanks skipped. The index holds plain dates."""
    values = pd.Series(history[column], dtype=float)
    return [
        (cast(date, d), float(v)) for d, v in zip(history.index, values, strict=True) if pd.notna(v)
    ]


def split_factor(history: pd.DataFrame, as_of: date) -> float:
    """Product of the split ratios after `as_of`: today's adjusted price x this factor is
    the price on the as-of date's share basis (B6)."""
    factor = 1.0
    for when, ratio in points(history, "Stock Splits"):
        if when > as_of and ratio > 0:
            factor *= ratio
    return factor


def _monthly(history: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """Monthly closes keyed by the month's first day, months before the as-of month only
    (every one complete), over the live fetch's 6-year window."""
    first = as_of.replace(day=1)
    start = date(first.year - MONTHLY_YEARS, first.month, 1)
    close = dict(points(history, "Close"))
    adjusted = dict(points(history, "Adj Close"))
    last: dict[date, date] = {}  # month -> its last trading day with a close
    for day in sorted(close):
        if start <= day < first:
            last[day.replace(day=1)] = day
    months = sorted(last)
    return pd.DataFrame(
        {
            "Close": [close[last[m]] for m in months],
            "Adj Close": [adjusted.get(last[m], float("nan")) for m in months],
        },
        index=pd.Index(months),
    )


def add_months(when: date, months: int) -> date:
    """The same day `months` later (or earlier), clamped to the month's last day."""
    total = when.month - 1 + months
    year, month = when.year + total // 12, total % 12 + 1
    for day in (when.day, 30, 29, 28):
        try:
            return date(year, month, day)
        except ValueError:
            continue
    raise ValueError(when)


def as_of_raw(
    history: pd.DataFrame,
    as_of: date,
    dividend_months: int = 12,
    window_days: int = DAILY_WINDOW_DAYS,
) -> YfRaw:
    """What the live pipeline would have seen for one stock before `as_of`.

    - Prices: monthly closes before the as-of month, daily closes in the 14 days before
      it, all on the as-of share basis (B6).
    - Dividends: paid before the as-of date; `dividendRate` is the sum of the 12 months
      before it (B4), in place of yfinance's current indicated rate.
    - Splits: on or before the as-of date (C24 never looks past it).
    - Statements, quarterlies and estimates: empty (B1-B3). yfinance keeps only about four
      current years of them, with no availability date.
    """
    factor = split_factor(history, as_of)
    monthly = _monthly(history, as_of)
    monthly["Close"] = monthly["Close"] * factor
    since = as_of - timedelta(days=window_days)
    recent = [(d, v * factor) for d, v in points(history, "Close") if since <= d < as_of]
    daily = pd.DataFrame({"Close": [v for _, v in recent]}, index=pd.Index([d for d, _ in recent]))
    paid = [(d, v * factor) for d, v in points(history, "Dividends") if v > 0 and d < as_of]
    divs = pd.Series([v for _, v in paid], index=pd.Index([d for d, _ in paid]), dtype=float)
    year_ago = add_months(as_of, -dividend_months)
    trailing = sum(v for d, v in paid if d > year_ago)  # D-12m itself is outside
    split_rows = [(d, v) for d, v in points(history, "Stock Splits") if v > 0 and d <= as_of]
    splits = pd.Series(
        [v for _, v in split_rows], index=pd.Index([d for d, _ in split_rows]), dtype=float
    )
    return YfRaw(
        income_annual=pd.DataFrame(),
        income_quarterly=pd.DataFrame(),
        balance_annual=pd.DataFrame(),
        prices_monthly=monthly,
        prices_daily=daily,
        revenue_estimate=pd.DataFrame(),
        dividends=divs,
        info={"dividendRate": trailing or None, "sharesOutstanding": None, "currency": None},
        splits=splits,
    )


def as_of_market(
    gspc: pd.DataFrame, tnx: pd.DataFrame, as_of: date, window_days: int = DAILY_WINDOW_DAYS
) -> MarketRaw:
    """^GSPC monthly closes before the as-of month and ^TNX closes in the 14 days before it."""
    since = as_of - timedelta(days=window_days)
    recent = [(d, v) for d, v in points(tnx, "Close") if since <= d < as_of]
    tnx_daily = pd.DataFrame(
        {"Close": [v for _, v in recent]}, index=pd.Index([d for d, _ in recent])
    )
    return MarketRaw(gspc_monthly=_monthly(gspc, as_of), tnx_daily=tnx_daily)


def close_before(history: pd.DataFrame, when: date, column: str = "Adj Close") -> float | None:
    """The last `column` value before `when`, or None."""
    before = [(d, v) for d, v in points(history, column) if d < when]
    return max(before)[1] if before else None


def last_day_before(history: pd.DataFrame, when: date) -> date | None:
    days = [d for d, _ in points(history, "Close") if d < when]
    return max(days) if days else None


def traded_before(history: pd.DataFrame | None, as_of: date, stale_days: int) -> bool:
    """B7's price condition: a close in the `stale_days` before the as-of date."""
    day = None if history is None else last_day_before(history, as_of)
    return day is not None and (as_of - day).days <= stale_days


def forward_return(
    history: pd.DataFrame, start: date, end: date, stale_days: int = 14
) -> float | None:
    """Total return from the last close before `start` to the last close before `end`
    (dividends reinvested: `Adj Close`). None without a close before each date, or when
    either close is more than `stale_days` before its date (not trading then, delisted,
    or not yet reached)."""
    first, last = close_before(history, start), close_before(history, end)
    if first is None or last is None or first <= 0:
        return None
    for when in (start, end):
        day = last_day_before(history, when)
        if day is None or (when - day).days > stale_days:
            return None
    return last / first - 1


# ---- cache and network ----


def save(frame: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(path)


def load(path: Path) -> pd.DataFrame:
    frame = pd.read_csv(path, index_col=0)
    frame.index = [date.fromisoformat(str(i)[:10]) for i in frame.index]
    for column in COLUMNS:
        if column not in frame:
            frame[column] = 0.0 if column in ("Dividends", "Stock Splits") else float("nan")
    return frame.sort_index()


def fetch_history(symbol: str, through: date) -> pd.DataFrame:
    """Daily close, adjusted close, dividends and splits from 2009 through `through`."""
    import yfinance as yf

    with warnings.catch_warnings():  # yfinance's pandas deprecation noise
        warnings.simplefilter("ignore")
        raw = yf.Ticker(symbol).history(
            start=HISTORY_START, end=through + timedelta(days=1), auto_adjust=False, actions=True
        )
    frame = pd.DataFrame(index=raw.index)
    for column in COLUMNS:
        frame[column] = raw.get(column, 0.0)
    return _dated(frame)


def fetch_index(symbol: str, through: date) -> pd.DataFrame:
    """Daily history of an index (^GSPC, ^SP500TR, ^TNX), same columns."""
    return fetch_history(symbol, through)
