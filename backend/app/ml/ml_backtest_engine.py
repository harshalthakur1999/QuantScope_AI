import math
import numpy as np
import polars as pl
from sqlalchemy import text
from sqlalchemy.orm import Session

MODEL_VERSION = "logreg-l2-walkforward-v1.0"
ROUND_TRIP_COST_PCT = 0.0015  # 0.15% (STT + Exchange Charges + Stamp Duty + Slippage)


def _sigmoid(z: np.ndarray) -> np.ndarray:
    z_clipped = np.clip(z, -30.0, 30.0)
    return 1.0 / (1.0 + np.exp(-z_clipped))


def train_l2_logistic_regression(
    X: np.ndarray, y: np.ndarray, lr: float = 0.05, l2_reg: float = 0.1, epochs: int = 600
) -> tuple[np.ndarray, float, np.ndarray, np.ndarray]:
    """Trains an L2-regularized probabilistic classifier using vectorized gradient descent."""
    mean = X.mean(axis=0)
    std = X.std(axis=0)
    std = np.where(std < 1e-8, 1.0, std)
    X_norm = (X - mean) / std

    n_samples, n_features = X_norm.shape
    weights = np.zeros(n_features, dtype=np.float64)
    bias = 0.0

    for _ in range(epochs):
        logits = X_norm @ weights + bias
        preds = _sigmoid(logits)
        error = preds - y
        grad_w = (X_norm.T @ error) / n_samples + (l2_reg * weights) / n_samples
        grad_b = float(np.mean(error))
        weights -= lr * grad_w
        bias -= lr * grad_b

    return weights, bias, mean, std


def predict_proba(
    X: np.ndarray, weights: np.ndarray, bias: float, mean: np.ndarray, std: np.ndarray
) -> np.ndarray:
    X_norm = (X - mean) / std
    return _sigmoid(X_norm @ weights + bias)


def compute_roc_auc(y_true: np.ndarray, y_prob: np.ndarray) -> float:
    pos = y_prob[y_true == 1]
    neg = y_prob[y_true == 0]
    if len(pos) == 0 or len(neg) == 0:
        return 0.5
    wins = 0.0
    for p in pos:
        wins += float(np.sum(p > neg)) + 0.5 * float(np.sum(p == neg))
    return round(wins / (len(pos) * len(neg)), 4)


def build_feature_matrix(df: pl.DataFrame) -> pl.DataFrame:
    """Builds strictly backward-looking technical & volume features plus 5-day forward target."""
    df = df.sort("trade_date").with_columns([
        pl.col("adj_close").cast(pl.Float64),
        pl.col("volume").cast(pl.Float64),
        pl.col("rsi_14").cast(pl.Float64),
        pl.col("macd_hist").cast(pl.Float64),
        pl.col("atr_14").cast(pl.Float64),
        pl.col("sma_20").cast(pl.Float64),
        pl.col("sma_50").cast(pl.Float64),
    ])

    df = df.with_columns([
        ((pl.col("adj_close") / pl.col("adj_close").shift(5)) - 1.0).alias("ret_5d"),
        ((pl.col("adj_close") / pl.col("adj_close").shift(10)) - 1.0).alias("ret_10d"),
        ((pl.col("adj_close") / pl.col("adj_close").shift(20)) - 1.0).alias("ret_20d"),
        ((pl.col("rsi_14") - 50.0) / 50.0).alias("rsi_norm"),
        (pl.col("macd_hist") / pl.col("adj_close")).alias("macd_hist_pct"),
        (pl.col("atr_14") / pl.col("adj_close")).alias("atr_pct"),
        ((pl.col("adj_close") - pl.col("sma_20")) / pl.col("sma_20")).alias("dist_sma20"),
        ((pl.col("adj_close") - pl.col("sma_50")) / pl.col("sma_50")).alias("dist_sma50"),
        (
            (pl.col("volume") - pl.col("volume").rolling_mean(20))
            / pl.col("volume").rolling_std(20)
        ).alias("vol_zscore_20"),
        # 5-day forward return (used strictly for supervised labels & non-overlapping backtest)
        ((pl.col("adj_close").shift(-5) / pl.col("adj_close")) - 1.0).alias("fwd_ret_5d"),
    ])

    return df


