# THIẾT KẾ ĐẶC TẢ PIPELINE ĐO ĐẠC ĐỘ TRỄ LIÊN KẾT MẠNG P2P BITCOIN
## (Live Edge Delay Measurement Pipeline Design: RegTest & Real Network Modes)

---

### 1. Tổng quan & Mục tiêu Thiết kế

Pipeline đo đạc độ trễ liên kết (`measure_live_edge_delays.py`) đóng vai trò then chốt trong hệ thống định vị nguồn phát tán block phân nhánh (Blockchain Fork Attribution & Source Localization). Để thuật toán suy diễn thời gian ngược (Maximum Likelihood Estimation - MLE với Trọng số Kỳ vọng Mềm Soft Expected Delays) đạt độ chính xác tối ưu (Top-1 Accuracy), ma trận độ trễ cạnh $d(u, v)$ và ma trận khoảng cách ngắn nhất $\hat{\tau}(s, u)$ phải phản ánh trung thực đặc tính truyền thông vật lý và tầng ứng dụng của giao thức Bitcoin Core P2P.

Tài liệu này đặc tả kiến trúc chuẩn hóa của pipeline đo đạc độ trễ thực nghiệm, hỗ trợ linh hoạt cả hai môi trường:
1. **Môi trường Giả lập Thử nghiệm (Bitcoin RegTest Network)**: Cụm 1.000 target nodes + 2 probe nodes độc lập.
2. **Môi trường Mạng Thực tế (Real Network - Bitcoin Testnet4 / Mainnet)**: Trạm giám sát Probe đặt ngoài Internet, lắng nghe thụ động các block xuất hiện trên mạng thực.

---

### 2. So sánh Pipeline Hiện tại vs Pipeline Chuẩn hóa

| Tiêu chí | Pipeline Cũ (`measure_live_edge_delays.py`) | Pipeline Chuẩn hóa Mới |
| :--- | :--- | :--- |
| **Môi trường hỗ trợ** | Cố định chỉ chạy trên RegTest (hardcoded local RPC) | Hỗ trợ 2 chế độ: `--regtest` (mặc định) và `--no-regtest` (Real Net) |
| **Cơ chế phát sinh Block** | Luôn ép gọi RPC `generatetoaddress` tại node nguồn ngẫu nhiên | - RegTest: Tự động kích hoạt đào block ngẫu nhiên.<br>- Real Net: Lắng nghe thụ động block mới xuất hiện tự nhiên trên mạng. |
| **Thu thập Timestamp** | Chỉ có 1 cơ chế: Polling HTTP RPC `getbestblockhash` trên 1.000 node | **2 cơ chế đo độc lập**: <br>1. *RPC Ground Truth Oracle*: Polling HTTP RPC.<br>2. *Probe P2P Passive Monitor*: Đọc trực tiếp từ log P2P socket của Probe. |
| **Hiệu chỉnh RTT** | Tùy chọn trừ RTT/2 trên timestamp RPC | Chuẩn hóa hiệu chỉnh $T_{\text{calib}}(u) = T_{\text{obs}}(u) - \frac{\text{minping}(u, \text{Probe})}{2}$ cho P2P Probe |
| **Số vòng đo mặc định** | 100 vòng (tiêu tốn tài nguyên và thời gian dài) | **18 vòng** (`--rounds 18`), tối ưu hóa thời gian và độ bao phủ đồ thị |
| **Tương thích Thực tế** | Không thể chạy trên Testnet/Mainnet vì không có quyền RPC vào các node | Hoàn toàn tương thích môi trường thực tế thông qua chế độ P2P Passive |

---

### 3. Hai Chế độ Vận hành (Operating Modes)

Pipeline được điều khiển qua cờ dòng lệnh `--regtest` / `--no-regtest`.

```
                        ┌─────────────────────────────────┐
                        │   measure_live_edge_delays.py   │
                        └────────────────┬────────────────┘
                                         │
                 ┌───────────────────────┴───────────────────────┐
                 ▼                                               ▼
     [Chế độ: --regtest (Mặc định)]                 [Chế độ: --no-regtest (Real Net)]
     ├── Cụm mạng RegTest 1.000 node               ├── Mạng Bitcoin Testnet4 / Mainnet
     ├── Chọn ngẫu nhiên node s_r đào block        ├── Chờ thụ động block mới xuất hiện
     ├── Hỗ trợ 2 phương thức:                     └── BẮT BUỘC dùng Probe P2P Passive:
     │   ├── --groundtruth-delay (RPC Oracle)          (groundtruth_delay == False)
     │   └── --no-groundtruth-delay (Probe P2P)        Lắng nghe CMPCTBLOCK, HEADERS, INV, BLOCK
     └── Chạy đủ 18 vòng đo ngẫu nhiên             └── Thu thập dữ liệu qua 18 block thực tế
```

