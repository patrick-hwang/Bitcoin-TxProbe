"""Unit tests for multidimensional benchmark module."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

MODULE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = MODULE_DIR.parent.parent

for p in (MODULE_DIR, PROJECT_ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from benchmark_multidimensional import (
    perturb_topology,
    simulate_bip152_propagation,
    run_single_evaluation,
)
from locate_block_source import PropagationGraph


@pytest.fixture
def sample_adj() -> dict[int, list[int]]:
    return {
        1: [2, 3],
        2: [1, 3, 4],
        3: [1, 2, 4],
        4: [2, 3, 5],
        5: [4],
    }


def test_perturb_topology_drop(sample_adj: dict[int, list[int]]) -> None:
    perturbed = perturb_topology(sample_adj, drop_fraction=0.3, seed=42)
    # Check graph retains nodes
    assert set(perturbed.keys()) == set(sample_adj.keys())
    # Edge count should be lower
    orig_edges = sum(len(nbrs) for nbrs in sample_adj.values()) // 2
    pert_edges = sum(len(nbrs) for nbrs in perturbed.values()) // 2
    assert pert_edges < orig_edges


def test_perturb_topology_add(sample_adj: dict[int, list[int]]) -> None:
    perturbed = perturb_topology(sample_adj, add_fraction=0.3, seed=42)
    assert set(perturbed.keys()) == set(sample_adj.keys())
    orig_edges = sum(len(nbrs) for nbrs in sample_adj.values()) // 2
    pert_edges = sum(len(nbrs) for nbrs in perturbed.values()) // 2
    assert pert_edges > orig_edges


def test_simulate_bip152_propagation(sample_adj: dict[int, list[int]]) -> None:
    soft_delays = {
        "1_2": {"d_high": 1.0, "d_low": 5.0, "p_high": 0.5},
        "1_3": {"d_high": 1.0, "d_low": 5.0, "p_high": 0.5},
        "2_3": {"d_high": 1.0, "d_low": 5.0, "p_high": 0.5},
        "2_4": {"d_high": 1.0, "d_low": 5.0, "p_high": 0.5},
        "3_4": {"d_high": 1.0, "d_low": 5.0, "p_high": 0.5},
        "4_5": {"d_high": 1.0, "d_low": 5.0, "p_high": 0.5},
    }
    arrivals = simulate_bip152_propagation(sample_adj, source_node=1, soft_delays=soft_delays, seed=42)
    assert len(arrivals) == 5
    assert arrivals[1] == 0.0
    assert arrivals[5] > arrivals[4] > 0.0
