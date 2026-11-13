"""End to end on the 11 fixture companies, offline. Values are checked against their
own recorded inputs (the per-formula hand calculations live in the module tests);
these tests pin routing, the no-fair-value reasons, and the recorded IDs."""

import json
import shutil
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from fair_value.config import Parameters
from fair_value.data import yf
from fair_value.data.edgar import CompanyFacts
from fair_value.data.universe import parse_constituents
from fair_value.pipeline import company as pc
from fair_value.pipeline.run import run

FX = Path(__file__).parent / "fixtures"
P = Parameters()
RUN = date(2026, 10, 22)
TICKERS = ("AAPL", "MSFT", "NVDA", "XOM", "JNJ", "KO", "CAT", "JPM", "DUK", "PLD", "KVUE")


@pytest.fixture(scope="module")
def world():
    """Market inputs, raw data and pass-1 results for the fixture sample."""
    table = pd.read_csv(FX / "universe" / "sp500_wikipedia.csv")
    cons = {c.ticker: c for c in parse_constituents(table)}
    m = pc.market_inputs(yf.load_market(FX / "yfinance" / "_market"), RUN, P)
    data, prepared, out = {}, {}, {}
    for t in TICKERS:
        f = CompanyFacts(json.loads((FX / "edgar" / f"{t}.json").read_text()))
        raw = yf.load_raw(FX / "yfinance" / t)
        data[t] = (f, raw)
        try:
            p = pc.prepare(cons[t], f, raw, m, P)
        except pc.NoFairValue as missing:
            out[t] = pc.no_fair_value_row(cons[t], None, None, str(missing))
            continue
        assert p is not None
        prepared[t] = p
    return m, data, prepared, out


@pytest.fixture(scope="module")
def rows(world) -> dict[str, pc.Row]:
    m, data, prepared, out = world
    out = dict(out)
    peers = [p.peer for p in prepared.values() if p.peer]
    reit_peers = [p.reit_peer for p in prepared.values() if p.reit_peer]
    for t, p in prepared.items():
        f, raw = data[t]
        out[t] = pc.value(p, f, raw, m, peers, reit_peers, P)
    return out


def test_routing(rows):
    models = {t: r.model for t, r in rows.items() if r.model}
    assert models["JPM"] == "financial"
    assert models["DUK"] == "utility"
    assert models["PLD"] == "reit"
    assert {models[t] for t in ("AAPL", "MSFT", "NVDA", "XOM", "JNJ", "KO", "CAT")} == {"operating"}


def test_short_history_has_no_fair_value(rows, world):
    r = rows["KVUE"]  # 2023 IPO: 5 years of EBIT, 41 monthly closes
    assert (r.status, r.model) == ("no fair value", "operating")
    assert r.price is not None
    assert r.reason == "EBIT margin: 7 fiscal years needed, 5 available"
    kvue = world[2]["KVUE"].common
    assert kvue.beta is None and "60 monthly returns" in (kvue.beta_error or "")


def test_lone_reit_has_no_peer(rows):
    r = rows["PLD"]
    assert r.status == "no fair value"
    assert r.reason == "P/FFO: no peer REIT with positive normalized FFO"


def test_operating_rows_carry_the_work(rows):
    r = rows["MSFT"]
    assert r.dcf is not None and r.dcf == pytest.approx(r.detail["dcf"].per_share)
    w = r.detail["wacc"]
    assert w.value >= P.wacc_floor
    assert r.graham is not None  # C9: finite-lived intangibles only
    assert any(n.startswith("C9") for n in r.notes)
    assert {"S1", "S2", "S10", "S11", "S12"} <= set(r.substitutions)
    assert r.gate_passed is not None and r.detail["gate"].checks


def test_substitutions_reach_the_row(rows):
    assert {"S5", "S7"} <= set(rows["XOM"].substitutions)  # no OperatingIncomeLoss; basic shares
    assert "S6" in rows["CAT"].substitutions  # interest from yfinance
    assert rows["AAPL"].graham is None  # C9: neither goodwill nor intangibles


