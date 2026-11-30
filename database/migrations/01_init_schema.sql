-- ============================================================================
-- QUANTSCOPE AI - ENTERPRISE DATABASE SCHEMA (RELEASE 1)
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "vector";

CREATE SCHEMA IF NOT EXISTS governance;
CREATE SCHEMA IF NOT EXISTS core;
CREATE SCHEMA IF NOT EXISTS market;
CREATE SCHEMA IF NOT EXISTS fundamentals;
CREATE SCHEMA IF NOT EXISTS analytics;
CREATE SCHEMA IF NOT EXISTS portfolio;
CREATE SCHEMA IF NOT EXISTS rag;

-- 1. GOVERNANCE & DATA LINEAGE
CREATE TABLE governance.ingestion_runs (
    run_id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    pipeline_name       VARCHAR(100) NOT NULL,
    source_name         VARCHAR(100) NOT NULL,
    source_file_url     TEXT,
    file_checksum       VARCHAR(64),
    status              VARCHAR(20) NOT NULL CHECK (status IN ('STARTED', 'SUCCESS', 'FAILED', 'PARTIAL')),
    records_processed   INTEGER DEFAULT 0,
    records_inserted    INTEGER DEFAULT 0,
    records_rejected    INTEGER DEFAULT 0,
    error_summary       TEXT,
    started_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at        TIMESTAMPTZ
);

