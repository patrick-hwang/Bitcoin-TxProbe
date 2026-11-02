#!/usr/bin/env python3
"""Multidimensional Benchmark Suite for Block Source Localization.

Evaluates the robustness of Soft Expected Delays + MLE Source Localization across 4 key dimensions:
1. Source Diversity: Core Hub (Node 864), Leaf/Peripheral (Node 254), Bridge (Node 299), and Live Forker (Node 2).
2. Topology Resilience: Groundtruth G_GT, TxProbe Inferred G_inf, Edge Drop (5%, 10%, 20%), Edge Addition (5%, 10%).
3. Timestamp Monitoring Coverage: Sparse to dense observation (5%, 10%, 20%, 30%, 50%, 75%, 90%, 100%).
4. Clock Jitter & Network Skew: Gaussian timestamp noise sigma in {0ms, 2ms, 5ms, 10ms, 20ms}.

Also performs the fair ablation benchmark: Probe P2P + Soft Delays vs RPC + Soft Delays vs Raw Oracle.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
import logging
from pathlib import Path
import random
import sys
import time
from typing import Any, Sequence

import networkx as nx
import numpy as np
import scipy.sparse as sp
from scipy.sparse.csgraph import dijkstra

# Path setup
MODULE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = MODULE_DIR.parent.parent

for p in (MODULE_DIR, PROJECT_ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from config import (
    DEFAULT_INFERRED_TOPOLOGY_PATH,
    DEFAULT_RESULTS_DIR,
    DEFAULT_TOPOLOGY_PATH,
    load_topology,
)
from locate_block_source import (
    PropagationGraph,
    canonical_edge_str,
    load_delay_weights,
    locate_source,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("snapshot_fork.multidimensional_benchmark")

DEFAULT_SOFT_P2P_PATH = DEFAULT_RESULTS_DIR / "soft_edge_delays.json"
DEFAULT_SOFT_RPC_PATH = DEFAULT_RESULTS_DIR / "soft_edge_delays_oracle.json"
DEFAULT_RAW_RPC_PATH = DEFAULT_RESULTS_DIR / "edge_delays_live_18rounds_oracle.json"
DEFAULT_FORK_RUN_PATH = DEFAULT_RESULTS_DIR / "fork_subgraph_live_run_realtime_5ms.json"
DEFAULT_OUTPUT_BENCHMARK_PATH = DEFAULT_RESULTS_DIR / "multidimensional_benchmark_results.json"


def simulate_bip152_propagation(
    adj: dict[int, list[int]],
    source_node: int,
    soft_delays: dict[str, dict[str, float]],
    jitter_sigma_ms: float = 0.5,
    seed: int = 42,
) -> dict[int, float]:
    """Simulate stochastic BIP 152 block propagation from any arbitrary source node."""
    rng = np.random.default_rng(seed)
    nodes = sorted(list(adj.keys()))
    node_to_idx = {nid: idx for idx, nid in enumerate(nodes)}
    num_nodes = len(nodes)

    rows: list[int] = []
    cols: list[int] = []
    weights: list[float] = []

    for u, neighbors in adj.items():
        u_idx = node_to_idx[u]
        for v in neighbors:
            v_idx = node_to_idx[v]
            e_key = canonical_edge_str(u, v)
            stats = soft_delays.get(e_key, {})
            d_high = stats.get("d_high", 9.6)
            d_low = stats.get("d_low", 80.6)
            p_high = stats.get("p_high", 0.84)

            # Sample mode for this realization
            is_high = rng.random() < p_high
            base_d = d_high if is_high else d_low
            realized_d = max(0.1, base_d + rng.normal(0, jitter_sigma_ms))

            rows.append(u_idx)
            cols.append(v_idx)
            weights.append(realized_d)

    csr_mat = sp.csr_matrix((weights, (rows, cols)), shape=(num_nodes, num_nodes))
    s_idx = node_to_idx[source_node]
    dists = dijkstra(csgraph=csr_mat, directed=False, indices=s_idx)

    return {nodes[i]: float(dists[i]) for i in range(num_nodes)}


def perturb_topology(
    adj: dict[int, list[int]],
    drop_fraction: float = 0.0,
    add_fraction: float = 0.0,
    seed: int = 42,
) -> dict[int, list[int]]:
    """Perturb graph by randomly dropping or adding edges."""
    rng = random.Random(seed)
    edges = set()
    for u, nbrs in adj.items():
        for v in nbrs:
            if u < v:
                edges.add((u, v))
            elif v < u:
                edges.add((v, u))

    edge_list = sorted(list(edges))
    num_edges = len(edge_list)

    # 1. Edge drop (False Negatives)
    if drop_fraction > 0.0:
        k_drop = int(drop_fraction * num_edges)
        dropped = set(rng.sample(edge_list, k_drop))
        kept_edges = [e for e in edge_list if e not in dropped]
    else:
        kept_edges = list(edge_list)

    # 2. Edge add (False Positives)
    nodes = sorted(list(adj.keys()))
    existing = set(kept_edges)
    if add_fraction > 0.0:
        k_add = int(add_fraction * num_edges)
        added_count = 0
        attempts = 0
        while added_count < k_add and attempts < k_add * 20:
            attempts += 1
            u, v = rng.sample(nodes, 2)
            e = (min(u, v), max(u, v))
            if e not in existing:
                existing.add(e)
                kept_edges.append(e)
                added_count += 1

    # Reconstruct adjacency
    perturbed_adj: dict[int, set[int]] = {nid: set() for nid in nodes}
    for u, v in kept_edges:
        perturbed_adj[u].add(v)
        perturbed_adj[v].add(u)

    return {u: sorted(list(nbrs)) for u, nbrs in perturbed_adj.items()}


def run_single_evaluation(
    graph: PropagationGraph,
    all_arrivals_ms: dict[int, float],
    true_source: int,
    t_snap_ms: float,
    coverage_fraction: float = 0.20,
    monitoring_coverage: float = 1.0,
    clock_jitter_sigma_ms: float = 0.0,
    seeder_masked: bool = False,
    seed: int = 42,
) -> dict[str, Any]:
    """Run a single source localization evaluation under specific test conditions."""
    rng = np.random.default_rng(seed)
    all_nodes = sorted(list(all_arrivals_ms.keys()))
    num_total = len(all_nodes)

    # 1. Monitoring coverage: Select subset M of nodes that report timestamps to Probe
    if monitoring_coverage < 1.0:
        k_mon = max(10, int(monitoring_coverage * num_total))
        # Ensure true_source could be monitored unless masked
        monitored_nodes = set(rng.choice(all_nodes, size=k_mon, replace=False))
    else:
        monitored_nodes = set(all_nodes)

    # 2. Add clock jitter if specified
    reported_arrivals: dict[int, float] = {}
    for nid, t in all_arrivals_ms.items():
        if nid in monitored_nodes:
            jitter = rng.normal(0, clock_jitter_sigma_ms) if clock_jitter_sigma_ms > 0 else 0.0
            reported_arrivals[nid] = max(0.0, t + jitter)

    # 3. Partition into observed (O) and unobserved (U) relative to T_snap
    observed: dict[int, float] = {}
    unobserved: set[int] = set()

    for nid in monitored_nodes:
        t_arr = reported_arrivals[nid]
        if t_arr <= t_snap_ms:
            observed[nid] = t_arr
        else:
            unobserved.add(nid)

    if seeder_masked and true_source in observed:
        del observed[true_source]
        unobserved.add(true_source)

    if not observed:
        # Fallback: take earliest arrival
        earliest_nid = min(reported_arrivals.keys(), key=lambda x: reported_arrivals[x])
        observed[earliest_nid] = reported_arrivals[earliest_nid]
        unobserved.discard(earliest_nid)

    res = locate_source(
        graph=graph,
        observed_arrivals_ms=observed,
        unobserved_nodes=unobserved,
        t_snap_ms=t_snap_ms,
        true_source=true_source,
        seeder_masked=seeder_masked,
        target_block="Sim/Live",
        coverage_fraction=coverage_fraction,
    )

    return {
        "true_source": true_source,
        "predicted_source": res.predicted_source,
        "true_source_rank": res.true_source_rank,
        "top1_hit": res.top1_hit,
        "top3_hit": res.top3_hit,
        "top5_hit": res.top5_hit,
        "hop_error": res.hop_error,
        "num_observed": len(observed),
        "num_unobserved": len(unobserved),
        "inference_time_ms": res.inference_time_ms,
    }


def run_multidimensional_benchmarks(
    output_path: Path = DEFAULT_OUTPUT_BENCHMARK_PATH,
) -> dict[str, Any]:
    """Execute complete multidimensional evaluation suite."""
    log.info("Starting Multidimensional Benchmark Suite...")
    gt_adj = load_topology(DEFAULT_TOPOLOGY_PATH)
    inf_adj = load_topology(DEFAULT_INFERRED_TOPOLOGY_PATH)

    weights_p2p = load_delay_weights(DEFAULT_SOFT_P2P_PATH, use_soft_delays=True)
    weights_rpc_soft = load_delay_weights(DEFAULT_SOFT_RPC_PATH, use_soft_delays=True)
    weights_rpc_raw = load_delay_weights(DEFAULT_RAW_RPC_PATH, use_soft_delays=False)

    with open(DEFAULT_SOFT_P2P_PATH, "r", encoding="utf-8") as f:
        soft_p2p_data = json.load(f)["edge_soft_delays"]

    graph_gt_p2p = PropagationGraph(gt_adj, weights_p2p)
    graph_gt_rpc_soft = PropagationGraph(gt_adj, weights_rpc_soft)
    graph_gt_rpc_raw = PropagationGraph(gt_adj, weights_rpc_raw)
    graph_inf_p2p = PropagationGraph(inf_adj, weights_p2p)

    # Load live fork run for Node 2
    with open(DEFAULT_FORK_RUN_PATH, "r", encoding="utf-8") as f:
        fork_data = json.load(f)
    timings = fork_data["node_timings"]
    b1_hash = fork_data["fork_metadata"]["blocks"]["B1"]["block_hash"]
    live_b1_arrivals: dict[int, float] = {}
    for nid_str, info in timings.items():
        nid = int(nid_str)
        rec = info.get("block_received_at", {})
        if b1_hash in rec:
            live_b1_arrivals[nid] = rec[b1_hash]
    t_min = min(live_b1_arrivals.values())
    live_b1_rel_ms = {nid: (t - t_min) * 1000.0 for nid, t in live_b1_arrivals.items()}

    results_summary: dict[str, Any] = {}

    # =========================================================================
    # STEP 1: FAIR COMPARISON: P2P Soft Delays vs RPC Soft Delays vs RPC Raw
    # =========================================================================
    log.info("--- Step 1: Fair Comparison on Live Fork Data (Node 2) ---")
    coverages = [0.05, 0.10, 0.20, 0.30, 0.50, 0.80]
    sorted_nodes = sorted(live_b1_rel_ms.keys(), key=lambda x: live_b1_rel_ms[x])
    total_nodes = len(sorted_nodes)

    comparison_results = {"p2p_soft": [], "rpc_soft": [], "rpc_raw": []}

    for cov in coverages:
        k_obs = max(5, int(cov * total_nodes))
        t_snap = live_b1_rel_ms[sorted_nodes[k_obs - 1]]
        for mask in (False, True):
            for name, g in [
                ("p2p_soft", graph_gt_p2p),
                ("rpc_soft", graph_gt_rpc_soft),
                ("rpc_raw", graph_gt_rpc_raw),
            ]:
                r = run_single_evaluation(
                    graph=g,
                    all_arrivals_ms=live_b1_rel_ms,
                    true_source=2,
                    t_snap_ms=t_snap,
                    coverage_fraction=cov,
                    seeder_masked=mask,
                )
                comparison_results[name].append(r)

    def aggregate(res_list: list[dict[str, Any]]) -> dict[str, float]:
        tot = len(res_list)
        return {
            "top1_rate": round(sum(1 for r in res_list if r["top1_hit"]) / tot * 100, 2),
            "top3_rate": round(sum(1 for r in res_list if r["top3_hit"]) / tot * 100, 2),
            "avg_hop_error": round(sum(r["hop_error"] for r in res_list) / tot, 2),
            "masked_top1_rate": round(
                sum(1 for r in res_list if r["top1_hit"] and r["num_unobserved"] > 0) / tot * 100,
                2,
            ),
        }

    results_summary["step1_delay_source_comparison"] = {
        "p2p_soft_delays": aggregate(comparison_results["p2p_soft"]),
        "rpc_soft_delays": aggregate(comparison_results["rpc_soft"]),
        "rpc_raw_delays": aggregate(comparison_results["rpc_raw"]),
    }

    # =========================================================================
    # DIMENSION 1: Source Diversity (Hub vs Leaf vs Bridge vs Live Node 2)
    # =========================================================================
    log.info("--- Dimension 1: Source Diversity ---")
    source_candidates = {
        "live_forker_node_2": (2, live_b1_rel_ms),
        "core_hub_node_864": (
            864,
            simulate_bip152_propagation(gt_adj, 864, soft_p2p_data, seed=101),
        ),
        "leaf_node_254": (
            254,
            simulate_bip152_propagation(gt_adj, 254, soft_p2p_data, seed=102),
        ),
        "bridge_node_299": (
            299,
            simulate_bip152_propagation(gt_adj, 299, soft_p2p_data, seed=103),
        ),
    }

    dim1_results: dict[str, Any] = {}
    for label, (src_id, arrivals) in source_candidates.items():
        src_runs = []
        sorted_arr = sorted(arrivals.values())
        for cov in [0.05, 0.10, 0.20, 0.50]:
            k_obs = int(cov * len(sorted_arr))
            t_snap = sorted_arr[k_obs - 1]
            for mask in (False, True):
                r = run_single_evaluation(
                    graph=graph_gt_p2p,
                    all_arrivals_ms=arrivals,
                    true_source=src_id,
                    t_snap_ms=t_snap,
                    coverage_fraction=cov,
                    seeder_masked=mask,
                )
                src_runs.append(r)
        dim1_results[label] = aggregate(src_runs)

    results_summary["dimension_1_source_diversity"] = dim1_results

    # =========================================================================
    # DIMENSION 2: Topology Resilience (G_GT vs G_inf vs Perturbations)
    # =========================================================================
    log.info("--- Dimension 2: Topology Resilience ---")
    topo_scenarios = {
        "groundtruth_gt": graph_gt_p2p,
        "inferred_txprobe_inf": graph_inf_p2p,
        "drop_5pct_edges": PropagationGraph(
            perturb_topology(gt_adj, drop_fraction=0.05, seed=201), weights_p2p
        ),
        "drop_10pct_edges": PropagationGraph(
            perturb_topology(gt_adj, drop_fraction=0.10, seed=202), weights_p2p
        ),
        "drop_20pct_edges": PropagationGraph(
            perturb_topology(gt_adj, drop_fraction=0.20, seed=203), weights_p2p
        ),
        "add_5pct_false_edges": PropagationGraph(
            perturb_topology(gt_adj, add_fraction=0.05, seed=204), weights_p2p
        ),
        "add_10pct_false_edges": PropagationGraph(
            perturb_topology(gt_adj, add_fraction=0.10, seed=205), weights_p2p
        ),
    }

    dim2_results: dict[str, Any] = {}
    for topo_name, g in topo_scenarios.items():
        t_runs = []
        for cov in [0.05, 0.10, 0.20, 0.50]:
            k_obs = int(cov * total_nodes)
            t_snap = live_b1_rel_ms[sorted_nodes[k_obs - 1]]
            for mask in (False, True):
                r = run_single_evaluation(
                    graph=g,
                    all_arrivals_ms=live_b1_rel_ms,
                    true_source=2,
                    t_snap_ms=t_snap,
                    coverage_fraction=cov,
                    seeder_masked=mask,
                )
                t_runs.append(r)
        dim2_results[topo_name] = aggregate(t_runs)

    results_summary["dimension_2_topology_resilience"] = dim2_results

    # =========================================================================
    # DIMENSION 3: Timestamp Monitoring Coverage (5% to 100%)
    # =========================================================================
    log.info("--- Dimension 3: Timestamp Monitoring Coverage ---")
    monitoring_rates = [0.05, 0.10, 0.20, 0.30, 0.50, 0.75, 0.90, 1.00]
    dim3_results: dict[str, Any] = {}

    for m_rate in monitoring_rates:
        m_runs = []
        # Test across fixed snapshots (20% and 50% wave progress)
        for cov in [0.10, 0.20, 0.50]:
            k_obs = int(cov * total_nodes)
            t_snap = live_b1_rel_ms[sorted_nodes[k_obs - 1]]
            for mask in (False, True):
                for trial_seed in (301, 302, 303):
                    r = run_single_evaluation(
                        graph=graph_gt_p2p,
                        all_arrivals_ms=live_b1_rel_ms,
                        true_source=2,
                        t_snap_ms=t_snap,
                        coverage_fraction=cov,
                        monitoring_coverage=m_rate,
                        seeder_masked=mask,
                        seed=trial_seed,
                    )
                    m_runs.append(r)
        rate_key = f"monitor_{int(m_rate*100)}pct"
        dim3_results[rate_key] = aggregate(m_runs)

    results_summary["dimension_3_timestamp_monitoring_coverage"] = dim3_results

    # =========================================================================
    # DIMENSION 4: Clock Jitter & Network Skew (0ms to 20ms Gaussian Noise)
    # =========================================================================
    log.info("--- Dimension 4: Clock Jitter & Skew ---")
    jitter_sigmas = [0.0, 2.0, 5.0, 10.0, 20.0]
    dim4_results: dict[str, Any] = {}

    for sigma in jitter_sigmas:
        j_runs = []
        for cov in [0.05, 0.10, 0.20, 0.50]:
            k_obs = int(cov * total_nodes)
            t_snap = live_b1_rel_ms[sorted_nodes[k_obs - 1]]
            for mask in (False, True):
                for trial_seed in (401, 402, 403):
                    r = run_single_evaluation(
                        graph=graph_gt_p2p,
                        all_arrivals_ms=live_b1_rel_ms,
                        true_source=2,
                        t_snap_ms=t_snap,
                        coverage_fraction=cov,
                        clock_jitter_sigma_ms=sigma,
                        seeder_masked=mask,
                        seed=trial_seed,
                    )
                    j_runs.append(r)
        sigma_key = f"jitter_sigma_{int(sigma)}ms"
        dim4_results[sigma_key] = aggregate(j_runs)

    results_summary["dimension_4_clock_jitter_skew"] = dim4_results

    # Save to disk
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(results_summary, f, indent=2)

    log.info("Saved complete multidimensional benchmarks to %s", output_path)
    return results_summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Multidimensional Benchmark Suite")
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUTPUT_BENCHMARK_PATH,
        help="Output benchmark JSON path",
    )
    args = parser.parse_args()
    summary = run_multidimensional_benchmarks(args.out)
    print("\n=== MULTIDIMENSIONAL BENCHMARK COMPLETED SUCCESSFULLY ===")
    print(json.dumps(summary, indent=2))