def test_disputed_when_one_leg_is_empty(rows):
    # XOM has no Energy peer in the sample: the multiples leg is empty (C10)
    r = rows["XOM"]
    assert r.multiples is None
    assert (r.status, r.fair_value) == ("disputed", r.dcf)


def test_utility_row(rows):
    r = rows["DUK"]
    ddm = r.detail["ddm"]
    assert ddm.value == pytest.approx(ddm.next_dividend / (ddm.cost_of_equity - ddm.growth))
    assert r.dcf == ddm.value  # the DDM sits in the first leg column
    assert r.status == "disputed"  # no other utility in the sample, so no P/E value


def test_financial_row(rows):
    r = rows["JPM"]
    pb = r.detail["justified_pb"]
    assert r.fair_value == pytest.approx(pb.price_to_book * pb.book_value_per_share)
    assert r.status == "ok"


def test_discount_and_flags_are_consistent(rows):
    for r in rows.values():
        if r.fair_value is not None and r.price is not None:
            assert r.discount == pytest.approx((r.fair_value - r.price) / r.fair_value)
        if r.undervalued:
            assert r.gate_passed and r.discount is not None and r.discount >= 0.25 - 1e-9
        if r.high_conviction:
            assert r.undervalued
        assert (r.ranges is not None) == r.undervalued  # SPEC.md, "Price ranges"


def test_ranges_only_on_undervalued_rows():
    # fair value 0.60 x 104 + 0.40 x 94 = 100: buy 70.50 to 75, sell 100 to 104
    legs: dict[str, float | None] = {"DCF value": 104.0, "multiples value": 94.0}
    row = pc.Row("X", "X", "IT", "operating", 70.0, fair_value=100.0, status="ok")
    pc._ranges(row, legs, P)
    assert row.ranges is None  # not undervalued (the gate failed, say)
    row.undervalued = True
    pc._ranges(row, legs, P)
    assert row.ranges is not None
    assert (row.ranges.buy.low, row.ranges.buy.high) == (pytest.approx(70.5), pytest.approx(75.0))
    assert (row.ranges.sell.low, row.ranges.sell.high) == (100.0, 104.0)


def _repriced(world, ticker: str, price: float, peers=None, reit_peers=()) -> pc.Row:
    """The fixture company valued again at another price: the fair value and the gate
    don't use the company's own latest close, so only the screen side moves."""
    from dataclasses import replace

    m, data, prepared, _ = world
    p = prepared[ticker]
    if peers is None:
        peers = [x.peer for x in prepared.values() if x.peer]
    f, raw = data[ticker]
    cheap = replace(p, common=replace(p.common, price=price))
    return pc.value(cheap, f, raw, m, peers, list(reit_peers), P)


def test_ranges_on_disputed_operating_rows(world, rows):
    """A disputed row: one buy price, and a sell range up to the higher leg."""
    for ticker, higher in (("MSFT", "multiples"), ("NVDA", "DCF")):
        base = rows[ticker]
        assert base.status == "disputed" and base.dcf is not None and base.multiples is not None
        fv = base.fair_value
        assert fv == min(base.dcf, base.multiples)
        r = _repriced(world, ticker, 0.5 * fv)
        assert r.fair_value == pytest.approx(fv) and r.undervalued and not r.high_conviction
        assert r.ranges is not None and not r.ranges.buy_low_is_graham  # MSFT has a Graham number
        assert r.ranges.buy.single and r.ranges.buy.high == pytest.approx(0.75 * fv)
        assert r.ranges.sell.low == pytest.approx(fv)
        assert r.ranges.sell.high == pytest.approx(max(base.dcf, base.multiples))
        assert r.ranges.sell.high_basis == f"the {higher} value"
    base = rows["XOM"]  # the multiples leg is empty (C10): the DCF alone
    r = _repriced(world, "XOM", 0.5 * base.fair_value)
    assert r.undervalued and r.ranges is not None
    assert r.ranges.buy.single and r.ranges.buy.high == pytest.approx(0.75 * base.fair_value)
    assert r.ranges.sell.single and r.ranges.sell.high == pytest.approx(base.fair_value)


