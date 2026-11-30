import json
import time
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.analytics.technical_engine import refresh_company_technical_indicators
from app.db import get_db_session
from app.pipelines.nse_bhavcopy_loader import ingest_nse_bhavcopy

BHAVCOPY_DIR = Path("E:/QuantScope_AI/data/raw/nse_bhavcopy")
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


def _fetch_recent_candles(symbol: str) -> list[dict]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}.NS?range=1mo&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=12) as resp:
        payload = json.loads(resp.read().decode("utf-8"))

    res = payload["chart"]["result"][0]
    timestamps = res.get("timestamp", [])
    quote = res["indicators"]["quote"][0]
    adj_list = res["indicators"].get("adjclose", [{}])[0].get("adjclose", [])

    out = []
    for idx, ts in enumerate(timestamps):
        o, h, l, c, v = (
            quote["open"][idx], quote["high"][idx], quote["low"][idx],
            quote["close"][idx], quote["volume"][idx],
        )
        adj_c = adj_list[idx] if idx < len(adj_list) and adj_list[idx] is not None else c
        if None in (o, h, l, c) or min(o, h, l, c) <= 0 or h < max(l, o, c):
            continue
        ratio = (adj_c / c) if c else 1.0
        out.append({
            "trade_date": datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d"),
            "open_price": round(Decimal(str(o)), 4),
            "high_price": round(Decimal(str(h)), 4),
            "low_price": round(Decimal(str(l)), 4),
            "close_price": round(Decimal(str(c)), 4),
            "adj_open": round(Decimal(str(o * ratio)), 4),
            "adj_high": round(Decimal(str(h * ratio)), 4),
            "adj_low": round(Decimal(str(l * ratio)), 4),
            "adj_close": round(Decimal(str(adj_c)), 4),
            "volume": int(v or 0),
        })
    return out


def run_daily_market_sync(session: Session) -> dict:
    run_id = session.execute(
        text("""
            INSERT INTO governance.ingestion_runs (pipeline_name, source_name, status)
            VALUES ('daily_eod_market_sync', 'NSE_BHAVCOPY_AND_EOD_FEED', 'STARTED')
            RETURNING run_id
        """)
    ).scalar_one()

    bhav_count = 0
    for csv_file in sorted(BHAVCOPY_DIR.glob("*.csv")):
        ingest_nse_bhavcopy(session, csv_file)
        bhav_count += 1

    companies = session.execute(
        text("SELECT company_id, nse_symbol FROM core.companies WHERE is_active = TRUE ORDER BY nse_symbol")
    ).all()

    new_rows = 0
    for comp in companies:
        try:
            candles = _fetch_recent_candles(comp.nse_symbol)
            for c in candles:
                res = session.execute(
                    text("""
                        INSERT INTO market.daily_ohlcv (
                            company_id, trade_date, open_price, high_price, low_price, close_price,
                            adj_open, adj_high, adj_low, adj_close, volume, source_name, run_id
                        ) VALUES (
                            :cid, :trade_date, :open_price, :high_price, :low_price, :close_price,
                            :adj_open, :adj_high, :adj_low, :adj_close, :volume,
                            'DAILY_EOD_SYNC', :rid
                        )
                        ON CONFLICT (company_id, trade_date) DO NOTHING
                    """),
                    {"cid": comp.company_id, **c, "rid": run_id},
                )
                new_rows += res.rowcount or 0
            refresh_company_technical_indicators(session, comp.company_id)
            time.sleep(0.1)
        except Exception:
            continue

    session.execute(
        text("""
            UPDATE governance.ingestion_runs
            SET status = 'SUCCESS', records_processed = :proc, records_inserted = :ins, completed_at = :ts
            WHERE run_id = :rid
        """),
        {"proc": len(companies), "ins": new_rows, "ts": datetime.now(timezone.utc), "rid": run_id},
    )

    return {
        "status": "SUCCESS",
        "run_id": str(run_id),
        "bhavcopy_files_processed": bhav_count,
        "companies_refreshed": len(companies),
        "new_eod_candles_inserted": new_rows,
    }


if __name__ == "__main__":
    with get_db_session() as db:
        print(run_daily_market_sync(db))