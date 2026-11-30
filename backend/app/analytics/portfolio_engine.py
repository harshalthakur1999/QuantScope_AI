import io
import math
import polars as pl
from sqlalchemy import text
from sqlalchemy.orm import Session


def compute_max_drawdown(equity_curve: list[float]) -> float:
    if not equity_curve:
        return 0.0
    peak = equity_curve[0]
    max_dd = 0.0
    for val in equity_curve:
        if val > peak:
            peak = val
        if peak > 0:
            dd = (peak - val) / peak
            if dd > max_dd:
                max_dd = dd
    return round(max_dd * 100.0, 4)


def compute_annualized_volatility(daily_returns: list[float]) -> float:
    if len(daily_returns) < 2:
        return 0.0
    mean_r = sum(daily_returns) / len(daily_returns)
    variance = sum((r - mean_r) ** 2 for r in daily_returns) / (len(daily_returns) - 1)
    return round(math.sqrt(variance) * math.sqrt(252.0) * 100.0, 4)


def analyze_portfolio_csv(session: Session, csv_bytes: bytes) -> dict:
    df = pl.read_csv(io.BytesIO(csv_bytes))
    df = df.rename({c: c.strip().lower() for c in df.columns})

    required = {"symbol", "quantity", "avg_buy_price"}
    if not required.issubset(set(df.columns)):
        raise ValueError(f"CSV must contain columns: {sorted(required)}")

    positions = []
    sector_totals: dict[str, float] = {}
    total_invested = 0.0
    total_current = 0.0
    company_quantities: dict[int, float] = {}

    for row in df.iter_rows(named=True):
        sym = str(row["symbol"]).strip().upper()
        qty = float(row["quantity"])
        buy_price = float(row["avg_buy_price"])

        meta = session.execute(
            text("""
                SELECT c.company_id, c.nse_symbol, c.company_name, c.sector,
                       o.adj_close AS latest_price, o.trade_date
                FROM core.companies c
                LEFT JOIN LATERAL (
                    SELECT adj_close, trade_date
                    FROM market.daily_ohlcv
                    WHERE company_id = c.company_id
                    ORDER BY trade_date DESC
                    LIMIT 1
                ) o ON TRUE
                WHERE c.nse_symbol = :sym
                LIMIT 1
            """),
            {"sym": sym},
        ).first()

        if not meta or meta.latest_price is None:
            continue

        ltp = float(meta.latest_price)
        invested = qty * buy_price
        current_val = qty * ltp
        pnl = current_val - invested
        pnl_pct = (pnl / invested * 100.0) if invested > 0 else 0.0

        total_invested += invested
        total_current += current_val
        sector = meta.sector or "Unclassified"
        sector_totals[sector] = sector_totals.get(sector, 0.0) + current_val
        company_quantities[meta.company_id] = qty

        positions.append({
            "symbol": meta.nse_symbol,
            "company_name": meta.company_name,
            "sector": sector,
            "quantity": qty,
            "avg_buy_price": round(buy_price, 2),
            "latest_price": round(ltp, 2),
            "as_of_date": str(meta.trade_date),
            "invested_value": round(invested, 2),
            "current_value": round(current_val, 2),
            "unrealized_pnl": round(pnl, 2),
            "unrealized_pnl_pct": round(pnl_pct, 2),
        })

    max_dd_pct = 0.0
    ann_vol_pct = 0.0
    if company_quantities:
        cids = list(company_quantities.keys())
        hist_rows = session.execute(
            text("""
                SELECT trade_date, company_id, adj_close
                FROM market.daily_ohlcv
                WHERE company_id = ANY(:cids)
                ORDER BY trade_date ASC
            """),
            {"cids": cids},
        ).all()

        daily_vals: dict[str, float] = {}
        for r in hist_rows:
            dt_key = str(r.trade_date)
            daily_vals[dt_key] = daily_vals.get(dt_key, 0.0) + (
                float(r.adj_close) * company_quantities[r.company_id]
            )

        curve = list(daily_vals.values())[-252:]
        max_dd_pct = compute_max_drawdown(curve)
        returns = [
            (curve[i] - curve[i - 1]) / curve[i - 1]
            for i in range(1, len(curve))
            if curve[i - 1] > 0
        ]
        ann_vol_pct = compute_annualized_volatility(returns)

    sector_exposure = [
        {
            "sector": sec,
            "value": round(val, 2),
            "weight_pct": round((val / total_current) * 100.0, 2) if total_current > 0 else 0.0,
        }
        for sec, val in sorted(sector_totals.items(), key=lambda x: x[1], reverse=True)
    ]

    total_pnl = total_current - total_invested
    return {
        "summary": {
            "total_invested": round(total_invested, 2),
            "total_current_value": round(total_current, 2),
            "total_unrealized_pnl": round(total_pnl, 2),
            "total_return_pct": round((total_pnl / total_invested) * 100.0, 2) if total_invested > 0 else 0.0,
            "annualized_volatility_pct": ann_vol_pct,
            "max_drawdown_pct": max_dd_pct,
        },
        "sector_exposure": sector_exposure,
        "positions": positions,
    }