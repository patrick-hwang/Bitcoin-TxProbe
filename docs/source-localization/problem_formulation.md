# ĐẶC TẢ BÀI TOÁN ĐỊNH VỊ NGUỒN PHÁT BLOCK TRONG MẠNG BITCOIN P2P
## (Blockchain Fork Attribution & Source Localization under Partial Propagation Snapshots)

---

### 1. Bối cảnh Hệ thống & Động lực Nghiên cứu

Trong mạng ngang hàng Bitcoin (Bitcoin P2P Network), sự xuất hiện của các phân nhánh chuỗi (blockchain forks) có thể bắt nguồn từ hai nguyên nhân cơ bản:
1. **Phân nhánh ngẫu nhiên do độ trễ truyền dẫn (Accidental Propagation Latency Fork)**: Hai thợ đào độc lập tìm thấy block hợp lệ gần như đồng thời ở cùng một độ cao khối.
2. **Phân nhánh cố ý nhằm trục lợi (Malicious / Deliberate Fork)**: Kẻ tấn công bí mật đào một nhánh riêng (ví dụ $B_2 \to B_3$) chứa giao dịch chi tiêu đúp ($tx_2$), trong khi phát tán block ban đầu ($B_1$) chứa $tx_1$ để lừa nạn nhân xác nhận thanh toán, sau đó bất ngờ xả nhánh dài hơn ($B_3$) nhằm kích hoạt tái tổ chức chuỗi (chain reorganization - reorg) trên toàn mạng lưới.

**Vấn đề cốt lõi**:
Do mạng Bitcoin sử dụng giao thức truyền tin Gossip phân tán (giao thức lan truyền dịch bệnh - epidemic propagation), các node chuyển tiếp block không ký tên hay lưu lại danh tính node gửi ban đầu. Do đó, khi các trạm giám sát (Probes) phát hiện có khối phân nhánh đang lan truyền, danh tính node nguồn (Forker Node) thực sự tạo ra và phát tán khối đó bị che giấu hoàn toàn. 

Bài toán đặt ra là: **Làm thế nào để truy nguyên chính xác node khởi tạo ($s^*$) và thời điểm phát tán ban đầu ($t_0$) của một block phân nhánh trong mạng P2P, chỉ dựa trên cấu trúc tô-pô mạng và các lát cắt snapshot trạng thái lan truyền thời gian thực?**

---

### 2. Thiết lập Môi trường & Dữ liệu Thực nghiệm (Experimental Setup)

Hệ thống thực nghiệm được triển khai thực tế trên cụm 1.002 tiến trình `bitcoind` (mạng Bitcoin RegTest):

1. **Cấu trúc mạng lưới**:
   - **Tập node mục tiêu (Target Nodes)**: Gồm $N = 1.000$ full nodes ($V = \{2, 3, \dots, 1001\}$).
   - **Trạm giám sát kép (Dual Probes)**: Node 0 và Node 1, đóng vai trò kết nối trực tiếp đến toàn bộ 1.000 target nodes để theo dõi các sự kiện thông báo khối (`inv`, `cmpctblock`, `headers`).
   - **Node gây phân nhánh (Forker Node)**: Node 2, được chỉ định thực thi kịch bản giải phóng khối có chủ đích.

2. **Kịch bản Phát tán Phân nhánh (One-Forker Sequence)**:
   - **Block $B_1$** (Độ cao $H+1$): Chứa giao dịch $tx_1$, được phát tán tại thời điểm $t_{\text{emit}}(B_1)$. Mạng tiếp nhận và lan truyền $B_1$ cho đến khi hội tụ 100%.
   - **Block $B_2$** (Độ cao $H+1$, cạnh tranh): Chứa giao dịch xung đột $tx_2$ chi tiêu cùng UTXO với $tx_1$, được Forker giữ lại hoặc phát ngầm.
   - **Block $B_3$** (Độ cao $H+2$, kích hoạt reorg): Mở rộng từ $B_2$, được Forker giải phóng vào mạng tại $t_{\text{emit}}(B_3)$. Do chuỗi $B_2 \to B_3$ có tổng độ khó cao hơn nhánh $B_1$, toàn bộ mạng lưới phải tiến hành đảo nhánh (reorganization) từ $B_1$ sang $B_3$.

