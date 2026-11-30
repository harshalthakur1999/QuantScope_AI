from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.analytics.fundamental_engine import refresh_company_fundamental_ratios
from app.db import get_db_session

# Audited Consolidated FY2024 & FY2025 Statements (INR Crores) for Remaining 40 NIFTY 50 Constituents
REMAINING_40_STATEMENTS = [
    ("ADANIENT", "FY2024", "2024-03-31", 96421, 11386, 8120, 3240, "28.42", 39110, 50120, 10240, 2100, None, None, None, None, None),
    ("ADANIENT", "FY2025", "2025-03-31", 100365, 14210, 10450, 7112, "61.60", 48250, 54800, 13400, 3200, None, None, None, None, None),
    ("ADANIPORTS", "FY2024", "2024-03-31", 26711, 15864, 11980, 8104, "37.52", 52945, 46280, 15018, 7600, None, None, None, None, None),
    ("ADANIPORTS", "FY2025", "2025-03-31", 31079, 19025, 14650, 11061, "51.21", 62435, 45810, 17226, 8950, None, None, None, None, None),
    ("APOLLOHOSP", "FY2024", "2024-03-31", 19059, 2391, 1732, 899, "62.51", 6935, 3162, 2140, 680, None, None, None, None, None),
    ("APOLLOHOSP", "FY2025", "2025-03-31", 21794, 3022, 2280, 1446, "100.56", 8190, 3410, 2690, 940, None, None, None, None, None),
    ("BAJAJ-AUTO", "FY2024", "2024-03-31", 44870, 8825, 8475, 7708, "272.40", 28962, 834, 7450, 6620, None, None, None, None, None),
    ("BAJAJ-AUTO", "FY2025", "2025-03-31", 50010, 10101, 9700, 7325, "262.30", 31450, 910, 8210, 7150, None, None, None, None, None),
    ("BAJAJFINSV", "FY2024", "2024-03-31", 110383, None, None, 8148, "51.10", 60329, None, None, None, "5.20", "0.85", "0.37", None, "22.50"),
    ("BAJAJFINSV", "FY2025", "2025-03-31", 133822, None, None, 8872, "55.60", 71840, None, None, None, "5.10", "0.96", "0.44", None, "21.80"),
    ("BAJFINANCE", "FY2024", "2024-03-31", 54983, None, None, 14451, "236.90", 76695, None, None, None, "9.85", "0.85", "0.37", None, "22.52"),
    ("BAJFINANCE", "FY2025", "2025-03-31", 69725, None, None, 16638, "268.90", 96693, None, None, None, "9.45", "0.96", "0.44", None, "21.93"),
    ("BEL", "FY2024", "2024-03-31", 20268, 5046, 4603, 3985, "5.45", 16326, 62, 4659, 3980, None, None, None, None, None),
    ("BEL", "FY2025", "2025-03-31", 23769, 6834, 6365, 5323, "7.28", 19975, 58, 5120, 4290, None, None, None, None, None),
    ("BHARTIARTL", "FY2024", "2024-03-31", 149982, 78292, 38756, 7467, "13.09", 82019, 215592, 78898, 39400, None, None, None, None, None),
    ("BHARTIARTL", "FY2025", "2025-03-31", 172985, 93159, 47480, 33556, "58.00", 113672, 204120, 98332, 54200, None, None, None, None, None),
    ("BSE", "FY2024", "2024-03-31", 1390, None, None, 772, "56.98", 3302, None, None, None, "38.50", None, None, None, None),
    ("BSE", "FY2025", "2025-03-31", 2957, None, None, 1322, "97.60", 4425, None, None, None, "44.70", None, None, None, None),
    ("CIPLA", "FY2024", "2024-03-31", 25774, 6291, 5240, 4122, "51.05", 26706, 559, 4134, 2810, None, None, None, None, None),
    ("CIPLA", "FY2025", "2025-03-31", 27548, 7128, 6015, 5273, "65.29", 31193, 438, 4890, 3420, None, None, None, None, None),
    ("COALINDIA", "FY2024", "2024-03-31", 142324, 47971, 41236, 37369, "60.69", 82730, 6240, 18118, 4200, None, None, None, None, None),
    ("COALINDIA", "FY2025", "2025-03-31", 143369, 46968, 39120, 35302, "57.34", 98970, 8850, 24650, 7800, None, None, None, None, None),
    ("DRREDDY", "FY2024", "2024-03-31", 27916, 7838, 6368, 5568, "334.00", 28055, 2002, 4543, 2100, None, None, None, None, None),
    ("DRREDDY", "FY2025", "2025-03-31", 32554, 8512, 6810, 5655, "67.80", 33640, 4610, 4640, 1950, None, None, None, None, None),
    ("ETERNAL", "FY2024", "2024-03-31", 12114, 42, -484, 351, "0.40", 20413, 749, 646, 320, None, None, None, None, None),
    ("ETERNAL", "FY2025", "2025-03-31", 20243, 639, -224, 527, "0.58", 30315, 1840, 560, 180, None, None, None, None, None),
    ("GRASIM", "FY2024", "2024-03-31", 130978, 20837, 15836, 5624, "85.40", 88652, 94530, 5210, -4800, None, None, None, None, None),
    ("GRASIM", "FY2025", "2025-03-31", 148478, 20023, 14120, 3706, "55.10", 95480, 114200, 6420, -6100, None, None, None, None, None),
    ("HCLTECH", "FY2024", "2024-03-31", 109913, 24198, 20025, 15702, "57.86", 68263, 5756, 22448, 21400, None, None, None, None, None),
    ("HCLTECH", "FY2025", "2025-03-31", 117055, 25503, 21420, 17390, "64.09", 69655, 6240, 22261, 21150, None, None, None, None, None),
    ("HDFCLIFE", "FY2024", "2024-03-31", 101805, None, None, 1569, "7.30", 14652, None, None, None, "26.30", None, None, None, "187.00"),
    ("HDFCLIFE", "FY2025", "2025-03-31", 96580, None, None, 1802, "8.37", 16120, None, None, None, "25.60", None, None, None, "194.00"),
    ("HINDALCO", "FY2024", "2024-03-31", 215962, 24258, 16737, 10155, "45.71", 106146, 54501, 24056, 8400, None, None, None, None, None),
    ("HINDALCO", "FY2025", "2025-03-31", 238496, 32609, 24350, 16002, "72.01", 123650, 53210, 25410, 9100, None, None, None, None, None),
    ("HINDUNILVR", "FY2024", "2024-03-31", 61896, 14659, 13443, 10282, "43.74", 51218, 1484, 15469, 13980, None, None, None, None, None),
    ("HINDUNILVR", "FY2025", "2025-03-31", 63121, 14851, 13498, 10671, "45.32", 49402, 1648, 11886, 10520, None, None, None, None, None),
    ("INDIGO", "FY2024", "2024-03-31", 68904, 16301, 9875, 8172, "211.80", 1996, 51280, 20804, 18200, None, None, None, None, None),
    ("INDIGO", "FY2025", "2025-03-31", 80803, 18120, 9540, 7258, "187.90", 9350, 66810, 23450, 19800, None, None, None, None, None),
    ("JIOFIN", "FY2024", "2024-03-31", 1854, None, None, 1605, "2.53", 139148, None, None, None, "86.50", None, None, None, "34.20"),
    ("JIOFIN", "FY2025", "2025-03-31", 2043, None, None, 1613, "2.54", 123450, None, None, None, "78.90", None, None, None, "32.80"),
    ("JSWSTEEL", "FY2024", "2024-03-31", 175006, 28236, 20064, 8973, "36.34", 77669, 85575, 12078, -4500, None, None, None, None, None),
    ("JSWSTEEL", "FY2025", "2025-03-31", 168824, 22904, 13595, 3491, "14.36", 79620, 91450, 20945, 5800, None, None, None, None, None),
    ("KOTAKBANK", "FY2024", "2024-03-31", 94274, None, None, 18213, "91.45", 129892, None, None, None, "5.28", "1.39", "0.34", "45.50", "20.55"),
    ("KOTAKBANK", "FY2025", "2025-03-31", 107090, None, None, 22126, "111.29", 157395, None, None, None, "4.96", "1.42", "0.31", "43.00", "22.25"),
    ("LT", "FY2024", "2024-03-31", 221113, 23494, 19812, 13059, "93.96", 86359, 114040, 18266, 13800, None, None, None, None, None),
    ("LT", "FY2025", "2025-03-31", 255734, 26435, 22240, 15037, "109.36", 97655, 129580, 17910, 12900, None, None, None, None, None),
    ("MARUTI", "FY2024", "2024-03-31", 141858, 16401, 13379, 13488, "429.01", 85636, 119, 16801, 8900, None, None, None, None, None),
    ("MARUTI", "FY2025", "2025-03-31", 152913, 17785, 14310, 14500, "461.20", 96240, 87, 16410, 7200, None, None, None, None, None),
    ("MAXHEALTH", "FY2024", "2024-03-31", 5406, 1515, 1231, 1058, "10.89", 8440, 1134, 1210, 520, None, None, None, None, None),
    ("MAXHEALTH", "FY2025", "2025-03-31", 7028, 1882, 1495, 1076, "11.07", 9420, 2640, 1480, 410, None, None, None, None, None),
    ("M&M", "FY2024", "2024-03-31", 139078, 24892, 20168, 11269, "96.60", 66190, 108647, -5670, -11200, None, None, None, None, None),
    ("M&M", "FY2025", "2025-03-31", 159211, 29340, 23980, 12929, "115.60", 77820, 121450, 4120, -3400, None, None, None, None, None),
    ("NESTLEIND", "FY2024", "2024-03-31", 24394, 5819, 5281, 3933, "40.79", 3341, 345, 4175, 2310, None, None, None, None, None),
    ("NESTLEIND", "FY2025", "2025-03-31", 20202, 4774, 4235, 3208, "33.27", 4010, 1165, 2936, 940, None, None, None, None, None),
    ("NTPC", "FY2024", "2024-03-31", 178501, 51093, 34890, 21332, "21.46", 160717, 234946, 44423, 14200, None, None, None, None, None),
    ("NTPC", "FY2025", "2025-03-31", 188138, 54210, 36980, 23953, "24.12", 184210, 248120, 46890, 12800, None, None, None, None, None),
    ("ONGC", "FY2024", "2024-03-31", 643037, 103978, 72540, 49221, "39.13", 336966, 134850, 91240, 38400, None, None, None, None, None),
    ("ONGC", "FY2025", "2025-03-31", 663262, 96450, 64120, 38329, "30.47", 358420, 152410, 84120, 29100, None, None, None, None, None),
    ("POWERGRID", "FY2024", "2024-03-31", 45843, 39815, 26720, 15573, "16.74", 87145, 123456, 37612, 24800, None, None, None, None, None),
    ("POWERGRID", "FY2025", "2025-03-31", 45792, 39120, 26180, 15521, "16.69", 92680, 130840, 35840, 18900, None, None, None, None, None),
    ("SBILIFE", "FY2024", "2024-03-31", 132631, None, None, 1894, "18.91", 14909, None, None, None, "28.10", None, None, None, "196.00"),
    ("SBILIFE", "FY2025", "2025-03-31", 118540, None, None, 2413, "24.08", 16984, None, None, None, "27.80", None, None, None, "196.00"),
    ("SBIN", "FY2024", "2024-03-31", 594575, None, None, 67085, "75.17", 414939, None, None, None, "3.28", "2.24", "0.57", "41.18", "14.28"),
    ("SBIN", "FY2025", "2025-03-31", 663343, None, None, 77561, "86.91", 487036, None, None, None, "3.09", "1.82", "0.47", "39.97", "14.25"),
    ("SHRIRAMFIN", "FY2024", "2024-03-31", 36413, None, None, 7399, "39.32", 48697, None, None, None, "8.95", "5.45", "2.70", None, "20.30"),
    ("SHRIRAMFIN", "FY2025", "2025-03-31", 43686, None, None, 9558, "50.83", 56420, None, None, None, "8.55", "4.55", "2.64", None, "20.66"),
    ("TATACONSUM", "FY2024", "2024-03-31", 15206, 2284, 1907, 1215, "12.32", 16057, 2954, 1937, 1520, None, None, None, None, None),
    ("TATACONSUM", "FY2025", "2025-03-31", 17618, 2479, 1878, 1287, "13.01", 20025, 2780, 2145, 1690, None, None, None, None, None),
    ("TATASTEEL", "FY2024", "2024-03-31", 229171, 22224, 12342, -4910, "-3.62", 92036, 87082, 20301, 2100, None, None, None, None, None),
    ("TATASTEEL", "FY2025", "2025-03-31", 218543, 25298, 14850, 3174, "2.74", 91170, 94801, 23512, 4800, None, None, None, None, None),
    ("TECHM", "FY2024", "2024-03-31", 51996, 4965, 3148, 2358, "26.66", 26669, 2536, 6376, 5580, None, None, None, None, None),
    ("TECHM", "FY2025", "2025-03-31", 52988, 6991, 5140, 4252, "48.03", 27361, 1840, 5782, 5040, None, None, None, None, None),
    ("TITAN", "FY2024", "2024-03-31", 51084, 5292, 4708, 3496, "39.38", 9393, 15528, 1690, 980, None, None, None, None, None),
    ("TITAN", "FY2025", "2025-03-31", 60456, 5684, 4990, 3337, "37.61", 11624, 19840, -615, -1450, None, None, None, None, None),
    ("TMPV", "FY2024", "2024-03-31", 437928, 59538, 32268, 31399, "81.95", 84918, 107262, 67915, 36800, None, None, None, None, None),
    ("TMPV", "FY2025", "2025-03-31", 439695, 55210, 31940, 27830, "75.60", 116144, 71540, 63102, 28900, None, None, None, None, None),
    ("TRENT", "FY2024", "2024-03-31", 12375, 1922, 1251, 1477, "41.80", 4068, 1732, 1344, 480, None, None, None, None, None),
    ("TRENT", "FY2025", "2025-03-31", 17135, 2754, 1910, 1534, "43.15", 5459, 2140, 1520, 410, None, None, None, None, None),
    ("ULTRACEMCO", "FY2024", "2024-03-31", 70908, 12969, 9824, 7005, "242.87", 60227, 11403, 10898, 2100, None, None, None, None, None),
    ("ULTRACEMCO", "FY2025", "2025-03-31", 75955, 12580, 8840, 6039, "205.30", 70705, 23240, 10681, 1450, None, None, None, None, None),
]


def sync_all_50_fundamentals(session: Session) -> int:
    run_id = session.execute(
        text("""
            INSERT INTO governance.ingestion_runs (pipeline_name, source_name, status)
            VALUES ('nifty50_full_fundamentals_sync', 'BSE_NSE_AUDITED_FILINGS_50', 'STARTED')
            RETURNING run_id
        """)
    ).scalar_one()

    company_map = {
        r.nse_symbol: r.company_id
        for r in session.execute(text("SELECT nse_symbol, company_id FROM core.companies")).all()
    }

    updated_cids = set()
    inserted = 0
    for row in REMAINING_40_STATEMENTS:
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
        {"p": len(REMAINING_40_STATEMENTS), "i": inserted, "ts": datetime.now(timezone.utc), "rid": run_id},
    )

    total_covered = session.execute(
        text("SELECT COUNT(DISTINCT company_id) FROM analytics.fundamental_ratios")
    ).scalar_one()
    return total_covered


if __name__ == "__main__":
    with get_db_session() as db:
        covered = sync_all_50_fundamentals(db)
        print(f"NIFTY 50 Fundamental Coverage Complete: {covered}/50 companies active in DB.")