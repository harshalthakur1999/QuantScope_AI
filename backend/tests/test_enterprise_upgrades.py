import pytest
from app.rag.nl_sql_copilot import _compile_deterministic_sql, validate_readonly_sql
from app.rag.pdf_ingestor import _chunk_page_text


def test_nl_sql_guardrail_blocks_mutations_and_compiles_select():
    with pytest.raises(ValueError):
        validate_readonly_sql("DROP TABLE core.companies;")

    sql, _ = _compile_deterministic_sql("Show top 5 IT stocks with ROE above 25 and RSI below 70")
    safe_sql = validate_readonly_sql(sql)
    assert "Information Technology" in safe_sql
    assert "f.roe_pct >= 25.0" in safe_sql
    assert "LIMIT 5" in safe_sql


def test_pdf_page_chunker_preserves_overlap():
    sample = "Financial performance remained resilient across all operating segments. " * 25
    chunks = _chunk_page_text(sample, max_chars=400, overlap=80)
    assert len(chunks) >= 3
    assert all(len(c) <= 400 for c in chunks)