3. **Cấu trúc Đồ thị Tô-pô Mạng**:
   - **Tô-pô Chuẩn (Ground Truth Topology - $G_{\text{GT}}$)**: Đồ thị vô hướng $G_{\text{GT}} = (V, E_{\text{GT}})$ gồm 1.000 node và $|E_{\text{GT}}| = 4.005$ cạnh (bậc trung bình $\bar{d} \approx 8,01$).
   - **Tô-pô Suy diễn (TxProbe Inferred Topology - $G_{\text{inf}}$)**: Đồ thị $G_{\text{inf}} = (V, E_{\text{inf}})$ được tái dựng bằng kỹ thuật side-channel mempool/orphan transactions của TxProbe, gồm 3.962 cạnh (đạt độ chính xác cạnh Precision = 99,899%, Recall = 98,827%).

4. **Lát cắt Trạng thái Truyền lan & Phân loại Node Quan trắc (Real-Time Sliced Snapshots & Observability)**:
   - Quá trình lan truyền được ghi nhận liên tục qua các worker đa tiến trình (20 Multi-process workers) với chu kỳ thăm dò $< 2\text{ ms}$, cắt lát theo bước thời gian $\Delta = 5,0\text{ ms}$.
   - Thời gian nhận khối quan sát được tại node $u$ được hiệu chỉnh bằng độ trễ P2P Round-Trip Time (RTT):
     $$T_{\text{obs}}(u) = T_{\text{raw}}(u) - \frac{\text{RTT}(u, \text{Probe})}{2}$$
   - **Hiện tượng mất dấu quan trắc (Unobserved / Missing Timestamp Nodes)**:
     Trong mạng P2P thực tế và đồ thị suy luận từ TxProbe, trạm giám sát **không thể đảm bảo thu được timestamp của 100% các node trong mạng**. Một số node có thể hoàn toàn không có dữ liệu thời gian nhận khối vì các lý do:
     + *Cố tình im lặng (Deliberate Silence / Covert Behavior)*: Node nhận được block nhưng không phát tán thông báo (`inv`) tới Probe (ví dụ: node chạy chế độ `-blocksonly`, node thợ đào ẩn danh, hoặc node tấn công cố tình không peer/không gửi block cho Probe để che giấu hành vi).
     + *Mất kết nối P2P (Connection Loss / Network Churn)*: Probe bị ngắt kết nối TCP với node trước hoặc trong thời điểm phát tán khối.
     + *Mất dấu nút hạt giống (Unobserved Seed / Source Node)*: Bản thân **nút seeder (node phát tán khối đầu tiên)** có thể cố tình không kết nối với Probe hoặc Probe không nhận được gói tin trực tiếp từ nó. Khi đó, **hoàn toàn không có dữ liệu timestamp của chính nút nguồn**!
   - Do đó, tại thời điểm cắt lát snapshot $T_{\text{snap}}$, không gian toàn mạng $V$ được phân thành các tập hợp:
     - **Tập node quan trắc được đã nhận khối ($\mathcal{O}$)**:
       $$\mathcal{O} = \{ u \in V \mid u \text{ có timestamp hợp lệ và } T_{\text{obs}}(u) \le T_{\text{snap}} \}$$
     - **Tập node chưa nhận khối hoặc không quan sát được ($\mathcal{U}$)**:
       Gồm các node chưa nhận khối tại $T_{\text{snap}}$ cùng các node bị mất dấu/im lặng.

