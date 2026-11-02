#!/usr/bin/env python3
"""Standardized Live Block Propagation & Minimum Edge Delay Measurer.

Supports two operational environments:
1. RegTest Network (--regtest, default):
   - Actively selects random source nodes across rounds to mine new blocks.
   - Dual Delay Collection Options:
     * Ground Truth Oracle (--groundtruth-delay):
       Direct HTTP RPC polling (getbestblockhash) across all target nodes using
       a multi-process concurrency pool (<2ms polling cycle per worker).
     * Passive Probe P2P (--no-groundtruth-delay, default):
       Passively collects arrival timestamps via Probe's P2P socket (txprobe_{id}.log)
       monitoring incoming CMPCTBLOCK, HEADERS, INV, and BLOCK messages,
       and applies one-way propagation delay calibration:
         T_calib(u) = T_obs(u) - minping(u, Probe) / 2.
2. Real Network Mode (--no-regtest, Testnet4 / Mainnet):
   - Passively waits for newly broadcasted blocks to appear on the network.
   - Strictly uses Passive Probe P2P measurements (groundtruth_delay forced to False).

Default rounds: 18 rounds (--rounds 18).
Extracts empirical minimum edge delay across rounds:
  d(u, v) = min_{r, Delta_r > epsilon} |T_calib,r(u) - T_calib,r(v)|
Exports full delay matrix and comprehensive statistics to JSON.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
from dataclasses import dataclass
import json
import logging
import math
import multiprocessing as mp
import os
from pathlib import Path
import random
import re
import resource
import shutil
import statistics
import sys
import time
from typing import Any

# Increase file descriptor limit for concurrent HTTP RPC polling / sockets
soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
resource.setrlimit(resource.RLIMIT_NOFILE, (min(hard, 65535), hard))

import aiohttp

# Path setup
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
MODULE_DIR = Path(__file__).resolve().parent

for p in (MODULE_DIR, PROJECT_ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from config import (
    BASE_P2P_PORT,
    DEFAULT_REGTEST_DIR,
    DEFAULT_RESULTS_DIR,
    DEFAULT_TOPOLOGY_PATH,
    TOTAL_NODES,
    connect_network_topology,
    get_node_config,
    load_topology,
    parse_node_id,
    wait_for_topology_ready,
)
from txprobe.rpc.client import AsyncBitcoinRpc

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("snapshot_fork.measure_live_delays")

DEFAULT_MINING_ADDRESS = "bcrt1qq25myyqyfvfaug3ramvssxpna0zvpayy09t99j"

# Regex matching C++ TxProbeLog lines:
# Format: [1792425545932] RECV_BLOCK peer=83 addr=127.0.0.1:10083 type=CMPCTBLOCK hash=463a8771...
RE_RECV_BLOCK = re.compile(
    r"\[(\d+)\]\s+RECV_BLOCK\s+peer=(\d+)(?:\s+addr=([^\s]+))?\s+type=([^\s]+)\s+hash=([0-9a-zA-Z]+)"
)


def canonical_edge(u: int, v: int) -> tuple[int, int]:
    """Return canonical undirected edge tuple (min(u, v), max(u, v))."""
    return (u, v) if u < v else (v, u)


def canonical_edge_str(u: int, v: int) -> str:
    """Return canonical undirected edge string 'min_max'."""
    return f"{min(u, v)}_{max(u, v)}"


def resolve_probe_log_path(probe_id: int, custom_path: Path | None = None) -> Path:
    """Locate txprobe_{probe_id}.log across known standard locations."""
    if custom_path is not None:
        return Path(custom_path)

    candidates = [
        DEFAULT_REGTEST_DIR / f"bitcoin-{probe_id}" / f"txprobe_{probe_id}.log",
        PROJECT_ROOT / "txprobe" / f"txprobe_{probe_id}.log",
        PROJECT_ROOT / f"txprobe_{probe_id}.log",
        Path(f"txprobe_{probe_id}.log"),
    ]
    for c in candidates:
        if c.exists():
            return c
    return candidates[0]


def get_regtest_inbound_port_map(target_p2p_port: int = 10000) -> dict[int, int]:
    """Map client ephemeral TCP ports connecting to target_p2p_port to their bitcoind node IDs on Linux.

    Returns:
        dict[int, int]: mapping of ephemeral_port -> node_id (e.g. 57376 -> 31).
    """
    sport_to_node: dict[int, int] = {}
    if sys.platform != "linux":
        return sport_to_node

    try:
        import glob
        target_hex = f"0100007F:{target_p2p_port:04X}"
        pid_to_node: dict[int, int] = {}
        for p in glob.glob("/proc/[0-9]*/cmdline"):
            try:
                with open(p, "rb") as f:
                    cmd = f.read().decode("utf-8", errors="ignore")
                    m = re.search(r"[/\\]bitcoin-(\d+)(?:[/\s\0]|$)", cmd)
                    if m:
                        pid_to_node[int(p.split("/")[2])] = int(m.group(1))
            except Exception:
                pass

        if not pid_to_node:
            return sport_to_node

        inode_to_sport: dict[str, int] = {}
        for tcp_file in ("/proc/net/tcp", "/proc/net/tcp6"):
            if not os.path.exists(tcp_file):
                continue
            try:
                with open(tcp_file, "r") as f:
                    for line in f:
                        parts = line.strip().split()
                        if len(parts) >= 10 and ":" in parts[1]:
                            if parts[2].upper() == target_hex and parts[3] == "01":
                                sport = int(parts[1].split(":")[1], 16)
                                inode = parts[9]
                                inode_to_sport[inode] = sport
            except Exception:
                pass

        if not inode_to_sport:
            return sport_to_node

        for pid, nid in pid_to_node.items():
            if nid == 0:
                continue
            fd_dir = f"/proc/{pid}/fd"
            try:
                for fd in os.listdir(fd_dir):
                    try:
                        target = os.readlink(os.path.join(fd_dir, fd))
                        if target.startswith("socket:["):
                            inode = target[8:-1]
                            if inode in inode_to_sport:
                                sport = inode_to_sport[inode]
                                sport_to_node[sport] = nid
                    except Exception:
                        pass
            except Exception:
                pass
    except Exception as e:
        log.debug("Could not build regtest inbound port map: %s", e)

    return sport_to_node


async def fetch_probe_peer_map(
    probe_id: int = 0,
    regtest: bool = True,
    target_nodes: set[int] | None = None,
) -> tuple[dict[int, float], dict[int, int], dict[int, int]]:
    """Fetch minping RTT (in ms), peer_id -> node_id mapping, and sport -> node_id mapping from Probe node."""
    cfg = get_node_config(probe_id)
    rtt_map: dict[int, float] = {probe_id: 0.0}
    peer_map: dict[int, int] = {}
    sport_to_node = get_regtest_inbound_port_map(cfg.p2p_port) if regtest else {}

    try:
        async with AsyncBitcoinRpc("127.0.0.1", cfg.rpc_port, cfg.rpc_user, cfg.rpc_pass, timeout_sec=5.0) as rpc:
            peers = await rpc.call("getpeerinfo")
            for p in peers:
                addr = p.get("addr", "")
                pid = p.get("id")
                sport = int(addr.split(":")[-1]) if ":" in addr else None
                nid: int | None = None

                # Outbound connection to target node listening port (10002..11001)
                if sport is not None and (BASE_P2P_PORT + 2 <= sport <= BASE_P2P_PORT + TOTAL_NODES):
                    cand = sport - BASE_P2P_PORT
                    if target_nodes is None or cand in target_nodes:
                        nid = cand

                # Inbound connection from target node via ephemeral client port on RegTest
                if nid is None and sport is not None and sport in sport_to_node:
                    cand = sport_to_node[sport]
                    if target_nodes is None or cand in target_nodes:
                        nid = cand

                # Fallback parse_node_id
                if nid is None and addr:
                    try:
                        cand = parse_node_id(addr)
                        if target_nodes is not None and cand in target_nodes:
                            nid = cand
                        elif target_nodes is None and cand < TOTAL_NODES:
                            nid = cand
                    except Exception:
                        pass

                if pid is not None and nid is not None:
                    peer_map[pid] = nid

                minping_s = p.get("minping")
                if nid is not None:
                    ping_ms = None
                    if minping_s is not None and minping_s > 0:
                        ping_ms = float(minping_s) * 1000.0
                    elif "pingtime" in p and p["pingtime"] > 0:
                        ping_ms = float(p["pingtime"]) * 1000.0

                    if ping_ms is not None:
                        if nid not in rtt_map or ping_ms < rtt_map[nid]:
                            rtt_map[nid] = ping_ms
    except Exception as e:
        log.warning("Failed to fetch getpeerinfo from Probe %d: %s", probe_id, e)
    return rtt_map, peer_map, sport_to_node


class ProbeLogReader:
    """Monitors and parses RECV_BLOCK events from txprobe_{probe_id}.log."""

    def __init__(
        self,
        log_path: Path,
        peer_map: dict[int, int] | None = None,
        target_nodes: set[int] | None = None,
        port_map: dict[int, int] | None = None,
    ) -> None:
        self.log_path = Path(log_path)
        self.peer_map: dict[int, int] = dict(peer_map or {})
        self.target_nodes: set[int] | None = target_nodes
        self.port_map: dict[int, int] = dict(port_map or {})
        self.file_pos = 0
        if self.log_path.exists():
            self.file_pos = self.log_path.stat().st_size

    def update_peer_map(self, peer_map: dict[int, int]) -> None:
        self.peer_map.update(peer_map)

    def update_port_map(self, port_map: dict[int, int]) -> None:
        self.port_map.update(port_map)

    def seek_to_end(self) -> None:
        if self.log_path.exists():
            self.file_pos = self.log_path.stat().st_size

    def read_block_arrivals(
        self,
        target_hash: str | None = None,
    ) -> tuple[dict[int, float], str | None]:
        """Read newly appended RECV_BLOCK lines from file_pos.

        Returns:
            (arrivals, detected_hash):
                arrivals: dict mapping node_id -> earliest arrival timestamp (seconds epoch)
                detected_hash: first block hash observed if target_hash was None
        """
        arrivals: dict[int, float] = {}
        detected_hash: str | None = None

        if not self.log_path.exists():
            return arrivals, detected_hash

        try:
            with open(self.log_path, "r", encoding="utf-8", errors="replace") as f:
                f.seek(self.file_pos)
                lines = f.readlines()
                self.file_pos = f.tell()
        except Exception as e:
            log.warning("Error reading probe log %s: %s", self.log_path, e)
            return arrivals, detected_hash

        target_lower = target_hash.lower() if target_hash else None

        for line in lines:
            m = RE_RECV_BLOCK.search(line)
            if not m:
                continue

            ts_ms = int(m.group(1))
            pid = int(m.group(2))
            addr = m.group(3)
            bhash = m.group(5).lower()

            if target_lower is not None:
                if bhash != target_lower:
                    continue
            else:
                if detected_hash is None:
                    detected_hash = bhash
                elif bhash != detected_hash:
                    continue

            # Resolve node_id
            nid: int | None = None

            # 1. First check peer_map (maps both inbound and outbound peer IDs)
            if pid in self.peer_map:
                cand = self.peer_map[pid]
                if self.target_nodes is None or cand in self.target_nodes:
                    nid = cand

            # 2. Check outbound port from addr (10002..11001) or port_map
            if nid is None and addr and ":" in addr:
                try:
                    sport = int(addr.split(":")[-1])
                    if BASE_P2P_PORT + 2 <= sport <= BASE_P2P_PORT + TOTAL_NODES:
                        cand = sport - BASE_P2P_PORT
                        if self.target_nodes is None or cand in self.target_nodes:
                            nid = cand
                    elif sport in self.port_map:
                        cand = self.port_map[sport]
                        if self.target_nodes is None or cand in self.target_nodes:
                            nid = cand
                except Exception:
                    pass

            # 3. Fallback parse_node_id
            if nid is None and addr:
                try:
                    cand = parse_node_id(addr)
                    if self.target_nodes is not None and cand in self.target_nodes:
                        nid = cand
                    elif self.target_nodes is None and cand < TOTAL_NODES:
                        nid = cand
                except Exception:
                    pass

            if self.target_nodes and (nid is None or nid not in self.target_nodes):
                continue

            if nid is None:
                nid = pid

            # Earliest observation for this block wins
            if nid not in arrivals:
                arrivals[nid] = ts_ms / 1000.0

        return arrivals, detected_hash


# ==============================================================================
# Multi-Process Worker for Ground Truth Oracle Mode (HTTP RPC Polling)
# ==============================================================================


def worker_process_main(
    worker_id: int,
    node_ids: list[int],
    shared_timestamps: mp.Array,
    shared_tip: mp.Array,
    arm_event: mp.Event,
    stop_event: mp.Event,
    done_event: mp.Event,
    shutdown_event: mp.Event,
) -> None:
    """Worker process body: runs independent asyncio event loop polling its dedicated node partition."""
    try:
        resource.setrlimit(resource.RLIMIT_NOFILE, (65535, 65535))
    except Exception:
        pass

    async def worker_loop() -> None:
        connector = aiohttp.TCPConnector(limit=0, limit_per_host=0)
        timeout = aiohttp.ClientTimeout(total=2.0)
        auth_headers: dict[int, dict[str, str]] = {}
        urls: dict[int, str] = {}
        payloads: dict[int, dict[str, Any]] = {}

        for nid in node_ids:
            cfg = get_node_config(nid)
            auth_str = f"{cfg.rpc_user}:{cfg.rpc_pass}"
            auth_token = f"Basic {base64.b64encode(auth_str.encode()).decode()}"
            auth_headers[nid] = {
                "Authorization": auth_token,
                "Content-Type": "application/json",
            }
            urls[nid] = cfg.rpc_url
            payloads[nid] = {"jsonrpc": "1.0", "id": nid, "method": "getbestblockhash", "params": []}

        async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
            while not shutdown_event.is_set():
                while not arm_event.is_set() and not shutdown_event.is_set():
                    await asyncio.sleep(0.001)

                if shutdown_event.is_set():
                    break

                old_tip = shared_tip.value.decode("ascii")
                pending = set(node_ids)

                async def poll_single_node(nid: int) -> None:
                    url = urls[nid]
                    headers = auth_headers[nid]
                    payload = payloads[nid]

                    while nid in pending and not stop_event.is_set():
                        try:
                            async with session.post(url, json=payload, headers=headers) as resp:
                                if resp.status == 200:
                                    data = await resp.json()
                                    tip = data.get("result")
                                    if tip and tip != old_tip:
                                        shared_timestamps[nid] = time.time()
                                        pending.remove(nid)
                                        return
                        except Exception:
                            pass
                        await asyncio.sleep(0.002)

                await asyncio.gather(*[poll_single_node(nid) for nid in list(node_ids)])
                done_event.set()

                while arm_event.is_set() and not shutdown_event.is_set():
                    await asyncio.sleep(0.001)

    asyncio.run(worker_loop())


# ==============================================================================
# Main Measurement Pipeline
# ==============================================================================


def measure_live_edge_delays(
    num_rounds: int = 18,
    regtest: bool = True,
    groundtruth_delay: bool = False,
    num_workers: int = 20,
    topology_path: Path = DEFAULT_TOPOLOGY_PATH,
    out_path: Path | None = None,
    probe_id: int = 0,
    probe_log_path: Path | None = None,
    mining_address: str = DEFAULT_MINING_ADDRESS,
    epsilon_ms: float = 0.05,
    seed: int = 42,
    timeout_sec: float = 10.0,
    use_rtt: bool = True,
) -> dict[str, Any]:
    """Execute live block propagation edge delay measurement.

    Args:
        num_rounds: Number of measurement rounds (default: 18).
        regtest: True for RegTest local network (active mining), False for real network (passive waiting).
        groundtruth_delay: If True on RegTest, measures via HTTP RPC getbestblockhash Oracle.
                           If False, measures passively via Probe P2P socket log.
        num_workers: Number of concurrent worker processes for Oracle mode.
        topology_path: Path to groundtruth_topology.json or inferred topology.
        out_path: Destination path for output JSON.
        probe_id: Probe node ID used for RTT calibration and log reading.
        probe_log_path: Optional explicit path to txprobe_{probe_id}.log.
        mining_address: Bitcoin address to receive mined block reward in RegTest.
        epsilon_ms: Minimum arrival delta filter threshold in ms (default: 0.05).
        seed: Random seed for source node selection in RegTest.
        timeout_sec: Maximum wait time per round in seconds.
        use_rtt: Whether to apply RTT calibration T_calib = T_obs - minping/2.
    """
    if not regtest and groundtruth_delay:
        log.warning("Real network mode does not support groundtruth_delay RPC polling. Forcing groundtruth_delay=False.")
        groundtruth_delay = False

    resolved_log_path = resolve_probe_log_path(probe_id, probe_log_path)

    adj = load_topology(topology_path, symmetrize=True)
    all_target_nodes = sorted(adj.keys())
    total_nodes = len(all_target_nodes)

    all_edges: set[tuple[int, int]] = set()
    for u in all_target_nodes:
        for v in adj[u]:
            all_edges.add(canonical_edge(u, v))
    total_edges = len(all_edges)

    mode_label = "RegTest (Active Mining)" if regtest else "Real Network (Passive Wait)"
    source_label = "Ground Truth Oracle (HTTP RPC)" if groundtruth_delay else "Passive Probe P2P (Socket Logs)"

    log.info("================================================================================")
    log.info("STARTING LIVE EDGE DELAY MEASUREMENT")
    log.info("Mode: %s | Source: %s", mode_label, source_label)
    log.info("Target Nodes: %d | Graph Edges: %d | Rounds: %d", total_nodes, total_edges, num_rounds)
    log.info("Probe Node: %d | Probe Log: %s", probe_id, resolved_log_path)
    log.info("================================================================================")

    # 1. Fetch RTT and Peer Mapping from Probe
    rtt_map: dict[int, float] = {}
    peer_map: dict[int, int] = {}
    port_map: dict[int, int] = {}
    if regtest or use_rtt:
        log.info("Querying Probe %d getpeerinfo for RTT minping and peer mapping...", probe_id)
        rtt_map, peer_map, port_map = asyncio.run(
            fetch_probe_peer_map(probe_id, regtest=regtest, target_nodes=set(all_target_nodes))
        )
        valid_rtts = [v for k, v in rtt_map.items() if k != probe_id]
        if len(valid_rtts) >= min(50, total_nodes):
            log.info(
                "RTT compensation active (%d peers mapped, %d RTT entries): min=%.3fms, median=%.3fms, max=%.3fms",
                len(peer_map),
                len(valid_rtts),
                min(valid_rtts),
                statistics.median(valid_rtts),
                max(valid_rtts),
            )
        else:
            log.warning("Probe %d returned %d active target peers.", probe_id, len(valid_rtts))
            if regtest:
                log.info("RegTest detected with insufficient probe peers. Attempting automatic topology peering...")
                try:
                    asyncio.run(connect_network_topology(topology_path, (probe_id,)))
                    asyncio.run(wait_for_topology_ready(min_probe_peers=min(500, total_nodes), timeout_sec=30.0))
                    rtt_map, peer_map, port_map = asyncio.run(
                        fetch_probe_peer_map(probe_id, regtest=regtest, target_nodes=set(all_target_nodes))
                    )
                    valid_rtts = [v for k, v in rtt_map.items() if k != probe_id]
                    log.info("Peering established: %d peers connected to Probe %d.", len(valid_rtts), probe_id)
                except Exception as e:
                    log.warning("Automatic peering failed: %s", e)

    log_reader = ProbeLogReader(resolved_log_path, peer_map, target_nodes=set(all_target_nodes), port_map=port_map)

    # 2. Setup Oracle Worker Pool if groundtruth_delay is enabled
    oracle_workers: list[mp.Process] = []
    arm_events: list[mp.Event] = []
    stop_events: list[mp.Event] = []
    done_events: list[mp.Event] = []
    shutdown_event = mp.Event()
    shared_timestamps: mp.Array | None = None
    shared_tip: mp.Array | None = None
    actual_workers = 0

    if regtest and groundtruth_delay:
        actual_workers = min(num_workers, total_nodes, os.cpu_count() or 4)
        chunk_size = math.ceil(total_nodes / actual_workers)
        node_chunks = [all_target_nodes[i * chunk_size : (i + 1) * chunk_size] for i in range(actual_workers)]
        node_chunks = [c for c in node_chunks if c]
        actual_workers = len(node_chunks)

        shared_timestamps = mp.Array("d", max(all_target_nodes) + 2)
        shared_tip = mp.Array("c", 65)
        shared_tip.value = b"0" * 64

        arm_events = [mp.Event() for _ in range(actual_workers)]
        stop_events = [mp.Event() for _ in range(actual_workers)]
        done_events = [mp.Event() for _ in range(actual_workers)]

        for i in range(actual_workers):
            p = mp.Process(
                target=worker_process_main,
                args=(
                    i,
                    node_chunks[i],
                    shared_timestamps,
                    shared_tip,
                    arm_events[i],
                    stop_events[i],
                    done_events[i],
                    shutdown_event,
                ),
                daemon=True,
            )
            p.start()
            oracle_workers.append(p)
        time.sleep(0.3)
        log.info("Initialized %d Oracle worker processes monitoring %d nodes.", actual_workers, total_nodes)

    rng = random.Random(seed)
    source_nodes: list[int] = []
    if regtest:
        if total_nodes >= num_rounds:
            source_nodes = rng.sample(all_target_nodes, num_rounds)
        else:
            source_nodes = [rng.choice(all_target_nodes) for _ in range(num_rounds)]

    edge_observations: dict[str, list[float]] = {}
    round_telemetries: list[dict[str, Any]] = []

    t_start_all = time.time()

    async def execute_rounds() -> None:
        if regtest:
            for r_idx, src in enumerate(source_nodes):
                round_idx = r_idx + 1
                cfg_src = get_node_config(src)

                # Reset probe log reader to tail
                log_reader.seek_to_end()

                if groundtruth_delay and shared_timestamps and shared_tip:
                    for nid in all_target_nodes:
                        shared_timestamps[nid] = 0.0

                    async with AsyncBitcoinRpc("127.0.0.1", cfg_src.rpc_port, cfg_src.rpc_user, cfg_src.rpc_pass, timeout_sec=3.0) as rpc:
                        old_tip = await rpc.call("getbestblockhash")
                    shared_tip.value = old_tip.encode("ascii")

                    for i in range(actual_workers):
                        stop_events[i].clear()
                        done_events[i].clear()
                        arm_events[i].set()

                # Mine block on designated source node
                t_mine_start = time.time()
                async with AsyncBitcoinRpc("127.0.0.1", cfg_src.rpc_port, cfg_src.rpc_user, cfg_src.rpc_pass, timeout_sec=5.0) as rpc:
                    block_hashes = await rpc.call("generatetoaddress", 1, mining_address)
                new_hash = block_hashes[0]
                t_mined = time.time()
                mining_dur_ms = (t_mined - t_mine_start) * 1000.0

                arrival_times: dict[int, float] = {}

                if groundtruth_delay and shared_timestamps:
                    if shared_timestamps[src] == 0.0:
                        shared_timestamps[src] = t_mined

                    deadline = time.time() + timeout_sec
                    while not all(e.is_set() for e in done_events) and time.time() < deadline:
                        await asyncio.sleep(0.005)

                    for i in range(actual_workers):
                        stop_events[i].set()
                        arm_events[i].clear()

                    for nid in all_target_nodes:
                        t_val = shared_timestamps[nid]
                        if t_val > 0.0:
                            arrival_times[nid] = t_val
                else:
                    # Passive Probe P2P socket measurement
                    deadline = time.time() + timeout_sec
                    last_change_t = time.time()

                    while time.time() < deadline:
                        new_arr, _ = log_reader.read_block_arrivals(target_hash=new_hash)
                        if new_arr:
                            for nid, t_val in new_arr.items():
                                if nid not in arrival_times:
                                    arrival_times[nid] = t_val
                                    last_change_t = time.time()

                        if len(arrival_times) >= total_nodes:
                            break
                        if len(arrival_times) > 1 and (time.time() - last_change_t > 1.5):
                            break
                        await asyncio.sleep(0.01)

                    if src not in arrival_times:
                        arrival_times[src] = t_mined

                # Calibrate timestamps with RTT
                if use_rtt and rtt_map:
                    calibrated_times: dict[int, float] = {}
                    for nid, t_val in arrival_times.items():
                        rtt_sec = (rtt_map.get(nid, 0.0) / 1000.0) / 2.0
                        calibrated_times[nid] = t_val - rtt_sec
                else:
                    calibrated_times = arrival_times

                # Calculate edge deltas
                round_delays: dict[str, float] = {}
                for u, v in all_edges:
                    if u in calibrated_times and v in calibrated_times:
                        delta_ms = abs(calibrated_times[u] - calibrated_times[v]) * 1000.0
                        if delta_ms > epsilon_ms:
                            edge_key = canonical_edge_str(u, v)
                            round_delays[edge_key] = delta_ms
                            if edge_key not in edge_observations:
                                edge_observations[edge_key] = []
                            edge_observations[edge_key].append(delta_ms)

                total_dur_ms = (max(arrival_times.values()) - min(arrival_times.values())) * 1000.0 if arrival_times else 0.0

                telemetry = {
                    "round": round_idx,
                    "source_node": src,
                    "block_hash": new_hash,
                    "mining_duration_ms": round(mining_dur_ms, 2),
                    "nodes_reached": len(arrival_times),
                    "total_propagation_duration_ms": round(total_dur_ms, 2),
                    "observed_edges_count": len(round_delays),
                }
                round_telemetries.append(telemetry)

                log.info(
                    "Round %2d/%d [%s] | Src %4d | Reached: %4d/%d nodes in %5.1f ms | Edges: %4d/%d",
                    round_idx,
                    num_rounds,
                    "Oracle" if groundtruth_delay else "ProbeP2P",
                    src,
                    len(arrival_times),
                    total_nodes,
                    total_dur_ms,
                    len(round_delays),
                    total_edges,
                )
                await asyncio.sleep(0.05)
        else:
            # Real Network Passive Waiting Mode
            log.info("Listening passively for %d new blocks on the network...", num_rounds)
            seen_hashes: set[str] = set()
            round_idx = 0

            while round_idx < num_rounds:
                target_hash: str | None = None
                round_arrivals: dict[int, float] = {}
                poll_t0 = time.time()

                while target_hash is None:
                    arrivals, bhash = log_reader.read_block_arrivals()
                    if bhash and bhash not in seen_hashes:
                        target_hash = bhash
                        seen_hashes.add(target_hash)
                        round_arrivals.update(arrivals)
                        log.info("Detected new block announcement on network: %s", target_hash)
                        break
                    await asyncio.sleep(0.05)
                    if time.time() - poll_t0 > 30.0:
                        log.info("Waiting for next block from peers... (%d/%d collected so far)", round_idx, num_rounds)
                        poll_t0 = time.time()

                # Collect announcements for this block during 20s propagation window
                window_deadline = time.time() + 20.0
                last_change_t = time.time()
                while time.time() < window_deadline:
                    new_arr, _ = log_reader.read_block_arrivals(target_hash=target_hash)
                    if new_arr:
                        for nid, t_val in new_arr.items():
                            if nid not in round_arrivals:
                                round_arrivals[nid] = t_val
                                last_change_t = time.time()
                    if len(round_arrivals) >= total_nodes:
                        break
                    if time.time() - last_change_t > 5.0 and len(round_arrivals) > 5:
                        break
                    await asyncio.sleep(0.05)

                round_idx += 1

                if use_rtt and rtt_map:
                    calibrated_times = {
                        nid: t_val - ((rtt_map.get(nid, 0.0) / 1000.0) / 2.0)
                        for nid, t_val in round_arrivals.items()
                    }
                else:
                    calibrated_times = round_arrivals

                round_delays = {}
                for u, v in all_edges:
                    if u in calibrated_times and v in calibrated_times:
                        delta_ms = abs(calibrated_times[u] - calibrated_times[v]) * 1000.0
                        if delta_ms > epsilon_ms:
                            edge_key = canonical_edge_str(u, v)
                            round_delays[edge_key] = delta_ms
                            if edge_key not in edge_observations:
                                edge_observations[edge_key] = []
                            edge_observations[edge_key].append(delta_ms)

                total_dur_ms = (max(round_arrivals.values()) - min(round_arrivals.values())) * 1000.0 if round_arrivals else 0.0

                telemetry = {
                    "round": round_idx,
                    "source_node": None,
                    "block_hash": target_hash,
                    "mining_duration_ms": 0.0,
                    "nodes_reached": len(round_arrivals),
                    "total_propagation_duration_ms": round(total_dur_ms, 2),
                    "observed_edges_count": len(round_delays),
                }
                round_telemetries.append(telemetry)

                log.info(
                    "RealNet Round %2d/%d | Block %s | Reached: %d peers in %5.1f ms | Edges: %d/%d",
                    round_idx,
                    num_rounds,
                    target_hash[:16],
                    len(round_arrivals),
                    total_dur_ms,
                    len(round_delays),
                    total_edges,
                )

    try:
        asyncio.run(execute_rounds())
    finally:
        if oracle_workers:
            log.info("Shutting down %d Oracle worker processes...", len(oracle_workers))
            shutdown_event.set()
            for e in arm_events:
                e.set()
            for p in oracle_workers:
                p.join(timeout=1.0)
                if p.is_alive():
                    p.terminate()

    t_total_all = time.time() - t_start_all
    log.info("Completed %d live rounds in %.2f seconds.", num_rounds, t_total_all)

    # Compute d(u, v) = min_{r} Delta_r(u, v)
    edge_delays_min: dict[str, float] = {}
    for edge_key, obs_list in edge_observations.items():
        edge_delays_min[edge_key] = round(min(obs_list), 4)

    all_observed_mins = list(edge_delays_min.values())
    fallback_delay = round(statistics.median(all_observed_mins), 4) if all_observed_mins else 10.0

    unobserved_count = 0
    for edge in all_edges:
        edge_key = canonical_edge_str(edge[0], edge[1])
        if edge_key not in edge_delays_min:
            edge_delays_min[edge_key] = fallback_delay
            unobserved_count += 1

    stats = {
        "num_rounds": num_rounds,
        "mode": "regtest" if regtest else "real_network",
        "delay_source": "rpc_oracle" if groundtruth_delay else "probe_p2p_passive",
        "concurrency_workers": actual_workers if groundtruth_delay else 1,
        "total_topology_edges": total_edges,
        "edges_directly_observed": len(edge_observations),
        "edges_fallback_filled": unobserved_count,
        "coverage_percentage": round(len(edge_observations) / total_edges * 100.0, 2),
        "min_delay_ms": round(min(edge_delays_min.values()), 4) if edge_delays_min else 0.0,
        "mean_delay_ms": round(statistics.mean(edge_delays_min.values()), 4) if edge_delays_min else 0.0,
        "median_delay_ms": round(statistics.median(edge_delays_min.values()), 4) if edge_delays_min else 0.0,
        "max_delay_ms": round(max(edge_delays_min.values()), 4) if edge_delays_min else 0.0,
        "fallback_default_delay_ms": fallback_delay,
        "total_measurement_time_sec": round(t_total_all, 2),
    }

    valid_rtts = [v for k, v in rtt_map.items() if k != probe_id] if rtt_map else []
    result_data = {
        "metadata": {
            "mode": "regtest" if regtest else "real_network",
            "delay_source": "rpc_oracle" if groundtruth_delay else "probe_p2p_passive",
            "num_rounds": num_rounds,
            "probe_id": probe_id,
            "probe_log": str(resolved_log_path),
            "rtt_compensation_enabled": bool(use_rtt and rtt_map),
            "formula": (
                f"Delta_r(u, v) = |(T_r(u) - RTT(u)/2) - (T_r(v) - RTT(v)/2)| > {epsilon_ms} ms; d(u, v) = min_r Delta_r(u, v)"
                if (use_rtt and rtt_map)
                else f"Delta_r(u, v) = |T_r(u) - T_r(v)| > {epsilon_ms} ms; d(u, v) = min_r Delta_r(u, v)"
            ),
            "unit": "milliseconds",
            "source_nodes": source_nodes,
            "epsilon_ms": epsilon_ms,
            "concurrency_workers": actual_workers if groundtruth_delay else 1,
            "rtt_statistics_ms": {
                "nodes_count": len(valid_rtts),
                "min_ms": round(min(valid_rtts), 4) if valid_rtts else 0.0,
                "median_ms": round(statistics.median(valid_rtts), 4) if valid_rtts else 0.0,
                "mean_ms": round(statistics.mean(valid_rtts), 4) if valid_rtts else 0.0,
                "max_ms": round(max(valid_rtts), 4) if valid_rtts else 0.0,
            } if valid_rtts else None,
        },
        "statistics": stats,
        "rounds": round_telemetries,
        "edge_delays": edge_delays_min,
        "edge_samples": {k: [round(x, 4) for x in v] for k, v in edge_observations.items()},
    }

    if out_path is None:
        source_suffix = "oracle" if groundtruth_delay else "probe_p2p"
        mode_prefix = "edge_delays_live" if regtest else "edge_delays_realnet"
        out_path = DEFAULT_RESULTS_DIR / f"{mode_prefix}_{num_rounds}rounds_{source_suffix}.json"

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result_data, f, indent=2)

    # Save to alias link_latencies.json
    alias_path = out_path.parent / "link_latencies.json"
    with open(alias_path, "w", encoding="utf-8") as f:
        json.dump(result_data, f, indent=2)

    log.info("Saved %d edge delays to %s (and alias %s)", len(edge_delays_min), out_path, alias_path)
    log.info(
        "Final Delay Statistics: coverage=%.1f%%, min=%.2fms, mean=%.2fms, median=%.2fms, max=%.2fms",
        stats["coverage_percentage"],
        stats["min_delay_ms"],
        stats["mean_delay_ms"],
        stats["median_delay_ms"],
        stats["max_delay_ms"],
    )

    return result_data


def build_parser() -> argparse.ArgumentParser:
    """Build and return argument parser for measure_live_edge_delays CLI."""
    parser = argparse.ArgumentParser(
        description="Standardized Live Block Propagation Delay Measurer (RegTest & Real Network)"
    )
    parser.add_argument("--rounds", type=int, default=18, help="Number of propagation rounds (default: 18)")
    parser.add_argument("--regtest", dest="regtest", action="store_true", default=True, help="Run in RegTest mode with active mining (default)")
    parser.add_argument("--no-regtest", dest="regtest", action="store_false", help="Run in Real Network mode (passive monitoring)")
    parser.add_argument(
        "--groundtruth-delay",
        dest="groundtruth_delay",
        action="store_true",
        default=False,
        help="Use HTTP RPC getbestblockhash Oracle polling across all nodes (RegTest only)",
    )
    parser.add_argument(
        "--no-groundtruth-delay",
        dest="groundtruth_delay",
        action="store_false",
        help="Use passive Probe P2P socket log measurements (default)",
    )
    parser.add_argument("--workers", type=int, default=20, help="Number of concurrent worker processes for Oracle mode (default: 20)")
    parser.add_argument("--topology", type=Path, default=DEFAULT_TOPOLOGY_PATH, help="Path to topology adjacency JSON")
    parser.add_argument("--out", type=Path, default=None, help="Output JSON path")
    parser.add_argument("--probe-id", type=int, default=0, help="Probe node ID for RTT minping querying and log reading (default: 0)")
    parser.add_argument("--probe-log", type=Path, default=None, help="Path to txprobe_{id}.log")
    parser.add_argument("--epsilon-ms", type=float, default=0.05, help="Minimum non-zero delta filter threshold (default: 0.05 ms)")
    parser.add_argument("--seed", type=int, default=42, help="Random seed for source selection (default: 42)")
    parser.add_argument("--no-rtt", dest="use_rtt", action="store_false", help="Disable RTT latency compensation")
    parser.add_argument("--timeout-sec", type=float, default=10.0, help="Timeout per round in seconds (default: 10.0)")
    parser.set_defaults(regtest=True, groundtruth_delay=False, use_rtt=True)
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    measure_live_edge_delays(
        num_rounds=args.rounds,
        regtest=args.regtest,
        groundtruth_delay=args.groundtruth_delay,
        num_workers=args.workers,
        topology_path=args.topology,
        out_path=args.out,
        probe_id=args.probe_id,
        probe_log_path=args.probe_log,
        epsilon_ms=args.epsilon_ms,
        seed=args.seed,
        timeout_sec=args.timeout_sec,
        use_rtt=args.use_rtt,
    )


if __name__ == "__main__":
    main()
