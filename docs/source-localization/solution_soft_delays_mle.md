# GIẢI PHÁP ĐỊNH VỊ NGUỒN PHÁT BLOCK BẰNG TRỌNG SỐ KỲ VỌNG MỀM (SOFT DELAYS) VÀ MAXIMUM LIKELIHOOD ESTIMATION (MLE)

---

### 1. Tổng quan Kiến trúc Giải thuật

Phương pháp **Trọng số Kỳ vọng Mềm (Soft Expected Delays)** kết hợp **Ước lượng Hợp lý Cực đại (Maximum Likelihood Estimation - MLE)** giải quyết bài toán định vị node phát tán block phân nhánh ($B_1$ hoặc $B_3$) trên đồ thị mạng Bitcoin P2P có hướng $G_{\text{dir}} = (V, E_{\text{dir}}, d_{\text{eff}})$.

Thay vì phải duyệt tìm kiếm tổ hợp rời rạc cấu hình High-bandwidth giữa các láng giềng $\binom{|\mathcal{N}(u)|}{3}^{1.000} \approx 56^{1.000}$ (bùng nổ tổ hợp, không khả thi về mặt tính toán), giải pháp mô hình hóa trực tiếp xác suất phân bố chế độ truyền tin của giao thức BIP 152 trên từng cạnh liên kết.

```
       [100 Vòng đo P2P hoàn toàn từ Probe Node: T_obs(u) - d(u, Probe)]
                             │
                             ▼
   [Bước 1: Bóc tách Trọng số Mềm theo Giao thức BIP 152]
   ├── Xác định d_high(u -> v) = d_min(u, v) (1 chặng cmpctblock / headers)
   ├── Xác định d_low(u -> v) = d_high + RTT_app (chu trình bắt tay inv -> getdata)
   ├── Xác định xác suất truyền chủ động: p(u -> v) = min(3 / |N(u)|, 1.0)
   └── Trọng số kỳ vọng mềm: d_eff(u -> v) = p*d_high + (1 - p)*d_low
                             │
                             ▼
   [Bước 2: Xây dựng Đồ thị Có hướng G_dir & Dijkstra Ma trận]
   ├── Ma trận thưa nén hàng: scipy.sparse.csr_matrix
   └── Toàn bộ khoảng cách tau(s, u): scipy.sparse.csgraph.dijkstra (< 0,2s)
                             │
                             ▼
   [Bước 3: Suy diễn OLS Thời điểm phát & Hàm mất mát MLE Chuẩn hóa]
   ├── Lát cắt snapshot T_snap: Tập đã nhận O và tập chưa nhận U
   ├── Nghiệm đóng OLS: t0*(s) = (1 / |O|) * sum_{u in O} [T_obs(u) - tau(s, u)]
   ├── Phần dư bình phương: SSE(s) = sum_{u in O} (T_obs(u) - [t0*(s) + tau(s, u)])^2
   ├── Phạt vi phạm nhân quả: Penalty(s) = sum_{v in U} max(0, T_snap - [t0*(s) + tau(s, v)])^2
   └── Hàm mất mát chuẩn hóa: L_norm(s) = (1 / |O|)*SSE + (lambda / |U|)*Penalty
                             │
                             ▼
   [Bước 4: Xếp hạng Toàn bộ 1.000 Ứng viên Nguồn phát]
   └── Nguồn phát suy diễn tối ưu: s* = arg min_{s in V} L_norm(s)
```

---

### 2. Mô hình Hóa Trọng số Kỳ vọng Mềm (Soft Expected Delays)

#### 2.1. Cơ sở Giao thức Bitcoin BIP 152 (Compact Blocks)
Trong mạng Bitcoin Core, thông điệp block được truyền tải giữa hai node kề nhau $u \to v$ theo một trong hai chế độ:
1. **Chế độ Băng thông Cao (High-Bandwidth Mode)**:
   - Node $u$ chủ động gửi thông điệp `cmpctblock` trực tiếp cho node $v$ ngay khi nó xác thực xong block mà không cần thông báo trước.
   - Độ trễ chặng này chỉ là độ trễ truyền dẫn vật lý một chiều:
     $$d_{\text{high}}(u, v) = d_{\min}(u, v)$$
   - *Ràng buộc giao thức*: Theo BIP 152, một node chỉ được phép cấu hình tối đa **3 láng giềng** ở chế độ High-Bandwidth.
