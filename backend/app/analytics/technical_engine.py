from datetime import datetime, timezone
import numpy as np
import polars as pl
from sqlalchemy import text
from sqlalchemy.orm import Session

FORMULA_VERSION = "v1.0"


def compute_technical_indicators_df(df: pl.DataFrame) -> pl.DataFrame:
    """
    Computes SMA (20,50,200), EMA (12,26), RSI-14 (Wilder), MACD (12,26,9),
    ATR-14 (Wilder), Bollinger Bands (20,2), ADX-14, and OBV on adjusted OHLCV data.
    """
    if df.is_empty():
        return df

    df = df.sort("trade_date").with_columns([
        pl.col("adj_open").cast(pl.Float64),
        pl.col("adj_high").cast(pl.Float64),
        pl.col("adj_low").cast(pl.Float64),
        pl.col("adj_close").cast(pl.Float64),
        pl.col("volume").cast(pl.Int64),
    ])

    # 1. Moving Averages & Bollinger Bands
    df = df.with_columns([
        pl.col("adj_close").rolling_mean(window_size=20).alias("sma_20"),
        pl.col("adj_close").rolling_mean(window_size=50).alias("sma_50"),
        pl.col("adj_close").rolling_mean(window_size=200).alias("sma_200"),
        pl.col("adj_close").rolling_std(window_size=20).alias("bb_std_20"),
        pl.col("adj_close").ewm_mean(span=12, adjust=False).alias("ema_12"),
        pl.col("adj_close").ewm_mean(span=26, adjust=False).alias("ema_26"),
        pl.col("adj_close").shift(1).alias("prev_close"),
        pl.col("adj_high").shift(1).alias("prev_high"),
        pl.col("adj_low").shift(1).alias("prev_low"),
    ])

    df = df.with_columns([
        pl.col("sma_20").alias("bb_middle"),
        (pl.col("sma_20") + 2.0 * pl.col("bb_std_20")).alias("bb_upper"),
        (pl.col("sma_20") - 2.0 * pl.col("bb_std_20")).alias("bb_lower"),
        (pl.col("ema_12") - pl.col("ema_26")).alias("macd_line"),
    ])

    df = df.with_columns([
        pl.col("macd_line").ewm_mean(span=9, adjust=False).alias("macd_signal"),
    ]).with_columns([
        (pl.col("macd_line") - pl.col("macd_signal")).alias("macd_hist"),
    ])

    # 2. Wilder's RSI-14
    df = df.with_columns([
        (pl.col("adj_close") - pl.col("prev_close")).alias("delta"),
    ]).with_columns([
        pl.when(pl.col("delta") > 0).then(pl.col("delta")).otherwise(0.0).alias("gain"),
        pl.when(pl.col("delta") < 0).then(-pl.col("delta")).otherwise(0.0).alias("loss"),
    ]).with_columns([
        pl.col("gain").ewm_mean(alpha=1.0 / 14.0, adjust=False, min_samples=14).alias("avg_gain"),
        pl.col("loss").ewm_mean(alpha=1.0 / 14.0, adjust=False, min_samples=14).alias("avg_loss"),
    ]).with_columns([
        pl.when(pl.col("avg_loss") == 0.0)
        .then(100.0)
        .otherwise(100.0 - (100.0 / (1.0 + (pl.col("avg_gain") / pl.col("avg_loss")))))
        .alias("rsi_14")
    ])

    # 3. True Range, ATR-14 & ADX-14
    df = df.with_columns([
        pl.max_horizontal([
            pl.col("adj_high") - pl.col("adj_low"),
            (pl.col("adj_high") - pl.col("prev_close")).abs(),
            (pl.col("adj_low") - pl.col("prev_close")).abs(),
        ]).alias("tr"),
        (pl.col("adj_high") - pl.col("prev_high")).alias("up_move"),
        (pl.col("prev_low") - pl.col("adj_low")).alias("down_move"),
    ]).with_columns([
        pl.col("tr").ewm_mean(alpha=1.0 / 14.0, adjust=False, min_samples=14).alias("atr_14"),
        pl.when((pl.col("up_move") > pl.col("down_move")) & (pl.col("up_move") > 0))
        .then(pl.col("up_move"))
        .otherwise(0.0)
        .alias("plus_dm"),
        pl.when((pl.col("down_move") > pl.col("up_move")) & (pl.col("down_move") > 0))
        .then(pl.col("down_move"))
        .otherwise(0.0)
        .alias("minus_dm"),
    ]).with_columns([
        (100.0 * pl.col("plus_dm").ewm_mean(alpha=1.0 / 14.0, adjust=False, min_samples=14) / pl.col("atr_14")).alias("plus_di"),
        (100.0 * pl.col("minus_dm").ewm_mean(alpha=1.0 / 14.0, adjust=False, min_samples=14) / pl.col("atr_14")).alias("minus_di"),
    ]).with_columns([
        (
            100.0
            * (pl.col("plus_di") - pl.col("minus_di")).abs()
            / (pl.col("plus_di") + pl.col("minus_di"))
        ).alias("dx")
    ]).with_columns([
        pl.col("dx").ewm_mean(alpha=1.0 / 14.0, adjust=False, min_samples=14).alias("adx_14")
    ])

    # 4. On-Balance Volume (OBV)
    df = df.with_columns([
        pl.when(pl.col("adj_close") > pl.col("prev_close"))
        .then(pl.col("volume"))
        .when(pl.col("adj_close") < pl.col("prev_close"))
        .then(-pl.col("volume"))
        .otherwise(0)
        .cum_sum()
        .alias("obv")
    ])

    output_cols = [
        "trade_date", "sma_20", "sma_50", "sma_200", "ema_12", "ema_26",
        "rsi_14", "macd_line", "macd_signal", "macd_hist", "atr_14",
        "bb_upper", "bb_middle", "bb_lower", "adx_14", "obv",
    ]
    return df.select(output_cols)


