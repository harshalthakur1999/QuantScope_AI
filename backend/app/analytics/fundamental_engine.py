from datetime import date, datetime, timezone
from decimal import Decimal
from sqlalchemy import text
from sqlalchemy.orm import Session

FUNDAMENTAL_FORMULA_VERSION = "v1.0"


def calculate_ratios_from_statements(
    current_stmt: dict,
    prev_year_stmt: dict | None,
    latest_close: Decimal | None,
    is_banking: bool,
) -> dict[str, Decimal | None]:
    rev = current_stmt.get("revenue")
    ebitda = current_stmt.get("ebitda")
    ebit = current_stmt.get("ebit")
    pat = current_stmt.get("net_profit_pat")
    eps = current_stmt.get("eps")
    equity = current_stmt.get("total_equity")
    debt = current_stmt.get("total_debt")

    roe_pct = (
        round((pat / equity) * Decimal("100"), 4)
        if pat is not None and equity is not None and equity > 0
        else None
    )

    if is_banking:
        roce_pct = None
        debt_to_equity = None
        operating_margin_pct = current_stmt.get("nim_pct")
    else:
        capital_employed = (
            (equity + debt)
            if equity is not None and debt is not None
            else equity
        )
        roce_pct = (
            round((ebit / capital_employed) * Decimal("100"), 4)
            if ebit is not None and capital_employed is not None and capital_employed > 0
            else None
        )
        debt_to_equity = (
            round(debt / equity, 4)
            if debt is not None and equity is not None and equity > 0
            else None
        )
        operating_margin_pct = (
            round((ebitda / rev) * Decimal("100"), 4)
            if ebitda is not None and rev is not None and rev > 0
            else None
        )

    revenue_growth_yoy = None
    pat_growth_yoy = None
    if prev_year_stmt:
        prev_rev = prev_year_stmt.get("revenue")
        prev_pat = prev_year_stmt.get("net_profit_pat")
        if rev is not None and prev_rev is not None and prev_rev > 0:
            revenue_growth_yoy = round(((rev - prev_rev) / prev_rev) * Decimal("100"), 4)
        if pat is not None and prev_pat is not None and prev_pat > 0:
            pat_growth_yoy = round(((pat - prev_pat) / prev_pat) * Decimal("100"), 4)

    pe_ratio = None
    market_cap_cr = None
    pb_ratio = None
    if latest_close is not None and latest_close > 0 and eps is not None and eps > 0:
        pe_ratio = round(latest_close / eps, 4)
        if pat is not None and pat > 0:
            implied_shares_cr = pat / eps
            market_cap_cr = round(latest_close * implied_shares_cr, 4)
            if equity is not None and equity > 0:
                pb_ratio = round(market_cap_cr / equity, 4)

    return {
        "market_cap_cr": market_cap_cr,
        "pe_ratio": pe_ratio,
        "pb_ratio": pb_ratio,
        "roe_pct": roe_pct,
        "roce_pct": roce_pct,
        "debt_to_equity": debt_to_equity,
        "operating_margin_pct": operating_margin_pct,
        "revenue_growth_yoy": revenue_growth_yoy,
        "pat_growth_yoy": pat_growth_yoy,
    }


def refresh_company_fundamental_ratios(session: Session, company_id: int) -> bool:
    company = session.execute(
        text("SELECT is_banking_entity FROM core.companies WHERE company_id = :cid"),
        {"cid": company_id},
    ).first()
    if not company:
        return False

    stmts = session.execute(
        text("""
            SELECT *
            FROM fundamentals.financial_statements
            WHERE company_id = :cid AND period_type = 'ANNUAL'
            ORDER BY filing_nature ASC, period_end_date DESC
            LIMIT 2
        """),
        {"cid": company_id},
    ).all()

    if not stmts:
        return False

    latest_price_row = session.execute(
        text("""
            SELECT trade_date, adj_close
            FROM market.daily_ohlcv
            WHERE company_id = :cid
            ORDER BY trade_date DESC
            LIMIT 1
        """),
        {"cid": company_id},
    ).first()

    curr_dict = dict(stmts[0]._mapping)
    prev_dict = dict(stmts[1]._mapping) if len(stmts) > 1 else None
    latest_close = latest_price_row.adj_close if latest_price_row else None
    as_of_date = latest_price_row.trade_date if latest_price_row else date.today()

    ratios = calculate_ratios_from_statements(
        current_stmt=curr_dict,
        prev_year_stmt=prev_dict,
        latest_close=latest_close,
        is_banking=company.is_banking_entity,
    )

    session.execute(
        text("""
            INSERT INTO analytics.fundamental_ratios (
                company_id, as_of_date, market_cap_cr, pe_ratio, pb_ratio,
                roe_pct, roce_pct, debt_to_equity, operating_margin_pct,
                revenue_growth_yoy, pat_growth_yoy, formula_version, computed_at
            ) VALUES (
                :cid, :as_of_date, :market_cap_cr, :pe_ratio, :pb_ratio,
                :roe_pct, :roce_pct, :debt_to_equity, :operating_margin_pct,
                :revenue_growth_yoy, :pat_growth_yoy, :version, :computed_at
            )
            ON CONFLICT (company_id, as_of_date) DO UPDATE SET
                market_cap_cr = EXCLUDED.market_cap_cr,
                pe_ratio = EXCLUDED.pe_ratio,
                pb_ratio = EXCLUDED.pb_ratio,
                roe_pct = EXCLUDED.roe_pct,
                roce_pct = EXCLUDED.roce_pct,
                debt_to_equity = EXCLUDED.debt_to_equity,
                operating_margin_pct = EXCLUDED.operating_margin_pct,
                revenue_growth_yoy = EXCLUDED.revenue_growth_yoy,
                pat_growth_yoy = EXCLUDED.pat_growth_yoy,
                formula_version = EXCLUDED.formula_version,
                computed_at = EXCLUDED.computed_at
        """),
        {
            "cid": company_id,
            "as_of_date": as_of_date,
            **ratios,
            "version": FUNDAMENTAL_FORMULA_VERSION,
            "computed_at": datetime.now(timezone.utc),
        },
    )
    return True