def test_ranges_on_an_agreeing_operating_row(world, rows):
    """Status ok with a Graham number: the lower buy end is the high-conviction price."""
    from fair_value.valuation.multiples import PeerMetrics

    p = world[2]["MSFT"]
    base, c = rows["MSFT"], p.common.constituent
    assert p.operating is not None and base.dcf is not None and base.graham is not None
    e = p.operating.earnings
    # a stand-in peer whose P/E puts the multiples value on the DCF value
    peer = PeerMetrics(
        "ZZZ",
        1,
        c.sub_industry,
        p.common.industry_code,
        c.sector,
        base.dcf / e.eps,
        None,
        None,
        e.margin,
    )
    fv = 0.60 * base.dcf + 0.25 * base.dcf + 0.15 * base.graham
    assert base.graham < 0.75 * fv  # so the Graham number sets the lower end
    r = _repriced(world, "MSFT", base.graham - 0.01, [peer])
    assert r.status == "ok" and r.multiples == pytest.approx(base.dcf)
    assert r.fair_value == pytest.approx(fv) and r.undervalued and r.high_conviction
    assert r.ranges is not None and r.ranges.buy_low_is_graham
    assert (r.ranges.buy.low, r.ranges.buy.high) == (base.graham, pytest.approx(0.75 * fv))
    assert (r.ranges.sell.low, r.ranges.sell.high) == (pytest.approx(fv), pytest.approx(base.dcf))
    # at the Graham number the price is not below it; above it, the same
    for price in (base.graham, base.graham + 0.01):
        r = _repriced(world, "MSFT", price, [peer])
        assert r.undervalued and not r.high_conviction and r.ranges is not None


def test_ranges_on_single_leg_rows(world, rows):
    """A financial and a REIT: one buy price, which is the high-conviction price."""
    from fair_value.valuation.reits import ReitPeer

    ffo = world[2]["PLD"].ffo
    assert ffo is not None
    for ticker, fv, reit_peers in (
        ("JPM", rows["JPM"].fair_value, ()),
        ("PLD", 20.0 * ffo.value, (ReitPeer("SPG", 1, 20.0),)),
    ):
        r = _repriced(world, ticker, 0.75 * fv, reit_peers=reit_peers)
        assert r.status == "ok" and r.fair_value == pytest.approx(fv)
        assert r.undervalued and r.high_conviction and r.ranges is not None
        assert r.ranges.buy.single and r.ranges.buy.high == pytest.approx(0.75 * fv)
        assert r.ranges.sell.single and r.ranges.sell.high == pytest.approx(fv)
        r = _repriced(world, ticker, 0.76 * fv, reit_peers=reit_peers)
        assert not r.undervalued and r.ranges is None


