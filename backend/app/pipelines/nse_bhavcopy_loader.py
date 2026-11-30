import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from uuid import UUID

import polars as pl
from sqlalchemy import text
from sqlalchemy.orm import Session

VALID_EQUITY_SERIES = {"EQ", "BE", "BZ", "SM", "ST"}


@dataclass
class ValidationResult:
    valid_rows: list[dict[str, Any]]
    rejected_rows: list[dict[str, Any]]


def compute_sha256(file_path: Path) -> str:
    hasher = hashlib.sha256()
    with file_path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def parse_decimal(value: Any) -> Decimal | None:
    if value is None or str(value).strip() in {"", "-", "NA", "nan", "None"}:
        return None
    try:
        return Decimal(str(value).strip())
    except InvalidOperation:
        return None


def validate_bhavcopy_dataframe(
    df: pl.DataFrame, isin_to_company_id: dict[str, int]
) -> ValidationResult:
    valid_rows: list[dict[str, Any]] = []
    rejected_rows: list[dict[str, Any]] = []

    df = df.rename({col: col.strip().upper() for col in df.columns})

    for row in df.iter_rows(named=True):
        series = str(row.get("SCTYSRS", "")).strip().upper()
        if series not in VALID_EQUITY_SERIES:
            continue

        isin = str(row.get("ISIN", "")).strip().upper()
        company_id = isin_to_company_id.get(isin)
        if company_id is None:
            continue

        trade_date_raw = str(row.get("TRADDT", "")).strip()
        open_p = parse_decimal(row.get("OPNPRIC"))
        high_p = parse_decimal(row.get("HGHPRIC"))
        low_p = parse_decimal(row.get("LWPRIC"))
        close_p = parse_decimal(row.get("CLSPRIC"))
        prev_close = parse_decimal(row.get("PRVSCLSGPRIC"))
        turnover = parse_decimal(row.get("TTLTRFVAL"))

        try:
            volume = int(float(row.get("TTLTRADGVOL", 0)))
        except (TypeError, ValueError):
            volume = -1

        record_key = f"{isin}|{trade_date_raw}"

        if None in (open_p, high_p, low_p, close_p) or not trade_date_raw:
            rejected_rows.append({
                "record_identifier": record_key,
                "rule_violated": "MISSING_OHLC_OR_DATE",
                "severity": "ERROR",
                "details": {"isin": isin, "trade_date": trade_date_raw},
            })
            continue

        if open_p <= 0 or high_p <= 0 or low_p <= 0 or close_p <= 0 or volume < 0:
            rejected_rows.append({
                "record_identifier": record_key,
                "rule_violated": "NON_POSITIVE_PRICE_OR_VOLUME",
                "severity": "ERROR",
                "details": {"open": str(open_p), "close": str(close_p), "volume": volume},
            })
            continue

        if high_p < low_p or high_p < open_p or high_p < close_p or low_p > open_p or low_p > close_p:
            rejected_rows.append({
                "record_identifier": record_key,
                "rule_violated": "OHLC_RANGE_VIOLATION",
                "severity": "CRITICAL",
                "details": {
                    "open": str(open_p),
                    "high": str(high_p),
                    "low": str(low_p),
                    "close": str(close_p),
                },
            })
            continue

        turnover_lakhs = (turnover / Decimal("100000")) if turnover is not None else None

        valid_rows.append({
            "company_id": company_id,
            "trade_date": trade_date_raw,
            "open_price": open_p,
            "high_price": high_p,
            "low_price": low_p,
            "close_price": close_p,
            "prev_close": prev_close,
            "adj_open": open_p,
            "adj_high": high_p,
            "adj_low": low_p,
            "adj_close": close_p,
            "volume": volume,
            "turnover_lakhs": turnover_lakhs,
        })

    return ValidationResult(valid_rows=valid_rows, rejected_rows=rejected_rows)


def ingest_nse_bhavcopy(session: Session, csv_path: Path) -> UUID | None:
    if not csv_path.exists():
        raise FileNotFoundError(f"Bhavcopy file not found: {csv_path}")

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
            VALUES ('nse_eod_bhavcopy', 'NSE_UDIFF_ARCHIVE', :url, :checksum, 'STARTED')
            RETURNING run_id
        """),
        {"url": str(csv_path), "checksum": checksum},
    ).scalar_one()

    try:
        company_rows = session.execute(
            text("SELECT isin, company_id FROM core.companies WHERE is_active = TRUE")
        ).all()
        isin_map = {r.isin: r.company_id for r in company_rows}

        df = pl.read_csv(csv_path, infer_schema_length=0)
        validation = validate_bhavcopy_dataframe(df, isin_map)

        for row in validation.valid_rows:
            session.execute(
                text("""
                    INSERT INTO market.daily_ohlcv (
                        company_id, trade_date, open_price, high_price, low_price, close_price,
                        prev_close, adj_open, adj_high, adj_low, adj_close,
                        volume, turnover_lakhs, source_name, run_id
                    ) VALUES (
                        :company_id, :trade_date, :open_price, :high_price, :low_price, :close_price,
                        :prev_close, :adj_open, :adj_high, :adj_low, :adj_close,
                        :volume, :turnover_lakhs, 'NSE_BHAVCOPY', :run_id
                    )
                    ON CONFLICT (company_id, trade_date) DO UPDATE SET
                        open_price = EXCLUDED.open_price,
                        high_price = EXCLUDED.high_price,
                        low_price = EXCLUDED.low_price,
                        close_price = EXCLUDED.close_price,
                        prev_close = EXCLUDED.prev_close,
                        volume = EXCLUDED.volume,
                        turnover_lakhs = EXCLUDED.turnover_lakhs,
                        run_id = EXCLUDED.run_id,
                        updated_at = NOW()
                """),
                {**row, "run_id": run_id},
            )

        for err in validation.rejected_rows:
            session.execute(
                text("""
                    INSERT INTO governance.data_quality_logs (
                        run_id, table_name, record_identifier, rule_violated, severity, details
                    ) VALUES (
                        :run_id, 'market.daily_ohlcv', :record_identifier, :rule_violated, :severity, CAST(:details AS jsonb)
                    )
                """),
                {
                    "run_id": run_id,
                    "record_identifier": err["record_identifier"],
                    "rule_violated": err["rule_violated"],
                    "severity": err["severity"],
                    "details": json.dumps(err["details"]),
                },
            )

        total_processed = len(validation.valid_rows) + len(validation.rejected_rows)
        session.execute(
            text("""
                UPDATE governance.ingestion_runs
                SET status = 'SUCCESS',
                    records_processed = :processed,
                    records_inserted = :inserted,
                    records_rejected = :rejected,
                    completed_at = :completed_at
                WHERE run_id = :run_id
            """),
            {
                "processed": total_processed,
                "inserted": len(validation.valid_rows),
                "rejected": len(validation.rejected_rows),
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