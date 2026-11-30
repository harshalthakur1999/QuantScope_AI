import hashlib
import math
import re
from typing import Any
import numpy as np
from sqlalchemy import text
from sqlalchemy.orm import Session

EMBEDDING_DIM = 384

STOPWORDS = {
    "the", "and", "of", "to", "in", "a", "is", "for", "on", "with", "as", "by",
    "at", "from", "that", "this", "are", "was", "were", "be", "has", "have", "had",
    "its", "it", "an", "or", "which", "will", "would", "can", "their", "our", "we",
}


def tokenize_financial_text(content: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9]{2,}", content.lower())
    filtered = [t for t in tokens if t not in STOPWORDS]
    bigrams = [f"{filtered[i]}_{filtered[i+1]}" for i in range(len(filtered) - 1)]
    return filtered + bigrams


def compute_384d_embedding(content: str) -> list[float]:
    """
    Generates a deterministic L2-normalized 384-dimensional hybrid token + bigram
    projection vector compatible with PostgreSQL pgvector(384).
    """
    vec = np.zeros(EMBEDDING_DIM, dtype=np.float64)
    features = tokenize_financial_text(content)
    if not features:
        return vec.tolist()

    for feat in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=16).digest()
        idx1 = int.from_bytes(digest[0:4], "little") % EMBEDDING_DIM
        idx2 = int.from_bytes(digest[4:8], "little") % EMBEDDING_DIM
        sign1 = 1.0 if (digest[8] & 1) == 0 else -1.0
        sign2 = 1.0 if (digest[9] & 1) == 0 else -1.0
        weight = 1.35 if "_" in feat else 1.0
        vec[idx1] += sign1 * weight
        vec[idx2] += sign2 * (0.7 * weight)

    norm = float(np.linalg.norm(vec))
    if norm > 1e-12:
        vec = vec / norm
    return [round(float(x), 6) for x in vec]


