import json
import os
import re
import urllib.request
from sqlalchemy import text
from sqlalchemy.orm import Session

FORBIDDEN_SQL = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|GRANT|REVOKE|EXEC|COPY|VACUUM)\b",
    re.IGNORECASE,
)

SECTOR_ALIASES = {
    "it": "Information Technology",
    "software": "Information Technology",
    "tech": "Information Technology",
    "bank": "Financial Services",
    "banking": "Financial Services",
    "finance": "Financial Services",
    "financial": "Financial Services",
    "auto": "Automobile and Auto Components",
    "automobile": "Automobile and Auto Components",
    "pharma": "Healthcare",
    "healthcare": "Healthcare",
    "hospital": "Healthcare",
    "fmcg": "Fast Moving Consumer Goods",
    "consumer": "Fast Moving Consumer Goods",
    "oil": "Oil Gas & Consumable Fuels",
    "energy": "Oil Gas & Consumable Fuels",
    "metal": "Metals & Mining",
    "steel": "Metals & Mining",
    "power": "Power",
    "telecom": "Telecommunication",
    "capital goods": "Capital Goods",
    "construction": "Construction Materials",
    "cement": "Construction Materials",
}


def validate_readonly_sql(sql_str: str) -> str:
    cleaned = sql_str.strip().rstrip(";")
    if ";" in cleaned:
        raise ValueError("Multiple SQL statements are blocked for security.")
    if not cleaned.lower().startswith(("select", "with")):
        raise ValueError("Only read-only SELECT queries are permitted.")
    if FORBIDDEN_SQL.search(cleaned):
        raise ValueError("Query blocked by read-only governance guardrail.")
    if "limit" not in cleaned.lower():
        cleaned += " LIMIT 50"
    return cleaned


def _compile_deterministic_sql(question: str) -> tuple[str, str]:
    q = question.lower()
    clauses = ["c.is_active = TRUE"]

    for alias, sector_name in SECTOR_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", q):
            clauses.append(f"c.sector = '{sector_name}'")
            break

    if "non-bank" in q or "non bank" in q:
        clauses.append("c.is_banking_entity = FALSE")
    elif "bank" in q:
        clauses.append("c.is_banking_entity = TRUE")

    patterns = [
        (r"roce\s*(?:above|greater than|over|>|>=)\s*(\d+(?:\.\d+)?)", "f.roce_pct >= {val}"),
        (r"roce\s*(?:below|less than|under|<|<=)\s*(\d+(?:\.\d+)?)", "f.roce_pct <= {val}"),
        (r"roe\s*(?:above|greater than|over|>|>=)\s*(\d+(?:\.\d+)?)", "f.roe_pct >= {val}"),
        (r"roe\s*(?:below|less than|under|<|<=)\s*(\d+(?:\.\d+)?)", "f.roe_pct <= {val}"),
        (r"(?:pe|p/e)\s*(?:below|less than|under|<|<=)\s*(\d+(?:\.\d+)?)", "f.pe_ratio <= {val}"),
        (r"(?:pe|p/e)\s*(?:above|greater than|over|>|>=)\s*(\d+(?:\.\d+)?)", "f.pe_ratio >= {val}"),
        (r"rsi\s*(?:below|less than|under|<|<=)\s*(\d+(?:\.\d+)?)", "i.rsi_14 <= {val}"),
        (r"rsi\s*(?:above|greater than|over|>|>=)\s*(\d+(?:\.\d+)?)", "i.rsi_14 >= {val}"),
        (r"(?:debt|d/e|debt to equity)\s*(?:below|less than|under|<|<=)\s*(\d+(?:\.\d+)?)", "f.debt_to_equity <= {val}"),
    ]
    for pat, tmpl in patterns:
        m = re.search(pat, q)
        if m:
            clauses.append(tmpl.format(val=float(m.group(1))))

    if "low debt" in q:
        clauses.append("f.debt_to_equity <= 0.5")
    if "above 200" in q or "above sma 200" in q or "uptrend" in q:
        clauses.append("o.adj_close > i.sma_200")
    if "oversold" in q:
        clauses.append("i.rsi_14 < 35")
    if "overbought" in q:
        clauses.append("i.rsi_14 > 70")

    order_by = "f.roe_pct DESC NULLS LAST"
    if "roce" in q:
        order_by = "f.roce_pct DESC NULLS LAST"
    elif "pe" in q or "p/e" in q or "valuation" in q or "cheap" in q:
        order_by = "f.pe_ratio ASC NULLS LAST"
    elif "rsi" in q:
        order_by = "i.rsi_14 DESC NULLS LAST"
    elif "growth" in q or "revenue" in q:
        order_by = "f.revenue_growth_yoy DESC NULLS LAST"
    elif "margin" in q or "nim" in q:
        order_by = "f.operating_margin_pct DESC NULLS LAST"

    limit_m = re.search(r"\btop\s+(\d+)\b", q)
    limit_val = min(int(limit_m.group(1)), 50) if limit_m else 20

    where_sql = " AND ".join(clauses)
    sql = f"""
SELECT
    c.nse_symbol AS symbol,
    c.company_name,
    c.sector,
    ROUND(o.adj_close::numeric, 2) AS adj_close,
    ROUND(f.roce_pct::numeric, 2) AS roce_pct,
    ROUND(f.roe_pct::numeric, 2) AS roe_pct,
    ROUND(f.pe_ratio::numeric, 2) AS pe_ratio,
    ROUND(f.debt_to_equity::numeric, 2) AS debt_to_equity,
    ROUND(f.operating_margin_pct::numeric, 2) AS margin_or_nim_pct,
    ROUND(i.rsi_14::numeric, 2) AS rsi_14
FROM core.companies c
JOIN LATERAL (
    SELECT adj_close FROM market.daily_ohlcv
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
ORDER BY {order_by}
LIMIT {limit_val}
""".strip()
    return sql, "Deterministic Quantitative NL-to-SQL Engine"


