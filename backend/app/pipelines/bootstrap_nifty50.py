import http.cookiejar
import json
import time
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from sqlalchemy import text

from app.analytics.technical_engine import refresh_company_technical_indicators
from app.db import get_db_session
from app.pipelines.nifty50_master_loader import ingest_nifty50_master
from app.pipelines.nse_bhavcopy_loader import ingest_nse_bhavcopy

RAW_DIR = Path("E:/QuantScope_AI/data/raw")
BHAVCOPY_DIR = RAW_DIR / "nse_bhavcopy"
NIFTY50_CSV = RAW_DIR / "ind_nifty50list.csv"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,text/csv,*/*;q=0.8",
}


def download_official_nifty50_csv(dest: Path) -> bool:
    """Attempts to download official NIFTY 50 constituent CSV from NSE Archives."""
    try:
        cj = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
        opener.addheaders = list(HEADERS.items())
        opener.open("https://www.nseindia.com", timeout=10).read()
        resp = opener.open(
            "https://nsearchives.nseindia.com/content/indices/ind_nifty50list.csv",
            timeout=15,
        )
        raw_bytes = resp.read()
        if b"ISIN Code" in raw_bytes and b"Symbol" in raw_bytes:
            dest.write_bytes(raw_bytes)
            return True
    except Exception as exc:
        print(f"[INFO] Direct NSE archive download skipped ({exc}). Checking local file...")
    return dest.exists()


def fetch_prototype_eod_for_symbol(symbol: str) -> list[dict]:
    """Fetches 1Y daily EOD candles from public Yahoo Finance chart API for prototype analytics."""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}.NS?range=1y&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": HEADERS["User-Agent"]})
    with urllib.request.urlopen(req, timeout=15) as resp:
        payload = json.loads(resp.read().decode("utf-8"))

    result = payload["chart"]["result"][0]
    timestamps = result.get("timestamp", [])
    quote = result["indicators"]["quote"][0]
    adj_list = result["indicators"].get("adjclose", [{}])[0].get("adjclose", [])

    candles = []
    for idx, ts in enumerate(timestamps):
        o = quote["open"][idx]
        h = quote["high"][idx]
        l = quote["low"][idx]
        c = quote["close"][idx]
        v = quote["volume"][idx]
        adj_c = adj_list[idx] if idx < len(adj_list) and adj_list[idx] is not None else c

        if None in (o, h, l, c) or o <= 0 or h <= 0 or l <= 0 or c <= 0:
            continue
        if h < l or h < o or h < c:
            continue

        ratio = (adj_c / c) if c else 1.0
        trade_dt = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
        candles.append({
            "trade_date": trade_dt,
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
    return candles


def main():
    print("=== QuantScope AI: Phase 1 & 2 Data Bootstrap ===")
    if not download_official_nifty50_csv(NIFTY50_CSV):
        raise RuntimeError(
            f"Please place official ind_nifty50list.csv in {NIFTY50_CSV} and re-run."
        )

    with get_db_session() as session:
        run_id = ingest_nifty50_master(session, NIFTY50_CSV)
        print(f"[1/4] NIFTY 50 Master Synced (run_id={run_id})")

        # Ingest any official NSE UDiFF Bhavcopy CSVs placed in data/raw/nse_bhavcopy
        bhav_files = sorted(BHAVCOPY_DIR.glob("*.csv"))
        for csv_file in bhav_files:
            b_run = ingest_nse_bhavcopy(session, csv_file)
            print(f"[2/4] Ingested Bhavcopy {csv_file.name} (run_id={b_run})")

        companies = session.execute(
            text("SELECT company_id, nse_symbol FROM core.companies WHERE is_nifty50 = TRUE ORDER BY nse_symbol")
        ).all()
        print(f"[2/4] Active NIFTY 50 Companies in DB: {len(companies)}")

        # Load 1Y EOD candles for companies without price history yet
        eod_run_id = session.execute(
            text("""
                INSERT INTO governance.ingestion_runs (pipeline_name, source_name, status)
                VALUES ('nifty50_prototype_eod_sync', 'YAHOO_FINANCE_EOD_PROTOTYPE', 'STARTED')
                RETURNING run_id
            """)
        ).scalar_one()

        total_inserted = 0
        for comp in companies:
            existing_cnt = session.execute(
                text("SELECT COUNT(*) FROM market.daily_ohlcv WHERE company_id = :cid"),
                {"cid": comp.company_id},
            ).scalar_one()

            if existing_cnt >= 200:
                continue

            try:
                candles = fetch_prototype_eod_for_symbol(comp.nse_symbol)
                for c in candles:
                    session.execute(
                        text("""
                            INSERT INTO market.daily_ohlcv (
                                company_id, trade_date, open_price, high_price, low_price, close_price,
                                adj_open, adj_high, adj_low, adj_close, volume, source_name, run_id
                            ) VALUES (
                                :cid, :trade_date, :open_price, :high_price, :low_price, :close_price,
                                :adj_open, :adj_high, :adj_low, :adj_close, :volume,
                                'YAHOO_FINANCE_EOD_PROTOTYPE', :run_id
                            )
                            ON CONFLICT (company_id, trade_date) DO NOTHING
                        """),
                        {"cid": comp.company_id, **c, "run_id": eod_run_id},
                    )
                total_inserted += len(candles)
                print(f"  -> {comp.nse_symbol}: {len(candles)} EOD rows synced")
                time.sleep(0.25)
            except Exception as sym_err:
                print(f"  [WARN] {comp.nse_symbol} skipped: {sym_err}")

        session.execute(
            text("""
                UPDATE governance.ingestion_runs
                SET status = 'SUCCESS', records_inserted = :ins, completed_at = :ts
                WHERE run_id = :rid
            """),
            {"ins": total_inserted, "ts": datetime.now(timezone.utc), "rid": eod_run_id},
        )

        # Compute Technical Indicators for all NIFTY 50 companies
        print("[3/4] Computing Technical Indicators (SMA, EMA, RSI-14, MACD, ATR, BB, ADX, OBV)...")
        ind_total = 0
        for comp in companies:
            ind_total += refresh_company_technical_indicators(session, comp.company_id)
        print(f"[4/4] Complete! Total indicator rows updated: {ind_total}")


if __name__ == "__main__":
    main()