from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import polars as pl
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.pipelines.nse_bhavcopy_loader import compute_sha256

BANKING_KEYWORDS = ("FINANCIAL SERVICES", "BANK", "NBFC", "FINANCE")


def is_banking_sector(industry: str | None) -> bool:
    if not industry:
        return False
    upper_ind = industry.strip().upper()
    return any(keyword in upper_ind for keyword in BANKING_KEYWORDS)


def ingest_nifty50_master(session: Session, csv_path: Path) -> UUID | None:
    if not csv_path.exists():
        raise FileNotFoundError(f"NIFTY 50 constituent file not found: {csv_path}")

    checksum = compute_sha256(csv_path)
    existing = session.execute(
        text("""
            SELECT run_id FROM governance.ingestion_runs
            WHERE file_checksum = :checksum AND status = 'SUCCESS'
            LIMIT 1
        """),
        {"checksum": checksum},
    ).scalar_one_or_none()

    if existing is not None:
        return None

    run_id = session.execute(
        text("""
            INSERT INTO governance.ingestion_runs (pipeline_name, source_name, source_file_url, file_checksum, status)
            VALUES ('nifty50_master_seed', 'NSE_INDICES_OFFICIAL', :url, :checksum, 'STARTED')
            RETURNING run_id
        """),
        {"url": str(csv_path), "checksum": checksum},
    ).scalar_one()

    try:
        df = pl.read_csv(csv_path, infer_schema_length=0)
        df = df.rename({col: col.strip().upper() for col in df.columns})

        session.execute(text("UPDATE core.companies SET is_nifty50 = FALSE"))

        inserted = 0
        for row in df.iter_rows(named=True):
            isin = str(row.get("ISIN CODE", "")).strip().upper()
            symbol = str(row.get("SYMBOL", "")).strip().upper()
            name = str(row.get("COMPANY NAME", "")).strip()
            industry = str(row.get("INDUSTRY", "")).strip()

            if not isin or not symbol or not name:
                continue

            banking_flag = is_banking_sector(industry)

            session.execute(
                text("""
                    INSERT INTO core.companies (
                        isin, nse_symbol, company_name, sector, industry,
                        is_banking_entity, is_nifty50, is_nifty500, is_active
                    ) VALUES (
                        :isin, :symbol, :name, :sector, :industry,
                        :is_banking, TRUE, TRUE, TRUE
                    )
                    ON CONFLICT (isin) DO UPDATE SET
                        nse_symbol = EXCLUDED.nse_symbol,
                        company_name = EXCLUDED.company_name,
                        sector = EXCLUDED.sector,
                        industry = EXCLUDED.industry,
                        is_banking_entity = EXCLUDED.is_banking_entity,
                        is_nifty50 = TRUE,
                        is_nifty500 = TRUE,
                        is_active = TRUE,
                        updated_at = NOW()
                """),
                {
                    "isin": isin,
                    "symbol": symbol,
                    "name": name,
                    "sector": industry,
                    "industry": industry,
                    "is_banking": banking_flag,
                },
            )
            inserted += 1

        session.execute(
            text("""
                UPDATE governance.ingestion_runs
                SET status = 'SUCCESS',
                    records_processed = :processed,
                    records_inserted = :inserted,
                    completed_at = :completed_at
                WHERE run_id = :run_id
            """),
            {
                "processed": len(df),
                "inserted": inserted,
                "completed_at": datetime.now(timezone.utc),
                "run_id": run_id,
            },
        )
        return run_id

    except Exception as exc:
        session.execute(
            text("""
                UPDATE governance.ingestion_runs
                SET status = 'FAILED', error_summary = :err, completed_at = :completed_at
                WHERE run_id = :run_id
            """),
            {"err": str(exc), "completed_at": datetime.now(timezone.utc), "run_id": run_id},
        )
        raise