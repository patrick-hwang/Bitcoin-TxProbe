#!/usr/bin/env python3
"""Block Source Localization Engine using Soft Expected Delays and Maximum Likelihood Estimation (MLE).

Locates the originating seed/forker node s* in a Bitcoin P2P network using:
1. Shortest propagation delay matrix tau(s, u) computed via SciPy Dijkstra.
2. Closed-form OLS estimation for block emission time t0*(s).
3. Normalized MLE loss function with causal right-censored penalty:
   L_norm(s) = (1 / |O|) * sum_{u in O} (T_obs(u) - [t0*(s) + tau(s, u)])^2
             + (lambda / |U|) * sum_{v in U} max(0, T_snap - [t0*(s) + tau(s, v)])^2
4. Candidate ranking and evaluation across early snapshot coverage fractions.
5. Seeder Masking Resilience: Blind localization when s_true is absent from O.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
import logging
from pathlib import Path
import statistics
import sys
import time
from typing import Any, Sequence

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
log = logging.getLogger("snapshot_fork.locate_source")

DEFAULT_SOFT_DELAYS_PATH = DEFAULT_RESULTS_DIR / "soft_edge_delays.json"
DEFAULT_ORACLE_DELAYS_PATH = DEFAULT_RESULTS_DIR / "edge_delays_live_18rounds_oracle.json"
DEFAULT_FORK_RUN_PATH = DEFAULT_RESULTS_DIR / "fork_subgraph_live_run_realtime_5ms.json"
DEFAULT_OUTPUT_LOCALIZATION_PATH = DEFAULT_RESULTS_DIR / "source_localization_comparison.json"


@dataclass
class CandidateScore:
    """Evaluation score for a candidate source node."""

    node_id: int
    rank: int
    loss: float
    observed_sse: float
    censored_penalty: float
    estimated_t0: float
    hop_distance_to_true_source: int = -1


@dataclass
class LocalizationResult:
    """Source localization inference result for a single snapshot state."""

    target_block: str
    coverage_fraction: float
    num_observed: int
    num_unobserved: int
    t_snap_ms: float
    seeder_masked: bool
    true_source: int
    predicted_source: int
    true_source_rank: int
    top1_hit: bool
    top3_hit: bool
    top5_hit: bool
    hop_error: int
    time_error_ms: float
    inference_time_ms: float
    top_candidates: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class PropagationGraph:
    """Manages distance matrices on the target network topology using SciPy CSR Dijkstra."""

    def __init__(
        self,
        adj: dict[int, list[int]],
        edge_weights: dict[str, float],
        default_weight_ms: float = 10.0,
    ) -> None:
        self.adj = adj
        self.nodes = sorted(list(adj.keys()))
        self.node_to_idx = {nid: idx for idx, nid in enumerate(self.nodes)}
        self.idx_to_node = {idx: nid for idx, nid in enumerate(self.nodes)}
        self.num_nodes = len(self.nodes)

        # Build CSR sparse adjacency matrix
        rows: list[int] = []
        cols: list[int] = []
        data: list[float] = []

        for u, neighbors in adj.items():
            u_idx = self.node_to_idx[u]
            for v in neighbors:
                v_idx = self.node_to_idx[v]
                e_key = canonical_edge_str(u, v)
                w = float(edge_weights.get(e_key, default_weight_ms))
                rows.append(u_idx)
                cols.append(v_idx)
                data.append(w)

        self.csr_mat = sp.csr_matrix(
            (data, (rows, cols)), shape=(self.num_nodes, self.num_nodes)
        )

        # Precompute all-pairs shortest propagation delays: tau(s, u) in ms
        t0 = time.perf_counter()
        self.dist_matrix = dijkstra(
            csgraph=self.csr_mat, directed=False, unweighted=False
        )
        t_elapsed = (time.perf_counter() - t0) * 1000.0
        log.info(
            "Computed 1000x1000 Dijkstra shortest delay matrix in %.2f ms", t_elapsed
        )

        # Precompute unweighted hop distance matrix for evaluation
        self.hop_matrix = dijkstra(csgraph=self.csr_mat, directed=False, unweighted=True)

    def get_delay_ms(self, source_node: int, target_node: int) -> float:
        """Return precomputed shortest propagation delay in ms."""
        s_idx = self.node_to_idx[source_node]
        t_idx = self.node_to_idx[target_node]
        return float(self.dist_matrix[s_idx, t_idx])

    def get_hop_distance(self, u: int, v: int) -> int:
        """Return shortest hop distance between u and v."""
        u_idx = self.node_to_idx[u]
        v_idx = self.node_to_idx[v]
        return int(self.hop_matrix[u_idx, v_idx])


def load_delay_weights(
    weights_path: Path, use_soft_delays: bool = True
) -> dict[str, float]:
    """Load edge delay dictionary from either soft_edge_delays.json or edge_delays JSON."""
    with open(weights_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    weights: dict[str, float] = {}
    if "edge_soft_delays" in data and use_soft_delays:
        # Load d_eff from soft delays
        for e_key, stats in data["edge_soft_delays"].items():
            weights[e_key] = float(stats["d_eff"])
    elif "edge_delays" in data:
        # Load empirical minimum delays
        for e_key, val in data["edge_delays"].items():
            weights[e_key] = float(val)
    else:
        raise ValueError(f"Unrecognized delay file format in {weights_path}")

    return weights


def locate_source(
    graph: PropagationGraph,
    observed_arrivals_ms: dict[int, float],
    unobserved_nodes: set[int],
    t_snap_ms: float,
    true_source: int = 2,
    true_emit_time_ms: float | None = None,
    seeder_masked: bool = False,
    target_block: str = "B1",
    coverage_fraction: float = 0.1,
    penalty_lambda: float = 1.0,
    top_k: int = 10,
) -> LocalizationResult:
    """Perform Maximum Likelihood Estimation to rank all candidate source nodes."""
    t_start = time.perf_counter()

    num_obs = len(observed_arrivals_ms)
    num_unobs = len(unobserved_nodes)

    if num_obs == 0:
        raise ValueError("Cannot perform source localization with 0 observed nodes.")

    obs_nodes = list(observed_arrivals_ms.keys())
    obs_indices = np.array([graph.node_to_idx[u] for u in obs_nodes], dtype=np.int32)
    obs_times = np.array([observed_arrivals_ms[u] for u in obs_nodes], dtype=np.float64)

    unobs_indices = (
        np.array([graph.node_to_idx[v] for v in unobserved_nodes], dtype=np.int32)
        if num_unobs > 0
        else np.array([], dtype=np.int32)
    )

    # Vectorized computation across all 1000 candidates
    # dist_matrix shape: (1000, 1000), rows=sources, cols=targets
    tau_obs = graph.dist_matrix[:, obs_indices]  # shape: (1000, |O|)

    # 1. Closed-form OLS for emission time t0*(s):
    # t0*(s) = (1 / |O|) * sum_{u in O} (T_obs(u) - tau(s, u))
    residuals_obs = obs_times - tau_obs  # shape: (1000, |O|)
    t0_star = np.mean(residuals_obs, axis=1)  # shape: (1000,)

    # 2. Observed SSE component (normalized):
    # SSE(s) = (1 / |O|) * sum (T_obs(u) - [t0*(s) + tau(s, u)])^2
    err_obs = residuals_obs - t0_star[:, np.newaxis]
    sse_norm = np.mean(err_obs**2, axis=1)  # shape: (1000,)

    # 3. Right-censored Penalty component (normalized):
    # Penalty(s) = (lambda / |U|) * sum max(0, T_snap - [t0*(s) + tau(s, v)])^2
    if num_unobs > 0:
        tau_unobs = graph.dist_matrix[:, unobs_indices]  # shape: (1000, |U|)
        pred_unobs = t0_star[:, np.newaxis] + tau_unobs
        violations = np.maximum(0.0, t_snap_ms - pred_unobs)
        penalty_norm = penalty_lambda * np.mean(violations**2, axis=1)
    else:
        penalty_norm = np.zeros(graph.num_nodes, dtype=np.float64)

    # 4. Total Normalized Loss
    total_loss = sse_norm + penalty_norm

    # 5. Rank all candidates
    sorted_order = np.argsort(total_loss)

    scores: list[CandidateScore] = []
    true_rank = -1

    for rank_0, idx in enumerate(sorted_order):
        nid = graph.idx_to_node[int(idx)]
        rank = rank_0 + 1
        hop_dist = graph.get_hop_distance(nid, true_source)

        if nid == true_source:
            true_rank = rank

        scores.append(
            CandidateScore(
                node_id=nid,
                rank=rank,
                loss=round(float(total_loss[idx]), 4),
                observed_sse=round(float(sse_norm[idx]), 4),
                censored_penalty=round(float(penalty_norm[idx]), 4),
                estimated_t0=round(float(t0_star[idx]), 4),
                hop_distance_to_true_source=hop_dist,
            )
        )

    pred_candidate = scores[0]
    t_inference_ms = (time.perf_counter() - t_start) * 1000.0

    time_err = (
        abs(pred_candidate.estimated_t0 - true_emit_time_ms)
        if true_emit_time_ms is not None
        else 0.0
    )

    top_candidates_dicts = [asdict(c) for c in scores[:top_k]]

    return LocalizationResult(
        target_block=target_block,
        coverage_fraction=coverage_fraction,
        num_observed=num_obs,
        num_unobserved=num_unobs,
        t_snap_ms=round(t_snap_ms, 3),
        seeder_masked=seeder_masked,
        true_source=true_source,
        predicted_source=pred_candidate.node_id,
        true_source_rank=true_rank,
        top1_hit=(pred_candidate.node_id == true_source),
        top3_hit=(true_rank <= 3),
        top5_hit=(true_rank <= 5),
        hop_error=pred_candidate.hop_distance_to_true_source,
        time_error_ms=round(time_err, 3),
        inference_time_ms=round(t_inference_ms, 3),
        top_candidates=top_candidates_dicts,
    )


def run_benchmark_on_fork_run(
    graph: PropagationGraph,
    fork_run_path: Path = DEFAULT_FORK_RUN_PATH,
    target_blocks: Sequence[str] = ("B1", "B3"),
    coverages: Sequence[float] = (0.05, 0.10, 0.20, 0.30, 0.50, 0.80),
    mask_seeder_options: Sequence[bool] = (False, True),
    true_source: int = 2,
    model_name: str = "Soft_Expected_Delays",
) -> list[LocalizationResult]:
    """Execute a comprehensive benchmark suite across multiple block snapshots and coverage slices."""
    with open(fork_run_path, "r", encoding="utf-8") as f:
        run_data = json.load(f)

    timings = run_data["node_timings"]
    fork_meta = run_data["fork_metadata"]

    results: list[LocalizationResult] = []

    for blk in target_blocks:
        blk_info = fork_meta["blocks"][blk]
        blk_hash = blk_info["block_hash"]
        true_emit_time_s = blk_info.get("time")

        # Extract all node arrival times for this block
        raw_arrivals: dict[int, float] = {}
        for nid_str, info in timings.items():
            nid = int(nid_str)
            rec = info.get("block_received_at", {})
            if blk_hash in rec:
                raw_arrivals[nid] = rec[blk_hash]

        if not raw_arrivals:
            log.warning("No arrivals found for block %s (hash %s)", blk, blk_hash)
            continue

        # Convert to relative milliseconds from the earliest arrival
        t_base = min(raw_arrivals.values())
        sorted_arrivals = sorted(raw_arrivals.items(), key=lambda x: x[1])
        total_nodes = len(sorted_arrivals)

        true_emit_rel_ms = (
            (true_emit_time_s - t_base) * 1000.0 if true_emit_time_s is not None else 0.0
        )

        for cov in coverages:
            k_obs = max(5, int(cov * total_nodes))
            obs_slice = sorted_arrivals[:k_obs]
            unobs_slice = sorted_arrivals[k_obs:]

            t_snap_abs = obs_slice[-1][1]
            t_snap_ms = (t_snap_abs - t_base) * 1000.0

            all_obs_dict = {nid: (t - t_base) * 1000.0 for nid, t in obs_slice}
            unobs_set = {nid for nid, _ in unobs_slice}

            for mask in mask_seeder_options:
                active_obs = dict(all_obs_dict)
                active_unobs = set(unobs_set)

                if mask and true_source in active_obs:
                    # Deliberately hide seeder from observed set (Blind Localization)
                    del active_obs[true_source]
                    active_unobs.add(true_source)

                res = locate_source(
                    graph=graph,
                    observed_arrivals_ms=active_obs,
                    unobserved_nodes=active_unobs,
                    t_snap_ms=t_snap_ms,
                    true_source=true_source,
                    true_emit_time_ms=true_emit_rel_ms,
                    seeder_masked=mask,
                    target_block=blk,
                    coverage_fraction=cov,
                )
                results.append(res)

    return results


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Source Localization Benchmark: Soft Delays vs Oracle Delays"
    )
    parser.add_argument(
        "--soft-delays",
        type=Path,
        default=DEFAULT_SOFT_DELAYS_PATH,
        help="Path to soft_edge_delays.json",
    )
    parser.add_argument(
        "--oracle-delays",
        type=Path,
        default=DEFAULT_ORACLE_DELAYS_PATH,
        help="Path to edge_delays_live_18rounds_oracle.json",
    )
    parser.add_argument(
        "--fork-run",
        type=Path,
        default=DEFAULT_FORK_RUN_PATH,
        help="Path to fork_subgraph_live_run.json",
    )
    parser.add_argument(
        "--topology",
        type=Path,
        default=DEFAULT_TOPOLOGY_PATH,
        help="Path to groundtruth_topology.json",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_LOCALIZATION_PATH,
        help="Output JSON summary path",
    )

    args = parser.parse_args()

    adj = load_topology(args.topology)

    log.info("=== 1. Benchmarking Model A: Soft Expected Delays (Probe P2P) ===")
    soft_weights = load_delay_weights(args.soft_delays, use_soft_delays=True)
    graph_soft = PropagationGraph(adj, soft_weights)
    results_soft = run_benchmark_on_fork_run(
        graph=graph_soft,
        fork_run_path=args.fork_run,
        model_name="Soft_Expected_Delays",
    )

    log.info("=== 2. Benchmarking Model B: Oracle Delays (RPC Groundtruth) ===")
    oracle_weights = load_delay_weights(args.oracle_delays, use_soft_delays=False)
    graph_oracle = PropagationGraph(adj, oracle_weights)
    results_oracle = run_benchmark_on_fork_run(
        graph=graph_oracle,
        fork_run_path=args.fork_run,
        model_name="Oracle_Delays",
    )

    # Format summary report
    summary = {
        "metadata": {
            "title": "Block Source Localization Performance: Soft Expected Delays vs Oracle Delays",
            "fork_run_file": str(args.fork_run),
            "true_forker_node": 2,
            "blocks_evaluated": ["B1", "B3"],
            "coverages_evaluated": [0.05, 0.10, 0.20, 0.30, 0.50, 0.80],
        },
        "model_soft_delays": [r.to_dict() for r in results_soft],
        "model_oracle_delays": [r.to_dict() for r in results_oracle],
    }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    log.info("Saved complete localization comparison to %s", args.output)


if __name__ == "__main__":
    main()
