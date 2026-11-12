"""Backtest: point-in-time price views, coverage (B7), membership attributes, summaries."""

from datetime import date
from typing import ClassVar

import pandas as pd
import pytest

from fair_value.data import history as hist
from fair_value.data.universe import Change, Constituent, Listed, parse_snapshot
from fair_value.pipeline import backtest as bt
from fair_value.pipeline.company import Row


def history(rows: list[tuple[str, float, float, float]]) -> pd.DataFrame:
    """(day, close, dividend, split) -> a history frame; Adj Close = Close."""
    frame = pd.DataFrame(
        {
            "Close": [r[1] for r in rows],
            "Adj Close": [r[1] for r in rows],
            "Dividends": [r[2] for r in rows],
            "Stock Splits": [r[3] for r in rows],
        },
        index=[date.fromisoformat(r[0]) for r in rows],
    )
    return frame


class TestAsOfPrices:
    def test_nothing_on_or_after_the_date(self):
        h = history(
            [
                ("2020-01-31", 100.0, 0, 0),
                ("2020-02-28", 110.0, 0, 0),
                ("2020-03-30", 120.0, 0, 0),
                ("2020-03-31", 999.0, 0, 0),  # the as-of day itself: not a close "before"
                ("2020-04-30", 999.0, 0, 0),
            ]
        )
        raw = hist.as_of_raw(h, date(2020, 3, 31))
        assert list(raw.prices_daily["Close"]) == [120.0]
        # monthly closes stop at the month before the as-of month (beta's last month)
        assert list(raw.prices_monthly.index) == [date(2020, 1, 1), date(2020, 2, 1)]
        assert list(raw.prices_monthly["Close"]) == [100.0, 110.0]
        assert raw.income_annual.empty and raw.revenue_estimate.empty  # B1-B3

    def test_split_after_the_date_puts_prices_back_on_that_days_basis(self):
        # a 4-for-1 split in 2021: today's adjusted 25 was 100 on 2020-03-30 (B6)
        h = history(
            [("2020-02-28", 25.0, 0.25, 0), ("2020-03-30", 25.0, 0, 0), ("2021-06-01", 30.0, 0, 4)]
        )
        raw = hist.as_of_raw(h, date(2020, 3, 31))
        assert hist.split_factor(h, date(2020, 3, 31)) == 4.0
        assert list(raw.prices_daily["Close"]) == [100.0]
        assert list(raw.prices_monthly["Close"]) == [100.0]
        assert list(raw.dividends) == [1.0]
        assert raw.splits.empty  # C24 sees no split after the as-of date
        assert hist.split_factor(h, date(2021, 6, 1)) == 1.0  # a split on the date applies

    def test_trailing_dividends_are_the_twelve_months_before(self):
        h = history(
            [
                ("2019-03-01", 50.0, 0.5, 0),  # more than a year before: left out
                ("2019-06-01", 50.0, 0.5, 0),
                ("2019-12-01", 50.0, 0.6, 0),
                ("2020-03-30", 50.0, 0, 0),
            ]
        )
        raw = hist.as_of_raw(h, date(2020, 3, 31))
        assert raw.info["dividendRate"] == pytest.approx(1.1)  # B4

    def test_no_dividends_is_none(self):
        raw = hist.as_of_raw(history([("2020-03-30", 50.0, 0, 0)]), date(2020, 3, 31))
        assert raw.info["dividendRate"] is None

    def test_market_view(self):
        h = history([("2020-02-28", 3000.0, 0, 0), ("2020-03-20", 1.5, 0, 0)])
        tnx = history([("2020-03-01", 1.0, 0, 0), ("2020-03-30", 0.7, 0, 0)])
        m = hist.as_of_market(h, tnx, date(2020, 3, 31))
        assert list(m.tnx_daily["Close"]) == [0.7]  # 14-day window before the date
        assert list(m.gspc_monthly["Close"]) == [3000.0]