5. **Quy chuẩn Đo đạc Độ trễ & Thu thập Timestamp Hoàn toàn bằng Probe Node (100% Passive P2P Probe-based Measurement)**:
   Để đảm bảo tính khả thi tuyệt đối trong môi trường thực tế (Testnet4 / Mainnet) nơi Probe là một nút độc lập bên ngoài và không có quyền truy cập RPC vào các node mục tiêu, toàn bộ quy trình đo đạc được chuẩn hóa thực hiện **100% từ góc nhìn của Probe Node**:
   - **Bước 1 (Lắng nghe P2P Thụ động)**: Probe duy trì kết nối P2P mở tới các node mục tiêu $u \in V$. Probe ngồi chờ thông điệp đầu tiên liên quan đến block mục tiêu phát ra từ từng peer $u$:
     * *Nhận trực tiếp khối (High-Bandwidth)*: Thông điệp nhị phân `cmpctblock` hoặc `block` đầy đủ nếu hai bên đã thiết lập kết nối High-Bandwidth.
     * *Nhận tiêu đề khối (Direct Headers Announcement - BIP 130)*: Thông điệp `headers` chuyển tiếp nhanh.
     * *Nhận thông báo kiểm kê (Low-Bandwidth)*: Thông điệp `inv(MSG_BLOCK / MSG_CMPCT_BLOCK)`.
   - **Bước 2 (Ghi nhận Timestamp Quan trắc)**: Ngay khi nhận được gói tin P2P đầu tiên từ node $u$, Probe ghi lại thời điểm đến:
     $$T_{\text{obs}}(u) = T_{\text{recv\_probe}}(u) \quad \text{kèm nhãn } \text{msg\_type}(u)$$
   - **Bước 3 (Khử Trễ Lan truyền Ngược về Probe)**: Vì Probe không đồng bộ đồng hồ tuyệt đối với các node mục tiêu, Probe sử dụng chu trình gửi `ping` và nhận `pong` định kỳ qua P2P để xác định $\text{RTT}(u, \text{Probe})$. Thời điểm node $u$ thực sự phát sinh thông điệp được ước lượng bằng cách trừ đi thời gian truyền dẫn mạng một chiều:
     $$T_{\text{calib}}(u) = T_{\text{obs}}(u) - d(u, \text{Probe}) = T_{\text{obs}}(u) - \frac{\text{minping}(u, \text{Probe})}{2}$$
     *(Sử dụng $\text{minping}$ thay vì $\text{ping}$ trung bình để loại bỏ nhiễu hàng đợi mạng ngẫu nhiên).*
   - **Bước 4 (Ước lượng Độ trễ Cạnh Đồ thị qua Đa Vòng Đo)**: Từ tập $\{ T_{\text{calib}}(u) \}$ thu được qua $R$ vòng đào block ngẫu nhiên từ các nguồn phát khác nhau, độ trễ cạnh có hướng giữa hai node láng giềng $u \to v$ được xác định hoàn toàn qua góc nhìn Probe:
     $$d_{\min}(u \to v) = \min_{r, \Delta_r > \epsilon} \left( T_{\text{calib}}(v) - T_{\text{calib}}(u) \right) \quad \text{với } T_{\text{calib}}(v) > T_{\text{calib}}(u) + \epsilon$$
   - **Bước 5 (Xử lý Node Im lặng)**: Nếu node $u$ không gửi bất kỳ thông điệp nào về Probe (do chính sách `-blocksonly`, Probe đã biết block trước, hoặc đứt kết nối), node $u$ tự động được xếp vào tập kiểm duyệt $\mathcal{U}$ để xử phạt bằng Censored Penalty mà không làm gián đoạn tiến trình suy luận.

