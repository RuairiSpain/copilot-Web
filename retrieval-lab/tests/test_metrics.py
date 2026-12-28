import math

import pytest

from retrieval_lab import metrics as m

REL = {"a": 3, "b": 0, "c": 2, "d": 1}  # relevant (>=2): a, c


def test_precision_recall_f1_hand_computed():
    ranked = ["b", "a", "d", "c", "e"]
    assert m.precision_at_k(ranked, REL, 2) == 0.5          # a in top 2
    assert m.recall_at_k(ranked, REL, 2) == 0.5             # 1 of {a, c}
    assert m.precision_at_k(ranked, REL, 5) == pytest.approx(0.4)  # a, c
    assert m.recall_at_k(ranked, REL, 5) == 1.0
    assert m.f1(0.4, 1.0) == pytest.approx(2 * 0.4 / 1.4)


def test_mrr_and_hit_rate():
    assert m.mrr_at_k(["b", "a"], REL, 5) == 0.5
    assert m.mrr_at_k(["b", "d"], REL, 5) == 0.0
    assert m.hit_rate_at_k(["b", "d", "c"], REL, 2) == 0.0
    assert m.hit_rate_at_k(["b", "d", "c"], REL, 3) == 1.0


def test_graded_ndcg_hand_computed():
    ranked = ["c", "a", "d"]
    dcg = (2**2 - 1) / math.log2(2) + (2**3 - 1) / math.log2(3) + (2**1 - 1) / math.log2(4)
    idcg = (2**3 - 1) / math.log2(2) + (2**2 - 1) / math.log2(3) + (2**1 - 1) / math.log2(4)
    assert m.ndcg_at_k(ranked, REL, 3) == pytest.approx(dcg / idcg)
    assert m.ndcg_at_k(["a", "c", "d"], REL, 3) == pytest.approx(1.0)
    assert m.ndcg_at_k(["x"], {}, 3) == 0.0


def test_threshold_is_configurable():
    assert m.precision_at_k(["d"], REL, 1, threshold=1) == 1.0
    assert m.precision_at_k(["d"], REL, 1, threshold=2) == 0.0