def run_stock_ml_and_backtest(session: Session, symbol: str) -> dict:
    sym = symbol.strip().upper()
    company = session.execute(
        text("SELECT company_id, nse_symbol, company_name FROM core.companies WHERE nse_symbol = :sym"),
        {"sym": sym},
    ).first()

    if not company:
        raise ValueError(f"Symbol '{sym}' not found.")

    rows = session.execute(
        text("""
            SELECT o.trade_date, o.adj_close, o.volume,
                   i.rsi_14, i.macd_hist, i.atr_14, i.sma_20, i.sma_50
            FROM market.daily_ohlcv o
            JOIN analytics.daily_indicators i
              ON o.company_id = i.company_id AND o.trade_date = i.trade_date
            WHERE o.company_id = :cid
            ORDER BY o.trade_date ASC
        """),
        {"cid": company.company_id},
    ).all()

    if len(rows) < 120:
        raise ValueError(f"Insufficient history for ML evaluation ({len(rows)} rows; minimum 120 required).")

    raw_df = pl.DataFrame(
        [dict(r._mapping) for r in rows],
        schema={
            "trade_date": pl.Date,
            "adj_close": pl.Float64,
            "volume": pl.Float64,
            "rsi_14": pl.Float64,
            "macd_hist": pl.Float64,
            "atr_14": pl.Float64,
            "sma_20": pl.Float64,
            "sma_50": pl.Float64,
        },
    )

    feat_df = build_feature_matrix(raw_df)
    feature_cols = [
        "ret_5d", "ret_10d", "ret_20d", "rsi_norm",
        "macd_hist_pct", "atr_pct", "dist_sma20", "dist_sma50", "vol_zscore_20",
    ]

    # Latest row (today's live inference point where fwd_ret_5d is unknown)
    latest_valid = feat_df.drop_nulls(subset=feature_cols).tail(1)
    if latest_valid.is_empty():
        raise ValueError("Unable to compute latest feature vector.")

    # Historical labeled dataset (drop last 5 rows where fwd_ret_5d is null)
    labeled_df = feat_df.drop_nulls(subset=feature_cols + ["fwd_ret_5d"])
    X_all = labeled_df.select(feature_cols).to_numpy()
    fwd_returns = labeled_df["fwd_ret_5d"].to_numpy()
    y_all = (fwd_returns > 0.0).astype(np.float64)

    # Strict chronological 70/30 Out-of-Sample Walk-Forward Split
    split_idx = int(len(X_all) * 0.70)
    X_train, y_train = X_all[:split_idx], y_all[:split_idx]
    X_test, y_test = X_all[split_idx:], y_all[split_idx:]
    test_fwd_ret = fwd_returns[split_idx:]
    test_dates = labeled_df["trade_date"].to_list()[split_idx:]

    weights, bias, mean, std = train_l2_logistic_regression(X_train, y_train)
    test_probs = predict_proba(X_test, weights, bias, mean, std)
    test_preds = (test_probs >= 0.50).astype(np.float64)

    # Classification Metrics
    accuracy = float(np.mean(test_preds == y_test))
    tp = float(np.sum((test_preds == 1) & (y_test == 1)))
    fp = float(np.sum((test_preds == 1) & (y_test == 0)))
    fn = float(np.sum((test_preds == 0) & (y_test == 1)))
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    roc_auc = compute_roc_auc(y_test, test_probs)
    brier_score = float(np.mean((test_probs - y_test) ** 2))

    # Non-Overlapping 5-Day Walk-Forward Backtest (with 0.15% round-trip cost + slippage)
    step_indices = list(range(0, len(X_test), 5))
    strat_returns = []
    bench_returns = []
    equity_curve = [1.0]

    for idx in step_indices:
        b_ret = float(test_fwd_ret[idx])
        bench_returns.append(b_ret)
        if test_probs[idx] >= 0.55:
            s_ret = b_ret - ROUND_TRIP_COST_PCT
        else:
            s_ret = 0.0
        strat_returns.append(s_ret)
        equity_curve.append(equity_curve[-1] * (1.0 + s_ret))

    strat_cum_return_pct = (equity_curve[-1] - 1.0) * 100.0
    bench_cum = 1.0
    for r in bench_returns:
        bench_cum *= (1.0 + r)
    bench_cum_return_pct = (bench_cum - 1.0) * 100.0

    # Max Drawdown on Strategy Equity Curve
    peak = equity_curve[0]
    max_dd = 0.0
    for val in equity_curve:
        if val > peak:
            peak = val
        dd = (peak - val) / peak if peak > 0 else 0.0
        if dd > max_dd:
            max_dd = dd

    # Annualized Sharpe Ratio (50.4 five-day periods per 252-day year)
    if len(strat_returns) > 1 and np.std(strat_returns, ddof=1) > 1e-8:
        sharpe = (np.mean(strat_returns) / np.std(strat_returns, ddof=1)) * math.sqrt(252.0 / 5.0)
    else:
        sharpe = 0.0

    # Latest Live Probabilistic Inference & Anomaly Detection
    X_latest = latest_valid.select(feature_cols).to_numpy()
    latest_prob_up = float(predict_proba(X_latest, weights, bias, mean, std)[0])
    latest_row = latest_valid.row(0, named=True)
    vol_z = float(latest_row["vol_zscore_20"])
    ann_vol_est = float(latest_row["atr_pct"]) * math.sqrt(252.0) * 100.0

    if latest_prob_up >= 0.60:
        regime = "HIGH_POSITIVE_MOMENTUM_PROBABILITY"
    elif latest_prob_up <= 0.40:
        regime = "ELEVATED_DOWNSIDE_DRIFT_PROBABILITY"
    else:
        regime = "NEUTRAL_RANGE_BOUND_REGIME"

    # Top Feature Contributions for Explainability
    x_latest_norm = ((X_latest[0] - mean) / std)
    contribs = {
        feature_cols[i]: round(float(weights[i] * x_latest_norm[i]), 4)
        for i in range(len(feature_cols))
    }

    return {
        "symbol": company.nse_symbol,
        "company_name": company.company_name,
        "model_version": MODEL_VERSION,
        "disclaimer": "Probabilistic statistical research output only — not investment advice or trade signal.",
        "latest_inference": {
            "as_of_date": str(latest_row["trade_date"]),
            "prob_positive_5d_return": round(latest_prob_up, 4),
            "regime_classification": regime,
            "estimated_annualized_volatility_pct": round(ann_vol_est, 2),
            "volume_anomaly_zscore": round(vol_z, 2),
            "is_unusual_volume_activity": abs(vol_z) >= 2.0,
            "feature_log_odds_contributions": contribs,
        },
        "out_of_sample_validation": {
            "test_window": f"{test_dates[0]} to {test_dates[-1]}",
            "test_samples": len(X_test),
            "accuracy": round(accuracy, 4),
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1_score": round(f1, 4),
            "roc_auc": roc_auc,
            "brier_calibration_score": round(brier_score, 4),
        },
        "walk_forward_backtest": {
            "probability_threshold": 0.55,
            "round_trip_cost_and_slippage_pct": round(ROUND_TRIP_COST_PCT * 100.0, 2),
            "strategy_net_return_pct": round(strat_cum_return_pct, 2),
            "buy_and_hold_benchmark_pct": round(bench_cum_return_pct, 2),
            "annualized_sharpe_ratio": round(float(sharpe), 2),
            "max_drawdown_pct": round(max_dd * 100.0, 2),
        },
    }