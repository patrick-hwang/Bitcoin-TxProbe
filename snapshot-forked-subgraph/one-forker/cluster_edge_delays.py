#!/usr/bin/env python3
"""1D Optimal K-Means Clustering for Soft Expected Edge Delays (BIP 152).

Clusters empirical edge delay sample distributions D(u -> v) into two distinct modes:
1. High-bandwidth mode (C_high with mean d_high): Direct compact block relay (0.5 RTT).
2. Low-bandwidth mode (C_low with mean d_low): Headers / inv round-trip cycle (1.5 RTT).

Computes empirical high-bandwidth probability p(u -> v) and Soft Expected Delay:
    d_eff(u -> v) = p(u -> v) * d_high + (1 - p(u -> v)) * d_low

Outputs soft_edge_delays.json containing per-edge parameters and per-node averages.
"""

from __future__ import annotations

import argparse
import collections
import json
import logging
from pathlib import Path
import statistics
import sys
from typing import Any

import numpy as np

# Path setup
MODULE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = MODULE_DIR.parent.parent

for p in (MODULE_DIR, PROJECT_ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from config import (
    DEFAULT_RESULTS_DIR,
    DEFAULT_TOPOLOGY_PATH,
    load_topology,
)

def canonical_edge_str(u: int, v: int) -> str:
    return f"{min(u, v)}_{max(u, v)}"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("snapshot_fork.cluster_delays")

DEFAULT_INPUT_DELAYS = DEFAULT_RESULTS_DIR / "edge_delays_live_18rounds_probe_p2p.json"
DEFAULT_OUTPUT_SOFT_DELAYS = DEFAULT_RESULTS_DIR / "soft_edge_delays.json"


def kmeans_1d_optimal(
    samples: list[float] | np.ndarray,
    min_diff_ms: float = 0.5,
    default_rtt_ms: float = 0.75,
    default_p_high: float = 0.375,
) -> dict[str, float]:
    """Globally optimal 1D 2-means clustering using prefix sums.

    Finds the exact split index k* that maximizes the between-cluster sum of squares
    (equivalently minimizes within-cluster SSE). Guaranteed deterministic and O(N log N).

    Returns:
        d_high: Center of high-bandwidth cluster (lower delay)
        d_low: Center of low-bandwidth cluster (higher delay)
        p_high: Empirical probability of high-bandwidth mode
        d_eff: Soft expected delay = p_high * d_high + (1 - p_high) * d_low
    """
    arr = np.sort(np.asarray([x for x in samples if x > 0.04], dtype=float))
    n = len(arr)

    # Edge case: sparse observations (< 5 samples)
    if n < 5:
        d_h = float(arr[0]) if n > 0 else default_rtt_ms
        d_l = d_h + default_rtt_ms
        p_h = default_p_high
        d_eff = p_h * d_h + (1.0 - p_h) * d_l
        return {
            "d_high": round(d_h, 4),
            "d_low": round(d_l, 4),
            "p_high": round(p_h, 4),
            "d_eff": round(d_eff, 4),
        }

    # Vectorized prefix sums for O(N) evaluation across all N-1 partition points
    s1 = np.cumsum(arr)
    k_range = np.arange(1, n)
    sum1 = s1[:-1]
    sum2 = s1[-1] - sum1
    n1 = k_range
    n2 = n - k_range

    between_ss = (sum1**2) / n1 + (sum2**2) / n2
    best_k = int(np.argmax(between_ss)) + 1

    mu_h = float(sum1[best_k - 1] / best_k)
    mu_l = float(sum2[best_k - 1] / (n - best_k))

    # Unimodal check: if the two cluster centers are too close
    if (mu_l - mu_h) < min_diff_ms:
        mu_l = mu_h + default_rtt_ms
        p_h = 1.0
    else:
        p_h = float(best_k / n)

    d_eff = p_h * mu_h + (1.0 - p_h) * mu_l

    return {
        "d_high": round(mu_h, 4),
        "d_low": round(mu_l, 4),
        "p_high": round(p_h, 4),
        "d_eff": round(d_eff, 4),
    }


def cluster_all_edge_delays(
    input_delays_path: Path = DEFAULT_INPUT_DELAYS,
    topology_path: Path = DEFAULT_TOPOLOGY_PATH,
    out_path: Path = DEFAULT_OUTPUT_SOFT_DELAYS,
    min_diff_ms: float = 0.5,
    default_rtt_ms: float = 0.75,
) -> dict[str, Any]:
    """Process all graph edges, compute 1D K-Means, and export soft expected delays."""
    log.info("Loading measured live delays from %s", input_delays_path)
    with open(input_delays_path, "r", encoding="utf-8") as f:
        delay_data = json.load(f)

    log.info("Loading topology graph from %s", topology_path)
    adj = load_topology(topology_path)
    all_target_nodes = sorted(list(adj.keys()))

    edge_samples: dict[str, list[float]] = delay_data.get("edge_samples", {})
    fallback_min_delays: dict[str, float] = delay_data.get("edge_delays", {})

    log.info("Clustering %d edges using 1D Optimal 2-Means...", len(adj))

    edge_soft_delays: dict[str, dict[str, Any]] = {}
    node_edges: dict[int, list[dict[str, float]]] = collections.defaultdict(list)

    all_d_high: list[float] = []
    all_d_low: list[float] = []
    all_p_high: list[float] = []
    all_d_eff: list[float] = []

    # Iterate over all canonical undirected edges
    visited_edges: set[str] = set()
    for u in all_target_nodes:
        deg_u = len(adj.get(u, []))
        bip152_p_high = min(3.0 / max(deg_u, 1), 1.0)

        for v in adj.get(u, []):
            edge_key = canonical_edge_str(u, v)
            if edge_key in visited_edges:
                continue
            visited_edges.add(edge_key)

            samples = edge_samples.get(edge_key, [])
            if not samples and edge_key in fallback_min_delays:
                samples = [fallback_min_delays[edge_key]]

            res = kmeans_1d_optimal(
                samples=samples,
                min_diff_ms=min_diff_ms,
                default_rtt_ms=default_rtt_ms,
                default_p_high=bip152_p_high,
            )
            res["sample_count"] = len(samples)
            edge_soft_delays[edge_key] = res

            all_d_high.append(res["d_high"])
            all_d_low.append(res["d_low"])
            all_p_high.append(res["p_high"])
            all_d_eff.append(res["d_eff"])

            # Map to both endpoints for per-node analysis
            node_edges[u].append(res)
            node_edges[v].append(res)

    # Compute per-node aggregated averages
    node_averages: dict[str, dict[str, float]] = {}
    for nid, edges_res in sorted(node_edges.items()):
        node_averages[str(nid)] = {
            "degree": len(edges_res),
            "d_high_mean": round(statistics.mean(x["d_high"] for x in edges_res), 4),
            "d_low_mean": round(statistics.mean(x["d_low"] for x in edges_res), 4),
            "p_high_mean": round(statistics.mean(x["p_high"] for x in edges_res), 4),
            "d_eff_mean": round(statistics.mean(x["d_eff"] for x in edges_res), 4),
        }

    global_stats = {
        "total_edges": len(visited_edges),
        "d_high_median_ms": round(statistics.median(all_d_high), 4),
        "d_high_mean_ms": round(statistics.mean(all_d_high), 4),
        "d_low_median_ms": round(statistics.median(all_d_low), 4),
        "d_low_mean_ms": round(statistics.mean(all_d_low), 4),
        "p_high_median": round(statistics.median(all_p_high), 4),
        "p_high_mean": round(statistics.mean(all_p_high), 4),
        "d_eff_median_ms": round(statistics.median(all_d_eff), 4),
        "d_eff_mean_ms": round(statistics.mean(all_d_eff), 4),
    }

    output_data = {
        "metadata": {
            "description": "BIP 152 Soft Expected Delays via 1D Optimal 2-Means Clustering",
            "formula": "d_eff(u -> v) = p(u -> v) * d_high + (1 - p(u -> v)) * d_low",
            "source_file": str(input_delays_path),
            "min_diff_ms": min_diff_ms,
            "default_rtt_ms": default_rtt_ms,
        },
        "global_statistics": global_stats,
        "node_averages": node_averages,
        "edge_soft_delays": edge_soft_delays,
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(output_data, f, indent=2)

    log.info("Saved soft expected delays to %s", out_path)
    log.info(
        "Global Stats: d_high_median=%.2fms, d_low_median=%.2fms, p_high_mean=%.2f, d_eff_median=%.2fms",
        global_stats["d_high_median_ms"],
        global_stats["d_low_median_ms"],
        global_stats["p_high_mean"],
        global_stats["d_eff_median_ms"],
    )

    return output_data


def main() -> None:
    parser = argparse.ArgumentParser(description="1D Optimal K-Means for Soft Expected Delays")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT_DELAYS, help="Path to input delays JSON")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_SOFT_DELAYS, help="Path to output soft delays JSON")
    parser.add_argument("--topology", type=Path, default=DEFAULT_TOPOLOGY_PATH, help="Path to topology JSON")
    parser.add_argument("--min-diff", type=float, default=0.5, help="Minimum separation threshold for 2 clusters (ms)")
    parser.add_argument("--default-rtt", type=float, default=0.75, help="Default RTT when unimodal (ms)")

    args = parser.parse_args()
    cluster_all_edge_delays(
        input_delays_path=args.input,
        topology_path=args.topology,
        out_path=args.output,
        min_diff_ms=args.min_diff,
        default_rtt_ms=args.default_rtt,
    )


if __name__ == "__main__":
    main()