def test_offline_run_from_cache(tmp_path, monkeypatch):
    """run() end to end from a cache laid out like data/raw, without the network."""
    day = RUN.isoformat()
    table = pd.read_csv(FX / "universe" / "sp500_wikipedia.csv")
    sample = pd.DataFrame(table[table["Symbol"].isin([*TICKERS, "BRK.B"])])
    (tmp_path / "universe" / day).mkdir(parents=True)
    sample.to_csv(tmp_path / "universe" / day / "sp500_wikipedia.csv", index=False)
    edgar_dir = tmp_path / "edgar" / day
    edgar_dir.mkdir(parents=True)
    tickers = {}
    for c in parse_constituents(sample):
        if c.ticker == "BRK.B":
            continue
        shutil.copy(FX / "edgar" / f"{c.ticker}.json", edgar_dir / f"CIK{c.cik:010d}.json")
        tickers[str(len(tickers))] = {"ticker": c.yf_symbol, "cik_str": c.listed_cik}
        shutil.copytree(FX / "yfinance" / c.ticker, tmp_path / "yfinance" / day / c.yf_symbol)
    (edgar_dir / "company_tickers.json").write_text(json.dumps(tickers))
    shutil.copytree(FX / "yfinance" / "_market", tmp_path / "yfinance" / day / "_market")
    monkeypatch.setenv("SEC_USER_AGENT", "fair-value test@example.com")

    result = run(RUN, P, cache_root=tmp_path)
    by_ticker = {r.ticker: r for r in result.rows}
    assert set(by_ticker) == {*TICKERS, "BRK.B"}
    assert by_ticker["BRK.B"].reason == "excluded (SPEC.md, Universe)"
    assert by_ticker["MSFT"].dcf is not None


def test_report_renders(tmp_path, monkeypatch):
    """The offline run renders a report with the spec's columns and the footer."""
    from fair_value.report.render import write

    test_offline_run_from_cache(tmp_path, monkeypatch)
    result = run(RUN, P, cache_root=tmp_path)
    path = write(result, tmp_path / "reports")
    html = path.read_text(encoding="utf-8")
    assert path.name == "index.html" and path.parent.name == RUN.isoformat()
    for column in (
        "Ticker",
        "Sector",
        "Model",
        "Price",
        "Fair value",
        "Discount",
        "Status",
        "Quality gate",
        "Undervalued",
        "Buy range",
        "Sell range",
    ):
        assert f">{column}<" in html
    assert "Not investment advice" in html
    assert 'id="MSFT"' in html and "WACC" in html


def test_buy_prices_print_rounded_down():
    """SPEC.md, "Price ranges": buy prices round down to the cent, sell prices to the
    nearest cent; float rounding at a whole cent doesn't lose a cent."""
    from fair_value.report.render import _money_down, _price_range
    from fair_value.screen.ranges import PriceRange

    assert _money_down(71.175) == "71.17"  # at 71.18 the discount on 94.9 is 24.995%
    assert _money_down(70.507) == "70.50" and _money_down(71.176) == "71.17"
    assert _money_down(70.5) == "70.50" and _money_down(1234.999) == "1,234.99"
    assert _money_down(74.99999999999999) == "75.00"  # 0.75 x 100 in binary
    assert _money_down(0.29) == "0.29"  # 0.29 x 100 = 28.999999999999996
    assert _money_down(None) == ""
    r = PriceRange(70.507, 71.176, "75% of the multiples value", "75% of fair value")
    assert _price_range(r, down=True) == "70.50 to 71.17"
    assert _price_range(r) == "70.51 to 71.18"  # a sell range rounds to the nearest cent
    # two ends inside the same cent print as one price
    assert _price_range(PriceRange(71.171, 71.175, "", ""), down=True) == "71.17"