class TestForwardReturn:
    def test_from_and_to_the_last_close_before_each_date(self):
        h = history(
            [("2020-03-30", 100.0, 0, 0), ("2021-03-30", 130.0, 0, 0), ("2021-03-31", 1.0, 0, 0)]
        )
        assert hist.forward_return(h, date(2020, 3, 31), date(2021, 3, 31)) == pytest.approx(0.3)

    def test_history_that_stops_early_is_none(self):
        h = history([("2020-03-30", 100.0, 0, 0), ("2020-12-01", 130.0, 0, 0)])
        assert hist.forward_return(h, date(2020, 3, 31), date(2021, 3, 31)) is None

    def test_no_close_before_the_start_is_none(self):
        h = history([("2020-04-01", 100.0, 0, 0), ("2021-03-30", 130.0, 0, 0)])
        assert hist.forward_return(h, date(2020, 3, 31), date(2021, 3, 31)) is None


class TestDates:
    def test_quarter_ends(self):
        ends = bt.quarter_ends(date(2016, 3, 31), date(2017, 3, 31))
        assert ends == [
            date(2016, 3, 31),
            date(2016, 6, 30),
            date(2016, 9, 30),
            date(2016, 12, 31),
            date(2017, 3, 31),
        ]
        assert len(bt.quarter_ends(date(2016, 3, 31), date(2025, 12, 31))) == 40

    def test_add_months(self):
        assert bt.add_months(date(2016, 3, 31), 12) == date(2017, 3, 31)
        assert bt.add_months(date(2019, 2, 28), 12) == date(2020, 2, 28)
        assert bt.add_months(date(2016, 12, 31), 3) == date(2017, 3, 31)


def current_member(ticker: str, cik: int) -> Constituent:
    return Constituent(ticker, ticker, "Health Care", "Pharmaceuticals", cik, cik)


class TestCoverage:
    as_of = date(2018, 3, 31)
    changes: ClassVar[list[Change]] = [
        Change(date(2019, 6, 1), "NEW", "OLDCO", "Old Co", ""),
        Change(date(2019, 6, 1), "NEW2", "RECY", "Recycled Inc", ""),
        Change(date(2019, 6, 1), "NEW3", "GONE", "Gone Inc", ""),
        Change(date(2019, 6, 1), "NEW4", "OLDG", "Old GICS Inc", ""),
    ]
    snapshots: ClassVar[dict[date, dict[str, Listed]]] = {
        date(2018, 3, 31): {
            "OLDCO": Listed("OLDCO", "Old Co", "Health Care", "Pharmaceuticals", 11),
            "RECY": Listed("RECY", "Recycled Inc", "Health Care", "Pharmaceuticals", 22),
            "GONE": Listed("GONE", "Gone Inc", "Health Care", "Pharmaceuticals", 33),
            "OLDG": Listed("OLDG", "Old GICS Inc", "Consumer Discretionary", "Internet Retail", 44),
        },
        # after the removal: never used for the as-of date's attributes
        date(2019, 9, 30): {
            "OLDCO": Listed("OLDCO", "Someone Else", "Financials", "Diversified Banks", 99)
        },
    }
    sec: ClassVar[dict[str, int]] = {"OLDCO": 11, "RECY": 77, "OLDG": 44, "KEEP": 5}
    members: ClassVar[dict[str, str]] = {
        "KEEP": "Keep",
        "OLDCO": "Old Co",
        "RECY": "Recycled",
        "GONE": "Gone",
        "OLDG": "G",
    }

    def run(self, has_price=lambda _s, _d: True):
        current = {"KEEP": current_member("KEEP", 5)}
        return {
            m.ticker: m
            for m in bt.coverage(
                self.as_of,
                self.members,
                current,
                self.changes,
                self.snapshots,
                self.sec,
                has_price,
            )
        }

    def test_removed_member_with_its_cik_still_on_the_ticker_is_covered(self):
        m = self.run()["OLDCO"]
        assert m.status == "covered"
        assert m.constituent is not None and m.constituent.cik == 11
        assert m.source == "revision 2018-03-31"

    def test_recycled_ticker_is_a_gap(self):
        m = self.run()["RECY"]
        assert m.status == "gap" and "another filer" in (m.reason or "")

    def test_ticker_gone_from_sec_is_a_gap(self):
        m = self.run()["GONE"]
        assert m.status == "gap" and "not in SEC" in (m.reason or "")

    def test_gics_string_outside_the_map_is_a_gap(self):
        m = self.run()["OLDG"]
        assert m.status == "gap" and "2023 map" in (m.reason or "")

    def test_continuing_member_without_a_price_is_a_gap(self):
        result = self.run(has_price=lambda symbol, _d: symbol != "KEEP")
        assert result["KEEP"].status == "gap"
        assert "no yfinance close" in (result["KEEP"].reason or "")
        assert result["OLDCO"].status == "covered"

    def test_every_member_is_accounted_for(self):
        assert set(self.run()) == set(self.members)