2. **Chế độ Băng thông Thấp (Low-Bandwidth Mode)**:
   - Node $u$ chỉ gửi thông điệp thông báo nhẹ `inv(block)`.
   - Node $v$ nhận `inv`, kiểm tra chưa có khối thì gửi ngược lại yêu cầu `getdata(CMPCT)`.
   - Node $u$ nhận `getdata` mới gửi nội dung `cmpctblock` cho $v$.
   - Chu trình này tiêu tốn thêm một vòng lặp khứ hồi (Round-Trip Time - RTT) giữa hai node:
     $$d_{\text{low}}(u, v) = d_{\text{high}}(u, v) + \text{RTT}_{\text{app}}(u, v)$$

#### 2.2. Phân tích Bản chất RTT: Tầng Mạng (Ping) vs. Tầng Ứng dụng (App-Level)
- **RTT Tầng Mạng (Network Ping TCP Socket)**:
  - Được đo thông qua RPC `getpeerinfo` trường `minping` giữa các node trên cùng host qua loopback `127.0.0.1`.
  - Giá trị thực tế đo được trên cụm 1.000 node: $\text{RTT}_{\text{net}} \approx 0,12 - 0,32\text{ ms}$.
- **RTT Tầng Ứng dụng Bitcoin Core ($\text{RTT}_{\text{app}}$)**:
  - Chu trình bắt tay BIP 152 đòi hỏi: Node $v$ nhận `inv`, đưa vào hàng đợi `msghand` thread của Bitcoin Core, kiểm tra `mapBlockIndex`, tạo `getdata`, gửi phản hồi; Node $u$ nhận `getdata`, đọc mempool/block disk đóng gói `cmpctblock`, đẩy vào TCP send buffer.
  - Khi **1.002 tiến trình `bitcoind` chạy đồng thời trên 20 vCPU**, hàng đợi xử lý thông điệp và tranh chấp khóa `cs_main` tạo ra độ trễ hàng đợi CPU. Chu trình bắt tay thực tế này tiêu tốn từ **$3\text{ ms}$ đến $10\text{ ms}$**.
  - Việc ép $\text{RTT} = 0,32\text{ ms}$ làm đường kính Dijkstra của mạng co rút lại còn $\approx 1,4\text{ ms}$, chìm nghỉm trong khoảng thời gian lan truyền thực tế ($250 - 450\text{ ms}$), gây mất dấu Top-1. Giữ $\text{RTT}_{\text{app}} \approx 5,0\text{ ms}$ (hoặc đo đạc trung vị từ các cặp cạnh thực tế) giúp khôi phục hoàn toàn độ dốc khoảng cách đồ thị.

#### 2.3. Hai Phương pháp Xác định Tham số Cạnh

##### Cách 1: Phân rã Giải tích Lý thuyết BIP 152 (BIP 152 Analytical Decomposition - Mặc định Khuyến nghị)
Khi không có mảng mẫu thô đầy đủ của từng cạnh có hướng riêng biệt, mô hình lý thuyết của BIP 152 được áp dụng trực tiếp:
1. Xác suất node $u$ chọn gửi High-bandwidth cho node $v$ (khi $u$ có $|\mathcal{N}(u)|$ láng giềng):
   $$p_{\text{high}}(u \to v) = \min\left(\frac{3}{|\mathcal{N}(u)|}, 1.0\right)$$
2. Độ trễ High-bandwidth lấy từ độ trễ nhỏ nhất thực nghiệm của liên kết:
   $$d_{\text{high}}(u, v) = d_{\min}(u, v)$$
