import hashlib
import io
import re
from datetime import datetime, timezone
from pypdf import PdfReader
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.rag.rag_engine import compute_384d_embedding, format_pgvector


def _infer_heading(page_text: str, page_num: int) -> str:
    for line in page_text.splitlines():
        clean = re.sub(r"\s+", " ", line).strip()
        if 6 <= len(clean) <= 85 and not clean.endswith(".") and any(c.isalpha() for c in clean):
            return clean
    return f"Annual Report Page {page_num}"


def _chunk_page_text(text_str: str, max_chars: int = 950, overlap: int = 150) -> list[str]:
    cleaned = re.sub(r"\s+", " ", text_str).strip()
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]
    chunks = []
    start = 0
    while start < len(cleaned):
        end = min(start + max_chars, len(cleaned))
        chunks.append(cleaned[start:end].strip())
        if end >= len(cleaned):
            break
        start = max(end - overlap, start + 1)
    return chunks


def ingest_pdf_annual_report(
    session: Session,
    symbol: str,
    pdf_bytes: bytes,
    title: str,
    fiscal_year: str = "FY2025",
    doc_type: str = "ANNUAL_REPORT",
) -> dict:
    sym = symbol.strip().upper()
    comp = session.execute(
        text("SELECT company_id FROM core.companies WHERE nse_symbol = :sym"),
        {"sym": sym},
    ).first()
    if not comp:
        raise ValueError(f"Symbol '{sym}' not found in tracked universe.")

    file_sha256 = hashlib.sha256(pdf_bytes).hexdigest()
    existing = session.execute(
        text("SELECT document_id::text, total_pages FROM rag.documents WHERE file_sha256 = :sha"),
        {"sha": file_sha256},
    ).first()
    if existing:
        return {
            "status": "ALREADY_INDEXED",
            "document_id": existing.document_id,
            "total_pages": existing.total_pages,
            "chunks_indexed": 0,
        }

    reader = PdfReader(io.BytesIO(pdf_bytes))
    total_pages = len(reader.pages)
    if total_pages == 0:
        raise ValueError("Uploaded PDF contains zero readable pages.")

    run_id = session.execute(
        text("""
            INSERT INTO governance.ingestion_runs (pipeline_name, source_name, status)
            VALUES ('pdf_annual_report_rag', :src, 'STARTED')
            RETURNING run_id
        """),
        {"src": f"{sym}:{title[:80]}"},
    ).scalar_one()

    doc_id = session.execute(
        text("""
            INSERT INTO rag.documents (
                company_id, doc_type, fiscal_year, title,
                file_sha256, total_pages, ingestion_status
            ) VALUES (
                :cid, :dtype, :fy, :title,
                :sha, :pages, 'COMPLETED'
            )
            RETURNING document_id
        """),
        {
            "cid": comp.company_id,
            "dtype": doc_type,
            "fy": fiscal_year,
            "title": title,
            "sha": file_sha256,
            "pages": total_pages,
        },
    ).scalar_one()

    chunk_idx = 0
    for page_num, page in enumerate(reader.pages, start=1):
        raw_text = page.extract_text() or ""
        heading = _infer_heading(raw_text, page_num)
        for chunk_txt in _chunk_page_text(raw_text):
            emb = compute_384d_embedding(f"{heading}. {chunk_txt}")
            session.execute(
                text("""
                    INSERT INTO rag.document_chunks (
                        document_id, chunk_index, page_number, section_heading,
                        chunk_text, token_count, embedding
                    ) VALUES (
                        :did, :idx, :pg, :hdg, :txt, :tok, CAST(:emb AS vector)
                    )
                """),
                {
                    "did": doc_id,
                    "idx": chunk_idx,
                    "pg": page_num,
                    "hdg": heading,
                    "txt": chunk_txt,
                    "tok": len(chunk_txt.split()),
                    "emb": format_pgvector(emb),
                },
            )
            chunk_idx += 1

    session.execute(
        text("""
            UPDATE governance.ingestion_runs
            SET status = 'SUCCESS', records_processed = :pages, records_inserted = :chunks, completed_at = :ts
            WHERE run_id = :rid
        """),
        {"pages": total_pages, "chunks": chunk_idx, "ts": datetime.now(timezone.utc), "rid": run_id},
    )

    return {
        "status": "INDEXED",
        "document_id": str(doc_id),
        "symbol": sym,
        "title": title,
        "total_pages": total_pages,
        "chunks_indexed": chunk_idx,
    }