class TestSnapshot:
    def test_old_and_new_column_names(self):
        old = pd.DataFrame(
            {
                "Ticker symbol": ["MMM"],
                "Security": ["3M Company"],
                "GICS Sector": ["Industrials"],
                "GICS Sub Industry": ["Industrial Conglomerates"],
                "CIK": [66740],
            }
        )
        new = old.rename(
            columns={"Ticker symbol": "Symbol", "GICS Sub Industry": "GICS Sub-Industry"}
        )
        for table in (old, new):
            row = parse_snapshot(table)["MMM"]
            assert row.cik == 66740 and row.sub_industry == "Industrial Conglomerates"

    def test_missing_cik_column(self):
        table = pd.DataFrame(
            {"Symbol": ["X"], "Security": ["X"], "GICS Sector": ["S"], "GICS Sub-Industry": ["T"]}
        )
        assert parse_snapshot(table)["X"].cik is None


def pick(ticker: str, model: str) -> Row:
    return Row(ticker, ticker, "", model, 10.0, undervalued=True)  # type: ignore[arg-type]


def result(as_of: date, complete: bool, returns: dict[str, float], bench: float) -> bt.DateResult:
    members = [
        bt.Member(t, t, "covered", "today's list", None, current_member(t, i))
        for i, t in enumerate(returns)
    ]
    rows = [pick("A", "operating"), pick("B", "reit")] + [
        Row(t, t, "", "operating", 10.0) for t in returns if t not in ("A", "B")
    ]
    return bt.DateResult(as_of, as_of, complete, members, rows, dict(returns), bench, bench)


class TestSummary:
    def test_hit_rate_and_excess_over_complete_dates_only(self):
        dates = [
            result(date(2016, 3, 31), True, {"A": 0.20, "B": 0.00, "C": 0.10}, 0.05),
            result(date(2016, 6, 30), True, {"A": -0.10, "B": 0.00, "C": 0.00}, 0.00),
            result(date(2016, 9, 30), False, {"A": 9.0, "B": 9.0, "C": 0.0}, 0.0),  # partial
        ]
        s = bt.summarize(dates)
        assert s.dates == 2
        # picks: (0.20 + 0.00) / 2 = 0.10 and (-0.10 + 0.00) / 2 = -0.05
        assert s.pick_return == pytest.approx(0.025)
        assert s.excess_benchmark == pytest.approx(((0.10 - 0.05) + (-0.05 - 0.00)) / 2)
        assert s.hit_benchmark == pytest.approx(0.5)
        # universe: 0.10 and -0.0333...
        assert s.excess_universe == pytest.approx(((0.10 - 0.10) + (-0.05 + 0.1 / 3)) / 2)

    def test_by_model(self):
        dates = [result(date(2016, 3, 31), True, {"A": 0.20, "B": 0.00, "C": 0.10}, 0.05)]
        reit = bt.summarize(dates, "reit")
        assert reit.dates == 1 and reit.pick_return == pytest.approx(0.0)
        assert reit.excess_universe == pytest.approx(0.0)  # B is the only covered REIT
        assert bt.summarize(dates, "utility").dates == 0