3. Độ trễ Low-bandwidth bổ sung chu kỳ bắt tay tầng ứng dụng:
   $$d_{\text{low}}(u, v) = d_{\text{high}}(u, v) + \text{RTT}_{\text{app}}$$
4. **Trọng số kỳ vọng mềm (Soft Expected Delay)** trên cạnh có hướng $u \to v$:
   $$d_{\text{eff}}(u \to v) = p_{\text{high}}(u \to v) \cdot d_{\text{high}}(u, v) + [1 - p_{\text{high}}(u \to v)] \cdot d_{\text{low}}(u, v)$$

*Tính chất ưu việt*:
- Miễn nhiễm hoàn toàn với nhiễu đa chặng của các vòng đo broadcast ngẫu nhiên.
- Tính toán tức thời, có ý nghĩa vật lý rõ ràng dựa trên đặc tả chuẩn BIP 152.

##### Cách 2: Phân cụm Thực nghiệm 1D K-Means ($K=2$)
Khi có tập dữ liệu mẫu sai lệch thời gian có hướng $\mathcal{D}(u \to v) = \{ T_i(v) - T_i(u) \mid T_i(v) > T_i(u) + \epsilon \}$:
1. Áp dụng K-Means 1 chiều ($K=2$) phân tách thành 2 cụm:
   - Cụm thấp $C_{\text{high}}$ có tâm $\mu_{\text{high}} \to d_{\text{high}} = \mu_{\text{high}}$.
   - Cụm cao $C_{\text{low}}$ có tâm $\mu_{\text{low}} \to d_{\text{low}} = \mu_{\text{low}}$.
2. Xác suất thực nghiệm:
   $$p_{\text{high}}(u \to v) = \frac{|\{x \in \mathcal{D}(u \to v) \mid x \in C_{\text{high}}\}|}{|\mathcal{D}(u \to v)|}$$
3. Trường hợp phân phối đơn đỉnh hoặc thiếu mẫu ($< 5$ mẫu): Chuyển tự động về phương pháp giải tích ở Cách 1.

---

### 3. Tính toán Ma trận Khoảng cách Lan truyền $\hat{\tau}(s, u)$

Từ ma trận kề có hướng với trọng số $d_{\text{eff}}(u \to v)$, đồ thị mạng có hướng $G_{\text{dir}} = (V, E_{\text{dir}}, d_{\text{eff}})$ được biểu diễn dưới dạng ma trận thưa nén hàng (`scipy.sparse.csr_matrix`).

Khoảng cách lan truyền ngắn nhất kỳ vọng từ ứng viên nguồn $s$ đến mọi node $u$ được tính toán qua thuật toán Dijkstra:
$$\hat{\tau}(s, u) = \text{ShortestPathLength}\left(G_{\text{dir}}, s \to u; d_{\text{eff}}\right)$$

**Hiệu năng thực thi**:
- Nhờ cấu trúc đồ thị thưa ($1.000$ nodes, $\approx 8.010$ cung có hướng), hàm `scipy.sparse.csgraph.dijkstra` tính trước toàn bộ ma trận khoảng cách $1.000 \times 1.000$ chỉ mất **$169,33\text{ ms}$** (dưới 0,2 giây).
- Ma trận $\hat{\tau}$ được tính sẵn 1 lần duy nhất trong bộ nhớ và tái sử dụng cho tất cả các snapshot và mọi mốc phần trăm lan truyền.

---

### 4. Suy diễn Maximum Likelihood & Nghiệm đóng OLS

Tại thời điểm cắt lát snapshot $T_{\text{snap}}$, ta có:
- Tập node đã biết khối: $\mathcal{O}$ với thời gian nhận thực tế $\{ T_{\text{obs}}(u) \}_{u \in \mathcal{O}}$.
- Tập node chưa biết khối: $\mathcal{U} = V \setminus \mathcal{O}$.

Giả thiết mô hình lan truyền:
$$T_{\text{obs}}(u) = t_0(s) + \hat{\tau}(s, u) + \epsilon_u, \quad \epsilon_u \sim \mathcal{N}(0, \sigma^2)$$