def _clean_float(val: float | None, decimals: int = 4) -> float | None:
    if val is None or (isinstance(val, float) and (np.isnan(val) or np.isinf(val))):
        return None
    return round(float(val), decimals)


def refresh_company_technical_indicators(session: Session, company_id: int) -> int:
    rows = session.execute(
        text("""
            SELECT trade_date, adj_open, adj_high, adj_low, adj_close, volume
            FROM market.daily_ohlcv
            WHERE company_id = :cid
            ORDER BY trade_date ASC
        """),
        {"cid": company_id},
    ).all()

    if not rows:
        return 0

    raw_df = pl.DataFrame(
        [dict(r._mapping) for r in rows],
        schema={
            "trade_date": pl.Date,
            "adj_open": pl.Float64,
            "adj_high": pl.Float64,
            "adj_low": pl.Float64,
            "adj_close": pl.Float64,
            "volume": pl.Int64,
        },
    )

    ind_df = compute_technical_indicators_df(raw_df)
    now_ts = datetime.now(timezone.utc)
    upserted = 0

    for row in ind_df.iter_rows(named=True):
        session.execute(
            text("""
                INSERT INTO analytics.daily_indicators (
                    company_id, trade_date, sma_20, sma_50, sma_200,
                    ema_12, ema_26, rsi_14, macd_line, macd_signal, macd_hist,
                    atr_14, bb_upper, bb_middle, bb_lower, adx_14, obv,
                    formula_version, computed_at
                ) VALUES (
                    :cid, :trade_date, :sma_20, :sma_50, :sma_200,
                    :ema_12, :ema_26, :rsi_14, :macd_line, :macd_signal, :macd_hist,
                    :atr_14, :bb_upper, :bb_middle, :bb_lower, :adx_14, :obv,
                    :version, :computed_at
                )
                ON CONFLICT (company_id, trade_date) DO UPDATE SET
                    sma_20 = EXCLUDED.sma_20,
                    sma_50 = EXCLUDED.sma_50,
                    sma_200 = EXCLUDED.sma_200,
                    ema_12 = EXCLUDED.ema_12,
                    ema_26 = EXCLUDED.ema_26,
                    rsi_14 = EXCLUDED.rsi_14,
                    macd_line = EXCLUDED.macd_line,
                    macd_signal = EXCLUDED.macd_signal,
                    macd_hist = EXCLUDED.macd_hist,
                    atr_14 = EXCLUDED.atr_14,
                    bb_upper = EXCLUDED.bb_upper,
                    bb_middle = EXCLUDED.bb_middle,
                    bb_lower = EXCLUDED.bb_lower,
                    adx_14 = EXCLUDED.adx_14,
                    obv = EXCLUDED.obv,
                    formula_version = EXCLUDED.formula_version,
                    computed_at = EXCLUDED.computed_at
            """),
            {
                "cid": company_id,
                "trade_date": row["trade_date"],
                "sma_20": _clean_float(row["sma_20"]),
                "sma_50": _clean_float(row["sma_50"]),
                "sma_200": _clean_float(row["sma_200"]),
                "ema_12": _clean_float(row["ema_12"]),
                "ema_26": _clean_float(row["ema_26"]),
                "rsi_14": _clean_float(row["rsi_14"]),
                "macd_line": _clean_float(row["macd_line"]),
                "macd_signal": _clean_float(row["macd_signal"]),
                "macd_hist": _clean_float(row["macd_hist"]),
                "atr_14": _clean_float(row["atr_14"]),
                "bb_upper": _clean_float(row["bb_upper"]),
                "bb_middle": _clean_float(row["bb_middle"]),
                "bb_lower": _clean_float(row["bb_lower"]),
                "adx_14": _clean_float(row["adx_14"]),
                "obv": int(row["obv"]) if row["obv"] is not None else None,
                "version": FORMULA_VERSION,
                "computed_at": now_ts,
            },
        )
        upserted += 1

    return upserted