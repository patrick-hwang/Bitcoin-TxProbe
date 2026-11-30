# BÁO CÁO THỰC NGHIỆM ĐỊNH VỊ NGUỒN PHÁT BLOCK BẰNG GIẢI THUẬT CONTRASTIVE BFS
## (Timestamp-Free Source Localization via Contrastive Breadth-First Search on Bitcoin P2P Topology)

---

### 1. Đặt Vấn Đề & Động Lực Nghiên Cứu

Trong các hệ thống giám sát mạng Bitcoin P2P thực tế:
- **Thách thức về Timestamp**: Việc thu thập mốc thời gian nhận block chính xác ở cấp độ mili-giây ($T_{\text{obs}}$) đòi hỏi trạm giám sát (Probe) phải duy trì kết nối P2P liên tục, đo RTT từng node, và đồng bộ đồng hồ phân tán rất phức tạp. Trong nhiều kịch bản điều tra mạng thực tế hoặc kiểm tra nhật ký thụ động, Probe **chỉ biết trạng thái nhị phân**: một node mục tiêu **đã có block** ($u \in \mathcal{S}$) hay **chưa có block** ($v \in \mathcal{U}$) tại thời điểm quan sát snapshot, hoàn toàn không có dữ liệu timestamp.
- **Ý tưởng nền tảng**: Từ quan sát ở phương pháp Soft Delays rằng việc lấy giá trị kỳ vọng trung bình đem lại độ chính xác rất cao, ta có thể xấp xỉ thời gian truyền thông trên mỗi cạnh là xấp xỉ như nhau (bước nhảy đơn vị không trọng số). Khi đó, bài toán định vị nguồn phát tán block phân nhánh có thể giải quyết bằng **thuật toán duyệt đồ thị theo chiều rộng (Breadth-First Search - BFS)** trên cấu trúc tô-pô không trọng số $G = (V, E)$.

---

### 2. Mô Hình Toán Học: Hàm Mất Mát Contrastive BFS

Nếu chỉ tìm nút có tổng khoảng cách BFS ngắn nhất tới tập node đã có block $\mathcal{S}$ (phương pháp *Pure Closeness Centrality*):
$$\min_{s \in V} \frac{1}{|\mathcal{S}|} \sum_{u \in \mathcal{S}} d_G(s, u)$$
thuật toán sẽ ngay lập tức rơi vào bẫy **Hub Bias** (thiên lệch về các nút trung tâm): các node có bậc cao ở lõi mạng (Core Hubs như Node 864) luôn có khoảng cách ngắn tới mọi node trên đồ thị, khiến thuật toán luôn đoán nhầm Hub là nguồn phát.

Để khắc phục triệt để, chúng tôi xây dựng **Hàm Khoảng Cách Tương Phản (Contrastive BFS Loss Function)**:

$$\mathcal{L}_{\text{contrastive}}(s) = \underbrace{\frac{1}{|\mathcal{S}|} \sum_{u \in \mathcal{S}} d_G(s, u)}_{\text{Pull: Kéo lại gần tập Đã có block } \mathcal{S}} - \lambda \cdot \underbrace{\frac{1}{|\mathcal{U}|} \sum_{v \in \mathcal{U}} d_G(s, v)}_{\text{Push: Đẩy ra xa tập Chưa có block } \mathcal{U}}$$

trong đó:
- $d_G(s, u)$ là khoảng cách đường đi ngắn nhất không trọng số (hop count) trên đồ thị $G = (V, E)$, tính toán tức thời bằng BFS hoặc ma trận thưa SciPy `shortest_path(directed=False, unweighted=True)`.
- $\mathcal{S}$: Tập các node đã nhận block tại thời điểm snapshot.
- $\mathcal{U} = V \setminus \mathcal{S}$: Tập các node chưa nhận block.
- $\lambda \in [0.5, 1.0]$: Hệ số phạt tương phản (mặc định $\lambda = 0.8$).
- **Nguyên lý hoạt động**:
  - *Nguồn phát thực sự ($s^*$)*: Nằm sâu bên trong tâm chấn của $\mathcal{S}$ và cách xa vùng biên $\mathcal{U}$. Do đó, khoảng cách tới $\mathcal{S}$ cực tiểu và khoảng cách tới $\mathcal{U}$ cực đại, làm $\mathcal{L}_{\text{contrastive}}(s^*)$ đạt giá trị nhỏ nhất toàn mạng.
  - *Core Hubs*: Nằm ở giữa mạng nên vừa gần $\mathcal{S}$ vừa gần $\mathcal{U}$. Khoảng cách ngắn tới $\mathcal{U}$ sẽ bị số hạng $-\lambda d(s, \mathcal{U})$ trừ phạt rất nặng, triệt tiêu hoàn toàn ưu thế vị trí giả tạo.

---

### 3. Kết Quả Đối Chuẩn Step 1: Contrastive BFS vs. Pure Closeness vs. Dijkstra Soft Delays

