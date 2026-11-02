"""Unit tests for cluster_edge_delays.py."""

import numpy as np
import pytest

from cluster_edge_delays import canonical_edge_str, kmeans_1d_optimal


def test_canonical_edge_str() -> None:
    assert canonical_edge_str(2, 213) == "2_213"
    assert canonical_edge_str(213, 2) == "2_213"


def test_kmeans_1d_sparse_fallback() -> None:
    # Less than 5 samples -> BIP 152 fallback
    samples = [1.2, 1.5]
    res = kmeans_1d_optimal(samples, default_rtt_ms=1.0, default_p_high=0.375)
    assert res["d_high"] == 1.2
    assert res["d_low"] == 2.2
    assert res["p_high"] == 0.375
    assert res["d_eff"] == round(0.375 * 1.2 + 0.625 * 2.2, 4)


def test_kmeans_1d_two_distinct_clusters() -> None:
    # 8 samples clearly separated into [1.0, 1.2, 1.1, 0.9] and [10.0, 10.5, 9.8, 10.2]
    samples = [1.0, 1.2, 1.1, 0.9, 10.0, 10.5, 9.8, 10.2]
    res = kmeans_1d_optimal(samples, min_diff_ms=1.0)
    assert abs(res["d_high"] - 1.05) < 0.1
    assert abs(res["d_low"] - 10.125) < 0.1
    assert res["p_high"] == 0.5
    assert res["d_high"] < res["d_low"]
    assert res["d_high"] <= res["d_eff"] <= res["d_low"]


def test_kmeans_1d_unimodal_data() -> None:
    # All samples almost identical, difference < min_diff_ms
    samples = [2.0, 2.05, 2.02, 2.08, 2.01, 2.04]
    res = kmeans_1d_optimal(samples, min_diff_ms=1.0, default_rtt_ms=0.5)
    assert res["p_high"] == 1.0
    assert abs(res["d_high"] - 2.03) < 0.05
    assert res["d_low"] == round(res["d_high"] + 0.5, 4)
    assert res["d_eff"] == res["d_high"]