#### 3.1. Chế độ RegTest (`regtest == True`)
- **Mục đích**: Nghiên cứu thực nghiệm, đánh giá độ chính xác, benchmark so sánh giữa Ground Truth Oracle và cơ chế đo đạc thực tế qua P2P.
- **Quy trình thực thi**:
  1. Nạp tô-pô mạng mục tiêu từ `groundtruth_topology.json` (hoặc đồ thị suy diễn `full_inferred_topology.json`).
  2. Với mỗi vòng đo $r \in [1, R]$ (mặc định $R = 18$):
     - Chọn ngẫu nhiên một node $s_r \in V_{\text{target}}$ làm node nguồn phát tán khối.
     - Kiểm tra và ghi nhận hash đỉnh chuỗi hiện tại ($tip_{\text{old}}$).
     - Kích hoạt đào 1 block tại node $s_r$ qua RPC `generatetoaddress(1, mining_address)`.
     - Thu thập timestamp nhận block của các node theo cờ `--groundtruth-delay` hoặc `--no-groundtruth-delay`.
     - Đợi mạng lan truyền hội tụ và tính toán độ trễ chênh lệch giữa các cặp cạnh láng giềng.

#### 3.2. Chế độ Mạng Thực tế (`regtest == False`)
- **Mục đích**: Triển khai trạm giám sát thực chiến trên Bitcoin Testnet4 hoặc Mainnet.
- **Đặc điểm**:
  - Không có quyền điều khiển việc sinh khối (block xuất hiện theo phân phối Poisson của thợ đào toàn cầu).
  - Không có quyền truy cập RPC vào các node trong mạng (chỉ Probe node của nhóm nghiên cứu là có RPC nội bộ).
  - **Bắt buộc áp dụng `groundtruth_delay == False`**: Mọi timestamp đều thu thập từ các thông điệp P2P gửi về Probe node.
- **Quy trình thực thi**:
  1. Nạp danh sách peer và tô-pô suy diễn từ TxProbe.
  2. Probe node kết nối P2P tới các target nodes, duy trì socket mở.
  3. Lắng nghe liên tục luồng log `txprobe.log` của Probe node.
  4. Khi phát hiện một hash block mới xuất hiện lần đầu tiên, mở cửa sổ ghi nhận thời gian đến $T_{\text{obs}}(u)$ từ tất cả các peer gửi thông báo về block đó trong vòng $T_{\text{window}}$ (ví dụ 10 giây).
  5. Lặp lại qua 18 block tự nhiên của mạng lưới để tích lũy dữ liệu độ trễ cạnh.

---

### 4. Cơ chế Thu thập Độ trễ Kép (Dual Delay Collection)

Pipeline hỗ trợ hai phương pháp thu thập timestamp nhận khối:

```
                  ┌─────────────────────────────────────────────────────────┐
                  │                 Phát tán Khối Mới (Block)               │
                  └────────────┬────────────────────────────────┬───────────┘
                               │                                │
               [Phương thức A: RPC Ground Truth]      [Phương thức B: Probe P2P Passive]
                               │                                │
            Worker Pool (aiohttp HTTP RPC)             C++ Hooks trong src/net_processing.cpp
            POST getbestblockhash trên 1000 node       Ghi nhận vào txprobe.log:
            T_raw(u) = thời điểm tip == new_hash       [timestamp_ms] RECV_BLOCK peer=... type=...
                               │                                │
            (Tùy chọn trừ RTT/2)                       Khử trễ mạng một chiều:
            T_oracle(u) = T_raw(u)                     T_calib(u) = T_obs(u) - minping(u, Probe)/2
                               │                                │
                               └────────────────┬───────────────┘
                                                │
                                                ▼
                             Tính chênh lệch độ trễ trên cạnh (u, v):
                             Delta_r(u, v) = |T_r(u) - T_r(v)| > epsilon
                                                │
                                                ▼
                             Độ trễ nhỏ nhất thực nghiệm qua 18 vòng:
                             d_min(u, v) = min_{r} Delta_r(u, v)
```

#### 4.1. Phương thức A: RPC Ground Truth Oracle (`groundtruth_delay == True`)
- **Nguyên lý**: Sử dụng pool đa tiến trình (20 Multi-Process Worker Processes) gửi yêu cầu HTTP RPC `getbestblockhash` liên tục tới toàn bộ 1.000 target nodes với chu kỳ thăm dò $< 2\text{ ms}$.
- **Thời điểm ghi nhận**: Ngay khi node $u$ trả về `result == new_block_hash`, worker ghi nhận timestamp epoch vào mảng chia sẻ `multiprocessing.Array`.
- **Ưu điểm**: Thu được thời điểm khối được chấp thuận vào `mapBlockIndex` của từng node với độ chính xác cao tuyệt đối, không phụ thuộc vào việc node có gửi thông báo ra ngoài hay không.
- **Hạn chế**: Chỉ khả thi trong môi trường mô phỏng cục bộ (RegTest), nơi nhà nghiên cứu sở hữu thông tin xác thực RPC của toàn bộ các node.

