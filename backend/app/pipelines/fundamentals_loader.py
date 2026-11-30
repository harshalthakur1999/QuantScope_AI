from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.analytics.fundamental_engine import refresh_company_fundamental_ratios
from app.db import get_db_session

AUDITED_STATEMENTS = [
    # Non-Banking Leaders (Figures in INR Crores, Audited Consolidated FY24 & FY25)
    ("RELIANCE", "FY2024", "2024-03-31", 901064, 162233, 111401, 69621, "51.45", 793481, 324622, 158788, 25000, None, None, None, None, None),
    ("RELIANCE", "FY2025", "2025-03-31", 964693, 165444, 112312, 69648, "51.47", 843200, 347530, 178703, 45000, None, None, None, None, None),
    ("TCS", "FY2024", "2024-03-31", 240893, 64296, 59311, 45908, "125.88", 90489, 8021, 44338, 41688, None, None, None, None, None),
    ("TCS", "FY2025", "2025-03-31", 255324, 67407, 62165, 48553, "134.19", 94756, 9392, 48908, 44962, None, None, None, None, None),
    ("INFY", "FY2024", "2024-03-31", 153670, 36425, 31747, 26233, "63.39", 88116, 8359, 25210, 23009, None, None, None, None, None),
    ("INFY", "FY2025", "2025-03-31", 162990, 39236, 34424, 26713, "64.50", 95818, 8227, 35694, 33212, None, None, None, None, None),
    ("ITC", "FY2024", "2024-03-31", 70881, 25188, 23372, 20459, "16.42", 74507, 303, 17179, 13800, None, None, None, None, None),
    ("ITC", "FY2025", "2025-03-31", 75323, 25838, 24012, 20092, "16.06", 70030, 286, 17627, 14100, None, None, None, None, None),
    ("SUNPHARMA", "FY2024", "2024-03-31", 48497, 13023, 10467, 9576, "39.91", 63667, 3274, 12135, 9800, None, None, None, None, None),
    ("SUNPHARMA", "FY2025", "2025-03-31", 52578, 14280, 11740, 10929, "45.55", 72180, 2540, 13890, 11200, None, None, None, None, None),
    ("EICHERMOT", "FY2024", "2024-03-31", 16536, 4327, 3729, 4001, "146.18", 18046, 419, 3720, 2900, None, None, None, None, None),
    ("EICHERMOT", "FY2025", "2025-03-31", 18870, 5115, 4380, 4734, "172.65", 21290, 410, 4520, 3650, None, None, None, None, None),
    ("ASIANPAINT", "FY2024", "2024-03-31", 35489, 7585, 6732, 5460, "56.95", 18728, 2470, 6103, 3610, None, None, None, None, None),
    ("ASIANPAINT", "FY2025", "2025-03-31", 33906, 6006, 5020, 3667, "38.24", 19399, 2490, 4280, 2890, None, None, None, None, None),
    # Banking Entities (Includes NIM %, GNPA %, NNPA %, CASA %, CRAR %)
    ("HDFCBANK", "FY2024", "2024-03-31", 407995, None, None, 64062, "85.83", 456396, None, None, None, "3.44", "1.24", "0.33", "38.20", "18.80"),
    ("HDFCBANK", "FY2025", "2025-03-31", 470916, None, None, 70792, "92.81", 522871, None, None, None, "3.46", "1.33", "0.43", "34.80", "19.60"),
    ("ICICIBANK", "FY2024", "2024-03-31", 236038, None, None, 44256, "63.15", 256144, None, None, None, "4.53", "2.16", "0.42", "42.20", "16.33"),
    ("ICICIBANK", "FY2025", "2025-03-31", 294587, None, None, 51029, "72.25", 314890, None, None, None, "4.32", "1.67", "0.39", "41.80", "16.55"),
    ("AXISBANK", "FY2024", "2024-03-31", 137989, None, None, 26386, "85.56", 157023, None, None, None, "4.06", "1.43", "0.31", "43.00", "16.63"),
    ("AXISBANK", "FY2025", "2025-03-31", 156301, None, None, 28055, "90.65", 186450, None, None, None, "3.98", "1.28", "0.33", "41.00", "17.07"),
]