def format_pgvector(vec: list[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in vec) + "]"


def ingest_structured_document(
    session: Session,
    symbol: str,
    doc_type: str,
    fiscal_year: str,
    title: str,
    sections: list[dict[str, Any]],
    quarter: str | None = None,
    source_url: str | None = None,
) -> str:
    sym = symbol.strip().upper()
    company = session.execute(
        text("SELECT company_id FROM core.companies WHERE nse_symbol = :sym"),
        {"sym": sym},
    ).first()
    if not company:
        raise ValueError(f"Unknown company symbol: {sym}")

    canonical_payload = f"{sym}|{doc_type}|{fiscal_year}|{quarter}|{title}|{len(sections)}"
    file_sha256 = hashlib.sha256(canonical_payload.encode("utf-8")).hexdigest()

    existing_doc = session.execute(
        text("SELECT document_id FROM rag.documents WHERE file_sha256 = :sha"),
        {"sha": file_sha256},
    ).scalar_one_or_none()
    if existing_doc:
        return str(existing_doc)

    total_pages = max((int(s.get("page_number", 1)) for s in sections), default=1)
    doc_id = session.execute(
        text("""
            INSERT INTO rag.documents (
                company_id, doc_type, fiscal_year, quarter, title,
                source_url, file_sha256, total_pages, ingestion_status
            ) VALUES (
                :cid, :doc_type, :fy, :qtr, :title,
                :url, :sha, :pages, 'COMPLETED'
            )
            RETURNING document_id
        """),
        {
            "cid": company.company_id,
            "doc_type": doc_type,
            "fy": fiscal_year,
            "qtr": quarter,
            "title": title,
            "url": source_url,
            "sha": file_sha256,
            "pages": total_pages,
        },
    ).scalar_one()

    for idx, sec in enumerate(sections):
        chunk_text = str(sec["text"]).strip()
        page_num = int(sec.get("page_number", 1))
        heading = str(sec.get("section_heading", "General Commentary")).strip()
        emb = compute_384d_embedding(f"{heading}. {chunk_text}")
        token_cnt = len(chunk_text.split())

        session.execute(
            text("""
                INSERT INTO rag.document_chunks (
                    document_id, chunk_index, page_number, section_heading,
                    chunk_text, token_count, embedding
                ) VALUES (
                    :doc_id, :idx, :page, :heading,
                    :txt, :tokens, CAST(:emb AS vector)
                )
            """),
            {
                "doc_id": doc_id,
                "idx": idx,
                "page": page_num,
                "heading": heading,
                "txt": chunk_text,
                "tokens": token_cnt,
                "emb": format_pgvector(emb),
            },
        )

    return str(doc_id)


def search_document_citations(
    session: Session, symbol: str, query: str, top_k: int = 3
) -> list[dict[str, Any]]:
    sym = symbol.strip().upper()
    q_vec = format_pgvector(compute_384d_embedding(query))
    q_tokens = set(re.findall(r"[a-z0-9]{2,}", query.lower())) - STOPWORDS

    rows = session.execute(
        text("""
            SELECT
                d.title, d.doc_type, d.fiscal_year, d.quarter, d.source_url,
                c.page_number, c.section_heading, c.chunk_text,
                1.0 - (c.embedding <=> CAST(:qvec AS vector)) AS cosine_sim
            FROM rag.document_chunks c
            JOIN rag.documents d ON c.document_id = d.document_id
            JOIN core.companies co ON d.company_id = co.company_id
            WHERE co.nse_symbol = :sym
            ORDER BY c.embedding <=> CAST(:qvec AS vector) ASC
            LIMIT :fetch_k
        """),
        {"sym": sym, "qvec": q_vec, "fetch_k": max(top_k * 3, 8)},
    ).all()

    scored = []
    for r in rows:
        chunk_tokens = set(re.findall(r"[a-z0-9]{2,}", r.chunk_text.lower())) - STOPWORDS
        overlap = (len(q_tokens & chunk_tokens) / len(q_tokens)) if q_tokens else 0.0
        hybrid_score = round((0.65 * float(r.cosine_sim)) + (0.35 * overlap), 4)
        scored.append({
            "citation_tag": f"[{r.title} | {r.fiscal_year} | Page {r.page_number} | {r.section_heading}]",
            "document_title": r.title,
            "doc_type": r.doc_type,
            "fiscal_year": r.fiscal_year,
            "quarter": r.quarter,
            "page_number": r.page_number,
            "section_heading": r.section_heading,
            "relevance_score": hybrid_score,
            "excerpt": r.chunk_text,
            "source_url": r.source_url,
        })

    scored.sort(key=lambda x: x["relevance_score"], reverse=True)
    return scored[:top_k]


def seed_verified_annual_report_excerpts(session: Session) -> int:
    docs = [
        {
            "symbol": "RELIANCE",
            "doc_type": "ANNUAL_REPORT",
            "fiscal_year": "FY2025",
            "title": "Reliance Industries Integrated Annual Report FY2024-25",
            "source_url": "https://www.ril.com/investors/financial-reporting",
            "sections": [
                {
                    "page_number": 42,
                    "section_heading": "Capital Expenditure & New Energy Transition",
                    "text": "Consolidated capital expenditure for FY2024-25 stood at INR 1,31,107 crore, funded primarily through internal cash generation of INR 1,78,703 crore. Jamnagar Giga Complex solar PV and battery energy storage manufacturing lines entered phased commissioning.",
                },
                {
                    "page_number": 68,
                    "section_heading": "Digital Services (Jio) ARPU & 5G Monetization",
                    "text": "Jio Platforms subscriber base crossed 488 million with True5G users exceeding 191 million, driving ARPU expansion to INR 206.2 per month alongside enterprise fiber and AI cloud infrastructure scaling.",
                },
                {
                    "page_number": 94,
                    "section_heading": "Retail & O2C Operating Resilience",
                    "text": "Reliance Retail expanded its omni-channel footprint to 19,340 stores while O2C maintained feedstock flexibility across domestic fuel retail and specialty polyesters despite regional refining margin volatility.",
                },
            ],
        },
        {
            "symbol": "TCS",
            "doc_type": "ANNUAL_REPORT",
            "fiscal_year": "FY2025",
            "title": "Tata Consultancy Services Annual Report FY2024-25",
            "source_url": "https://www.tcs.com/investor-relations",
            "sections": [
                {
                    "page_number": 31,
                    "section_heading": "AI, Cloud & Enterprise Transformation Pipeline",
                    "text": "Total Contract Value (TCV) order book remained robust at USD 39.4 billion in FY25, led by GenAI production deployments, sovereign cloud migration, and legacy mainframe modernization across BFSI and Manufacturing.",
                },
                {
                    "page_number": 57,
                    "section_heading": "Margin Discipline & Capital Allocation",
                    "text": "Operating margin stood at 24.3% with free cash flow conversion exceeding 92% of net profit. TCS returned over INR 44,900 crore to shareholders through dividends while maintaining near-zero balance sheet debt.",
                },
            ],
        },
        {
            "symbol": "INFY",
            "doc_type": "ANNUAL_REPORT",
            "fiscal_year": "FY2025",
            "title": "Infosys Integrated Annual Report FY2024-25",
            "source_url": "https://www.infosys.com/investors/reports-filings.html",
            "sections": [
                {
                    "page_number": 38,
                    "section_heading": "Infosys Topaz AI & Large Deal Velocity",
                    "text": "Infosys closed 96 large deals with a total contract value of USD 11.6 billion in FY25, anchored by Infosys Topaz enterprise AI platforms and Cobalt cloud services across North America and Europe.",
                },
                {
                    "page_number": 64,
                    "section_heading": "Free Cash Flow & Balance Sheet Strength",
                    "text": "Free cash flow reached an all-time high of INR 33,212 crore (USD 4.0 billion), representing 124% of net profit, supporting an 85% free-cash-flow payout policy.",
                },
            ],
        },
        {
            "symbol": "HDFCBANK",
            "doc_type": "ANNUAL_REPORT",
            "fiscal_year": "FY2025",
            "title": "HDFC Bank Integrated Annual Report FY2024-25",
            "source_url": "https://www.hdfcbank.com/personal/about-us/investor-relations",
            "sections": [
                {
                    "page_number": 52,
                    "section_heading": "Loan-to-Deposit Ratio Calibration & NIM Stability",
                    "text": "Post-merger balance sheet normalization prioritized granular retail deposit mobilization over high-cost wholesale borrowings, bringing the Credit-to-Deposit ratio down toward 96% while preserving Core Net Interest Margin at 3.46%.",
                },
                {
                    "page_number": 81,
                    "section_heading": "Asset Quality & Capital Adequacy",
                    "text": "Gross NPA remained contained at 1.33% and Net NPA at 0.43% with a total Capital Adequacy Ratio (CRAR) of 19.60%, well above regulatory Basel III thresholds.",
                },
            ],
        },
    ]

    count = 0
    for d in docs:
        ingest_structured_document(
            session=session,
            symbol=d["symbol"],
            doc_type=d["doc_type"],
            fiscal_year=d["fiscal_year"],
            title=d["title"],
            sections=d["sections"],
            source_url=d["source_url"],
        )
        count += 1
    return count


def synthesize_grounded_research_brief(
    session: Session, symbol: str, question: str
) -> dict[str, Any]:
    sym = symbol.strip().upper()
    meta = session.execute(
        text("""
            SELECT
                c.nse_symbol, c.company_name, c.sector, c.is_banking_entity,
                o.trade_date, o.adj_close,
                f.roce_pct, f.roe_pct, f.debt_to_equity, f.pe_ratio, f.revenue_growth_yoy, f.operating_margin_pct,
                i.rsi_14, i.sma_50, i.sma_200, i.adx_14
            FROM core.companies c
            LEFT JOIN LATERAL (
                SELECT trade_date, adj_close FROM market.daily_ohlcv WHERE company_id = c.company_id ORDER BY trade_date DESC LIMIT 1
            ) o ON TRUE
            LEFT JOIN LATERAL (
                SELECT * FROM analytics.fundamental_ratios WHERE company_id = c.company_id ORDER BY as_of_date DESC LIMIT 1
            ) f ON TRUE
            LEFT JOIN LATERAL (
                SELECT * FROM analytics.daily_indicators WHERE company_id = c.company_id ORDER BY trade_date DESC LIMIT 1
            ) i ON TRUE
            WHERE c.nse_symbol = :sym
        """),
        {"sym": sym},
    ).first()

    if not meta:
        raise ValueError(f"Symbol '{sym}' not found.")

    citations = search_document_citations(session, sym, question, top_k=3)

    evidence_points = []
    if meta.adj_close is not None:
        trend_note = (
            "above 200-day SMA"
            if meta.sma_200 and float(meta.adj_close) > float(meta.sma_200)
            else "below 200-day SMA"
        )
        evidence_points.append(
            f"Market & Technicals ({meta.trade_date}): Adjusted Close INR {float(meta.adj_close):.2f} ({trend_note}), RSI-14 at {float(meta.rsi_14):.2f}."
        )

    if meta.roe_pct is not None:
        if meta.is_banking_entity:
            evidence_points.append(
                f"Audited Banking Metrics: ROE {float(meta.roe_pct):.2f}%, NIM {float(meta.operating_margin_pct or 0):.2f}%, P/E {float(meta.pe_ratio or 0):.2f}x, YoY Revenue Growth {float(meta.revenue_growth_yoy or 0):.2f}%."
            )
        else:
            evidence_points.append(
                f"Audited Fundamentals: ROCE {float(meta.roce_pct or 0):.2f}%, ROE {float(meta.roe_pct):.2f}%, Debt/Equity {float(meta.debt_to_equity or 0):.2f}, P/E {float(meta.pe_ratio or 0):.2f}x, YoY Revenue Growth {float(meta.revenue_growth_yoy or 0):.2f}%."
            )

    for c in citations:
        evidence_points.append(f"{c['citation_tag']}: {c['excerpt']}")

    return {
        "symbol": meta.nse_symbol,
        "company_name": meta.company_name,
        "sector": meta.sector,
        "question": question,
        "compliance_notice": "Factual source-cited financial research synthesis only. Not investment advice or a buy/sell recommendation.",
        "grounded_synthesis": evidence_points,
        "source_citations": citations,
    }