#### 4.2. Phương thức B: Probe P2P Passive Monitor (`groundtruth_delay == False`)
- **Nguyên lý**: Probe node (Node 0 hoặc Node 1) duy trì kết nối TCP P2P mở tới tất cả các target node. Probe hoàn toàn không gửi bất kỳ block nào ra ngoài (nhờ cờ C++ `-txprobedisableblockrelay`). Khi target node nhận được block, nó tự động thông báo cho Probe theo các giao thức Bitcoin Core chuẩn:
  1. `CMPCTBLOCK`: Thông điệp compact block (BIP 152 High-Bandwidth mode).
  2. `HEADERS`: Tiêu đề khối trực tiếp (BIP 130 Direct Headers Announcement).
  3. `INV`: Thông báo kiểm kê với loại `MSG_BLOCK` (Fallback announcement).
  4. `BLOCK`: Gói tin khối đầy đủ.
- **C++ Hooks Logging**: Tại `src/net_processing.cpp`, Probe node ghi nhật ký tức thời ngay khi giải mã tiêu đề thông điệp:
  ```
  [1792425545932] RECV_BLOCK peer=83 addr=127.0.0.1:10083 type=CMPCTBLOCK hash=463a8771...
  ```
- **Hiệu chỉnh Trễ Đường truyền (P2P RTT Calibration)**:
  Thời điểm node $u$ thực sự phát sinh thông báo được khôi phục bằng cách lấy thời điểm Probe nhận được gói tin trừ đi thời gian truyền dẫn mạng một chiều:
  $$T_{\text{calib}}(u) = T_{\text{obs}}(u) - \frac{\text{minping}(u, \text{Probe})}{2}$$
  trong đó $\text{minping}(u, \text{Probe})$ được truy vấn trực tiếp từ RPC `getpeerinfo` của Probe node. Việc lấy $\min(\text{ping})$ giúp loại bỏ các biến thiên hàng đợi và giữ lại thời gian trễ truyền dẫn vật lý tối thiểu.

---

### 5. Cấu hình Chuẩn 18 Vòng đo (`--rounds 18`)

Trong các phiên bản thử nghiệm ban đầu, pipeline sử dụng 100 vòng đo. Tuy nhiên, cấu hình chuẩn hóa chuyển sang **18 vòng đo** dựa trên các luận cứ khoa học và thực nghiệm:

1. **Định lý Bao phủ Đồ thị Ngẫu nhiên (Graph Edge Coverage Convergence)**:
   - Trong đồ thị ngẫu nhiên $G_{\text{GT}}$ ($N = 1.000$, $|E| = 4.005$, bậc trung bình $\bar{d} \approx 8$), một đợt phát sóng (broadcast) từ một node bất kỳ sẽ kích hoạt một cây lan truyền (propagation tree) bao phủ toàn bộ 1.000 node với độ sâu $h \approx 4 - 6$ bước.
   - Qua 18 vòng đào từ 18 node nguồn phân tán đều khắp không gian mạng (được chọn ngẫu nhiên độc lập qua seed), xác suất để một cạnh $(u, v)$ tham gia vào ít nhất một cây lan truyền với hướng truyền $u \to v$ hoặc $v \to u$ đạt trên **99.5%**.
2. **Hội tụ Giá trị Nhỏ nhất Thực nghiệm ($d_{\min}$)**:
   - Các xung đột lan truyền đa chặng (multi-hop interference) thường làm tăng khoảng cách quan sát $\Delta_r(u, v) \ge d(u, v)$.
   - Vì ta lấy giá trị cực tiểu qua các vòng $d(u, v) = \min_r \Delta_r(u, v)$, sau 18 vòng đo, các cạnh đã đạt tới tiệm cận trễ vật lý 1 chặng mà không cần chạy thêm hàng trăm vòng lặp gây quá tải hệ thống.
3. **Hiệu suất Tính toán & Thời gian Thực nghiệm**:
   - Chạy 100 vòng trên mạng 1.000 node tiêu tốn $\approx 45 - 60$ phút và tạo ra lượng log P2P khổng lồ.
   - Chuyển sang 18 vòng rút ngắn thời gian đo xuống chỉ còn $\approx 3 - 5$ phút trên RegTest, cho phép thực hiện nhiều đợt thử nghiệm độc lập nhanh chóng.

---

### 6. Mô hình Trọng số Kỳ vọng Mềm (Soft Expected Delays)