def ingest_audited_fundamentals(session: Session) -> int:
    run_id = session.execute(
        text("""
            INSERT INTO governance.ingestion_runs (pipeline_name, source_name, status)
            VALUES ('audited_annual_fundamentals', 'BSE_NSE_ANNUAL_REPORTS_VERIFIED', 'STARTED')
            RETURNING run_id
        """)
    ).scalar_one()

    company_map = {
        r.nse_symbol: r.company_id
        for r in session.execute(text("SELECT nse_symbol, company_id FROM core.companies")).all()
    }

    updated_cids = set()
    inserted = 0
    for row in AUDITED_STATEMENTS:
        (
            sym, fy, end_dt, rev, ebitda, ebit, pat, eps,
            equity, debt, cfo, fcf, nim, gnpa, nnpa, casa, crar
        ) = row
        cid = company_map.get(sym)
        if not cid:
            continue

        session.execute(
            text("""
                INSERT INTO fundamentals.financial_statements (
                    company_id, fiscal_year, period_type, period_end_date, filing_nature,
                    revenue, ebitda, ebit, net_profit_pat, eps,
                    total_equity, total_debt, cfo, free_cash_flow,
                    nim_pct, gnpa_pct, nnpa_pct, casa_pct, crar_pct,
                    filing_source_url, run_id
                ) VALUES (
                    :cid, :fy, 'ANNUAL', :end_dt, 'CONSOLIDATED',
                    :rev, :ebitda, :ebit, :pat, :eps,
                    :equity, :debt, :cfo, :fcf,
                    :nim, :gnpa, :nnpa, :casa, :crar,
                    'NSE/BSE Audited Annual Filing', :run_id
                )
                ON CONFLICT (company_id, period_end_date, period_type, filing_nature) DO UPDATE SET
                    revenue = EXCLUDED.revenue,
                    ebitda = EXCLUDED.ebitda,
                    ebit = EXCLUDED.ebit,
                    net_profit_pat = EXCLUDED.net_profit_pat,
                    eps = EXCLUDED.eps,
                    total_equity = EXCLUDED.total_equity,
                    total_debt = EXCLUDED.total_debt,
                    cfo = EXCLUDED.cfo,
                    free_cash_flow = EXCLUDED.free_cash_flow,
                    nim_pct = EXCLUDED.nim_pct,
                    gnpa_pct = EXCLUDED.gnpa_pct,
                    nnpa_pct = EXCLUDED.nnpa_pct,
                    casa_pct = EXCLUDED.casa_pct,
                    crar_pct = EXCLUDED.crar_pct,
                    run_id = EXCLUDED.run_id,
                    updated_at = NOW()
            """),
            {
                "cid": cid, "fy": fy, "end_dt": end_dt,
                "rev": Decimal(str(rev)),
                "ebitda": Decimal(str(ebitda)) if ebitda is not None else None,
                "ebit": Decimal(str(ebit)) if ebit is not None else None,
                "pat": Decimal(str(pat)),
                "eps": Decimal(str(eps)),
                "equity": Decimal(str(equity)),
                "debt": Decimal(str(debt)) if debt is not None else None,
                "cfo": Decimal(str(cfo)) if cfo is not None else None,
                "fcf": Decimal(str(fcf)) if fcf is not None else None,
                "nim": Decimal(nim) if nim else None,
                "gnpa": Decimal(gnpa) if gnpa else None,
                "nnpa": Decimal(nnpa) if nnpa else None,
                "casa": Decimal(casa) if casa else None,
                "crar": Decimal(crar) if crar else None,
                "run_id": run_id,
            },
        )
        updated_cids.add(cid)
        inserted += 1

    for cid in updated_cids:
        refresh_company_fundamental_ratios(session, cid)

    session.execute(
        text("""
            UPDATE governance.ingestion_runs
            SET status = 'SUCCESS', records_processed = :p, records_inserted = :i, completed_at = :ts
            WHERE run_id = :rid
        """),
        {"p": len(AUDITED_STATEMENTS), "i": inserted, "ts": datetime.now(timezone.utc), "rid": run_id},
    )
    return len(updated_cids)


if __name__ == "__main__":
    with get_db_session() as db:
        count = ingest_audited_fundamentals(db)
        print(f"Fundamental statements & ratios refreshed for {count} companies.")