# QuantScope AI — Enterprise Financial Research & Decision Intelligence Platform

An end-to-end **Data Analytics & AI/ML Engineering** platform covering Indian equities (**NIFTY 50** expandable to **NIFTY 500**). Built with **FastAPI**, **PostgreSQL + pgvector**, **Polars**, and **React**.

> **Regulatory Compliance Notice:** Institutional research, quantitative modeling, and source-cited document intelligence only — strictly non-advisory.

---

## Live System Proof & Architecture Screenshots

### 1. Enterprise Research Terminal & Live Intraday Ticker (15s Auto-Poll)
![Enterprise Research Terminal](docs/screenshots/01_terminal_overview.png)

### 2. Technical Moving Averages & SQL Window Function Peer Benchmarking
![Charts and Peer Benchmarking](docs/screenshots/02_charts_and_peers.png)

### 3. Enterprise REST API & OpenAPI Documentation (`/docs`)
![Swagger API Architecture](docs/screenshots/03_swagger_api_architecture.png)

### 4. Automated Test Suite (10/10 Passed) & Engineering Verification
![Pytest Verification](docs/screenshots/04_pytest_and_governance.png)

---

## Core Architecture & Capabilities
- **Multi-Schema Warehouse (`PostgreSQL 17 + pgvector`):** `core`, `market`, `fundamentals`, `analytics`, `rag`, and `governance` schemas with full ingestion audit lineage.
- **Vectorized Quantitative Analytics (`Polars`):** Wilder RSI-14, SMA (20/50/200), EMA, MACD, ATR-14, ADX-14, OBV, ROE, ROCE, Debt/Equity, Banking NIM/GNPA/NNPA/CASA/CRAR, and SQL Window Function sector peer benchmarking.
- **Walk-Forward ML & Backtesting Lab:** Chronological 70/30 out-of-sample split, L2 probabilistic classifier, ROC-AUC, Brier calibration score, Sharpe ratio, and 0.15% round-trip Indian market transaction cost simulation.
- **GenAI Research Copilot:** Natural Language-to-SQL warehouse querying + 384-dimensional hybrid vector embeddings (`pgvector` HNSW) for page-cited PDF Annual Report & Ind-AS XBRL XML intelligence.
- **Automated Operations & BI Reporting:** 15-second live intraday quote polling, automated 4:15 PM IST daily EOD scheduler, one-click 4-sheet `.xlsx` research pack export, and Docker Compose deployment.

## Quick Start
```powershell
cd E:\QuantScope_AI\backend
.\.venv\Scripts\Activate.ps1
pytest -v
uvicorn app.main:app --port 8000
```
- **Research Terminal:** `http://127.0.0.1:8000` | **Swagger API Docs:** `http://127.0.0.1:8000/docs`