Từ tập độ trễ nhỏ nhất thực nghiệm $d(u, v)$ thu được sau 18 vòng đo, ta kết hợp mô hình giao thức BIP 152 để xác định trọng số kỳ vọng trên đồ thị có hướng $G_{\text{dir}}$:

1. **Độ trễ Chế độ Băng thông Cao (High-Bandwidth Delay)**:
   $$d_{\text{high}}(u, v) = d(u, v)$$
2. **Độ trễ Chế độ Băng thông Thấp (Low-Bandwidth Delay)**:
   Bao gồm thêm một vòng bắt tay ứng dụng `inv` $\to$ `getdata` $\to$ `cmpctblock`:
   $$d_{\text{low}}(u, v) = d_{\text{high}}(u, v) + \text{RTT}_{\text{app}}$$
   (Trong đó $\text{RTT}_{\text{app}} \approx 5.0\text{ ms}$ trên môi trường mô phỏng đa tiến trình).
3. **Xác suất Lựa chọn High-Bandwidth**:
   Vì mỗi node Bitcoin Core chỉ cấp quyền High-Bandwidth cho tối đa 3 láng giềng:
   $$p(u \to v) = \min\left(\frac{3}{|\mathcal{N}(u)|}, 1.0\right)$$
4. **Trọng số Kỳ vọng Mềm (Soft Expected Delay)**:
   $$d_{\text{eff}}(u \to v) = p(u \to v) \cdot d_{\text{high}}(u, v) + [1 - p(u \to v)] \cdot d_{\text{low}}(u, v)$$

---

### 7. Đặc tả Giao diện Dòng lệnh (CLI Specification)

Script `snapshot-forked-subgraph/one-forker/measure_live_edge_delays.py` được gọi với các tham số:

```bash
python3 snapshot-forked-subgraph/one-forker/measure_live_edge_delays.py \
    --rounds 18 \
    --workers 20 \
    --regtest \
    --no-groundtruth-delay \
    --probe-id 0 \
    --epsilon-ms 0.05 \
    --out results/edge_delays_live_18rounds_probe_p2p.json
```

Các tham số dòng lệnh chính:
- `--rounds`: Số lượng vòng đo (mặc định: `18`).
- `--regtest` / `--no-regtest`: Bật/tắt chế độ RegTest (mặc định: `--regtest`).
- `--groundtruth-delay` / `--no-groundtruth-delay`: Lựa chọn phương pháp thu thập độ trễ:
  - `--groundtruth-delay`: Dùng RPC HTTP Oracle `getbestblockhash`.
  - `--no-groundtruth-delay`: Dùng Passive Probe P2P socket log + hiệu chỉnh RTT (mặc định cho mạng thực).
- `--probe-id`: ID của node Probe dùng để lấy RTT và đọc log (mặc định: `0`).
- `--probe-log`: Đường dẫn tới file log P2P của Probe (mặc định tự động xác định theo datadir của Probe).
- `--workers`: Số lượng tiến trình worker song song (mặc định: `20`).
- `--topology`: Đường dẫn file đồ thị mạng (mặc định: `groundtruth_topology.json`).
- `--out`: Đường dẫn lưu file kết quả JSON.

---

### 8. Cấu trúc File Dữ liệu Đầu ra (Output JSON Schema)

Kết quả đo đạc được lưu dưới định dạng JSON với cấu trúc chuẩn:

```json
{
  "metadata": {
    "mode": "regtest",
    "delay_source": "probe_p2p_passive",
    "num_rounds": 18,
    "probe_id": 0,
    "rtt_compensation_enabled": true,
    "epsilon_ms": 0.05,
    "concurrency_workers": 20,
    "formula": "T_calib(u) = T_obs(u) - minping(u, Probe)/2; d(u, v) = min_r |T_r(u) - T_r(v)|",
    "unit": "milliseconds"
  },
  "statistics": {
    "num_rounds": 18,
    "total_topology_edges": 4005,
    "edges_directly_observed": 3982,
    "edges_fallback_filled": 23,
    "coverage_percentage": 99.43,
    "min_delay_ms": 0.052,
    "mean_delay_ms": 4.12,
    "median_delay_ms": 3.45,
    "max_delay_ms": 18.20,
    "fallback_default_delay_ms": 3.45,
    "total_measurement_time_sec": 42.5
  },
  "rounds": [
    {
      "round": 1,
      "source_node": 245,
      "block_hash": "0000000000...",
      "nodes_reached": 1000,
      "total_propagation_duration_ms": 284.5,
      "observed_edges_count": 3120
    }
  ],
  "edge_delays": {
    "2_15": 1.24,
    "2_89": 3.10
  }
}
```

Tài liệu này xác lập tiêu chuẩn thiết kế và cơ sở kỹ thuật để triển khai mã nguồn đo đạc, đảm bảo tính nhất quán giữa mô phỏng và thực tế.