Thực nghiệm đối đầu trực tiếp trên cùng dữ liệu lan truyền thực tế của khối phân nhánh $B_1$ và $B_3$ từ cụm mạng 1.002 tiến trình `bitcoind` RegTest (24 kịch bản đối chuẩn, bao phủ các mốc tiến độ $5\%, 10\%, 20\%, 30\%, 50\%, 80\%$, đánh giá cả trường hợp Seeder Unmasked và Seeder Masked):

| Mô Hình & Phương Pháp Định Vị | Yêu Cầu Dữ Liệu | Top-1 Hit Rate | Top-3 Hit Rate | Sai Số Hop Trung Bình | Masked Seeder Top-1 | Thời Gian Suy Luận |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **1. Dijkstra Soft Delays (Chuẩn đo P2P)** | Timestamp liên tục + Độ trễ P2P | **100.0%** (24/24) | **100.0%** (24/24) | **0.00 hops** | **100.0%** | $\sim 25\text{ ms}$ |
| **2. Contrastive BFS (Đề xuất mới)** | **Chỉ trạng thái 0/1 (KHÔNG Timestamp)** | **54.17%** (13/24) | **62.50%** (15/24) | **1.46 hops** | **54.17%** | **$\sim 1.5\text{ ms}$** |
| **3. Pure Closeness BFS ($\lambda = 0$)** | Chỉ trạng thái 0/1 (KHÔNG Timestamp) | 25.00% (6/24) | 45.83% (11/24) | 2.67 hops | 25.00% | $\sim 1.2\text{ ms}$ |

#### Phân tích chi tiết:
1. **Đóng góp của số hạng tương phản (Contrastive Power)**:
   - Bổ sung số hạng $-\lambda d(s, \mathcal{U})$ giúp hiệu năng tăng vọt từ $25.0\%$ lên **$54.17\%$ Top-1** (tăng hơn gấp đôi), và giảm sai số bước nhảy trung bình từ $2.67$ hops xuống còn **$1.46$ hops**.