6. **Đặc tả Cơ chế Phát tán Thông báo Block trong Bitcoin Core & Chế độ Passive Silent của Probe**:
   - **So sánh Cơ chế Delay: Block vs Transaction**:
     * *Giao dịch (Transaction - `MSG_TX`, `MSG_WTX`)*: Bitcoin Core áp dụng cơ chế **Poisson Trickling Delay** để bảo vệ quyền riêng tư người dùng (chống lại phân tích thời gian nhằm truy vết địa chỉ IP phát sinh giao dịch). Thời gian trễ trung bình cho Inbound peers là 5 giây (`INBOUND_INVENTORY_BROADCAST_INTERVAL`), cho Outbound peers là 2 giây (`OUTBOUND_INVENTORY_BROADCAST_INTERVAL`). Mỗi đợt phát tán `inv` cho TX phải chờ đến thời điểm ngẫu nhiên `m_next_inv_send_to_exp`.
     * *Khối (Block - `MSG_BLOCK`, `headers`, `cmpctblock`)*: **HOÀN TOÀN KHÔNG CÓ TRICKLING DELAY (0 GIÂY)**. Để đảm bảo tính ổn định và tính đồng thuận của toàn mạng, việc lan truyền khối cần tốc độ tối đa nhằm giảm thiểu rủi ro orphan/stale blocks. Mã nguồn Bitcoin Core (`src/net_processing.cpp:165-171` & `6083-6115`) quy định rõ: *`Blocks and peers with NetPermissionFlags::NoBan permission bypass this, they are always sent immediately and in the order requested`*. Cụ thể:
       - **BIP 152 High-Bandwidth**: Gửi thẳng gói tin `cmpctblock` ngay trong hàm `NewPoWValidBlock()` mà không qua bất kỳ hàng đợi thông báo nào.
       - **BIP 130 Headers**: Đưa hash vào `peer.m_blocks_for_headers_relay` và gửi đi ngay lập tức trong `SendMessages()`.
       - **Fallback `INV(MSG_BLOCK)`**: Chỉ xảy ra khi peer không hỗ trợ `sendheaders` hoặc số block mới cần báo $> 8$ (`MAX_BLOCKS_TO_ANNOUNCE`), nhưng khi gửi thì `vInv` chứa block cũng được đẩy ngay tức thì, hoàn toàn bypass bộ đếm Poisson của TX.
   - **Tắt Tính năng Phát tán Block Tự động của Nút Probe (Passive Silent Monitor)**:
     * *Vấn đề*: Trong mô hình P2P chuẩn, nếu Probe kết nối tới cả node $u$ và node $v$, khi Probe nhận được block từ $u$ sớm hơn, Probe có thể tự động forward `cmpctblock` hoặc `headers`/`inv` sang cho $v$. Khi đó, node $v$ sẽ không còn phát tán thông báo block đó về Probe nữa (suppressed announcement do $v$ biết Probe đã có block), làm sai lệch hoặc mất hoàn toàn dữ liệu đo $T_{\text{obs}}(v)$.
     * *Giải pháp*: Can thiệp trực tiếp vào mã nguồn C++ của Probe (`src/init.cpp` và `src/net_processing.cpp`), bổ sung cờ dòng lệnh `-txprobedisableblockrelay` (mặc định kích hoạt khi chạy cùng `-txprobelogfile`). Khi cờ này bật:
       1. Vô hiệu hóa việc gửi `cmpctblock` trong `NewPoWValidBlock()`.
       2. Bỏ qua bước xếp hàng `headers`/`inv` trong `UpdatedBlockTip()`.
       3. Bỏ qua continuation block `INV` trong `ProcessGetBlockData()`.
       4. Xóa sạch mọi hàng đợi `m_blocks_for_headers_relay` và `m_blocks_for_inv_relay` trong `SendMessages()`.
     * *Kết quả*: Hai nút Probe trở thành các trạm giám sát thụ động tuyệt đối (pure eavesdroppers), chỉ lắng nghe mọi thông điệp đến từ mạng mà không phát tán bất kỳ thông tin block nào ra ngoài, triệt tiêu hoàn toàn hiệu ứng làm im lặng các node mục tiêu.

---

### 3. Phát biểu Toán học của Bài toán (Formal Problem Definition)

**Đầu vào (Inputs)**:
1. Đồ thị mạng P2P $G = (V, E)$ (Tô-pô Chuẩn $G_{\text{GT}}$ hoặc Tô-pô Suy diễn $G_{\text{inf}}$ từ TxProbe).
2. Dữ liệu độ trễ truyền thông liên kết giữa các node kề nhau.
3. Snapshot trạng thái lan truyền tại mốc thời gian $T_{\text{snap}}$ của block mục tiêu (ví dụ $B_1$ hoặc $B_3$):
   - Danh sách các node quan trắc được $\mathcal{O}$ kèm véc-tơ thời gian nhận $\{ T_{\text{obs}}(u) \}_{u \in \mathcal{O}}$.
   - Danh sách các node còn lại $\mathcal{U} = V \setminus \mathcal{O}$ (chưa nhận hoặc không quan sát được).
   - **Lưu ý đặc biệt**: Nút seeder thực sự $s_{\text{true}}$ **có thể không thuộc $\mathcal{O}$** ($s_{\text{true}} \in \mathcal{U}$ do bị mất dấu hoặc im lặng).

