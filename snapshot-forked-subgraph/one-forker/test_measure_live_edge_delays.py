"""Unit tests for measure_live_edge_delays.py."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import tempfile
import pytest

from measure_live_edge_delays import (
    ProbeLogReader,
    canonical_edge,
    canonical_edge_str,
    resolve_probe_log_path,
)


def test_canonical_edge() -> None:
    assert canonical_edge(10, 5) == (5, 10)
    assert canonical_edge(5, 10) == (5, 10)
    assert canonical_edge_str(10, 5) == "5_10"
    assert canonical_edge_str(5, 10) == "5_10"


def test_resolve_probe_log_path(tmp_path: Path) -> None:
    custom = tmp_path / "custom_probe.log"
    custom.touch()
    assert resolve_probe_log_path(0, custom) == custom

    # When custom is None, returns candidate
    res = resolve_probe_log_path(0, None)
    assert isinstance(res, Path)
    assert "txprobe_0.log" in res.name


def test_probe_log_reader_recv_block(tmp_path: Path) -> None:
    log_file = tmp_path / "txprobe_0.log"
    sample_lines = [
        "[1000000000100] RECV_BLOCK peer=10 addr=127.0.0.1:10010 type=CMPCTBLOCK hash=aaaabbbbcccc0001\n",
        "[1000000000200] RECV_BLOCK peer=20 addr=127.0.0.1:10020 type=HEADERS hash=aaaabbbbcccc0001\n",
        "[1000000000300] RECV_BLOCK peer=30 addr=127.0.0.1:10030 type=INV hash=aaaabbbbcccc0001\n",
        "[1000000000400] RECV_BLOCK peer=40 addr=127.0.0.1:10040 type=BLOCK hash=aaaabbbbcccc0001\n",
        "[1000000000500] RECV_BLOCK peer=50 type=CMPCTBLOCK hash=aaaabbbbcccc0001\n",
        "[1000000000600] RECV_BLOCK peer=10 addr=127.0.0.1:10010 type=CMPCTBLOCK hash=different_hash\n",
    ]
    log_file.write_text("".join(sample_lines), encoding="utf-8")

    peer_map = {50: 50}
    reader = ProbeLogReader(log_file, peer_map)
    reader.file_pos = 0  # read from beginning

    # Target specific block hash
    arrivals, detected_hash = reader.read_block_arrivals(target_hash="aaaabbbbcccc0001")
    assert len(arrivals) == 5
    assert arrivals[10] == 1000000000.1
    assert arrivals[20] == 1000000000.2
    assert arrivals[30] == 1000000000.3
    assert arrivals[40] == 1000000000.4
    assert arrivals[50] == 1000000000.5
    assert detected_hash is None

    # Incremental read without target hash
    with open(log_file, "a", encoding="utf-8") as f:
        f.write("[1000000000700] RECV_BLOCK peer=60 addr=127.0.0.1:10060 type=CMPCTBLOCK hash=newhash999\n")

    arrivals2, detected_hash2 = reader.read_block_arrivals()
    assert detected_hash2 == "newhash999"
    assert 60 in arrivals2
    assert arrivals2[60] == 1000000000.7


def test_probe_log_reader_port_map(tmp_path: Path) -> None:
    log_file = tmp_path / "txprobe_0.log"
    sample_lines = [
        "[1000000000100] RECV_BLOCK peer=960 addr=127.0.0.1:57376 type=CMPCTBLOCK hash=aaaabbbbcccc0002\n",
    ]
    log_file.write_text("".join(sample_lines), encoding="utf-8")

    port_map = {57376: 31}
    reader = ProbeLogReader(log_file, port_map=port_map, target_nodes={31})
    reader.file_pos = 0

    arrivals, _ = reader.read_block_arrivals(target_hash="aaaabbbbcccc0002")
    assert 31 in arrivals
    assert arrivals[31] == 1000000000.1


def test_cli_argument_defaults() -> None:
    from measure_live_edge_delays import build_parser

    parser = build_parser()

    args = parser.parse_args([])
    assert args.rounds == 18
    assert args.regtest is True
    assert args.groundtruth_delay is False
    assert args.probe_id == 0

    args_real = parser.parse_args(["--no-regtest", "--rounds", "18"])
    assert args_real.regtest is False
    assert args_real.rounds == 18

    args_gt = parser.parse_args(["--groundtruth-delay"])
    assert args_gt.groundtruth_delay is True
