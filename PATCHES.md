# Bitcoin Core C++ Patches for TxProbe & Fork Attribution Probe

This document details all modifications made to Bitcoin Core in the `Bitcoin-TxProbe` fork. If rebasing onto a newer upstream release (e.g. Bitcoin Core v31.x, v32.x or master), use this specification to re-apply and verify each patch.

---

## 1. Network Capacity & Multi-Peer Scaling (`src/net.h`)

### File & Constants
- `src/net.h`:
  - `MAX_ADDNODE_CONNECTIONS`: Increased from `8` to `1100`.
  - `DEFAULT_MAX_PEER_CONNECTIONS`: Increased from `125` to `1200`.

### Purpose
In large-scale empirical experiments (e.g., 1,000 target nodes on RegTest or large Testnet4 vantage points), the Probe nodes (Node 0 and Node 1) must maintain persistent TCP/P2P sockets to all target nodes simultaneously. Unmodified Bitcoin Core caps manual `addnode` outbound connections to 8 and total peer connections to 125.

### Expected Behavior
- Probe node can successfully execute `addnode <target_ip:port> "add"` for >1,000 peers without encountering outbound connection exhaustion.

### Upstream Rebase Notes
- In modern Bitcoin Core (v28.x+), these constants are defined in `src/net.h` as static constants. Simply adjust the numerical limits.

---

## 2. Command-Line Arguments (`src/init.cpp`)

### File & Function
- `src/init.cpp` $\rightarrow$ `SetupServerArgs()`

### Added Arguments
```cpp
argsman.AddArg("-txprobelogfile=<filename>", 
               "Specify output log file for txprobe events (default: txprobe.log)", 
               ArgsManager::ALLOW_ANY, OptionsCategory::CONNECTION);
argsman.AddArg("-txprobedisableblockrelay", 
               "Disable all automatic block announcements (inv, headers, cmpctblock) for passive probe monitoring (default: 0, or 1 if -txprobelogfile is set)", 
               ArgsManager::ALLOW_ANY, OptionsCategory::CONNECTION);
```

### Purpose
Allows launching `bitcoind` with custom logging and pure passive listening mode enabled via standard configuration or command-line flags.

---

## 3. Passive Eavesdropping & Real-Time Event Logging (`src/net_processing.cpp`)

### File & Functions
- `src/net_processing.cpp`:
  - `TxProbeLog(const std::string& msg, std::chrono::microseconds time_received)`
  - `IsProbeBlockRelayDisabled()`
  - `PeerManagerImpl::NewPoWValidBlock()`
  - `PeerManagerImpl::ProcessMessage()`
  - `PeerManagerImpl::SendMessages()`
  - `PeerManagerImpl::ProcessGetBlockData()`

### Purpose
1. **Accurate Timestamping**: Record the exact microsecond arrival time of every block announcement (`INV`, `CMPCTBLOCK`, `HEADERS`, `BLOCK`) and `getdata` request directly at the network processing loop before any queue jitter or thread scheduling delays.
2. **Elimination of Self-Suppression (Passive Silent Probe)**:
   - When a probe receives a block from Node $u$, normal Bitcoin Core would immediately relay the header or compact block to Node $v$.
   - Node $v$, seeing the probe already has the block, would suppress its announcement to the probe.
   - Disabling block relay ensures the probe never speaks, so *every* peer announces the block as soon as they receive it, capturing the true uninhibited propagation wave.

### Log Format
```
[<timestamp_ms>] RECV_BLOCK peer=<id> addr=<ip:port> type=<INV|CMPCTBLOCK|HEADERS|BLOCK> hash=<hex_hash>
[<timestamp_ms>] received getdata (<size> invsz) peer=<id>
```

### Upstream Rebase Notes
- In `NewPoWValidBlock()`: Wrap the `m_connman.ForEachNode(...)` compact block announcement loop with `if (!IsProbeBlockRelayDisabled()) { ... }`.
- In `SendMessages()`: When `IsProbeBlockRelayDisabled()` is true, clear `peer.m_blocks_for_headers_relay` and `peer.m_blocks_for_inv_relay` without sending `INV` or `HEADERS`.
- In `ProcessMessage()`: Hook into `NetMsgType::INV`, `NetMsgType::CMPCTBLOCK`, `NetMsgType::HEADERS`, and `NetMsgType::BLOCK` handlers to invoke `TxProbeLog(...)`.

---

## 4. TxProbe Side-Channel Orphan RPC Methods (`src/rpc/mempool.cpp`, `src/rpc/net.cpp`, `src/net_processing.cpp`)

### Purpose
TxProbe reconstructs network topology by exploiting the handling of orphan transactions (transactions whose parents are missing from the peer's mempool). Specialized RPC commands allow the probe to inject orphan transactions and measure eviction/forwarding behavior across peers.

### Added RPC Commands
1. **`sendrawtransaction_orphan(hexstring, maxfeerate, maxburnamount, peer_ids)`**:
   - Submits a raw transaction directly to specific peer IDs bypassing normal broadcast.
2. **`sendinv_orphan(transactions, peer_ids)`**:
   - Sends targeted `inv` messages for transactions directly to a set of destination peer IDs.
3. **`sendtxs_orphan(source_set, sink_set, parent_txs, marker_txs, flooding_tx)`**:
   - Automates the 3-phase TxProbe packet sequence:
     1. Flooding transaction sent to sink set.
     2. Wait delay $\rightarrow$ Parent transactions sent to source set.
     3. Wait delay $\rightarrow$ Marker transactions sent to source set.
4. **`clearinv_probe()`**:
   - Clears active probe inventory caches in `PeerManager`.

### Upstream Rebase Notes
- Register RPC commands in `RegisterMempoolRPCCommands()` (`src/rpc/mempool.cpp`) and `RegisterNetRPCCommands()` (`src/rpc/net.cpp`).
- Implement helper dispatch methods in `PeerManagerImpl` (`src/net_processing.cpp` & `src/net_processing.h`).

---

## 5. Verification Checklist

To verify that the patches are working correctly on any built binary:
1. Start with `./build/bin/bitcoind -txprobelogfile=txprobe.log -txprobedisableblockrelay=1`.
2. Connect to peers: verify `addnode` allows >8 connections.
3. Trigger a block generation: verify `txprobe.log` records timestamped `RECV_BLOCK` lines.
4. Verify the probe node does NOT send out compact blocks or header announcements to connected peers.
5. In `bitcoin-cli`, run `help sendrawtransaction_orphan` and `help sendtxs_orphan` to verify RPC registration.