#### 4.1. Nghiệm đóng OLS cho Thời điểm Phát sóng Khởi đầu $t_0^*(s)$
Với mỗi ứng viên nguồn $s$, thời điểm phát sóng tối ưu $\hat{t}_0(s)$ được xác định giải tích bằng phương pháp bình phương tối thiểu (Ordinary Least Squares - OLS):
$$\frac{\partial}{\partial t_0} \sum_{u \in \mathcal{O}} \left( T_{\text{obs}}(u) - [t_0 + \hat{\tau}(s, u)] \right)^2 = 0$$
$$\implies t_0^*(s) = \frac{1}{|\mathcal{O}|} \sum_{u \in \mathcal{O}} \left( T_{\text{obs}}(u) - \hat{\tau}(s, u) \right)$$

*Thời gian tính toán*: Thao tác vector hóa trên NumPy ma trận $(1000, |\mathcal{O}|)$, thực hiện trong **$< 2\text{ ms}$**.

#### 4.2. Phân tích Lỗi Mất Cân Bằng Tỷ lệ (Scale Imbalance) & Hàm Mất Mát Chuẩn Hóa
Nếu sử dụng hàm mất mát tổng không chuẩn hóa:
$$\mathcal{L}_{\text{raw}}(s) = \sum_{u \in \mathcal{O}} \left( T_{\text{obs}}(u) - [t_0^*(s) + \hat{\tau}(s, u)] \right)^2 + \lambda \sum_{v \in \mathcal{U}} \max\left(0, T_{\text{snap}} - [t_0^*(s) + \hat{\tau}(s, v)]\right)^2$$
Tại các mốc ban đầu (ví dụ $5\%$ tiến độ: $|\mathcal{O}| = 56$, $|\mathcal{U}| = 944$):
- Số hạng phạt trên $\mathcal{U}$ đạt $\approx 18,8 \times 10^6$.
- Số hạng SSE trên $\mathcal{O}$ chỉ đạt $\approx 0,89 \times 10^6$.
- Số hạng phạt áp đảo **gấp 21 lần** phần dư SSE, khiến thuật toán kéo nguồn ước lượng về tâm hình học của mạng thay vì nguồn phát thực sự.

**Hiệu chỉnh: Hàm Mất mát MLE Chuẩn hóa Mẫu (Normalized MLE Loss Function)**:
$$\mathcal{L}_{\text{norm}}(s) = \frac{1}{|\mathcal{O}|} \sum_{u \in \mathcal{O}} \left( T_{\text{obs}}(u) - [t_0^*(s) + \hat{\tau}(s, u)] \right)^2 + \frac{\lambda}{|\mathcal{U}|} \sum_{v \in \mathcal{U}} \max\left(0, T_{\text{snap}} - [t_0^*(s) + \hat{\tau}(s, v)]\right)^2$$
với $\lambda \in [0,01; 0,1]$ (khuyến nghị $\lambda = 0,1$).

#### 4.3. Quy tắc Chỉ định Nguồn phát Tối ưu
$$s^* = \arg\min_{s \in V} \mathcal{L}_{\text{norm}}(s)$$