**Mục tiêu Cốt lõi (Core Objective)**:
Dù cho có một số node trong mạng bị mất dấu timestamp, và ngay cả khi **hoàn toàn không thu thập được timestamp từ chính nút hạt giống (Seeder Node)**, thuật toán vẫn phải suy luận chính xác tuyệt đối nút seeder $s^* \in V$ đã phát tán block đó cùng thời điểm phát sóng ước lượng $\hat{t}_0$:
$$s^* = \arg\min_{s \in V} \mathcal{L}\left(s \mid G, \mathcal{O}, \mathcal{U}, T_{\text{snap}}\right)$$
trong đó $\mathcal{L}(s)$ là hàm mất mát đo lường mức độ khớp giữa sóng truyền lan lý thuyết tỏa ra từ ứng viên $s$ và các mốc thời gian quan sát được gián tiếp tại tập $\mathcal{O}$, đồng thời phạt các vi phạm nhân quả đối với tập $\mathcal{U}$.

**Yêu cầu nghiệm chuẩn (Ground Truth Validation)**:
- Nguồn phát thực tế đã biết trước: $s_{\text{true}} = 2$ (Forker Node).
- Thuật toán phải đưa ra bảng xếp hạng toàn bộ 1.000 ứng viên theo thứ tự điểm lỗi tăng dần và kiểm chứng khả năng đưa $s_{\text{true}}$ lên vị trí Top-1 ngay cả khi loại bỏ hoàn toàn timestamp của chính Node 2 khỏi tập quan trắc $\mathcal{O}$.

---

### 4. Các Thách thức Kỹ thuật Cốt lõi (Key Challenges)

1. **Tính Không Hoàn Chỉnh ở Giai đoạn Sớm (Partial Observation & Early Detection)**:
   - Nếu chờ đến khi 100% mạng đã nhận khối thì reorg đã hoàn tất, gây thiệt hại thực tế. Thuật toán buộc phải định vị chính xác nguồn phát từ giai đoạn rất sớm, khi số node biết khối mới chỉ đạt $5\%$, $10\%$, hoặc $25\%$.
   - Tại mốc $5\%$, $|\mathcal{O}| \approx 50$ nodes trong khi $|\mathcal{U}| \approx 950$ nodes. Lượng thông tin dương tính rất thưa thớt.

2. **Thông tin Kiểm duyệt Phải (Right-Censored Data)**:
   - Các node $v \in \mathcal{U}$ không có giá trị thời gian nhận cụ thể tại $T_{\text{snap}}$. Tuy nhiên, chúng cung cấp ràng buộc nhân quả khắt khe: **Nếu $s$ là nguồn phát thực sự, thì sóng truyền lan từ $s$ đến $v$ không thể diễn ra nhanh đến mức $v$ lẽ ra phải nhận được khối trước $T_{\text{snap}}$**. Mọi dự báo vi phạm điều này đều phải bị xử phạt (Censored Penalty).

3. **Tính Đa Chế độ & Bất Đối Xứng của Giao thức Bitcoin BIP 152 (Compact Blocks)**:
   - Khối không lan truyền theo một độ trễ cố định. Theo chuẩn BIP 152, một liên kết $u \to v$ có thể hoạt động ở:
     - **High-Bandwidth Mode**: Node $u$ chủ động đẩy `cmpctblock` ngay cho $v$ (chỉ tốn trễ 1 chặng). Mỗi node chỉ chọn tối đa 3 peer ở chế độ này.
     - **Low-Bandwidth Mode**: Node $u$ gửi `inv`, node $v$ kiểm tra rồi gửi lại `getdata`, sau đó $u$ mới gửi `cmpctblock` (tốn thêm 1 chu kỳ bắt tay RTT).
   - Mô hình khoảng cách phải phản ánh được tính bất định này mà không làm bùng nổ độ phức tạp tính toán.

