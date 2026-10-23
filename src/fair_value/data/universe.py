"""S&P 500 constituents with GICS classification and the CIK that holds each history.

`parse_constituents` is pure and works on the Wikipedia table as a DataFrame;
`fetch_wikipedia_table` is the network part. Rules: docs/DATA.md, "Ticker -> CIK".
"""

from dataclasses import dataclass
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