def test_report_shows_the_ranges(tmp_path, monkeypatch):
    """An undervalued row shows both ranges in the table and the work behind them."""
    from fair_value.report.render import render
    from fair_value.screen.ranges import price_ranges

    test_offline_run_from_cache(tmp_path, monkeypatch)
    result = run(RUN, P, cache_root=tmp_path)
    row = next(r for r in result.rows if r.ticker == "MSFT")
    legs: dict[str, float | None] = {"DCF value": 104.0, "multiples value": 94.0}
    row.status, row.fair_value, row.undervalued = "ok", 100.0, True
    row.ranges = price_ranges("ok", 100.0, legs, None, P)
    html = render(result)
    assert "<td>70.50 to 75.00</td>" in html and "<td>100.00 to 104.00</td>" in html
    assert "lower end 70.50 is 75% of the multiples value, the high-conviction price." in html
    assert "Sell range 100.00 to 104.00: from fair value up to the DCF value." in html
    # the Graham number sets the lower end (fair value 94.9): high conviction only below it
    row.fair_value = 94.9
    row.ranges = price_ranges("ok", 94.9, legs, 60.0, P)
    html = render(result)
    assert "<td>60.00 to 71.17</td>" in html  # 0.75 x 94.9 = 71.175, rounded down
    assert "undervalued at or below 71.17 (75% of fair value)" in html
    assert (
        "lower end 60.00 is the Graham number, and the name is high conviction only below it."
        in html
    )
    # a disputed name (legs 150 and 100): one buy price, no high-conviction price
    row.status, row.fair_value = "disputed", 100.0
    row.ranges = price_ranges(
        "disputed", 100.0, {"DCF value": 150.0, "multiples value": 100.0}, None, P
    )
    html = render(result)
    assert "<td>75.00</td>" in html and "<td>100.00 to 150.00</td>" in html
    assert (
        "Buy range 75.00, as of the run date: undervalued at or below 75.00 "
        "(75% of fair value); a disputed name has no high-conviction price." in html
    )
    # a single-leg name: one buy price, one sell price
    row.status, row.fair_value = "ok", 40.0
    row.ranges = price_ranges("ok", 40.0, {"P/FFO value": 40.0}, None, P)
    html = render(result)
    assert "<td>30.00</td>\n  <td>40.00</td>" in html
    assert (
        "Buy range 30.00, as of the run date: undervalued at or below 30.00 "
        "(75% of fair value); that is also the high-conviction price." in html
    )
    assert "Sell range 40.00: from fair value." in html


def test_cli_stops_without_user_agent(monkeypatch, tmp_path):
    from typer.testing import CliRunner

    from fair_value.cli import app

    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    result = CliRunner().invoke(app, ["run", "--date", "2026-10-22", "--cache", str(tmp_path)])
    assert result.exit_code == 1
    assert "SEC_USER_AGENT" in result.output


def test_dcf_input_missing_is_no_fair_value(world):
    """C7: missing debt at t-1 stops the cost of debt, so the name has no fair value
    (not a disputed multiples-only value)."""
    from dataclasses import replace

    m, data, prepared, _ = world
    p = prepared["MSFT"]
    prior = p.common.fiscal_ends[-2]
    debt = {d: x for d, x in p.common.debt.items() if d != prior}
    broken = replace(p, common=replace(p.common, debt=debt))
    peers = [x.peer for x in prepared.values() if x.peer]
    f, raw = data["MSFT"]
    r = pc.value(broken, f, raw, m, peers, [], P)
    assert r.status == "no fair value"
    assert r.reason == f"DCF: cost of debt: no interest-bearing debt at {prior}"


def test_utility_with_no_value_records_the_reason(world):
    from dataclasses import replace

    m, data, prepared, _ = world
    f, raw = data["DUK"]
    r = pc.value(prepared["DUK"], f, replace(raw, info={}), m, [], [], P)
    assert (r.status, r.reason) == ("no fair value", "no positive value")


def test_reit_valued_with_a_peer(world):
    """C16 P/FFO and the C19 gate EBITDA = fiscal EBIT + D&A, with a stand-in peer."""
    from fair_value.valuation.reits import ReitPeer

    m, data, prepared, _ = world
    p = prepared["PLD"]
    assert p.ffo is not None
    f, raw = data["PLD"]
    r = pc.value(p, f, raw, m, [], [ReitPeer("SPG", 1, 20.0)], P)
    assert r.fair_value == pytest.approx(20.0 * p.ffo.value)
    assert "S3" in r.substitutions
    lev = next(c for c in r.detail["gate"].checks if c.name.startswith("net debt"))
    # net debt / (operating income 4,357,864k + D&A 2,626,028k)
    t = p.common.latest_end
    net_debt = p.common.debt[t].value - p.common.cash[t].value
    assert lev.detail == f"{net_debt / (4_357_864e3 + 2_626_028e3):.2f}x"