class TestRecycledTickerInTodaysList:
    """DD left the index in 2017 (E.I. du Pont, CIK 30554); today's DD is DuPont de
    Nemours (CIK 1666700). At a date before the removal it is a removed member (B7)."""

    def test_today_s_holder_is_not_used_before_the_removal(self):
        changes = [Change(date(2017, 9, 1), "DWDP", "DD", "DuPont", "")]
        snapshots = {
            date(2016, 3, 31): {
                "DD": Listed("DD", "E.I. du Pont", "Materials", "Commodity Chemicals", 30554)
            }
        }
        current = {"DD": current_member("DD", 1666700)}
        (m,) = bt.coverage(
            date(2016, 3, 31),
            {"DD": "DuPont"},
            current,
            changes,
            snapshots,
            {"DD": 1666700},
            lambda _s, _d: True,
        )
        assert m.status == "gap" and "another filer" in (m.reason or "")

    def test_after_the_removal_today_s_list_applies(self):
        changes = [Change(date(2017, 9, 1), "DWDP", "DD", "DuPont", "")]
        current = {"DD": current_member("DD", 1666700)}
        (m,) = bt.coverage(
            date(2020, 3, 31), {"DD": "DuPont"}, current, changes, {}, {}, lambda _s, _d: True
        )
        assert m.status == "covered" and m.source == "today's list"


class TestStaleCloses:
    def test_start_close_older_than_the_limit_is_no_return(self):
        h = history([("2020-01-02", 100.0, 0, 0), ("2021-03-30", 130.0, 0, 0)])
        assert hist.forward_return(h, date(2020, 3, 31), date(2021, 3, 31)) is None

    def test_dividend_window_is_twelve_calendar_months(self):
        # ex-dates on 2019-03-31 (D - 12 months) and 2020-03-30: only the second counts
        h = history(
            [
                ("2019-03-31", 50.0, 0.4, 0),
                ("2019-04-01", 50.0, 0.3, 0),
                ("2020-03-30", 50.0, 0.2, 0),
            ]
        )
        assert hist.as_of_raw(h, date(2020, 3, 31)).info["dividendRate"] == pytest.approx(0.5)


class TestTags:
    def test_codes_by_model(self):
        member = bt.Member("X", "X", "covered", "revision 2016-03-31")
        utility = Row("X", "X", "", "utility", 10.0)
        bt.tag_row(utility, member, 1.0)
        assert utility.substitutions == ["B2", "B3", "B4", "B5"]
        operating = Row("X", "X", "", "operating", 10.0)
        bt.tag_row(operating, member, 4.0)
        assert operating.substitutions == ["B1", "B2", "B3", "B5", "B6"]
        assert any(n.startswith("B6: prices and dividends x4") for n in operating.notes)


class TestPriceCoverage:
    """B7: covered only with a close in the 14 days before the as-of date."""

    def test_close_within_the_window(self):
        h = history([("2020-03-17", 10.0, 0, 0)])  # 14 days before 2020-03-31
        assert hist.traded_before(h, date(2020, 3, 31), 14)

    def test_close_older_than_the_window(self):
        h = history([("2020-03-16", 10.0, 0, 0)])  # 15 days before
        assert not hist.traded_before(h, date(2020, 3, 31), 14)

    def test_close_on_the_date_itself_does_not_count(self):
        h = history([("2020-03-31", 10.0, 0, 0)])
        assert not hist.traded_before(h, date(2020, 3, 31), 14)

    def test_no_history(self):
        assert not hist.traded_before(None, date(2020, 3, 31), 14)

    def test_coverage_uses_it(self):
        fresh = history([("2020-03-30", 10.0, 0, 0)])
        stale = history([("2020-01-02", 10.0, 0, 0)])
        prices = {"KEEP": fresh, "OLD": stale}
        current = {t: current_member(t, i) for i, t in enumerate(prices, 1)}
        members = bt.coverage(
            date(2020, 3, 31),
            {"KEEP": "Keep", "OLD": "Old"},
            current,
            [],
            {},
            {},
            lambda symbol, as_of: hist.traded_before(prices.get(symbol), as_of, 14),
        )
        assert [(m.ticker, m.status) for m in members] == [("KEEP", "covered"), ("OLD", "gap")]


