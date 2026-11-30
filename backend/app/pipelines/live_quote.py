import json
import urllib.request
from datetime import datetime, timedelta, timezone
from sqlalchemy import text
from sqlalchemy.orm import Session

IST = timezone(timedelta(hours=5, minutes=30))
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


def get_live_intraday_quote(session: Session, symbol: str) -> dict:
    sym = symbol.strip().upper()
    now_ist = datetime.now(IST)
    is_weekday = now_ist.weekday() < 5
    mins = now_ist.hour * 60 + now_ist.minute
    market_open = is_weekday and (555 <= mins <= 930)  # 09:15 to 15:30 IST
    market_state = "NSE LIVE (15s Auto-Poll)" if market_open else "NSE CLOSED (Latest Quote)"

    # Fallback baseline from PostgreSQL EOD warehouse
    row = session.execute(
        text("""
            SELECT o.adj_close, o.high_price, o.low_price, o.volume, o.trade_date
            FROM market.daily_ohlcv o
            JOIN core.companies c ON c.company_id = o.company_id
            WHERE c.nse_symbol = :sym
            ORDER BY o.trade_date DESC
            LIMIT 2
        """),
        {"sym": sym},
    ).all()

    db_price = float(row[0].adj_close) if row else 0.0
    db_prev = float(row[1].adj_close) if len(row) > 1 else db_price
    db_high = float(row[0].high_price) if row else db_price
    db_low = float(row[0].low_price) if row else db_price
    db_vol = int(row[0].volume or 0) if row else 0

    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}.NS?range=1d&interval=1m"
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))

        meta = payload["chart"]["result"][0]["meta"]
        live_p = float(meta.get("regularMarketPrice") or db_price)
        prev_c = float(meta.get("previousClose") or meta.get("chartPreviousClose") or db_prev)
        day_h = float(meta.get("regularMarketDayHigh") or max(live_p, db_high))
        day_l = float(meta.get("regularMarketDayLow") or min(live_p, db_low))
        vol = int(meta.get("regularMarketVolume") or db_vol)
        chg = round(live_p - prev_c, 2)
        chg_pct = round((chg / prev_c) * 100.0, 2) if prev_c else 0.0

        return {
            "symbol": sym,
            "market_state": market_state,
            "is_market_open": market_open,
            "live_price": round(live_p, 2),
            "previous_close": round(prev_c, 2),
            "change": chg,
            "change_pct": chg_pct,
            "day_high": round(day_h, 2),
            "day_low": round(day_l, 2),
            "volume": vol,
            "updated_ist": now_ist.strftime("%H:%M:%S IST"),
            "feed_source": "NSE_INTRADAY_POLL",
        }
    except Exception:
        chg = round(db_price - db_prev, 2)
        chg_pct = round((chg / db_prev) * 100.0, 2) if db_prev else 0.0
        return {
            "symbol": sym,
            "market_state": market_state,
            "is_market_open": market_open,
            "live_price": round(db_price, 2),
            "previous_close": round(db_prev, 2),
            "change": chg,
            "change_pct": chg_pct,
            "day_high": round(db_high, 2),
            "day_low": round(db_low, 2),
            "volume": db_vol,
            "updated_ist": now_ist.strftime("%H:%M:%S IST"),
            "feed_source": "POSTGRES_EOD_FALLBACK",
        }