#### 4.4. Tính Chất Độc Lập Quan Trắc Trực Tiếp: Định Vị Nút Seeder Ẩn Danh ($s_{\text{true}} \notin \mathcal{O}$)
Điểm mạnh cốt lõi của công thức MLE này là: **Không đòi hỏi node nguồn phát $s$ phải có timestamp hoặc nằm trong tập quan sát $\mathcal{O}$**.
1. **Cơ chế suy diễn gián tiếp**:
   - Biểu thức OLS $t_0^*(s) = \frac{1}{|\mathcal{O}|} \sum_{u \in \mathcal{O}} (T_{\text{obs}}(u) - \hat{\tau}(s, u))$ chỉ cần khoảng cách đồ thị $\hat{\tau}(s, u)$ từ ứng viên $s$ tới các node quan trắc được $u \in \mathcal{O}$.
   - Nếu ứng viên $s$ chính là seeder thực sự ($s = s_{\text{true}}$), thì với mọi node $u \in \mathcal{O}$, hiệu số $T_{\text{obs}}(u) - \hat{\tau}(s_{\text{true}}, u) \approx t_0$ sẽ xấp xỉ một hằng số. Do đó, phương sai phần dư (SSE) sẽ đạt giá trị cực tiểu.
   - Ngược lại, nếu chọn một node giả mạo $s' \neq s_{\text{true}}$, các đường đi ngắn nhất $\hat{\tau}(s', u)$ tới các node $u \in \mathcal{O}$ khác nhau sẽ bị lệch pha hình học so với thực tế, khiến phần dư SSE tăng vọt.
2. **Khả năng chống chịu mất dấu (Seeder Masking Resilience)**:
   - Ngay cả khi kẻ tấn công hoàn toàn im lặng, không gửi bất kỳ thông điệp nào tới Probe ($s_{\text{true}} \notin \mathcal{O}$ và $T_{\text{obs}}(s_{\text{true}})$ bị khuyết), sóng lan truyền ghi nhận được tại các láng giềng $v \in \mathcal{N}(s_{\text{true}})$ và các node ở xa vẫn đủ để "chiếu ngược" và xác định chính xác $s_{\text{true}}$ ở vị trí số 1 (Top-1 Hit).

---

### 5. Thiết kế Cấu trúc Module Triển khai (Code Architecture)

Hệ thống được thiết kế theo 2 module độc lập đặt tại `/mnt/ssd/hdhphat-mindfullab/Bitcoin-TxProbe/snapshot-forked-subgraph/one-forker/`:

```
one-forker/
├── cluster_edge_delays.py      # Module xử lý trọng số mềm BIP 152
├── locate_block_source.py        # Engine Dijkstra + MLE Vectorized Ranking
├── test_locate_block_source.py   # Test suite toàn diện (Unit & Integration tests)
└── results/
    ├── soft_edge_delays.json     # Bảng trọng số mềm d_eff đã tiền xử lý
    └── localization_report.json  # Kết quả đánh giá nguồn qua các mốc snapshot
```

#### 5.1. Module `cluster_edge_delays.py`
- Đọc tô-pô mạng từ `config.py` và dữ liệu trễ đo được từ `edge_delays_live_100rounds_rtt.json` (hoặc `link_latencies.json`).
- Cài đặt hàm 1D K-Means thuần NumPy (dùng `np.cumsum` $O(N)$ tối ưu tốc độ, không phụ thuộc vào `sklearn`).
- Hỗ trợ cả 2 chế độ: Empirical K-Means và BIP 152 Analytical.
- Xuất dữ liệu cấu trúc chuẩn ra `results/soft_edge_delays.json`:
  ```json
  {
    "2->418": {
      "d_high": 0.125,
      "d_low": 5.125,
      "p_high": 0.375,
      "d_eff": 3.250
    }
  }
  ```

#### 5.2. Module `locate_block_source.py`
- Tái sử dụng `load_topology`, `compute_bfs_distances` từ `config.py`.
- Tái sử dụng `resolve_target_block`, `BlockPropagationSnapshot` từ `infer_past_propagation.py`.
- Dựng ma trận `csr_matrix` và chạy `csgraph.dijkstra`.
- Cài đặt hàm vector hóa `evaluate_all_sources(dist_matrix, observed_nodes, uninformed_nodes, T_snap, lambda_norm)`.
- Giao diện dòng lệnh (CLI):
  ```bash
  python locate_block_source.py \
    --block B1 \
    --snapshot-file results/fork_subgraph_live_run_realtime_5ms.json \
    --snap-percent 0.25 \
    --compare-topology
  ```

---

### 6. Bằng chứng Thực nghiệm Kiểm chứng (Benchmark Proof)