4. **Nhiễu Đo đạc & Sai số Tô-pô (Measurement Noise & Topology Artifacts)**:
   - Trên hệ thống thực tế chạy 1.002 tiến trình, hàng đợi CPU và cơ chế khóa trong Bitcoin Core (`cs_main`) gây ra biến thiên độ trễ ngẫu nhiên.
   - Khi áp dụng trên tô-pô suy diễn từ TxProbe ($G_{\text{inf}}$), một số cạnh thực bị thiếu hoặc cạnh giả xuất hiện, thuật toán phải đủ bền vững (resilient) để không làm lệch vị trí nguồn phát.

5. **Suy diễn khi Nút Seeder Hoàn toàn Ẩn danh (Unobserved Seeder & Silent Nodes Challenge)**:
   - Nếu trạm giám sát Probe có thể trực tiếp ghi nhận timestamp của node đầu tiên phát tán block, bài toán sẽ trở nên tầm thường (chỉ việc lấy $\arg\min T_{\text{obs}}$).
   - Tuy nhiên, trong kịch bản tấn công thực tế, **kẻ phát tán (seeder) thường cố tình che giấu vết tích** bằng cách không phát tán trực tiếp tới Probe, hoặc Probe bị mất kết nối tới seeder ngay thời điểm phát sóng. Do đó, $s_{\text{true}} \notin \mathcal{O}$.
   - Thuật toán buộc phải **định vị mù (Blind Localization)**: Giải ngược phương trình sóng lan truyền dựa trên chênh lệch pha thời gian (time-difference-of-arrival) giữa các node quan trắc gián tiếp ở xa, từ đó "chiếu ngược" về tâm chấn $s^*$ dù cho tại chính tâm chấn không có bất kỳ quan trắc trực tiếp nào.

---

### 5. Hệ thống Tiêu chí Đánh giá Thực nghiệm (Evaluation Metrics)

| Chỉ số | Ký hiệu / Định nghĩa | Ý nghĩa Thực tiễn |
| :--- | :--- | :--- |
| **Top-1 Hit Rate** | $\mathbb{I}(s^* == s_{\text{true}})$ | Tỷ lệ thuật toán chỉ định chính xác tuyệt đối Node 2 ở vị trí số 1. |
| **Top-$K$ Hit Rate** | $\mathbb{I}(s_{\text{true}} \in \text{Top-}K)$ | Khả năng thu hẹp diện tình nghi về một nhóm nhỏ $K$ nodes ($K \in \{3, 5, 10\}$). |
| **Hop Distance Error** | $\text{ShortestHop}(G, s^*, s_{\text{true}})$ | Khoảng cách bước nhảy đồ thị giữa node dự đoán #1 và Forker thực tế ($0$ là tối ưu). |
| **Temporal Error** | $|\hat{t}_0(s^*) - t_{\text{emit\_true}}|$ | Sai số tuyệt đối giữa thời điểm phát sóng ước lượng và thời điểm Forker bấm nút phát sóng (ms). |
| **Seeder Masking Resilience** | $\text{Rank}(s_{\text{true}} \mid s_{\text{true}} \notin \mathcal{O})$ | Thứ hạng của Node 2 khi bị cố tình che giấu (masking) hoàn toàn timestamp khỏi tập quan trắc. |
| **Topology Resilience** | $\Delta_{\text{metric}} = \text{Metric}(G_{\text{inf}}) - \text{Metric}(G_{\text{GT}})$ | Đo lường mức độ suy giảm hiệu năng khi thay thế tô-pô chuẩn bằng tô-pô suy diễn từ TxProbe. |
| **Execution Latency** | Runtime (seconds/ms) | Thời gian hoàn tất suy luận cho 1 snapshot (yêu cầu $< 1$ giây để đáp ứng thời gian thực). |