def test_market_inputs_last_complete_month():
    raw = yf.load_market(FX / "yfinance" / "_market")
    assert pc.market_inputs(raw, date(2026, 10, 22), P).last_month == date(2026, 9, 1)
    assert pc.market_inputs(raw, date(2026, 11, 1), P).last_month == date(2026, 10, 1)
    assert pc.market_inputs(raw, date(2027, 1, 15), P).last_month == date(2026, 12, 1)


def test_monthly_close_is_split_adjusted_close():
    raw = yf.load_raw(FX / "yfinance" / "NVDA")
    closes = yf.monthly_close(raw.prices_monthly)
    assert closes[date(2024, 1, 1)] == pytest.approx(61.527000427246094)  # "Close" column


def test_ranking():
    from fair_value.pipeline.run import _sort

    def row(t, uv, disc):
        r = pc.Row(t, t, "X", "operating", 1.0)
        r.undervalued, r.discount = uv, disc
        return r

    out = _sort(
        [row("Z", False, 0.9), row("A", True, 0.3), row("B", True, 0.5), row("C", False, None)]
    )
    assert [r.ticker for r in out] == ["B", "A", "C", "Z"]


def _no_beta(common):
    from dataclasses import replace

    return replace(common, beta=None, cost_of_equity=None, beta_error="beta: test")


def test_c3_skips_the_wacc_inputs(world):
    """C3: with normalized EBIT <= 0 the DCF leg is empty before WACC is needed, so a
    missing beta doesn't stop the multiples-only (EV/Sales) disputed value."""
    from dataclasses import replace

    from fair_value.valuation.multiples import PeerMetrics

    m, data, prepared, _ = world
    p = prepared["MSFT"]
    op = p.operating
    assert op is not None
    loss = replace(
        op,
        margin=replace(op.margin, value=-0.03),
        earnings=replace(op.earnings, ebit=-1.0, margin=-0.03),
    )
    broken = replace(p, common=_no_beta(p.common), operating=loss)
    c = p.common.constituent
    ind = p.common.industry_code
    band_peers = [  # C27: two peers inside the band
        PeerMetrics("X", 1, c.sub_industry, ind, c.sector, None, None, 3.0, -0.02),
        PeerMetrics("Y", 2, c.sub_industry, ind, c.sector, None, None, 5.0, -0.04),
    ]
    f, raw = data["MSFT"]
    r = pc.value(broken, f, raw, m, band_peers, [], P)
    assert (r.status, r.dcf) == ("disputed", None)
    assert r.fair_value == r.multiples
    assert "C3: normalized EBIT not positive; DCF leg empty" in r.notes


def test_reit_needs_no_beta_and_rebuilds_ebit(world):
    """A REIT is valued without beta; without the operating pass it rebuilds C19's EBIT."""
    from dataclasses import replace

    from fair_value.valuation.reits import ReitPeer

    m, data, prepared, _ = world
    p = prepared["PLD"]
    bare = replace(p, common=_no_beta(p.common), operating=None)
    f, raw = data["PLD"]
    r = pc.value(bare, f, raw, m, [], [ReitPeer("SPG", 1, 20.0)], P)
    assert r.status == "ok"
    lev = next(c for c in r.detail["gate"].checks if c.name.startswith("net debt"))
    t = p.common.latest_end
    net_debt = p.common.debt[t].value - p.common.cash[t].value
    assert lev.detail == f"{net_debt / (4_357_864e3 + 2_626_028e3):.2f}x"


def test_financial_without_beta_has_no_fair_value(world):
    from dataclasses import replace

    m, data, prepared, _ = world
    p = prepared["JPM"]
    f, raw = data["JPM"]
    r = pc.value(replace(p, common=_no_beta(p.common)), f, raw, m, [], [], P)
    assert (r.status, r.reason) == ("no fair value", "beta: test")


def test_split_notes_reach_the_row(rows):
    assert any(n.startswith("C24: 2022-01-30 diluted shares x10") for n in rows["NVDA"].notes)


