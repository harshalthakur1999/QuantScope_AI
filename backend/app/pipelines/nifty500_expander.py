import csv
import io
import time
import urllib.request
from datetime import datetime, timezone
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.analytics.technical_engine import refresh_company_technical_indicators
from app.pipelines.daily_scheduler import _fetch_recent_candles

NSE_NIFTY500_URL = "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv"

CURATED_EXTENDED_UNIVERSE = [
    ("ABB", "ABB India Ltd.", "Capital Goods", "INE117A01022"),
    ("ADANIGREEN", "Adani Green Energy Ltd.", "Power", "INE364U01010"),
    ("ADANIPOWER", "Adani Power Ltd.", "Power", "INE814H01011"),
    ("AMBUJACEM", "Ambuja Cements Ltd.", "Construction Materials", "INE079A01024"),
    ("AUROPHARMA", "Aurobindo Pharma Ltd.", "Healthcare", "INE406A01037"),
    ("BANKBARODA", "Bank of Baroda", "Financial Services", "INE028A01039"),
    ("BERGEPAINT", "Berger Paints India Ltd.", "Consumer Durables", "INE463A01038"),
    ("BHEL", "Bharat Heavy Electricals Ltd.", "Capital Goods", "INE257A01026"),
    ("BOSCHLTD", "Bosch Ltd.", "Automobile and Auto Components", "INE323A01026"),
    ("BRITANNIA", "Britannia Industries Ltd.", "Fast Moving Consumer Goods", "INE216A01030"),
    ("CANBK", "Canara Bank", "Financial Services", "INE476A01022"),
    ("CHOLAFIN", "Cholamandalam Investment and Finance Co. Ltd.", "Financial Services", "INE121A01024"),
    ("COLPAL", "Colgate-Palmolive (India) Ltd.", "Fast Moving Consumer Goods", "INE259A01022"),
    ("CUMMINSIND", "Cummins India Ltd.", "Capital Goods", "INE298A01020"),
    ("DABUR", "Dabur India Ltd.", "Fast Moving Consumer Goods", "INE016A01026"),
    ("DIVISLAB", "Divi's Laboratories Ltd.", "Healthcare", "INE361B01024"),
    ("DLF", "DLF Ltd.", "Realty", "INE271C01023"),
    ("DMART", "Avenue Supermarts Ltd.", "Consumer Services", "INE192R01011"),
    ("GAIL", "GAIL (India) Ltd.", "Oil Gas & Consumable Fuels", "INE129A01019"),
    ("GODREJCP", "Godrej Consumer Products Ltd.", "Fast Moving Consumer Goods", "INE102D01028"),
    ("HAL", "Hindustan Aeronautics Ltd.", "Capital Goods", "INE066F01020"),
    ("HAVELLS", "Havells India Ltd.", "Consumer Durables", "INE176B01034"),
    ("ICICIGI", "ICICI Lombard General Insurance Co. Ltd.", "Financial Services", "INE765G01017"),
    ("ICICIPRULI", "ICICI Prudential Life Insurance Co. Ltd.", "Financial Services", "INE726G01019"),
    ("INDHOTEL", "The Indian Hotels Co. Ltd.", "Consumer Services", "INE053A01029"),
    ("IOC", "Indian Oil Corporation Ltd.", "Oil Gas & Consumable Fuels", "INE242A01010"),
    ("IRCTC", "Indian Railway Catering And Tourism Corp. Ltd.", "Consumer Services", "INE335Y01020"),
    ("JINDALSTEL", "Jindal Steel & Power Ltd.", "Metals & Mining", "INE749A01030"),
    ("LICI", "Life Insurance Corporation of India", "Financial Services", "INE0J1Y01017"),
    ("LTIM", "LTIMindtree Ltd.", "Information Technology", "INE214T01019"),
    ("LUPIN", "Lupin Ltd.", "Healthcare", "INE326A01037"),
    ("MARICO", "Marico Ltd.", "Fast Moving Consumer Goods", "INE196A01026"),
    ("MOTHERSON", "Samvardhana Motherson International Ltd.", "Automobile and Auto Components", "INE775A01035"),
    ("MUTHOOTFIN", "Muthoot Finance Ltd.", "Financial Services", "INE414G01012"),
    ("NAUKRI", "Info Edge (India) Ltd.", "Consumer Services", "INE663F01024"),
    ("NHPC", "NHPC Ltd.", "Power", "INE848E01016"),
    ("NMDC", "NMDC Ltd.", "Metals & Mining", "INE584A01023"),
    ("OFSS", "Oracle Financial Services Software Ltd.", "Information Technology", "INE881D01027"),
    ("PAGEIND", "Page Industries Ltd.", "Textiles", "INE761H01022"),
    ("PERSISTENT", "Persistent Systems Ltd.", "Information Technology", "INE262H01021"),
    ("PETRONET", "Petronet LNG Ltd.", "Oil Gas & Consumable Fuels", "INE347G01014"),
    ("PFC", "Power Finance Corporation Ltd.", "Financial Services", "INE134E01011"),
    ("PIDILITIND", "Pidilite Industries Ltd.", "Chemicals", "INE318A01026"),
    ("PNB", "Punjab National Bank", "Financial Services", "INE160A01022"),
    ("POLYCAB", "Polycab India Ltd.", "Capital Goods", "INE455K01017"),
    ("RECLTD", "REC Ltd.", "Financial Services", "INE020B01018"),
    ("SBICARD", "SBI Cards and Payment Services Ltd.", "Financial Services", "INE018E01016"),
    ("SHREECEM", "Shree Cement Ltd.", "Construction Materials", "INE070A01015"),
    ("SIEMENS", "Siemens Ltd.", "Capital Goods", "INE003A01024"),
    ("SRF", "SRF Ltd.", "Chemicals", "INE647A01010"),
    ("TATAPOWER", "Tata Power Co. Ltd.", "Power", "INE245A01021"),
    ("TORNTPHARM", "Torrent Pharmaceuticals Ltd.", "Healthcare", "INE685A01028"),
    ("TVSMOTOR", "TVS Motor Company Ltd.", "Automobile and Auto Components", "INE494B01023"),
    ("UNIONBANK", "Union Bank of India", "Financial Services", "INE692A01016"),
    ("VBL", "Varun Beverages Ltd.", "Fast Moving Consumer Goods", "INE200M01039"),
    ("VEDL", "Vedanta Ltd.", "Metals & Mining", "INE205A01025"),
    ("VOLTAS", "Voltas Ltd.", "Consumer Durables", "INE226A01021"),
    ("ZYDUSLIFE", "Zydus Lifesciences Ltd.", "Healthcare", "INE010B01027"),
]


