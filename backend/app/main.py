from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.analytics.portfolio_engine import analyze_portfolio_csv
from app.db import SessionLocal
from app.ml.ml_backtest_engine import run_stock_ml_and_backtest
from app.rag.rag_engine import (
    ingest_structured_document,
    seed_verified_annual_report_excerpts,
    synthesize_grounded_research_brief,
)

app = FastAPI(
    title="QuantScope AI — Financial Research & Intelligence API",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_db():
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


class ScreenerRequest(BaseModel):
    min_roce_pct: float | None = None
    min_roe_pct: float | None = None
    max_debt_to_equity: float | None = None
    min_revenue_growth_yoy: float | None = None
    min_rsi_14: float | None = Field(default=None, ge=0, le=100)
    max_rsi_14: float | None = Field(default=None, ge=0, le=100)
    above_sma_200: bool = False
    sector: str | None = None
    limit: int = Field(default=50, ge=1, le=200)


class DocumentSectionInput(BaseModel):
    page_number: int = Field(ge=1)
    section_heading: str
    text: str


class DocumentIngestRequest(BaseModel):
    symbol: str
    doc_type: str = "ANNUAL_REPORT"
    fiscal_year: str
    quarter: str | None = None
    title: str
    source_url: str | None = None
    sections: list[DocumentSectionInput]


class ResearchQueryRequest(BaseModel):
    symbol: str
    question: str = Field(min_length=3)


@app.get("/health")
def health_check(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    return {"status": "healthy", "service": "quantscope-ai-core"}
@app.get("/api/v1/stocks/{symbol}")
def get_stock_intelligence(symbol: str, db: Session = Depends(get_db)):
    sym = symbol.strip().upper()
    sql = text("""
        SELECT
            c.isin, c.nse_symbol, c.company_name, c.sector, c.is_banking_entity,
            o.trade_date, o.close_price AS raw_close, o.adj_close,
            o.volume, o.delivery_pct, o.source_name,
            i.sma_20, i.sma_50, i.sma_200, i.rsi_14,
            i.macd_line, i.macd_signal, i.atr_14, i.adx_14,
            i.formula_version AS ta_ver,
            f.market_cap_cr, f.pe_ratio, f.pb_ratio, f.roe_pct, f.roce_pct,
            f.debt_to_equity, f.operating_margin_pct,
            f.revenue_growth_yoy, f.pat_growth_yoy,
            f.formula_version AS fa_ver
        FROM core.companies c
        LEFT JOIN LATERAL (
            SELECT * FROM market.daily_ohlcv
            WHERE company_id = c.company_id ORDER BY trade_date DESC LIMIT 1
        ) o ON TRUE
        LEFT JOIN LATERAL (
            SELECT * FROM analytics.daily_indicators
            WHERE company_id = c.company_id ORDER BY trade_date DESC LIMIT 1
        ) i ON TRUE
        LEFT JOIN LATERAL (
            SELECT * FROM analytics.fundamental_ratios
            WHERE company_id = c.company_id ORDER BY as_of_date DESC LIMIT 1
        ) f ON TRUE
        WHERE c.nse_symbol = :sym
    """)
    row = db.execute(sql, {"sym": sym}).first()
    if not row:
        raise HTTPException(status_code=404, detail=f"Symbol '{sym}' not found.")

    def flt(v):
        return float(v) if v is not None else None

    return {
        "profile": {
            "isin": row.isin,
            "symbol": row.nse_symbol,
            "company_name": row.company_name,
            "sector": row.sector,
            "is_banking_entity": row.is_banking_entity,
        },
        "market_snapshot": {
            "as_of_date": str(row.trade_date) if row.trade_date else None,
            "raw_close": flt(row.raw_close),
            "adjusted_close": flt(row.adj_close),
            "volume": row.volume,
            "delivery_pct": flt(row.delivery_pct),
            "data_source": row.source_name,
        },
        "fundamentals": {
            "market_cap_cr": flt(row.market_cap_cr),
            "pe_ratio": flt(row.pe_ratio),
            "pb_ratio": flt(row.pb_ratio),
            "roe_pct": flt(row.roe_pct),
            "roce_pct": flt(row.roce_pct),
            "debt_to_equity": flt(row.debt_to_equity),
            "operating_margin_pct": flt(row.operating_margin_pct),
            "revenue_growth_yoy": flt(row.revenue_growth_yoy),
            "pat_growth_yoy": flt(row.pat_growth_yoy),
            "formula_version": row.fa_ver,
        },
        "technicals": {
            "sma_20": flt(row.sma_20),
            "sma_50": flt(row.sma_50),
            "sma_200": flt(row.sma_200),
            "rsi_14": flt(row.rsi_14),
            "macd_line": flt(row.macd_line),
            "macd_signal": flt(row.macd_signal),
            "atr_14": flt(row.atr_14),
            "adx_14": flt(row.adx_14),
            "formula_version": row.ta_ver,
        },
    }


@app.post("/api/v1/screener")
def run_unified_screener(criteria: ScreenerRequest, db: Session = Depends(get_db)):
    clauses = ["c.is_active = TRUE"]
    params: dict = {"limit": criteria.limit}
    if criteria.sector:
        clauses.append("LOWER(c.sector) = LOWER(:sector)")
        params["sector"] = criteria.sector.strip()
    if criteria.min_roce_pct is not None:
        clauses.append("f.roce_pct >= :min_roce")
        params["min_roce"] = criteria.min_roce_pct
    if criteria.min_roe_pct is not None:
        clauses.append("f.roe_pct >= :min_roe")
        params["min_roe"] = criteria.min_roe_pct
    if criteria.max_debt_to_equity is not None:
        clauses.append("f.debt_to_equity <= :max_de")
        params["max_de"] = criteria.max_debt_to_equity
    if criteria.min_revenue_growth_yoy is not None:
        clauses.append("f.revenue_growth_yoy >= :min_rev_g")
        params["min_rev_g"] = criteria.min_revenue_growth_yoy
    if criteria.min_rsi_14 is not None:
        clauses.append("i.rsi_14 >= :min_rsi")
        params["min_rsi"] = criteria.min_rsi_14
    if criteria.max_rsi_14 is not None:
        clauses.append("i.rsi_14 <= :max_rsi")
        params["max_rsi"] = criteria.max_rsi_14
    if criteria.above_sma_200:
        clauses.append("o.adj_close > i.sma_200")

    where_sql = " AND ".join(clauses)
    query = text(f"""
        SELECT
            c.nse_symbol, c.company_name, c.sector,
            o.trade_date, o.adj_close,
            f.roce_pct, f.roe_pct, f.debt_to_equity,
            f.pe_ratio, f.revenue_growth_yoy,
            i.rsi_14, i.sma_200
        FROM core.companies c
        JOIN LATERAL (
            SELECT trade_date, adj_close FROM market.daily_ohlcv
            WHERE company_id = c.company_id ORDER BY trade_date DESC LIMIT 1
        ) o ON TRUE
        LEFT JOIN LATERAL (
            SELECT * FROM analytics.fundamental_ratios
            WHERE company_id = c.company_id ORDER BY as_of_date DESC LIMIT 1
        ) f ON TRUE
        LEFT JOIN LATERAL (
            SELECT * FROM analytics.daily_indicators
            WHERE company_id = c.company_id ORDER BY trade_date DESC LIMIT 1
        ) i ON TRUE
        WHERE {where_sql}
        ORDER BY f.roce_pct DESC NULLS LAST
        LIMIT :limit
    """)
    results = [dict(r._mapping) for r in db.execute(query, params).all()]
    return {"count": len(results), "results": results}


@app.post("/api/v1/portfolio/analyze")
async def analyze_uploaded_portfolio(
    file: UploadFile = File(...), db: Session = Depends(get_db)
):
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only .csv files are accepted.")
    content = await file.read()
    try:
        return analyze_portfolio_csv(db, content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/v1/ml/evaluate/{symbol}")
def evaluate_stock_ml_model(symbol: str, db: Session = Depends(get_db)):
    try:
        return run_stock_ml_and_backtest(db, symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/v1/rag/seed-defaults")
def seed_rag_documents(db: Session = Depends(get_db)):
    seeded = seed_verified_annual_report_excerpts(db)
    return {"status": "seeded", "documents_indexed": seeded}


@app.post("/api/v1/rag/ingest")
def ingest_company_document(
    payload: DocumentIngestRequest, db: Session = Depends(get_db)
):
    try:
        doc_id = ingest_structured_document(
            session=db,
            symbol=payload.symbol,
            doc_type=payload.doc_type,
            fiscal_year=payload.fiscal_year,
            quarter=payload.quarter,
            title=payload.title,
            source_url=payload.source_url,
            sections=[s.model_dump() for s in payload.sections],
        )
        return {"document_id": doc_id, "status": "COMPLETED"}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/v1/research/query")
def query_research_copilot(
    payload: ResearchQueryRequest, db: Session = Depends(get_db)
):
    try:
        return synthesize_grounded_research_brief(db, payload.symbol, payload.question)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
from fastapi.responses import FileResponse

@app.get("/")
def serve_frontend():
    return FileResponse("E:/QuantScope_AI/frontend/index.html")

@app.get("/api/v1/companies")
def list_tracked_companies(db: Session = Depends(get_db)):
    rows = db.execute(
        text("SELECT nse_symbol, company_name, sector, is_banking_entity FROM core.companies WHERE is_active = TRUE ORDER BY nse_symbol")
    ).all()
    return [dict(r._mapping) for r in rows]

from fastapi.responses import FileResponse

@app.get("/")
def serve_frontend():
    return FileResponse("E:/QuantScope_AI/frontend/index.html")

@app.get("/api/v1/companies")
def list_tracked_companies(db: Session = Depends(get_db)):
    rows = db.execute(
        text("SELECT nse_symbol, company_name, sector, is_banking_entity FROM core.companies WHERE is_active = TRUE ORDER BY nse_symbol")
    ).all()
    return [dict(r._mapping) for r in rows]

from app.pipelines.xbrl_filing_parser import ingest_xbrl_filing
from app.pipelines.daily_scheduler import run_daily_market_sync

@app.post("/api/v1/pipelines/xbrl/upload")
async def upload_xbrl_filing(file: UploadFile = File(...), db: Session = Depends(get_db)):
    if not file.filename or not file.filename.lower().endswith(".xml"):
        raise HTTPException(status_code=400, detail="Only official .xml XBRL files are accepted.")
    content = await file.read()
    try:
        return ingest_xbrl_filing(db, content, file.filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@app.post("/api/v1/pipelines/sync-eod")
def trigger_daily_eod_sync(db: Session = Depends(get_db)):
    return run_daily_market_sync(db)

@app.get("/api/v1/governance/runs")
def get_ingestion_lineage_runs(db: Session = Depends(get_db)):
    rows = db.execute(
        text("""
            SELECT run_id::text, pipeline_name, source_name, status,
                   records_processed, records_inserted, started_at, completed_at
            FROM governance.ingestion_runs
            ORDER BY started_at DESC
            LIMIT 15
        """)
    ).all()
    return [dict(r._mapping) for r in rows]

from fastapi import Form
from fastapi.responses import Response
from app.analytics.benchmark_and_export import build_equity_research_excel, get_chart_and_peer_benchmarks
from app.rag.pdf_ingestor import ingest_pdf_annual_report
from app.rag.nl_sql_copilot import execute_nl_to_sql_query
from app.pipelines.nifty500_expander import expand_to_nifty500

class NlSqlRequest(BaseModel):
    question: str = Field(min_length=4)

@app.get("/api/v1/stocks/{symbol}/analytics-pack")
def get_stock_charts_and_peers(symbol: str, db: Session = Depends(get_db)):
    try:
        return get_chart_and_peer_benchmarks(db, symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@app.get("/api/v1/stocks/{symbol}/export-excel")
def download_equity_research_excel(symbol: str, db: Session = Depends(get_db)):
    try:
        sym = symbol.strip().upper()
        xlsx_bytes = build_equity_research_excel(db, sym)
        return Response(
            content=xlsx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="QuantScope_AI_{sym}_Research.xlsx"'},
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@app.post("/api/v1/rag/upload-pdf")
async def upload_annual_report_pdf(
    symbol: str = Form(...),
    title: str = Form(...),
    fiscal_year: str = Form("FY2025"),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only .pdf files are accepted.")
    content = await file.read()
    try:
        return ingest_pdf_annual_report(db, symbol=symbol, pdf_bytes=content, title=title, fiscal_year=fiscal_year)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@app.post("/api/v1/copilot/nl-sql")
def run_natural_language_sql(payload: NlSqlRequest, db: Session = Depends(get_db)):
    try:
        return execute_nl_to_sql_query(db, payload.question)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@app.post("/api/v1/universe/expand-nifty500")
def trigger_nifty500_expansion(db: Session = Depends(get_db)):
    return expand_to_nifty500(db, sync_new_prices_limit=12)

from app.pipelines.live_quote import get_live_intraday_quote

@app.get("/api/v1/stocks/{symbol}/live-quote")
def fetch_live_intraday_quote(symbol: str, db: Session = Depends(get_db)):
    return get_live_intraday_quote(db, symbol)