def test_errors_become_rows_and_missing_splits_are_fetched(tmp_path, monkeypatch):
    """run(): an unexpected error in either pass keeps the model and price; a cached
    ticker without splits.csv gets its split history fetched (C24)."""
    import pandas as pd

    from fair_value.data import yf as yfmod
    from fair_value.pipeline import run as runmod

    test_offline_run_from_cache(tmp_path, monkeypatch)
    nvda = tmp_path / "yfinance" / RUN.isoformat() / "NVDA"
    real_splits = pd.read_csv(nvda / "splits.csv", index_col=0)
    (nvda / "splits.csv").unlink()
    monkeypatch.setattr(
        yfmod, "fetch_splits", lambda symbol: pd.Series(real_splits["Stock Splits"])
    )

    real_value, real_prepare = pc.value, pc.prepare

    def flaky_value(p, *args):
        if p.common.constituent.ticker == "MSFT":
            raise KeyError("boom")
        return real_value(p, *args)

    def flaky_prepare(c, *args):
        if c.ticker == "KO":
            raise KeyError("bad frame")
        return real_prepare(c, *args)

    monkeypatch.setattr(runmod.pc, "value", flaky_value)
    monkeypatch.setattr(runmod.pc, "prepare", flaky_prepare)
    rows = {r.ticker: r for r in run(RUN, P, cache_root=tmp_path).rows}
    assert (rows["MSFT"].model, rows["MSFT"].status) == ("operating", "no fair value")
    assert rows["MSFT"].price is not None and "boom" in (rows["MSFT"].reason or "")
    assert (rows["KO"].model, rows["KO"].price is not None) == ("operating", True)
    assert (nvda / "splits.csv").exists()
    assert any(n.startswith("C24") for n in rows["NVDA"].notes)


def test_flags(world):
    """C28 flags: informational; the fair value and gate are unchanged."""
    from dataclasses import replace

    prepared = world[2]
    p = prepared["MSFT"]
    op = p.operating
    assert op is not None
    t = p.common.latest_end
    prior = p.common.fiscal_ends[-2]
    shares = dict(p.common.shares) | {
        t: replace(p.common.shares[t], value=p.common.shares[prior].value * 1.6)
    }
    ebit = dict(op.ebit) | {prior: replace(op.ebit[prior], value=p.common.revenue[prior] * 1.2)}
    odd = replace(
        p,
        common=replace(p.common, shares=shares, revenue_rejected=(t,)),
        operating=replace(op, ebit=ebit),
    )
    row = pc.Row("MSFT", "Microsoft", "IT", "operating", 100.0, fair_value=350.0)
    flags = pc._flags(row, odd, P)
    assert f"EBIT above revenue in {prior} (margin 120%)" in flags
    assert f"revenue zero or negative in every tag for {t}" in flags
    assert f"diluted shares +60% from {prior} to {t}" in flags
    assert "fair value 3.50x the price" in flags
    assert pc._flags(pc.Row("X", "X", "IT", "operating", 100.0, fair_value=300.0), p, P) == []


def _flag_inputs(**kw):
    """data_flags arguments for a 12-year synthetic company, overridable."""
    from fair_value.data.edgar import Fact

    ends = [date(y, 12, 31) for y in range(2014, 2026)]
    args = {
        "fiscal_ends": ends,
        "revenue": dict.fromkeys(ends, 100.0),
        "revenue_rejected": (),
        "ebit": {d: Fact(d, 10.0, "OperatingIncomeLoss") for d in ends},
        "adjusted_margin": (ends[-1], 0.10),
        "shares": {d: Fact(d, 100.0, "Diluted") for d in ends},
        "fair_value": 100.0,
        "price": 100.0,
        "params": P,
    }
    return args | kw


