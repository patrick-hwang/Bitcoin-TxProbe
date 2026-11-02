"""Unit tests for locate_block_source.py."""

from pathlib import Path
import numpy as np
import pytest

from locate_block_source import (
    PropagationGraph,
    locate_source,
)


def test_propagation_graph_dijkstra() -> None:
    # 3-node line graph: 1 -- 2 -- 3
    adj = {
        1: [2],
        2: [1, 3],
        3: [2],
    }
    weights = {
        "1_2": 10.0,
        "2_3": 15.0,
    }
    graph = PropagationGraph(adj, weights)
    assert graph.get_delay_ms(1, 1) == 0.0
    assert graph.get_delay_ms(1, 2) == 10.0
    assert graph.get_delay_ms(1, 3) == 25.0
    assert graph.get_hop_distance(1, 3) == 2


def test_locate_source_exact_groundtruth() -> None:
    # 4-node diamond graph: 1 (source) -> 2, 3 -> 4
    # Delays: 1-2: 10ms, 1-3: 10ms, 2-4: 20ms, 3-4: 20ms
    adj = {
        1: [2, 3],
        2: [1, 4],
        3: [1, 4],
        4: [2, 3],
    }
    weights = {
        "1_2": 10.0,
        "1_3": 10.0,
        "2_4": 20.0,
        "3_4": 20.0,
    }
    graph = PropagationGraph(adj, weights)

    # Let block originate at node 1 at t=100.0 ms
    t0_true = 100.0
    arrivals = {
        1: t0_true,
        2: t0_true + 10.0,
        3: t0_true + 10.0,
    }
    unobs = {4}
    t_snap = 110.0

    res = locate_source(
        graph=graph,
        observed_arrivals_ms=arrivals,
        unobserved_nodes=unobs,
        t_snap_ms=t_snap,
        true_source=1,
        true_emit_time_ms=t0_true,
    )

    assert res.predicted_source == 1
    assert res.true_source_rank == 1
    assert res.top1_hit is True
    assert res.hop_error == 0
    assert abs(res.time_error_ms) < 1e-3


def test_locate_source_masked_seeder_resilience() -> None:
    # When node 1 is masked (absent from observed arrivals)
    adj = {
        1: [2, 3],
        2: [1, 4],
        3: [1, 4],
        4: [2, 3],
    }
    weights = {
        "1_2": 10.0,
        "1_3": 10.0,
        "2_4": 20.0,
        "3_4": 20.0,
    }
    graph = PropagationGraph(adj, weights)

    t0_true = 100.0
    # Node 1 is NOT in arrivals (masked)
    arrivals = {
        2: t0_true + 10.0,
        3: t0_true + 10.0,
    }
    unobs = {1, 4}
    t_snap = 110.0

    res = locate_source(
        graph=graph,
        observed_arrivals_ms=arrivals,
        unobserved_nodes=unobs,
        t_snap_ms=t_snap,
        true_source=1,
        true_emit_time_ms=t0_true,
        seeder_masked=True,
    )

    # Even though node 1 is completely unobserved, symmetry and backward wave projection
    # must identify node 1 as the epicenter (Rank #1)
    assert res.predicted_source == 1
    assert res.true_source_rank == 1
    assert res.top1_hit is True
