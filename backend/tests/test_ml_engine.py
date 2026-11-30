import numpy as np
from app.ml.ml_backtest_engine import compute_roc_auc, predict_proba, train_l2_logistic_regression


def test_l2_logistic_regression_learns_separable_signal():
    rng = np.random.default_rng(42)
    X = rng.normal(size=(200, 4))
    y = (X[:, 0] + 0.8 * X[:, 1] > 0.0).astype(np.float64)

    w, b, mean, std = train_l2_logistic_regression(X[:150], y[:150])
    probs = predict_proba(X[150:], w, b, mean, std)
    auc = compute_roc_auc(y[150:], probs)
    assert auc >= 0.85
    assert 0.0 <= float(probs.min()) <= float(probs.max()) <= 1.0