def test_flag_boundaries():
    from fair_value.data.edgar import Fact

    assert pc.data_flags(**_flag_inputs()) == []
    # exactly 1/3x and 3x of the price aren't flagged; just beyond is
    assert pc.data_flags(**_flag_inputs(fair_value=100 / 3)) == []
    assert pc.data_flags(**_flag_inputs(fair_value=300.0)) == []
    assert pc.data_flags(**_flag_inputs(fair_value=33.0)) == ["fair value 0.33x the price"]
    # exactly +50% isn't more than 50%
    d = date(2025, 12, 31)
    shares = _flag_inputs()["shares"]
    assert pc.data_flags(**_flag_inputs(shares=shares | {d: Fact(d, 150.0, "Diluted")})) == []
    assert pc.data_flags(**_flag_inputs(shares=shares | {d: Fact(d, 151.0, "Diluted")})) == [
        "diluted shares +51% from 2024-12-31 to 2025-12-31"
    ]


def test_flags_cover_ten_years_and_adjacent_years_only():
    from fair_value.data.edgar import Fact

    base = _flag_inputs()
    # EBIT above revenue in 2016 is inside the last 10 years (2016-2025), 2015 isn't
    ebit = base["ebit"] | {
        date(2015, 12, 31): Fact(date(2015, 12, 31), 120.0, "x"),
        date(2016, 12, 31): Fact(date(2016, 12, 31), 120.0, "x"),
    }
    assert pc.data_flags(**_flag_inputs(ebit=ebit)) == [
        "EBIT above revenue in 2016-12-31 (margin 120%)"
    ]
    # the latest margin after one-offs is checked too
    assert pc.data_flags(**_flag_inputs(adjusted_margin=(date(2025, 12, 31), 1.1))) == [
        "EBIT after one-offs above revenue in 2025-12-31 (margin 110%)"
    ]
    # a missing year: 2023 -> 2025 isn't compared as one year
    shares = {d: f for d, f in base["shares"].items() if d.year != 2024}
    shares[date(2025, 12, 31)] = Fact(date(2025, 12, 31), 160.0, "Diluted")
    assert pc.data_flags(**_flag_inputs(shares=shares)) == []
    # fiscal years two years apart (revenue missing for 2024) aren't compared either
    ends = [d for d in base["fiscal_ends"] if d.year != 2024]
    gap = base["shares"] | {date(2025, 12, 31): Fact(date(2025, 12, 31), 160.0, "Diluted")}
    assert pc.data_flags(**_flag_inputs(fiscal_ends=ends, shares=gap)) == []


def test_failed_rows_carry_flags_and_notes(world):
    """C28 on rows that fail in pass 1: the revenue and share data still gets checked."""
    m, data, _, _ = world
    f, raw = data["KVUE"]
    from fair_value.data.universe import parse_constituents

    table = pd.read_csv(FX / "universe" / "sp500_wikipedia.csv")
    kvue = next(c for c in parse_constituents(table) if c.ticker == "KVUE")
    row = pc.failed_row(kvue, "operating", f, raw, m, "test failure", P)
    assert (row.reason, row.model, row.price is not None) == ("test failure", "operating", True)
    assert isinstance(row.flags, list)
    assert not any(n.startswith("flags not computed") for n in row.notes)


def test_flag_shows_a_jump_that_c30_leaves_alone():
    """C30: with no year at 1,000,000 shares nothing is rescaled; the C28 flag shows it."""
    from fair_value.data.edgar import Fact
    from fair_value.valuation.common import unit_repaired

    a, b = date(2024, 12, 31), date(2025, 12, 31)
    raw = {a: Fact(a, 500e3, "Diluted"), b: Fact(b, 500.0, "Diluted")}
    shares, notes = unit_repaired(raw, P.share_unit_jump, P.share_unit_min_count)
    assert notes == []
    flags = pc.data_flags(**_flag_inputs(fiscal_ends=[a, b], shares=shares))
    assert flags == ["diluted shares -100% from 2024-12-31 to 2025-12-31"]
