import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.analytics.fundamental_engine import refresh_company_fundamental_ratios

TAG_MAP = {
    "Symbol": "symbol",
    "ScripCode": "scrip_code",
    "DateOfEndOfReportingPeriod": "period_end_date",
    "NatureOfReportStandaloneConsolidated": "filing_nature",
    "RevenueFromOperations": "revenue",
    "ProfitBeforeExceptionalItemsAndTax": "ebit",
    "ProfitBeforeTax": "pbt",
    "ProfitLossForPeriod": "net_profit_pat",
    "BasicEarningsLossPerShareFromContinuingOperations": "eps",
    "EquityShareCapital": "share_capital",
    "OtherEquity": "other_equity",
    "LongTermBorrowings": "lt_debt",
    "ShortTermBorrowings": "st_debt",
    "BorrowingsNonCurrent": "lt_debt",
    "BorrowingsCurrent": "st_debt",
    "CashFlowsFromUsedInOperatingActivities": "cfo",
}


def _to_crores(raw_text: str, is_per_share: bool = False) -> Decimal | None:
    try:
        val = Decimal(raw_text.strip().replace(",", ""))
    except (InvalidOperation, AttributeError):
        return None
    if is_per_share:
        return round(val, 4)
    # Indian XBRL filings store monetary amounts in absolute Rupees; normalize >= 1 Cr to INR Crores
    if abs(val) >= Decimal("10000000"):
        return round(val / Decimal("10000000"), 4)
    return round(val, 4)


def parse_ind_as_xbrl_bytes(xml_bytes: bytes) -> dict:
    """Parses BSE/NSE Ind-AS XBRL XML into normalized financial statement metrics (INR Crores)."""
    root = ET.fromstring(xml_bytes)
    extracted: dict = {}

    for elem in root.iter():
        if elem.text is None or not elem.text.strip():
            continue
        local_tag = elem.tag.split("}")[-1]
        field = TAG_MAP.get(local_tag)
        if not field:
            continue

        txt = elem.text.strip()
        if field in ("symbol", "scrip_code", "period_end_date", "filing_nature"):
            extracted.setdefault(field, txt)
        elif field == "eps":
            val = _to_crores(txt, is_per_share=True)
            if val is not None:
                extracted.setdefault(field, val)
        else:
            val = _to_crores(txt, is_per_share=False)
            if val is not None:
                extracted.setdefault(field, val)

    share_cap = extracted.get("share_capital", Decimal("0"))
    other_eq = extracted.get("other_equity", Decimal("0"))
    total_equity = (share_cap + other_eq) if ("share_capital" in extracted or "other_equity" in extracted) else None

    lt_debt = extracted.get("lt_debt", Decimal("0"))
    st_debt = extracted.get("st_debt", Decimal("0"))
    total_debt = (lt_debt + st_debt) if ("lt_debt" in extracted or "st_debt" in extracted) else None

    nature_raw = str(extracted.get("filing_nature", "CONSOLIDATED")).upper()
    filing_nature = "STANDALONE" if "STANDALONE" in nature_raw else "CONSOLIDATED"

    return {
        "symbol": str(extracted.get("symbol", "")).strip().upper(),
        "period_end_date": extracted.get("period_end_date"),
        "filing_nature": filing_nature,
        "revenue": extracted.get("revenue"),
        "ebit": extracted.get("ebit") or extracted.get("pbt"),
        "net_profit_pat": extracted.get("net_profit_pat"),
        "eps": extracted.get("eps"),
        "total_equity": total_equity,
        "total_debt": total_debt,
        "cfo": extracted.get("cfo"),
    }


def ingest_xbrl_filing(session: Session, xml_bytes: bytes, source_filename: str = "xbrl_upload.xml") -> dict:
    parsed = parse_ind_as_xbrl_bytes(xml_bytes)
    sym = parsed["symbol"]
    end_dt = parsed["period_end_date"]
    if not sym or not end_dt:
        raise ValueError("XBRL file missing required <Symbol> or <DateOfEndOfReportingPeriod> tags.")

    company = session.execute(
        text("SELECT company_id, nse_symbol FROM core.companies WHERE nse_symbol = :sym"),
        {"sym": sym},
    ).first()
    if not company:
        raise ValueError(f"Symbol '{sym}' from XBRL is not registered in tracked universe.")

    run_id = session.execute(
        text("""
            INSERT INTO governance.ingestion_runs (pipeline_name, source_name, status)
            VALUES ('xbrl_xml_parser', :src, 'STARTED')
            RETURNING run_id
        """),
        {"src": source_filename},
    ).scalar_one()

    fy_year = f"FY{end_dt[:4]}"
    session.execute(
        text("""
            INSERT INTO fundamentals.financial_statements (
                company_id, fiscal_year, period_type, period_end_date, filing_nature,
                revenue, ebit, net_profit_pat, eps, total_equity, total_debt, cfo,
                filing_source_url, run_id
            ) VALUES (
                :cid, :fy, 'ANNUAL', :end_dt, :nature,
                :rev, :ebit, :pat, :eps, :eq, :debt, :cfo,
                :src, :rid
            )
            ON CONFLICT (company_id, period_end_date, period_type, filing_nature) DO UPDATE SET
                revenue = COALESCE(EXCLUDED.revenue, fundamentals.financial_statements.revenue),
                ebit = COALESCE(EXCLUDED.ebit, fundamentals.financial_statements.ebit),
                net_profit_pat = COALESCE(EXCLUDED.net_profit_pat, fundamentals.financial_statements.net_profit_pat),
                eps = COALESCE(EXCLUDED.eps, fundamentals.financial_statements.eps),
                total_equity = COALESCE(EXCLUDED.total_equity, fundamentals.financial_statements.total_equity),
                total_debt = COALESCE(EXCLUDED.total_debt, fundamentals.financial_statements.total_debt),
                cfo = COALESCE(EXCLUDED.cfo, fundamentals.financial_statements.cfo),
                run_id = EXCLUDED.run_id,
                updated_at = NOW()
        """),
        {
            "cid": company.company_id,
            "fy": fy_year,
            "end_dt": end_dt,
            "nature": parsed["filing_nature"],
            "rev": parsed["revenue"],
            "ebit": parsed["ebit"],
            "pat": parsed["net_profit_pat"],
            "eps": parsed["eps"],
            "eq": parsed["total_equity"],
            "debt": parsed["total_debt"],
            "cfo": parsed["cfo"],
            "src": f"XBRL:{source_filename}",
            "rid": run_id,
        },
    )

    refresh_company_fundamental_ratios(session, company.company_id)

    session.execute(
        text("""
            UPDATE governance.ingestion_runs
            SET status = 'SUCCESS', records_processed = 1, records_inserted = 1, completed_at = :ts
            WHERE run_id = :rid
        """),
        {"ts": datetime.now(timezone.utc), "rid": run_id},
    )

    return {"status": "INGESTED", "run_id": str(run_id), "parsed_summary": {k: str(v) for k, v in parsed.items()}}