import io
from datetime import datetime
import openpyxl
from openpyxl.styles import Font, PatternFill
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.ml.ml_backtest_engine import run_stock_ml_and_backtest
from app.rag.rag_engine import search_document_citations


def get_chart_and_peer_benchmarks(session: Session, symbol: str) -> dict:
    sym = symbol.strip().upper()
    comp = session.execute(
        text("SELECT company_id, nse_symbol, company_name, sector, is_banking_entity FROM core.companies WHERE nse_symbol = :sym"),
        {"sym": sym},
    ).first()
    if not comp:
        raise ValueError(f"Symbol '{sym}' not found.")

    # 1. Last 180 trading days OHLCV + Technicals for Interactive Charting
    series_rows = session.execute(
        text("""
            SELECT o.trade_date, o.open_price, o.high_price, o.low_price, o.adj_close, o.volume,
                   i.sma_20, i.sma_50, i.sma_200, i.rsi_14
            FROM market.daily_ohlcv o
            LEFT JOIN analytics.daily_indicators i
              ON o.company_id = i.company_id AND o.trade_date = i.trade_date
            WHERE o.company_id = :cid
            ORDER BY o.trade_date DESC
            LIMIT 180
        """),
        {"cid": comp.company_id},
    ).all()

    chart_series = [
        {
            "date": str(r.trade_date),
            "open": float(r.open_price),
            "high": float(r.high_price),
            "low": float(r.low_price),
            "close": float(r.adj_close),
            "volume": int(r.volume or 0),
            "sma_20": float(r.sma_20) if r.sma_20 is not None else None,
            "sma_50": float(r.sma_50) if r.sma_50 is not None else None,
            "sma_200": float(r.sma_200) if r.sma_200 is not None else None,
            "rsi_14": float(r.rsi_14) if r.rsi_14 is not None else None,
        }
        for r in reversed(series_rows)
    ]

    # 2. SQL Window Function Sector Peer Benchmarking
    peer_rows = session.execute(
        text("""
            WITH latest_f AS (
                SELECT DISTINCT ON (company_id)
                    company_id, roce_pct, roe_pct, pe_ratio, debt_to_equity,
                    operating_margin_pct, revenue_growth_yoy
                FROM analytics.fundamental_ratios
                ORDER BY company_id, as_of_date DESC
            ),
            sector_stats AS (
                SELECT
                    c.nse_symbol,
                    c.company_name,
                    c.sector,
                    f.roce_pct,
                    f.roe_pct,
                    f.pe_ratio,
                    f.debt_to_equity,
                    f.operating_margin_pct,
                    f.revenue_growth_yoy,
                    AVG(f.roe_pct) OVER (PARTITION BY c.sector) AS sector_avg_roe,
                    AVG(f.roce_pct) OVER (PARTITION BY c.sector) AS sector_avg_roce,
                    AVG(f.pe_ratio) OVER (PARTITION BY c.sector) AS sector_avg_pe,
                    AVG(f.operating_margin_pct) OVER (PARTITION BY c.sector) AS sector_avg_margin,
                    PERCENT_RANK() OVER (PARTITION BY c.sector ORDER BY f.roe_pct ASC NULLS FIRST) AS roe_pct_rank,
                    COUNT(*) OVER (PARTITION BY c.sector) AS sector_peer_count
                FROM core.companies c
                JOIN latest_f f ON c.company_id = f.company_id
                WHERE c.is_active = TRUE
            )
            SELECT * FROM sector_stats WHERE sector = :sec ORDER BY roe_pct DESC NULLS LAST
        """),
        {"sec": comp.sector},
    ).all()

    target_peer = next((p for p in peer_rows if p.nse_symbol == sym), None)
    def flt(v):
        return round(float(v), 2) if v is not None else None

    benchmark_summary = None
    if target_peer:
        benchmark_summary = {
            "sector": comp.sector,
            "peer_count": int(target_peer.sector_peer_count),
            "company_roe_pct": flt(target_peer.roe_pct),
            "sector_avg_roe_pct": flt(target_peer.sector_avg_roe),
            "roe_sector_percentile": round(float(target_peer.roe_pct_rank) * 100.0, 1),
            "company_roce_pct": flt(target_peer.roce_pct),
            "sector_avg_roce_pct": flt(target_peer.sector_avg_roce),
            "company_pe_ratio": flt(target_peer.pe_ratio),
            "sector_avg_pe_ratio": flt(target_peer.sector_avg_pe),
            "company_margin_pct": flt(target_peer.operating_margin_pct),
            "sector_avg_margin_pct": flt(target_peer.sector_avg_margin),
        }

    peers_table = [
        {
            "symbol": p.nse_symbol,
            "company_name": p.company_name,
            "roe_pct": flt(p.roe_pct),
            "roce_pct": flt(p.roce_pct),
            "pe_ratio": flt(p.pe_ratio),
            "debt_to_equity": flt(p.debt_to_equity),
            "margin_pct": flt(p.operating_margin_pct),
            "rev_growth_yoy": flt(p.revenue_growth_yoy),
        }
        for p in peer_rows
    ]

    return {
        "symbol": sym,
        "company_name": comp.company_name,
        "sector": comp.sector,
        "benchmark_summary": benchmark_summary,
        "sector_peers": peers_table,
        "chart_series": chart_series,
    }


