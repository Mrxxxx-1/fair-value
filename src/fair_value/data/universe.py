"""S&P 500 constituents with GICS classification and the CIK that holds each history.

`parse_constituents` is pure and works on the Wikipedia table as a DataFrame;
`fetch_wikipedia_table` is the network part. Rules: docs/DATA.md, "Ticker -> CIK".
"""

import time
from dataclasses import dataclass
from datetime import date
from io import StringIO

import httpx
import pandas as pd

WIKIPEDIA_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"

# Tickers whose listed CIK is a new holding company with no filing history,
# mapped to the CIK that holds the history (DATA.md, "Ticker -> CIK").
CIK_OVERRIDES: dict[str, int] = {
    "XOM": 34088,  # Exxon Mobil Corp; listed 2115436 is ExxonMobil Holdings Corp (2026)
}


@dataclass(frozen=True)
class Constituent:
    ticker: str  # S&P / Wikipedia form, e.g. "BRK.B"
    name: str
    sector: str  # GICS sector name, e.g. "Financials"
    sub_industry: str  # GICS sub-industry name
    cik: int
    listed_cik: int  # CIK as listed; differs from `cik` when overridden

    @property
    def yf_symbol(self) -> str:
        """yfinance uses "-" for share classes: BRK.B -> BRK-B."""
        return self.ticker.replace(".", "-")

    @property
    def cik_overridden(self) -> bool:
        return self.cik != self.listed_cik


def parse_constituents(table: pd.DataFrame) -> list[Constituent]:
    out: list[Constituent] = []
    for row in table.to_dict("records"):
        ticker = str(row["Symbol"]).strip()
        listed = int(row["CIK"])
        out.append(
            Constituent(
                ticker=ticker,
                name=str(row["Security"]).strip(),
                sector=str(row["GICS Sector"]).strip(),
                sub_industry=str(row["GICS Sub-Industry"]).strip(),
                cik=CIK_OVERRIDES.get(ticker, listed),
                listed_cik=listed,
            )
        )
    return out


MIN_HISTORY_YEARS = 3  # fewer annual years under the mapped CIK → flag for review


def cik_flags(c: Constituent, sec_ciks: dict[str, int], annual_years: int) -> list[str]:
    """Review flags for a constituent's CIK (DATA.md, "Ticker -> CIK").

    `sec_ciks` is SEC's ticker map (`EdgarClient.ticker_ciks`), which writes share
    classes with "-" like yfinance. `annual_years` is how many fiscal years of
    history the company facts under `c.cik` hold. A flag doesn't drop the company;
    it marks a likely missing CIK override (XOM-style holding company).
    """
    flags: list[str] = []
    sec = sec_ciks.get(c.yf_symbol, sec_ciks.get(c.ticker))
    if sec is None:
        flags.append("ticker not in SEC ticker map")
    elif sec != c.listed_cik:
        flags.append(f"Wikipedia CIK {c.listed_cik} differs from SEC CIK {sec}")
    if annual_years < MIN_HISTORY_YEARS:
        flags.append(f"only {annual_years} annual years under CIK {c.cik}; check for a predecessor")
    return flags


def fetch_wikipedia_table(user_agent: str) -> pd.DataFrame:
    """The first table on the Wikipedia constituents page."""
    resp = httpx.get(WIKIPEDIA_URL, headers={"User-Agent": user_agent}, timeout=30)
    resp.raise_for_status()
    return pd.read_html(StringIO(resp.text))[0]


# ---- past membership (backtest) ----

HISTORY_URL = "https://en.wikipedia.org/wiki/Historical_components_of_the_S%26P_500"


@dataclass(frozen=True)
class Change:
    """One row of Wikipedia's "Historical components" changes table."""

    effective: date
    added: str | None  # ticker, Wikipedia form
    removed: str | None
    removed_name: str | None
    reason: str


def parse_changes(table: pd.DataFrame) -> list[Change]:
    """The changes table (columns: date, added ticker/security, removed ticker/security,
    reason[, refs]), newest first as Wikipedia lists it."""
    out: list[Change] = []
    for row in table.itertuples(index=False):
        values = list(row)
        when = pd.to_datetime(str(values[0])).date()
        added, removed = _cell(values[1]), _cell(values[3])
        removed_name, reason = _cell(values[4]), _cell(values[5])
        out.append(Change(when, added, removed, removed_name, reason or ""))
    return out


