from datetime import date, timedelta
from decimal import Decimal
import polars as pl
from app.analytics.fundamental_engine import calculate_ratios_from_statements
from app.analytics.portfolio_engine import compute_max_drawdown
from app.analytics.technical_engine import compute_technical_indicators_df


def test_technical_indicators_rsi_bounds_and_sma():
    base = date(2026, 1, 1)
    closes = [100.0 + (i * 1.5) for i in range(30)]
    df = pl.DataFrame({
        "trade_date": [base + timedelta(days=i) for i in range(30)],
        "adj_open": closes,
        "adj_high": [c + 2.0 for c in closes],
        "adj_low": [c - 1.0 for c in closes],
        "adj_close": closes,
        "volume": [100000 for _ in range(30)],
    })
    out = compute_technical_indicators_df(df)
    latest = out.row(-1, named=True)
    assert latest["sma_20"] is not None
    assert 0.0 <= latest["rsi_14"] <= 100.0
    assert latest["macd_line"] > 0.0


def test_fundamental_ratios_banking_vs_non_banking():
    stmt = {
        "revenue": Decimal("10000"),
        "ebitda": Decimal("2500"),
        "ebit": Decimal("2000"),
        "net_profit_pat": Decimal("1500"),
        "eps": Decimal("30"),
        "total_equity": Decimal("8000"),
        "total_debt": Decimal("2000"),
        "nim_pct": Decimal("4.15"),
    }
    non_bank = calculate_ratios_from_statements(stmt, None, Decimal("600"), is_banking=False)
    assert non_bank["roce_pct"] == Decimal("20.0000")
    assert non_bank["debt_to_equity"] == Decimal("0.2500")
    assert non_bank["pe_ratio"] == Decimal("20.0000")

    bank = calculate_ratios_from_statements(stmt, None, Decimal("600"), is_banking=True)
    assert bank["roce_pct"] is None
    assert bank["debt_to_equity"] is None
    assert bank["operating_margin_pct"] == Decimal("4.15")


def test_portfolio_max_drawdown():
    assert compute_max_drawdown([100.0, 200.0, 150.0, 180.0]) == 25.0