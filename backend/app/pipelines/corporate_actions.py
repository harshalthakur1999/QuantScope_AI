from decimal import Decimal
from sqlalchemy import text
from sqlalchemy.orm import Session


def compute_adjustment_factor(
    action_type: str, ratio_numerator: Decimal, ratio_denominator: Decimal
) -> Decimal:
    if ratio_numerator <= 0 or ratio_denominator <= 0:
        raise ValueError("Corporate action ratios must be strictly positive.")

    if action_type == "SPLIT":
        return (ratio_denominator / ratio_numerator).quantize(Decimal("0.00000001"))
    if action_type == "BONUS":
        total_new_shares = ratio_numerator + ratio_denominator
        return (ratio_denominator / total_new_shares).quantize(Decimal("0.00000001"))

    raise ValueError(f"Unsupported automated price adjustment type: {action_type}")


def recalculate_adjusted_prices(session: Session, company_id: int) -> int:
    actions = session.execute(
        text("""
            SELECT ex_date, adjustment_factor
            FROM core.corporate_actions
            WHERE company_id = :cid AND action_type IN ('SPLIT', 'BONUS')
            ORDER BY ex_date ASC
        """),
        {"cid": company_id},
    ).all()

    session.execute(
        text("""
            UPDATE market.daily_ohlcv
            SET adj_open = open_price,
                adj_high = high_price,
                adj_low = low_price,
                adj_close = close_price
            WHERE company_id = :cid
        """),
        {"cid": company_id},
    )

    updated_rows = 0
    for action in actions:
        res = session.execute(
            text("""
                UPDATE market.daily_ohlcv
                SET adj_open = ROUND(adj_open * :factor, 4),
                    adj_high = ROUND(adj_high * :factor, 4),
                    adj_low = ROUND(adj_low * :factor, 4),
                    adj_close = ROUND(adj_close * :factor, 4),
                    updated_at = NOW()
                WHERE company_id = :cid AND trade_date < :ex_date
            """),
            {
                "factor": action.adjustment_factor,
                "cid": company_id,
                "ex_date": action.ex_date,
            },
        )
        updated_rows += res.rowcount

    return updated_rows