def build_equity_research_excel(session: Session, symbol: str) -> bytes:
    """Generates a formatted multi-sheet Institutional Equity Research Workbook (.xlsx)."""
    sym = symbol.strip().upper()
    bench = get_chart_and_peer_benchmarks(session, sym)
    ml_res = run_stock_ml_and_backtest(session, sym)
    citations = search_document_citations(session, sym, "financial performance margin capital expenditure growth", top_k=5)

    wb = openpyxl.Workbook()
    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    header_font = Font(color="38BDF8", bold=True, size=11)
    title_font = Font(bold=True, size=13)

    # Sheet 1: Executive Summary & Sector Peer Benchmarking
    ws1 = wb.active
    ws1.title = "1_Peer_Benchmarking"
    ws1.append([f"QuantScope AI — Equity Research Pack: {bench['company_name']} ({sym})"])
    ws1["A1"].font = title_font
    ws1.append([f"Sector: {bench['sector']} | Generated: {datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')} | Research Only (Non-Advisory)"])
    ws1.append([])

    if bench["benchmark_summary"]:
        bs = bench["benchmark_summary"]
        ws1.append(["Metric", sym, f"{bench['sector']} Sector Avg", "Sector Percentile"])
        for cell in ws1[4]:
            cell.fill = header_fill
            cell.font = header_font
        ws1.append(["ROE (%)", bs["company_roe_pct"], bs["sector_avg_roe_pct"], f"{bs['roe_sector_percentile']}%"])
        ws1.append(["ROCE (%)", bs["company_roce_pct"], bs["sector_avg_roce_pct"], "-"])
        ws1.append(["P/E Ratio (x)", bs["company_pe_ratio"], bs["sector_avg_pe_ratio"], "-"])
        ws1.append(["Operating Margin / NIM (%)", bs["company_margin_pct"], bs["sector_avg_margin_pct"], "-"])
        ws1.append([])

    ws1.append(["Peer Symbol", "Company Name", "ROE (%)", "ROCE (%)", "P/E (x)", "Debt/Equity", "Margin (%)", "YoY Rev Growth (%)"])
    peer_hdr_row = ws1.max_row
    for cell in ws1[peer_hdr_row]:
        cell.fill = header_fill
        cell.font = header_font
    for p in bench["sector_peers"]:
        ws1.append([p["symbol"], p["company_name"], p["roe_pct"], p["roce_pct"], p["pe_ratio"], p["debt_to_equity"], p["margin_pct"], p["rev_growth_yoy"]])

    # Sheet 2: Historical Price & Technical Indicators
    ws2 = wb.create_sheet("2_Price_&_Technicals")
    ws2.append(["Date", "Open", "High", "Low", "Adj Close", "Volume", "SMA 20", "SMA 50", "SMA 200", "RSI 14"])
    for cell in ws2[1]:
        cell.fill = header_fill
        cell.font = header_font
    for row in bench["chart_series"]:
        ws2.append([row["date"], row["open"], row["high"], row["low"], row["close"], row["volume"], row["sma_20"], row["sma_50"], row["sma_200"], row["rsi_14"]])

    # Sheet 3: Walk-Forward ML & Backtest Audit
    ws3 = wb.create_sheet("3_ML_WalkForward_Audit")
    ws3.append(["Section", "Metric", "Value"])
    for cell in ws3[1]:
        cell.fill = header_fill
        cell.font = header_font
    for k, v in ml_res["latest_inference"].items():
        if not isinstance(v, dict):
            ws3.append(["Latest Inference", k, str(v)])
    for k, v in ml_res["out_of_sample_validation"].items():
        ws3.append(["Out-of-Sample Validation", k, str(v)])
    for k, v in ml_res["walk_forward_backtest"].items():
        ws3.append(["Walk-Forward Backtest (Net 0.15% Cost)", k, str(v)])

    # Sheet 4: Source-Cited Document Evidence
    ws4 = wb.create_sheet("4_RAG_Source_Citations")
    ws4.append(["Document Title", "Fiscal Year", "Page", "Section Heading", "Verified Excerpt"])
    for cell in ws4[1]:
        cell.fill = header_fill
        cell.font = header_font
    for c in citations:
        ws4.append([c["document_title"], c["fiscal_year"], c["page_number"], c["section_heading"], c["excerpt"]])

    for ws in [ws1, ws2, ws3, ws4]:
        for col in ws.columns:
            max_len = max((len(str(cell.value or "")) for cell in col), default=12)
            ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 55)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()