CREATE TABLE governance.data_quality_logs (
    log_id              BIGSERIAL PRIMARY KEY,
    run_id              UUID REFERENCES governance.ingestion_runs(run_id),
    table_name          VARCHAR(100) NOT NULL,
    record_identifier   VARCHAR(100),
    rule_violated       VARCHAR(100) NOT NULL,
    severity            VARCHAR(20) CHECK (severity IN ('WARNING', 'ERROR', 'CRITICAL')),
    details             JSONB,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. CORE MASTER DATA & CORPORATE ACTIONS
CREATE TABLE core.companies (
    company_id          SERIAL PRIMARY KEY,
    isin                VARCHAR(12) UNIQUE NOT NULL,
    nse_symbol          VARCHAR(20) UNIQUE,
    bse_code            VARCHAR(10) UNIQUE,
    company_name        VARCHAR(255) NOT NULL,
    sector              VARCHAR(100),
    industry            VARCHAR(100),
    is_banking_entity   BOOLEAN NOT NULL DEFAULT FALSE,
    is_nifty50          BOOLEAN NOT NULL DEFAULT FALSE,
    is_nifty500         BOOLEAN NOT NULL DEFAULT FALSE,
    is_active           BOOLEAN NOT NULL DEFAULT TRUE,
    listing_date        DATE,
    delisting_date      DATE,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE core.corporate_actions (
    action_id           SERIAL PRIMARY KEY,
    company_id          INTEGER NOT NULL REFERENCES core.companies(company_id) ON DELETE CASCADE,
    action_type         VARCHAR(30) NOT NULL CHECK (action_type IN ('SPLIT', 'BONUS', 'DIVIDEND', 'RIGHTS', 'MERGER')),
    ex_date             DATE NOT NULL,
    record_date         DATE,
    ratio_numerator     NUMERIC(12, 4) NOT NULL,
    ratio_denominator   NUMERIC(12, 4) NOT NULL,
    adjustment_factor   NUMERIC(18, 8) NOT NULL,
    source_name         VARCHAR(100) NOT NULL,
    run_id              UUID REFERENCES governance.ingestion_runs(run_id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (company_id, action_type, ex_date)
);

-- 3. MARKET DATA (EOD OHLCV & BENCHMARK INDICES)
CREATE TABLE market.daily_ohlcv (
    company_id          INTEGER NOT NULL REFERENCES core.companies(company_id) ON DELETE CASCADE,
    trade_date          DATE NOT NULL,
    open_price          NUMERIC(18, 4) NOT NULL,
    high_price          NUMERIC(18, 4) NOT NULL,
    low_price           NUMERIC(18, 4) NOT NULL,
    close_price         NUMERIC(18, 4) NOT NULL,
    prev_close          NUMERIC(18, 4),
    vwap                NUMERIC(18, 4),
    adj_open            NUMERIC(18, 4) NOT NULL,
    adj_high            NUMERIC(18, 4) NOT NULL,
    adj_low             NUMERIC(18, 4) NOT NULL,
    adj_close           NUMERIC(18, 4) NOT NULL,
    volume              BIGINT NOT NULL CHECK (volume >= 0),
    turnover_lakhs      NUMERIC(20, 4),
    delivery_qty        BIGINT CHECK (delivery_qty >= 0),
    delivery_pct        NUMERIC(6, 2),
    source_name         VARCHAR(50) NOT NULL DEFAULT 'NSE_BHAVCOPY',
    run_id              UUID REFERENCES governance.ingestion_runs(run_id),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (company_id, trade_date),
    CONSTRAINT chk_ohlc_logic CHECK (high_price >= low_price AND high_price >= open_price AND high_price >= close_price)
);

CREATE INDEX idx_daily_ohlcv_trade_date ON market.daily_ohlcv(trade_date DESC);

CREATE TABLE market.index_daily (
    index_symbol        VARCHAR(30) NOT NULL,
    trade_date          DATE NOT NULL,
    open_val            NUMERIC(18, 4) NOT NULL,
    high_val            NUMERIC(18, 4) NOT NULL,
    low_val             NUMERIC(18, 4) NOT NULL,
    close_val           NUMERIC(18, 4) NOT NULL,
    volume              BIGINT,
    pe_ratio            NUMERIC(10, 2),
    pb_ratio            NUMERIC(10, 2),
    div_yield           NUMERIC(10, 2),
    source_name         VARCHAR(50) NOT NULL DEFAULT 'NSE_INDEX',
    run_id              UUID REFERENCES governance.ingestion_runs(run_id),
    PRIMARY KEY (index_symbol, trade_date)
);

-- 4. FUNDAMENTAL INTELLIGENCE
CREATE TABLE fundamentals.financial_statements (
    statement_id        BIGSERIAL PRIMARY KEY,
    company_id          INTEGER NOT NULL REFERENCES core.companies(company_id) ON DELETE CASCADE,
    fiscal_year         VARCHAR(10) NOT NULL,
    period_type         VARCHAR(10) NOT NULL CHECK (period_type IN ('ANNUAL', 'Q1', 'Q2', 'Q3', 'Q4')),
    period_end_date     DATE NOT NULL,
    filing_nature       VARCHAR(15) NOT NULL CHECK (filing_nature IN ('CONSOLIDATED', 'STANDALONE')),
    currency            VARCHAR(5) NOT NULL DEFAULT 'INR',
    unit_scale          VARCHAR(15) NOT NULL DEFAULT 'CRORES',
    revenue             NUMERIC(20, 4),
    operating_expenses  NUMERIC(20, 4),
    ebitda              NUMERIC(20, 4),
    depreciation        NUMERIC(20, 4),
    ebit                NUMERIC(20, 4),
    interest_expense    NUMERIC(20, 4),
    profit_before_tax   NUMERIC(20, 4),
    net_profit_pat      NUMERIC(20, 4),
    eps                 NUMERIC(14, 4),
    share_capital       NUMERIC(20, 4),
    reserves_surplus    NUMERIC(20, 4),
    total_equity        NUMERIC(20, 4),
    total_debt          NUMERIC(20, 4),
    cash_and_equiv      NUMERIC(20, 4),
    total_assets        NUMERIC(20, 4),
    cfo                 NUMERIC(20, 4),
    cfi                 NUMERIC(20, 4),
    cff                 NUMERIC(20, 4),
    capex               NUMERIC(20, 4),
    free_cash_flow      NUMERIC(20, 4),
    interest_earned     NUMERIC(20, 4),
    nim_pct             NUMERIC(8, 4),
    gnpa_pct            NUMERIC(8, 4),
    nnpa_pct            NUMERIC(8, 4),
    casa_pct            NUMERIC(8, 4),
    crar_pct            NUMERIC(8, 4),
    filing_source_url   TEXT,
    run_id              UUID REFERENCES governance.ingestion_runs(run_id),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (company_id, period_end_date, period_type, filing_nature)
);

-- 5. PRECOMPUTED ANALYTICS
CREATE TABLE analytics.daily_indicators (
    company_id          INTEGER NOT NULL REFERENCES core.companies(company_id) ON DELETE CASCADE,
    trade_date          DATE NOT NULL,
    sma_20              NUMERIC(18, 4),
    sma_50              NUMERIC(18, 4),
    sma_200             NUMERIC(18, 4),
    ema_12              NUMERIC(18, 4),
    ema_26              NUMERIC(18, 4),
    rsi_14              NUMERIC(8, 4),
    macd_line           NUMERIC(14, 4),
    macd_signal         NUMERIC(14, 4),
    macd_hist           NUMERIC(14, 4),
    atr_14              NUMERIC(14, 4),
    bb_upper            NUMERIC(18, 4),
    bb_middle           NUMERIC(18, 4),
    bb_lower            NUMERIC(18, 4),
    adx_14              NUMERIC(8, 4),
    obv                 BIGINT,
    formula_version     VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    computed_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (company_id, trade_date)
);

CREATE TABLE analytics.fundamental_ratios (
    company_id          INTEGER NOT NULL REFERENCES core.companies(company_id) ON DELETE CASCADE,
    as_of_date          DATE NOT NULL,
    market_cap_cr       NUMERIC(20, 4),
    pe_ratio            NUMERIC(12, 4),
    pb_ratio            NUMERIC(12, 4),
    roe_pct             NUMERIC(10, 4),
    roce_pct            NUMERIC(10, 4),
    debt_to_equity      NUMERIC(10, 4),
    operating_margin_pct NUMERIC(10, 4),
    revenue_growth_yoy  NUMERIC(10, 4),
    pat_growth_yoy      NUMERIC(10, 4),
    formula_version     VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    computed_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (company_id, as_of_date)
);

-- 6. PORTFOLIO INTELLIGENCE
CREATE TABLE portfolio.portfolios (
    portfolio_id        UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    portfolio_name      VARCHAR(100) NOT NULL,
    benchmark_symbol    VARCHAR(30) NOT NULL DEFAULT 'NIFTY 50',
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE portfolio.holdings (
    holding_id          SERIAL PRIMARY KEY,
    portfolio_id        UUID NOT NULL REFERENCES portfolio.portfolios(portfolio_id) ON DELETE CASCADE,
    company_id          INTEGER NOT NULL REFERENCES core.companies(company_id),
    quantity            NUMERIC(18, 4) NOT NULL CHECK (quantity > 0),
    avg_buy_price       NUMERIC(18, 4) NOT NULL CHECK (avg_buy_price > 0),
    buy_date            DATE,
    uploaded_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 7. FINANCIAL DOCUMENT INTELLIGENCE & RAG
CREATE TABLE rag.documents (
    document_id         UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    company_id          INTEGER NOT NULL REFERENCES core.companies(company_id) ON DELETE CASCADE,
    doc_type            VARCHAR(40) NOT NULL CHECK (doc_type IN (
                            'ANNUAL_REPORT', 'QUARTERLY_RESULT', 'INVESTOR_PRESENTATION',
                            'EARNINGS_TRANSCRIPT', 'CORPORATE_ANNOUNCEMENT'
                        )),
    fiscal_year         VARCHAR(10) NOT NULL,
    quarter             VARCHAR(5),
    title               TEXT NOT NULL,
    source_url          TEXT,
    file_sha256         VARCHAR(64) UNIQUE NOT NULL,
    total_pages         INTEGER,
    ingestion_status    VARCHAR(20) NOT NULL DEFAULT 'PENDING',
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE rag.document_chunks (
    chunk_id            UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    document_id         UUID NOT NULL REFERENCES rag.documents(document_id) ON DELETE CASCADE,
    chunk_index         INTEGER NOT NULL,
    page_number         INTEGER NOT NULL,
    section_heading     TEXT,
    chunk_text          TEXT NOT NULL,
    token_count         INTEGER,
    embedding           vector(384),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (document_id, chunk_index)
);

CREATE INDEX idx_document_chunks_embedding
ON rag.document_chunks USING hnsw (embedding vector_cosine_ops);