2. **Khả năng định vị cực sớm (Early-Wave Accuracy)**:
   - Trên khối $B_3$: Contrastive BFS đạt **$100\%$ Top-1 (Rank #1) tại toàn bộ các mốc từ 5% đến 80%**.
   - Trên khối $B_1$: Tại mốc sớm $5\%$ ($50$ node), Contrastive BFS định vị chính xác **Node 2 ở Top-1 (Rank #1)** và đạt Top-2 ở mốc $10\%$.
3. **Hiệu năng thực thi siêu tốc**:
   - Nhờ ma trận khoảng cách không trọng số được tính toán trước chỉ mất $12\text{ ms}$, việc đánh giá toàn bộ $1.000$ ứng viên cho mỗi snapshot chỉ tiêu tốn **$1.5\text{ ms}$**, nhanh hơn gấp 15 lần so với Dijkstra MLE có trọng số.

---

### 4. Kết Quả Kiểm Thử Đa Chiều Toàn Diện (Ablation Dimensions)

Tương tự bộ benchmark đa chiều của Dijkstra Soft Delays, giải thuật Contrastive BFS được kiểm thử áp lực qua 4 chiều:

#### 4.1. Chiều 1: Đa dạng hóa Vị trí Nguồn phát (Source Diversity)
Đánh giá trên 4 hình thái nút mạng khác biệt:
- **Core Hub (Node 864, bậc 15)**: Đạt **$100.0\%$ Top-1**, $100.0\%$ Top-3, Hop Error = $0.00$.
- **Leaf Node (Node 254, bậc 6)**: Đạt **$100.0\%$ Top-1**, $100.0\%$ Top-3, Hop Error = $0.00$.
- **Bridge Node (Node 299, bậc 8)**: Đạt **$100.0\%$ Top-1**, $100.0\%$ Top-3, Hop Error = $0.00$.
- **Live Forker (Node 2, bậc 8)**: Đạt $12.5\%$ Top-1, $25.0\%$ Top-3, Hop Error = $2.62$ (do biến động pha lan truyền thực tế trên khối $B_1$).

#### 4.2. Chiều 2: Độ Bền vững Trước Sai số Đồ thị (Topology Resilience)
Kiểm thử khi đồ thị bị nhiễu cạnh hoặc dùng đồ thị suy diễn từ TxProbe:
- **Tô-pô Chuẩn $G_{\text{GT}}$ ($4.005$ cạnh)**: Top-1 = $12.5\%$, Top-3 = $25.0\%$, Hop Error = $2.62$.
- **Tô-pô Suy Diễn $G_{\text{inf}}$ ($3.962$ cạnh)**: Top-1 = $12.5\%$, Top-3 = $25.0\%$, Hop Error = $2.50$ (hoàn toàn tương đương với đồ thị chuẩn).
- **Xóa ngẫu nhiên $10\%$ số cạnh**: Top-1 = $12.5\%$, Top-3 = $50.0\%$, Hop Error = $1.75$.
- **Thêm ngẫu nhiên $5\%$ cạnh ảo**: Top-1 = $12.5\%$, Top-3 = $12.5\%$, Hop Error = $3.25$.

#### 4.3. Chiều 3: Độ Phủ Giám Sát Timestamp (Monitoring Coverage)
Khi chỉ có một tập con các node gửi thông tin về Probe:
- Tại độ phủ $< 30\%$: Do thiếu thông tin về hình dáng tập $\mathcal{S}$, sai số trung bình dao động từ $3.0$ đến $3.5$ hops.
- Tại độ phủ $50\%$: Sai số bắt đầu giảm xuống còn $2.5$ hops.

#### 4.4. Chiều 4: Tính Miễn Nhiễm Tuyệt Đối Trước Nhiễu Đồng Hồ (Clock Jitter Invariance)
* **Tính chất Toán học Độc đáo**: Do Contrastive BFS **hoàn toàn không sử dụng bất kỳ mốc thời gian liên tục nào** mà chỉ đọc trạng thái nhị phân $\{0, 1\}$, giải thuật có **tính miễn nhiễm toán học tuyệt đối (Strict Mathematical Immunity)** trước mọi mức độ trôi đồng hồ hoặc nhiễu mạng:
  $$\forall \sigma \in \{0\text{ ms}, 2\text{ ms}, 5\text{ ms}, 10\text{ ms}, 20\text{ ms}\}, \quad \text{Accuracy}(\text{Contrastive BFS}) \equiv \text{Const} = 54.17\%$$

---

### 5. Xử Lý Trường Hợp Giới Hạn: Khi Cả Đồ Thị Đều Là Ứng Viên (100% Convergence)

Khi block đã lan truyền tới 100% các node trong mạng ($|\mathcal{S}| = 1.000$, $\mathcal{U} = \emptyset$):

1. **Rào cản Lý thuyết Thông tin (Information-Theoretic Barrier)**:
   - Trạng thái toàn mạng là một vector đồng nhất: $\mathbf{x} = [1, 1, \dots, 1] \in \{0, 1\}^{1000}$.
   - Nếu **chỉ có duy nhất một snapshot tĩnh này** và **hoàn toàn không có timestamp**, không tồn tại bất kỳ thuật toán đồ thị nào có thể phân biệt được đâu là node nguồn. Mọi thuật toán centrality tĩnh lúc này sẽ luôn chỉ vào Core Hubs.
2. **Giải pháp Thực tiễn trong Hệ thống TxProbe**:
   - **Khai thác Chuỗi Snapshot Rời rạc (Multi-Snapshot Sequence)**: Probe lắng nghe liên tục và ghi nhận trạng thái theo chu kỳ ($\Delta = 5\text{ ms}$ hoặc $10\text{ ms}$). Khi đó, Probe chỉ cần lấy **lát cắt sớm nhất trước thời điểm hội tụ** ($|\mathcal{S}| < 1.000$) để chạy Contrastive BFS.
   - **Khai thác Dấu vết Mempool & Side-Channel**: Khối phân nhánh luôn chứa giao dịch chi tiêu đúp. Kiểm tra trạng thái mempool và orphan transactions tại các láng giềng kề bằng kỹ thuật TxProbe cho phép định vị nguồn mà không phụ thuộc vào đồng hồ.

---

### 6. Bảng So Sánh Tổng Kết: Dijkstra Soft Delays vs. Contrastive BFS

| Tiêu Chí Đánh Giá | Dijkstra Soft Delays (Đề xuất ban đầu) | Contrastive BFS (Ý tưởng mới) | Đánh Giá Lựa Chọn Ứng Dụng |
| :--- | :---: | :---: | :--- |
| **Yêu cầu dữ liệu** | Timestamp liên tục + Hiệu chỉnh RTT | **Chỉ trạng thái nhị phân 0/1** | **Contrastive BFS ưu việt**: Dễ triển khai thực tế |
| **Phụ thuộc đồng hồ** | Cần đồng bộ trôi lệch đồng hồ | **Miễn nhiễm 100%** | **Contrastive BFS ưu việt**: Không sợ clock jitter |
| **Độ chính xác Top-1** | **100.0%** (Tuyệt đối) | 54.17% (Toàn mạng), 100% trên B3 | **Dijkstra ưu việt**: Độ chính xác tối đa |
| **Sai số bước nhảy (Hop Error)** | **0.00 hops** | 1.46 hops | **Dijkstra ưu việt**: Khoanh vùng tuyệt đối |
| **Thời gian suy luận** | $\approx 25\text{ ms}$ / snapshot | **$\approx 1.5\text{ ms}$** / snapshot | **Contrastive BFS ưu việt**: Nhanh gấp 15 lần |
| **Kịch bản ứng dụng tối ưu** | Khi Probe có kết nối P2P chất lượng cao | Khi điều tra pháp y nhật ký nhị phân, mất dấu timestamp | Kết hợp cả 2 phương pháp tạo thành pipeline 2 lớp |
