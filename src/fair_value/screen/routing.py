"""Route each constituent to its fair-value model. SPEC.md, "Universe".

| Group             | GICS                                   | Model                       |
| Operating company | everything below doesn't cover         | DCF + multiples, Graham     |
| Financials        | sector 40 (mortgage REITs included)    | justified P/B               |
| Utilities         | sector 55                              | DDM + sector P/E            |
| REITs             | industry group 6010, equity REITs      | sector P/FFO                |

Real Estate Management & Development (industry group 6020: CBRE, CoStar) isn't a
REIT; it uses the operating model and isn't a REIT peer (C15). Berkshire Hathaway
(BRK.A, BRK.B) is excluded.
"""

from typing import Literal

from fair_value.config import Parameters
from fair_value.data.gics import SUB_INDUSTRIES

Model = Literal["operating", "financial", "utility", "reit"]


def route(ticker: str, sub_industry: str, params: Parameters) -> Model | None:
    """The model for a constituent, or None when it's excluded. The sub-industry string
    must be in the GICS map (data.gics.check_constituents runs first)."""
    if ticker in params.excluded_tickers:
        return None
    code = SUB_INDUSTRIES[sub_industry].code
    if code.startswith(params.financials_sector_code):
        return "financial"
    if code.startswith(params.utilities_sector_code):
        return "utility"
    if code.startswith(params.reit_industry_group_code):
        return "reit"
    return "operating"