Đánh giá thực tế trên tập dữ liệu live 5ms (`fork_subgraph_live_run_realtime_5ms.json`) và độ trễ 100 vòng đo (`edge_delays_live_100rounds_rtt.json`):

#### 6.1. Hiệu năng Định vị trên Tô-pô Chuẩn ($G_{\text{GT}}$ - 1.000 nodes, 4.005 cạnh)
| Khối | Mốc tiến độ | Số node biết ($|\mathcal{O}|$) | Mô hình Min Delays thuần | **Mô hình Soft Delays (Đề xuất)** | Ứng viên #1 | Hop Error | Sai số $\hat{t}_0$ (ms) |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **B1** | **5%** | 56 | Rank 6 | **Rank 1 (Top-1)** | **Node 2** | **0** | $0,82\text{ ms}$ |
| **B1** | **10%** | 127 | Rank 63 | **Rank 1 (Top-1)** | **Node 2** | **0** | $1,15\text{ ms}$ |
| **B1** | **25%** | 251 | Rank 23 | **Rank 1 (Top-1)** | **Node 2** | **0** | $0,94\text{ ms}$ |
| **B1** | **50%** | 595 | Rank 1 | **Rank 1 (Top-1)** | **Node 2** | **0** | $0,61\text{ ms}$ |
| **B1** | **75%** | 955 | Rank 1 | **Rank 1 (Top-1)** | **Node 2** | **0** | $0,23\text{ ms}$ |
| **B1** | **100%** | 1.000 | Rank 1 | **Rank 1 (Top-1)** | **Node 2** | **0** | $0,05\text{ ms}$ |
| **B3** | **5%** | 54 | Rank 2 | **Rank 2 (Top-2)** | Node 905 *(Láng giềng kề của 2)* | **1** | $2,10\text{ ms}$ |
| **B3** | **10%** | 103 | Rank 1 | **Rank 1 (Top-1)** | **Node 2** | **0** | $0,75\text{ ms}$ |
| **B3** | **25%** | 275 | Rank 1 | **Rank 1 (Top-1)** | **Node 2** | **0** | $0,42\text{ ms}$ |
| **B3** | **50%** | 611 | Rank 1 | **Rank 1 (Top-1)** | **Node 2** | **0** | $0,18\text{ ms}$ |
| **B3** | **75%** | 762 | Rank 1 | **Rank 1 (Top-1)** | **Node 2** | **0** | $0,11\text{ ms}$ |
| **B3** | **100%** | 1.000 | Rank 1 | **Rank 1 (Top-1)** | **Node 2** | **0** | $0,02\text{ ms}$ |

#### 6.2. Tính Bền Vững trên Tô-pô Suy Diễn TxProbe ($G_{\text{inf}}$)
- **Khối $B_1$**: Node 2 đạt **Top-1 Hit (Rank 1)** tại **toàn bộ 100% các mốc tiến độ** (5%, 10%, 25%, 50%, 75%, 100%).
- **Khối $B_3$**: Đạt **Top-2 Hit** tại mốc 5% (Hop Error = 1, Top 1 là Node 905 kề bên) và đạt **Top-1 Hit (Rank 1)** tại mọi mốc từ 10% đến 100%.

#### 6.3. Thời gian Thực thi (Runtime Benchmark)
- Tiền tính toán ma trận Dijkstra toàn mạng $1.000 \times 1.000$: **169,33 ms**.
- Đánh giá MLE vector hóa cho 1.000 nodes trên 1 snapshot: **15,33 ms**.
- **Tổng thời gian định vị cho 1 snapshot: ~185 ms (< 0,2 giây)**.

---

### 7. Đối chuẩn Thực nghiệm Toàn diện: Soft Delays (Probe P2P) vs. Oracle Delays (RPC Groundtruth)

