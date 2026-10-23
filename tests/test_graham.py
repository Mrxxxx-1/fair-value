"""Graham number and eligibility (SPEC.md, "Graham number"). Expected values are
worked out by hand, or read from the raw 10-K values in tests/fixtures/edgar."""

from datetime import date

import pytest

from fair_value.config import Parameters
from fair_value.valuation.common import NoFairValue
from fair_value.valuation.graham import Intangibles, graham, intangibles_at

P = Parameters()
ENDS = [date(y, 12, 31) for y in range(2016, 2026)]  # 10 fiscal years
LAST = ENDS[-1]
ALL_POSITIVE = dict.fromkeys(ENDS, 1.0)
SMALL = Intangibles(5.0, "IntangibleAssetsNetExcludingGoodwill")


def run(**overrides):
    args = {
        "normalized_eps": 4.0,
        "book_equity": 100.0,
        "diluted_shares": 10.0,
        "eps_history": ALL_POSITIVE,
        "latest_end": LAST,
        "goodwill": 10.0,
        "intangibles": SMALL,
        "params": P,
    }
    return graham(**(args | overrides))


def test_graham_number():
    # BVPS = 100 / 10 = 10; sqrt(22.5 x 4 x 10) = sqrt(900) = 30
    g = run()
    assert (g.eligible, g.value, g.book_value_per_share) == (True, pytest.approx(30.0), 10.0)
    assert g.intangibles_share == pytest.approx(0.15)  # (10 + 5) / 100


def test_eight_of_ten_positive_is_enough():
    eps = ALL_POSITIVE | {ENDS[0]: -1.0, ENDS[5]: 0.0}  # 0 isn't positive
    g = run(eps_history=eps)
    assert (g.eligible, g.positive_eps_years) == (True, 8)


def test_seven_of_ten_is_ineligible():
    eps = ALL_POSITIVE | {ENDS[0]: -1.0, ENDS[1]: -1.0, ENDS[2]: -1.0}
    g = run(eps_history=eps)
    assert not g.eligible
    assert g.value is None
    assert g.reasons == ("reported EPS positive in 7 of the last 10 years",)


def test_short_history_is_ineligible():
    g = run(eps_history=dict(list(ALL_POSITIVE.items())[1:]))  # 9 years
    assert g.reasons == ("reported EPS: 10 fiscal years needed, 9 available",)


def test_intangibles_at_half_of_equity_is_not_under_half():
    g = run(goodwill=45.0)  # (45 + 5) / 100 = 50%
    assert not g.eligible
    assert "50.0% of book equity" in g.reasons[0]


def test_non_positive_eps_and_book_value():
    g = run(normalized_eps=-1.0, book_equity=-5.0)
    assert g.reasons[:2] == ("normalized EPS not positive", "book value per share not positive")


def test_untagged_goodwill_or_intangibles_is_ineligible():
    g = run(goodwill=None, intangibles=None)
    assert g.reasons == ("goodwill and intangibles not reported at 2025-12-31",)
    assert run(intangibles=None).reasons == ("intangibles not reported at 2025-12-31",)
    assert run(goodwill=None).reasons == ("goodwill not reported at 2025-12-31",)


def test_eps_years_must_be_consecutive():
    eps = {d: 1.0 for d in ENDS if d.year != 2020} | {date(2015, 12, 31): 1.0}
    g = run(eps_history=eps)
    assert "not consecutive" in g.reasons[0]


def test_negative_book_equity_skips_the_intangibles_share():
    g = run(book_equity=-5.0)
    assert g.reasons == ("book value per share not positive",)
    assert g.intangibles_share is None


def test_no_shares():
    with pytest.raises(NoFairValue, match="diluted shares"):
        run(diluted_shares=0.0)


class TestIntangibles:
    def test_total_tag_first(self):
        i = intangibles_at({LAST: 50.4}, {LAST: 3.0}, {LAST: 17.4}, LAST)
        assert i is not None and i.value == 50.4

    def test_parts_when_both_tagged(self):
        i = intangibles_at({}, {LAST: 0.5}, {LAST: 12.5}, LAST)
        assert i is not None and (i.value, i.formula) == (13.0, "finite-lived + indefinite-lived")

    def test_indefinite_alone_is_incomplete(self):
        # KO FY2025 tags only indefinite-lived trademarks
        assert intangibles_at({}, {}, {LAST: 12.5}, LAST) is None

    def test_finite_alone_counts_indefinite_as_zero(self):
        # C9 (MSFT): finite-lived 18.6 tagged, indefinite-lived not → 18.6 + 0
        i = intangibles_at({}, {LAST: 18.6}, {}, LAST)
        assert i is not None and (i.value, i.formula) == (18.6, "finite-lived")
        assert i.note is not None and i.note.startswith("C9")
        g = run(intangibles=i)
        assert g.notes == (i.note,)
        assert g.intangibles_share == pytest.approx(0.286)  # (10 + 18.6) / 100
        assert g.eligible

    def test_nothing_tagged(self):
        assert intangibles_at({}, {}, {}, LAST) is None


def values(f, concept):
    return {d: x.value for d, x in f.concept(concept).items()}


def test_nvda_fixture(facts):
    f = facts("NVDA")
    end = date(2026, 1, 25)
    i = intangibles_at(
        values(f, "intangibles"),
        values(f, "intangibles_finite"),
        values(f, "intangibles_indefinite"),
        end,
    )
    g = graham(5.0, 157_293e6, 24.5e9, values(f, "eps_diluted"), end, 20_832e6, i, P)
    # FY2017-FY2026 diluted EPS all positive; (20,832 + 3,306) / 157,293 = 15.35%
    assert g.positive_eps_years == 10
    assert g.intangibles_share == pytest.approx(24_138 / 157_293)
    assert g.eligible


def test_msft_fixture_c9(facts):
    f = facts("MSFT")
    end = date(2026, 6, 30)
    i = intangibles_at(
        values(f, "intangibles"),
        values(f, "intangibles_finite"),
        values(f, "intangibles_indefinite"),
        end,
    )
    assert i is not None
    assert i.value == pytest.approx(18_610e6, rel=1e-3)  # FiniteLivedIntangibleAssetsNet FY2026
    assert i.note is not None


@pytest.mark.parametrize(
    ("ticker", "end"), [("AAPL", date(2025, 9, 27)), ("XOM", date(2025, 12, 31))]
)
def test_aapl_xom_have_neither_goodwill_nor_intangibles(facts, ticker, end):
    f = facts(ticker)
    assert end not in values(f, "goodwill")
    i = intangibles_at(
        values(f, "intangibles"),
        values(f, "intangibles_finite"),
        values(f, "intangibles_indefinite"),
        end,
    )
    assert i is None


def test_ko_fixture_intangibles_incomplete(facts):
    f = facts("KO")
    end = date(2025, 12, 31)
    i = intangibles_at(
        values(f, "intangibles"),
        values(f, "intangibles_finite"),
        values(f, "intangibles_indefinite"),
        end,
    )
    assert i is None  # trademarks 12,531 tagged, finite-lived not
