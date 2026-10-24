"""Financials (GICS 40): justified price to book. SPEC.md, "Financials".

    justified P/B = (normalized ROE - g) / (cost of equity - g)
    fair value    = justified P/B x book value per share

Normalized ROE is the 7-year median return on equity. g is the lesser of 2.5% and
retention ratio x normalized ROE. Cost of equity uses the operating-company formula
(market.cost_of_equity). The leg needs cost of equity > g, normalized ROE > 0 and
book value per share > 0; otherwise the name is `no fair value`.

ROE each year is net income / that year-end's book equity (C22). The retention ratio is
the latest fiscal year's 1 - dividends per share / diluted EPS. It needs diluted EPS
> 0; otherwise the ratio doesn't exist and, with no second leg, the name is `no fair
value` (C13). An untagged latest-year dividend counts as 0 and is recorded, so
retention is 100% and g is the lesser of 2.5% and normalized ROE (C12).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from fair_value.config import Parameters
from fair_value.valuation.common import NoFairValue, last_n, median_of


@dataclass(frozen=True)
class JustifiedPriceToBook:
    roe: dict[date, float]  # the 7 fiscal years behind the median
    normalized_roe: float
    retention: float
    growth: float
    cost_of_equity: float
    price_to_book: float
    book_value_per_share: float
    value: float
    notes: tuple[str, ...] = ()


def justified_price_to_book(
    net_income: Mapping[date, float],
    book_equity: Mapping[date, float],
    eps_diluted: Mapping[date, float],
    dividends_per_share: Mapping[date, float],
    latest_end: date,
    diluted_shares: float,
    cost_of_equity: float,
    params: Parameters,
) -> JustifiedPriceToBook:
    """Fair value per share for a financial. Series are by fiscal-year end."""
    common = dict.fromkeys(net_income.keys() & book_equity.keys(), 0.0)
    window = [
        d for d, _ in last_n(common, params.financial_roe_years, "return on equity", latest_end)
    ]
    if any(book_equity[d] == 0 for d in window):
        raise NoFairValue("return on equity: book equity is 0 in a fiscal year of the window")
    roe = {d: net_income[d] / book_equity[d] for d in window}
    normalized = median_of(list(roe.values()))
    if normalized <= 0:
        raise NoFairValue(f"justified P/B: normalized ROE {normalized:.4f} not positive")

    eps, dps = eps_diluted.get(latest_end), dividends_per_share.get(latest_end)
    if eps is None:
        raise NoFairValue(f"retention ratio: no diluted EPS for {latest_end}")
    if eps <= 0:
        raise NoFairValue(f"retention ratio: diluted EPS {eps} not positive (C13)")
    notes: list[str] = []
    if dps is None:
        dps = 0.0
        notes.append(f"C12: no dividend tagged for {latest_end}; counted as 0")
    retention = 1 - dps / eps
    growth = min(params.financial_growth_cap, retention * normalized)
    if cost_of_equity <= growth:
        raise NoFairValue(
            f"justified P/B: cost of equity {cost_of_equity:.4f} not above g {growth:.4f}"
        )

    if diluted_shares <= 0:
        raise NoFairValue("diluted shares: not positive")
    if latest_end not in book_equity:
        raise NoFairValue(f"book equity: no value for {latest_end}")
    bvps = book_equity[latest_end] / diluted_shares
    if bvps <= 0:
        raise NoFairValue("justified P/B: book value per share not positive")
    pb = (normalized - growth) / (cost_of_equity - growth)
    if pb <= 0:  # a justified P/B that isn't positive is no fair value (C22)
        raise NoFairValue(f"justified P/B: {pb:.4f} not positive")
    return JustifiedPriceToBook(
        roe, normalized, retention, growth, cost_of_equity, pb, bvps, pb * bvps, tuple(notes)
    )