def _cell(value: object) -> str | None:
    """A table cell as text; blank and NaN are None."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    return str(value).strip() or None


def members_as_of(current: dict[str, str], changes: list[Change], as_of: date) -> dict[str, str]:
    """S&P 500 members (ticker → name) at the close of `as_of`, rebuilt from today's
    list by undoing every change effective after it: an addition is taken out and a
    removal put back. A change effective on `as_of` itself already applies."""
    members = dict(current)
    for change in sorted(changes, key=lambda c: c.effective, reverse=True):
        if change.effective <= as_of:
            break
        if change.added is not None:
            members.pop(change.added, None)
        if change.removed is not None:
            members[change.removed] = change.removed_name or change.removed
    return members


def fetch_changes_table(user_agent: str) -> pd.DataFrame:
    """The changes table from Wikipedia's "Historical components of the S&P 500"."""
    resp = httpx.get(HISTORY_URL, headers={"User-Agent": user_agent}, timeout=30)
    resp.raise_for_status()
    table = pd.read_html(StringIO(resp.text))[0]
    table.columns = ["date", "added", "added_name", "removed", "removed_name", "reason", "refs"][
        : len(table.columns)
    ]
    return table


@dataclass(frozen=True)
class Listed:
    """One row of a past revision of the constituents list (backtest)."""

    ticker: str
    name: str
    sector: str
    sub_industry: str
    cik: int | None


def _column(table: pd.DataFrame, *names: str) -> str | None:
    lowered = {str(c).strip().lower(): c for c in table.columns}
    for name in names:
        if name in lowered:
            return lowered[name]
    return None


def parse_snapshot(table: pd.DataFrame) -> dict[str, Listed]:
    """A past revision's constituents table, ticker -> row. Column names changed over the
    years ("Ticker symbol" / "Symbol", "GICS Sub Industry" / "GICS Sub-Industry")."""
    ticker = _column(table, "symbol", "ticker symbol", "ticker")
    name = _column(table, "security", "company")
    sector = _column(table, "gics sector")
    sub = _column(table, "gics sub-industry", "gics sub industry")
    cik = _column(table, "cik")
    if ticker is None or name is None or sector is None or sub is None:
        raise ValueError(f"unrecognized constituents table columns: {list(table.columns)}")
    out: dict[str, Listed] = {}
    for row in table.to_dict("records"):
        symbol = _cell(row[ticker])
        if symbol is None:
            continue
        raw_cik = row[cik] if cik is not None else None
        out[symbol] = Listed(
            symbol,
            _cell(row[name]) or symbol,
            _cell(row[sector]) or "",
            _cell(row[sub]) or "",
            None if _cell(raw_cik) is None else int(float(str(raw_cik))),
        )
    return out


REVISIONS_API = "https://en.wikipedia.org/w/api.php"
API_PAUSE_SECONDS = 1.0  # between Wikipedia API calls; it answers 429 to bursts
API_RETRIES = 5


def _api_get(params: dict[str, str | int], headers: dict[str, str]) -> httpx.Response:
    """A paced Wikipedia API call that waits and retries on 429 (Retry-After, else
    doubling from 5 seconds)."""
    wait = 5.0
    for _ in range(API_RETRIES):
        time.sleep(API_PAUSE_SECONDS)
        resp = httpx.get(REVISIONS_API, params=params, headers=headers, timeout=60)
        if resp.status_code != 429:
            resp.raise_for_status()
            return resp
        retry_after = resp.headers.get("Retry-After", "")
        time.sleep(float(retry_after) if retry_after.isdigit() else wait)
        wait *= 2
    raise RuntimeError(f"Wikipedia API still rate-limited after {API_RETRIES} tries")


def fetch_revision_table(as_of: date, user_agent: str) -> tuple[int, pd.DataFrame]:
    """The constituents table as Wikipedia showed it at the end of `as_of` (UTC): the
    latest revision saved on or before that day, with its revision id."""
    query = {
        "action": "query",
        "prop": "revisions",
        "titles": "List of S&P 500 companies",
        "rvlimit": 1,
        "rvstart": f"{as_of.isoformat()}T23:59:59Z",
        "rvdir": "older",
        "rvprop": "ids|timestamp",
        "format": "json",
    }
    headers = {"User-Agent": user_agent}
    # the API answers 403 to a request without an Accept header (Wikimedia robot policy)
    api_headers = {**headers, "Accept": "application/json"}
    resp = _api_get(query, api_headers)
    page = next(iter(resp.json()["query"]["pages"].values()))
    revid = int(page["revisions"][0]["revid"])
    parsed = _api_get(
        {"action": "parse", "oldid": revid, "prop": "text", "format": "json"}, api_headers
    )
    html = parsed.json()["parse"]["text"]["*"]
    return revid, pd.read_html(StringIO(html), flavor="lxml")[0]