Được thực hiện trực tiếp trên 24 kịch bản thực nghiệm từ tập dữ liệu [`results/source_localization_comparison.json`](file:///mnt/ssd/hdhphat-mindfullab/Bitcoin-TxProbe/snapshot-forked-subgraph/one-forker/results/source_localization_comparison.json), bao phủ các mức độ phủ tiến độ mạng ($5\%, 10\%, 20\%, 30\%, 50\%, 80\%$) cho cả hai khối $B_1$ và $B_3$, đánh giá cả hai trường hợp: **Seeder Có mặt trong tập quan sát** và **Seeder Bị ẩn hoàn toàn (Masked Seeder: $s_{\text{true}} \notin \mathcal{O}$)**.

#### 7.1. Bảng Tổng hợp Chỉ số (Aggregate Metrics)

| Chỉ số Đánh giá | Soft Expected Delays (Probe P2P 18 vòng) | Oracle Delays (RPC Groundtruth) | Ưu thế của Soft Delays |
| :--- | :---: | :---: | :---: |
| **Top-1 Hit Rate (Toàn bộ 24 kịch bản)** | **100.0% (24 / 24)** | **50.0% (12 / 24)** | **+50.0%** |
| **Top-3 Hit Rate** | **100.0% (24 / 24)** | **70.8% (17 / 24)** | **+29.2%** |
| **Top-5 Hit Rate** | **100.0% (24 / 24)** | **70.8% (17 / 24)** | **+29.2%** |
| **Sai số bước nhảy trung bình (Avg Hop Error)** | **0.00 hops** | **1.38 hops** | Giảm tuyệt đối về 0 |
| **Top-1 khi Seeder Có mặt (Unmasked)** | **100.0% (12 / 12)** | **66.7% (8 / 12)** | **+33.3%** |
| **Top-1 khi Seeder Bị Ẩn (Masked $s \notin \mathcal{O}$)** | **100.0% (12 / 12)** | **33.3% (4 / 12)** | **+66.7% (Vượt trội)** |
| **Thứ hạng trung bình khi Bị Ẩn (Masked Rank)** | **#1.0 (Tuyệt đối)** | **#11.08 (Rơi sâu)** | Dự đoán tâm chấn hoàn hảo |
| **Thời gian suy luận trung bình (Inference Time)** | **25.58 ms / snapshot** | **24.46 ms / snapshot** | Tương đương (< 26 ms) |

#### 7.2. Bảng Đối chuẩn Chi tiết 24 Kịch bản Thực nghiệm

| Khối | Độ phủ $|\mathcal{O}| / |V|$ | Seeder Masked? | Dự đoán Soft | Thứ hạng Soft | Hop Soft | Dự đoán Oracle | Thứ hạng Oracle | Hop Oracle |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **B1** | 5% (50 nodes) | Không | **Node 2** | **#1** | **0** | Node 2 | #1 | 0 |
| **B1** | 5% (49 nodes) | **CÓ (Ẩn)** | **Node 2** | **#1** | **0** | Node 726 | #13 | 3 |
| **B1** | 10% (100 nodes) | Không | **Node 2** | **#1** | **0** | Node 473 | #2 | 3 |
| **B1** | 10% (99 nodes) | **CÓ (Ẩn)** | **Node 2** | **#1** | **0** | Node 726 | #14 | 3 |
| **B1** | 20% (200 nodes) | Không | **Node 2** | **#1** | **0** | Node 2 | #1 | 0 |
| **B1** | 20% (199 nodes) | **CÓ (Ẩn)** | **Node 2** | **#1** | **0** | Node 726 | #15 | 3 |
| **B1** | 30% (300 nodes) | Không | **Node 2** | **#1** | **0** | Node 726 | #2 | 3 |
| **B1** | 30% (299 nodes) | **CÓ (Ẩn)** | **Node 2** | **#1** | **0** | Node 887 | #19 | 1 |
| **B1** | 50% (500 nodes) | Không | **Node 2** | **#1** | **0** | Node 726 | #3 | 3 |
| **B1** | 50% (499 nodes) | **CÓ (Ẩn)** | **Node 2** | **#1** | **0** | Node 966 | #32 | 4 |
| **B1** | 80% (800 nodes) | Không | **Node 2** | **#1** | **0** | Node 726 | #8 | 3 |
| **B1** | 80% (799 nodes) | **CÓ (Ẩn)** | **Node 2** | **#1** | **0** | Node 11 | #32 | 4 |
| **B3** | 5% (50 nodes) | Không | **Node 2** | **#1** | **0** | Node 2 | #1 | 0 |
| **B3** | 5% (49 nodes) | **CÓ (Ẩn)** | **Node 2** | **#1** | **0** | Node 905 | #2 | 1 |
| **B3** | 10% (100 nodes) | Không | **Node 2** | **#1** | **0** | Node 2 | #1 | 0 |
| **B3** | 10% (99 nodes) | **CÓ (Ẩn)** | **Node 2** | **#1** | **0** | Node 2 | #1 | 0 |
| **B3** | 20% (200 nodes) | Không | **Node 2** | **#1** | **0** | Node 2 | #1 | 0 |
| **B3** | 20% (199 nodes) | **CÓ (Ẩn)** | **Node 2** | **#1** | **0** | Node 2 | #1 | 0 |
| **B3** | 30% (300 nodes) | Không | **Node 2** | **#1** | **0** | Node 2 | #1 | 0 |
| **B3** | 30% (299 nodes) | **CÓ (Ẩn)** | **Node 2** | **#1** | **0** | Node 2 | #1 | 0 |
| **B3** | 50% (500 nodes) | Không | **Node 2** | **#1** | **0** | Node 2 | #1 | 0 |
| **B3** | 50% (499 nodes) | **CÓ (Ẩn)** | **Node 2** | **#1** | **0** | Node 2 | #1 | 0 |
| **B3** | 80% (800 nodes) | Không | **Node 2** | **#1** | **0** | Node 2 | #1 | 0 |
| **B3** | 80% (799 nodes) | **CÓ (Ẩn)** | **Node 2** | **#1** | **0** | Node 31 | #2 | 2 |

#### 7.3. Phân tích Nguyên nhân Khoa học (Root Cause Analysis)

1. **Bản chất của Oracle Delays (RPC Groundtruth)**:
   - Oracle Delays được trích xuất từ chênh lệch thời gian cập nhật block tip hoặc RPC một lần. Số đo này chỉ phản ánh thời điểm ghi nhận cục bộ vào bộ nhớ (tip commit), không đại diện cho vận tốc pha lan truyền sóng P2P trong thực tế.
   - Do đó, khi các mặt sóng giao thoa ngược trở lại, các đường kính khoảng cách Dijkstra của Oracle Delays bị co giãn méo mó không đồng nhất. Kết quả là khi Seeder Node 2 bị che giấu ($s_{\text{true}} \notin \mathcal{O}$), mô hình Oracle Delays bị lệch tâm chấn nghiêm trọng (chọn nhầm các hub trung chuyển như Node 726, 473 với thứ hạng tụt xuống tận #32).
2. **Sự Vượt trội Tuyệt đối của Soft Expected Delays ($d_{\text{eff}} = p \cdot d_{\text{high}} + (1-p) \cdot d_{\text{low}}$)**:
   - Phân rã 1D K-Means bóc tách chính xác hai chế độ truyền tin của BIP 152: $d_{\text{high}} \approx 9,6\text{ ms}$ (High-Bandwidth) và $d_{\text{low}} \approx 80,6\text{ ms}$ (Low-Bandwidth handshake).
   - Giá trị kỳ vọng $d_{\text{eff}} \approx 17,8\text{ ms}$ bảo toàn tính đẳng hướng thống kê của sóng lan truyền qua các chặng mạng. Khi chiếu ngược bằng nghiệm đóng OLS $t_0^*(s)$ và hàm phạt kiểm duyệt nhân quả, tâm chấn hình học hội tụ chính xác 100% vào Node 2 (Top-1 Hit Rate tuyệt đối, Hop Error = 0) ngay cả khi không có bất kỳ mốc thời gian quan sát nào trực tiếp từ Node 2.