def _fetch_nifty500_rows() -> list[tuple[str, str, str, str]]:
    try:
        req = urllib.request.Request(
            NSE_NIFTY500_URL,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Accept": "text/csv"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw_csv = resp.read().decode("utf-8", errors="ignore")
        reader = csv.DictReader(io.StringIO(raw_csv))
        rows = []
        for r in reader:
            sym = (r.get("Symbol") or "").strip().upper()
            name = (r.get("Company Name") or "").strip()
            sec = (r.get("Industry") or "Diversified").strip()
            isin = (r.get("ISIN Code") or "").strip().upper()
            if sym and name and isin.startswith("INE"):
                rows.append((sym, name, sec, isin))
        if len(rows) >= 100:
            return rows
    except Exception:
        pass
    return CURATED_EXTENDED_UNIVERSE


def expand_to_nifty500(session: Session, sync_new_prices_limit: int = 12) -> dict:
    run_id = session.execute(
        text("""
            INSERT INTO governance.ingestion_runs (pipeline_name, source_name, status)
            VALUES ('nifty500_universe_expansion', 'NSE_NIFTY500_MASTER', 'STARTED')
            RETURNING run_id
        """)
    ).scalar_one()

    candidates = _fetch_nifty500_rows()
    added_symbols = []
    for sym, name, sector, isin in candidates:
        is_bank = "bank" in name.lower() or "financial" in sector.lower()
        res = session.execute(
            text("""
                INSERT INTO core.companies (isin, nse_symbol, company_name, sector, is_banking_entity, is_active)
                VALUES (:isin, :sym, :name, :sec, :bank, TRUE)
                ON CONFLICT (nse_symbol) DO NOTHING
            """),
            {"isin": isin, "sym": sym, "name": name, "sec": sector, "bank": is_bank},
        )
        if res.rowcount and res.rowcount > 0:
            added_symbols.append(sym)

    synced_prices = 0
    for sym in added_symbols[:sync_new_prices_limit]:
        cid = session.execute(
            text("SELECT company_id FROM core.companies WHERE nse_symbol = :sym"), {"sym": sym}
        ).scalar_one_or_none()
        if not cid:
            continue
        try:
            candles = _fetch_recent_candles(sym)
            for c in candles:
                session.execute(
                    text("""
                        INSERT INTO market.daily_ohlcv (
                            company_id, trade_date, open_price, high_price, low_price, close_price,
                            adj_open, adj_high, adj_low, adj_close, volume, source_name, run_id
                        ) VALUES (
                            :cid, :trade_date, :open_price, :high_price, :low_price, :close_price,
                            :adj_open, :adj_high, :adj_low, :adj_close, :volume,
                            'NIFTY500_EOD_SYNC', :rid
                        )
                        ON CONFLICT (company_id, trade_date) DO NOTHING
                    """),
                    {"cid": cid, **c, "rid": run_id},
                )
            refresh_company_technical_indicators(session, cid)
            synced_prices += 1
            time.sleep(0.1)
        except Exception:
            continue

    total_active = session.execute(
        text("SELECT COUNT(*) FROM core.companies WHERE is_active = TRUE")
    ).scalar_one()

    session.execute(
        text("""
            UPDATE governance.ingestion_runs
            SET status = 'SUCCESS', records_processed = :proc, records_inserted = :ins, completed_at = :ts
            WHERE run_id = :rid
        """),
        {"proc": len(candidates), "ins": len(added_symbols), "ts": datetime.now(timezone.utc), "rid": run_id},
    )

    return {
        "status": "EXPANDED",
        "newly_added_companies": len(added_symbols),
        "new_stocks_eod_synced": synced_prices,
        "total_active_universe": int(total_active),
    }