def daily(start: date, end: date, base: float, wiggle: float, split_on: date | None = None):
    """Business-day closes that drift up with a small cycle, so returns vary (beta needs
    variance). A 2-for-1 split on `split_on`; closes are split-adjusted, as yfinance's."""
    days = pd.bdate_range(start, end)
    rows = []
    for i, ts in enumerate(days):
        d = ts.date()
        close = base * (1.0003**i) * (1 + wiggle * ((i % 21) - 10) / 10)
        rows.append((d.isoformat(), close, 0.0, 2.0 if d == split_on else 0.0))
    return history(rows)


class TestScreenDate:
    """`screen_date` wiring: the CIK review reaches the rows, B codes are tagged, a gap
    is never screened, and a partial window ends on the last price day."""

    as_of = date(2020, 3, 31)

    def run(self):
        import json
        from pathlib import Path

        from fair_value.config import Parameters

        raw = json.loads((Path(__file__).parent / "fixtures" / "edgar" / "KO.json").read_text())
        ko = Constituent(
            "KO",
            "Coca-Cola",
            "Consumer Staples",
            "Soft Drinks & Non-alcoholic Beverages",
            21344,
            21344,
        )
        members = [
            bt.Member("KO", "Coca-Cola", "covered", "today's list", None, ko),
            bt.Member("GONE", "Gone Inc", "gap", "revision 2020-03-31", "ticker not in SEC"),
        ]
        stock = daily(date(2013, 1, 1), date(2020, 12, 31), 40.0, 0.03, date(2020, 6, 1))
        index = daily(date(2013, 1, 1), date(2020, 12, 31), 2000.0, 0.01)
        tnx = history([("2020-03-27", 0.7, 0, 0), ("2020-03-30", 0.7, 0, 0)])
        reviewed: list[str] = []

        def review(c, f):
            reviewed.append(c.ticker)
            return ["only 2 annual years under CIK 21344; check for a predecessor"]

        result = bt.screen_date(
            self.as_of,
            members,
            {21344: raw}.get,
            {"KO": stock}.get,
            index,
            tnx,
            index,
            date(2020, 12, 31),
            Parameters(),
            review=review,
        )
        return result, reviewed

    def test_review_runs_for_covered_names_and_lands_on_the_row(self):
        result, reviewed = self.run()
        assert reviewed == ["KO"]
        (row,) = result.rows
        assert any(n.startswith("CIK review: only 2 annual years") for n in row.notes)

    def test_rows_are_tagged_and_gaps_are_not_screened(self):
        result, _ = self.run()
        assert [r.ticker for r in result.rows] == ["KO"]
        (row,) = result.rows
        assert "B5" in row.substitutions and "B5: GICS from today's list" in row.notes
        # the 2-for-1 split on 2020-06-01 is after the as-of date: prices x2 (B6)
        assert "B6" in row.substitutions
        assert any(n.startswith("B6: prices and dividends x2") for n in row.notes)
        assert set(bt.BACKTEST_NOTES[row.model or ""]) <= set(row.substitutions)

    def test_partial_window_ends_on_the_last_price_day(self):
        result, _ = self.run()
        assert not result.complete
        assert result.end == date(2020, 12, 31)
        assert result.returns["KO"] is not None