def _try_gemini_sql_and_summary(question: str, rows_preview: list[dict] | None = None, generate_sql: bool = False) -> str | None:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None

    if generate_sql:
        prompt = (
            "Convert this Indian stock research question into ONE valid PostgreSQL SELECT query ONLY (no markdown, no explanation). "
            "Available tables: core.companies(company_id, nse_symbol, company_name, sector, is_banking_entity, is_active), "
            "market.daily_ohlcv(company_id, trade_date, adj_close, volume), "
            "analytics.fundamental_ratios(company_id, as_of_date, pe_ratio, roe_pct, roce_pct, debt_to_equity, operating_margin_pct, revenue_growth_yoy), "
            "analytics.daily_indicators(company_id, trade_date, sma_20, sma_50, sma_200, rsi_14, adx_14). "
            f"Question: {question}"
        )
    else:
        prompt = (
            "You are an institutional equity research analyst. Summarize these SQL query results in 3 concise, factual bullet points "
            "(strictly non-advisory, no buy/sell recommendations).\n"
            f"Question: {question}\nData: {json.dumps(rows_preview[:10], default=str)}"
        )

    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
    body = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        txt = data["candidates"][0]["content"]["parts"][0]["text"].strip()
        return re.sub(r"^```(?:sql)?|```$", "", txt, flags=re.IGNORECASE | re.MULTILINE).strip()
    except Exception:
        return None


def execute_nl_to_sql_query(session: Session, question: str) -> dict:
    engine_used = "Deterministic Quantitative NL-to-SQL Engine"
    sql_query = _try_gemini_sql_and_summary(question, generate_sql=True)
    if sql_query:
        try:
            sql_query = validate_readonly_sql(sql_query)
            engine_used = "Gemini 2.5 Flash NL-to-SQL + PostgreSQL"
        except Exception:
            sql_query = None

    if not sql_query:
        sql_query, engine_used = _compile_deterministic_sql(question)
        sql_query = validate_readonly_sql(sql_query)

    rows = [dict(r._mapping) for r in session.execute(text(sql_query)).all()]
    for r in rows:
        for k, v in r.items():
            if hasattr(v, "__float__"):
                r[k] = float(v)

    ai_summary = _try_gemini_sql_and_summary(question, rows_preview=rows, generate_sql=False)
    if not ai_summary:
        if rows:
            top_syms = ", ".join(str(r.get("symbol") or r.get("nse_symbol") or "") for r in rows[:5])
            ai_summary = f"Retrieved {len(rows)} matching NIFTY 50 records from PostgreSQL. Top matches: {top_syms}."
        else:
            ai_summary = "No NIFTY 50 securities matched all specified filter thresholds."

    return {
        "question": question,
        "engine": engine_used,
        "generated_sql": sql_query,
        "row_count": len(rows),
        "executive_summary": ai_summary,
        "results": rows,
    }