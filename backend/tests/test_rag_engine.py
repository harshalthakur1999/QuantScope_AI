import numpy as np
from app.rag.rag_engine import EMBEDDING_DIM, compute_384d_embedding


def test_384d_embedding_similarity_and_normalization():
    v1 = np.array(compute_384d_embedding("Jamnagar Giga Complex solar PV and battery energy storage capex"))
    v2 = np.array(compute_384d_embedding("Capital expenditure in solar PV and new energy battery storage"))
    v3 = np.array(compute_384d_embedding("Retail banking CASA deposits and net interest margin"))

    assert v1.shape == (EMBEDDING_DIM,)
    assert abs(float(np.linalg.norm(v1)) - 1.0) < 1e-5
    assert float(np.dot(v1, v2)) > float(np.dot(v1, v3))