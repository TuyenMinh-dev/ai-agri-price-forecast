# AgriSight — Agricultural Price Monitoring & Forecasting

Hệ thống thu thập dữ liệu giá nông sản thực tế theo ngày tại khu vực Đồng bằng Sông Cửu Long (ĐBSCL) và dự báo giá ngắn hạn theo chuỗi thời gian bằng hồi quy, học máy và mạng nơ-ron hồi quy sâu **LSTM (PyTorch)**, đi kèm ứng dụng Web theo dõi và đánh giá mô hình trực quan.

---

## 1. Tổng quan & Kiến trúc hệ thống

```text
[Smart Crawler 2 tầng (vietnambiz.vn) + NASA POWER API + World Bank Pink Sheet]
                                  │
                                  ▼
                       [Neon Cloud PostgreSQL]
            (products, market_prices, weather_data, forecasts)
                                  │
                 ┌────────────────┴────────────────┐
                 ▼                                 ▼
       [ML / LSTM Pipeline]               [FastAPI REST API]
 (train_baseline, walk-forward,                    │
  differencing Δyₜ, tuning,                        ▼
  worldbank, generate_forecast)        [ReactJS Web App (Vite)]
                                    (Dashboard, Price History,
                                     Forecast & EvaluationPanel)
```

* **Data Pipeline (`scripts/`):** Tự động thu thập giá nông sản hằng ngày từ `vietnambiz.vn` (gốc `luagaoviet.com`, mở rộng cà phê và hồ tiêu) cùng dữ liệu khí tượng từ NASA POWER API, nạp theo lô vào PostgreSQL trên Neon Cloud.
* **ML & Deep Learning (`ml/`):** Tiền xử lý chuỗi thời gian chống rò rỉ dữ liệu (*No Data Leakage*), đối sánh 5 mô hình (`Naïve`, `Linear Regression`, `Random Forest`, `XGBoost`, `PriceLSTM`), thực nghiệm mở rộng với sai phân bậc 1 ($\Delta y_t$), đối chứng dài hạn World Bank và tinh chỉnh siêu tham số tự động.
* **Web Application (`backend/`, `frontend/`):** FastAPI REST API kết nối với giao diện ReactJS (Vite) hiển thị bảng giá mới nhất, biểu đồ lịch sử, so sánh dự báo đa mô hình, bảng chỉ số sai số Walk-Forward (`75 folds`) và tự động lọc các mặt hàng ngừng niêm yết.

---

## 2. Nguồn dữ liệu & Kỷ luật chống rò rỉ dữ liệu (No Data Leakage)

| Nguồn dữ liệu | Vai trò | Phạm vi / Quy mô | Liên kết nguồn |
| :--- | :--- | :--- | :--- |
| **VietnamBiz / Hiệp hội Lương thực Việt Nam (`luagaoviet.com`)** | Dữ liệu chính huấn luyện & vận hành Web (`scripts/crawler/`) | **`1.261` bản ghi** lúa gạo ĐBSCL (`1.767` bản ghi nông sản, **12 mặt hàng**; sau tạo trễ: `1.187` quan sát — `956` Train / `231` Test) | [vietnambiz.vn/chu-de/gao-41.htm](https://vietnambiz.vn/chu-de/gao-41.htm) |
| **NASA POWER Project** | Dữ liệu khí tượng Cần Thơ đối chứng biến ngoại sinh (`scripts/data_external/`) | Nhiệt độ, độ ẩm, lượng mưa theo ngày (độ trễ cập nhật thực tế `2–4 ngày`) | [power.larc.nasa.gov](https://power.larc.nasa.gov/) |
| **World Bank Commodity Price Data (Pink Sheet)** | Dữ liệu đối chứng dài hạn độc lập (`evaluate_worldbank_benchmark.py`) | Giá gạo 5% tấm theo tháng (USD/tấn): **Việt Nam** (`239 tháng`, ~20 năm) & **Thái Lan** (`777 tháng`, ~65 năm) | [worldbank.org/.../commodity-markets](https://www.worldbank.org/en/research/commodity-markets) |

* **Kiểm toán nguồn dữ liệu:** Toàn bộ bản ghi có trường `source` lưu vết trong `docs/DATA_SOURCES.md`. Smart Crawler 2 tầng tự động bóc tách bản tin thị trường hằng ngày và fallback sang bảng tổng quan vào ngày nghỉ.
* **Nguyên tắc chống Data Leakage:**
  1. Giữ nguyên ngày giao dịch thực tế (không nội suy ngày nghỉ Chủ nhật).
  2. Tách `Train/Test` và `Walk-Forward` theo trình tự thời gian (không xáo trộn ngẫu nhiên).
  3. Toàn bộ đặc trưng `lag`/`rolling` chỉ tính từ quá khứ; `MinMaxScaler` và `GridSearchCV` (`TimeSeriesSplit`) chỉ `fit` trên tập Train của từng lát cắt.

---

## 3. Các mô hình sử dụng & Cấu hình chính

| Mô hình | Vai trò / Thiết lập chính |
| :--- | :--- |
| **Naïve** *(Baseline)* | Lấy trực tiếp giá phiên trước ($\hat{y}_t = y_{t-1}$) làm đường chuẩn cơ sở |
| **Linear Regression** | Hồi quy tuyến tính đa biến trên bộ đặc trưng trễ (`lag_1`, `rolling_mean_3`, `day_of_week`) |
| **Random Forest** | Tổ hợp cây quyết định (Bagging), mặc định `n_estimators=100` |
| **XGBoost** | Tăng cường độ dốc (Gradient Boosting), mặc định `n_estimators=100` |
| **PriceLSTM** *(PyTorch)* | `LSTM_WINDOW=3` (ở 80/20), `hidden_size=32`, `100 epochs`, `Adam (lr=0.005)`, `MinMaxScaler` fit trên Train |

Độ đo đánh giá sử dụng xuyên suốt: **`MAE`**, **`RMSE`**, **`MAPE`**.

---

## 4. Tổng hợp toàn bộ kết quả thực nghiệm

### 4.1. Lựa chọn đặc trưng & Đối chứng biến thời tiết
* **So sánh đặc trưng (`ml/experiments/enhanced_features.py`, `docs/feature_comparison_results.csv`):** Đối chứng bộ **3 biến cơ sở** (`lag_1`, `rolling_mean_3`, `day_of_week`) với bộ **7 biến mở rộng** (+ `lag_2`, `lag_7`, `rolling_mean_7`, `price_change`). Kết quả cho thấy bộ mở rộng không cải thiện đồng đều nên chốt **bộ 3 biến cơ sở** gọn nhẹ.
* **Đối chứng thời tiết (`ml/experiments/test_weather_*.py`):** Bổ sung dữ liệu khí tượng NASA POWER (`01/09/2026 – 23/11/2026`) không giúp giảm sai số đồng nhất và gặp độ trễ cập nhật 2–4 ngày → **không tích hợp vào pipeline vận hành chính**.

### 4.2. Đối sánh tổng hợp 5 mô hình — Tập 80/20, Giá gốc (`train_baseline.py`)
*Dữ liệu thực từ `21/04/2026` đến `25/11/2026` (`1.261` bản ghi lúa gạo; sau tạo trễ: `1.187` quan sát — `956` Train / `231` Test).*

| Mô hình | MAE (VND/kg) | Nhận xét |
| :--- | :---: | :--- |
| **Naïve** *(Baseline)* | `41,75` | Đường chuẩn cơ sở, phản ánh quán tính giá ngày cao |
| **Linear Regression** | **`45,30`** | Mô hình AI tốt nhất ở chế độ giá gốc |
| **Random Forest** | `104,90` | Hạn chế không ngoại suy được khi giá vượt đỉnh lịch sử |
| **PriceLSTM** *(PyTorch, W=3)* | `138,26` | Chịu độ trễ trước xu hướng giá không dừng |
| **XGBoost** | `166,49` | Dễ khớp nhiễu ngắn hạn ở chế độ giá gốc |

### 4.3. Kiểm định cuốn chiếu Walk-Forward — 6 folds/mặt hàng (`evaluate_walk_forward.py`)
* Mỗi chủng loại lúa gạo được chia thành 7 phần (1 phần Train khởi tạo + 6 phần Test liên tiếp — `docs/walk_forward_results.csv`).
* Với các mặt hàng chủ lực chuỗi dài (`>120` phiên) như `NL IR 504` (`45,38 ± 23,20 VND/kg`) hay `Cám` (`53,55 ± 29,88 VND/kg`), **`Linear Regression`** duy trì sai số thấp và ổn định vượt trội; các mặt hàng mùa vụ ngắn (`NL OM 5451`, `24` phiên) có độ biến động lớn giữa các fold đầu.

### 4.4. Dự báo biến thiên giá $\Delta y_t = y_t - y_{t-1}$ — 75 folds (`evaluate_differencing.py`)
Chuyển biến mục tiêu sang mức biến thiên giá theo ngày ($\Delta y_t$), dự báo $\Delta \hat{y}_t$ bằng các đặc trưng dừng (`delta_lag_1`, `momentum_3`, `day_of_week` cho mô hình bảng; chuỗi trượt 14 bước chuẩn hóa `[-1, 1]` cho `PriceLSTM`), sau đó khôi phục $\hat{y}_t = y_{t-1} + \Delta\hat{y}_t$. Tổng hợp trên **75 folds** cộng gộp từ 12 mặt hàng ĐBSCL (`docs/differencing_results.csv`):

| Mô hình | Giá gốc MAE | Giá gốc RMSE | Giá gốc MAPE | Sai phân $\Delta y_t$ MAE | Sai phân $\Delta y_t$ RMSE | Sai phân $\Delta y_t$ MAPE | Giảm MAE |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Linear Regression** | `226,20` | `258,55` | `2,32%` | `66,87` | `104,76` | `0,79%` | `-70,4%` |
| **Random Forest** | `193,51` | `228,72` | `2,41%` | `61,33` | `102,47` | `0,74%` | `-68,3%` |
| **XGBoost** | `208,21` | `247,28` | `2,54%` | `60,22` | `102,38` | `0,74%` | `-71,1%` |
| **PriceLSTM** *(PyTorch)* | `154,87` | `184,85` | `1,85%` | **`59,58`** | **`96,09`** | **`0,71%`** | **`-61,5%`** |

### 4.5. Đối chứng dài hạn trên dữ liệu World Bank — 6 folds/chuỗi (`evaluate_worldbank_benchmark.py`)
Đơn vị: `USD/tấn` (`docs/worldbank_benchmark_results.csv`):

* **Gạo 5% tấm Thái Lan (`777 tháng`, ~65 năm):** Với sai phân $\Delta y_t$, cả **`Linear Regression` (`13,33 USD/tấn`, MAPE `3,76%`)** và **`PriceLSTM` (`13,56 USD/tấn`, MAPE `3,83%`)** đều **vượt thắng đường chuẩn `Naïve` (`13,84 USD/tấn`, MAPE `3,92%`)**.
* **Gạo 5% tấm Việt Nam (`239 tháng`, ~20 năm):** Kỹ thuật $\Delta y_t$ giúp mô hình cây giảm gần **50%** sai số; `Linear Regression` (`17,68`) & `PriceLSTM` (`17,98`) tiệm cận `Naïve` (`17,54`).

<details>
<summary><b>Xem bảng số liệu chi tiết World Bank (USD/tấn)</b></summary>

| Chuỗi dữ liệu | Mô hình | Giá gốc MAE | Giá gốc RMSE | Giá gốc MAPE | Sai phân MAE | Sai phân RMSE | Sai phân MAPE |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Gạo 5% tấm VN** (`239 tháng`) | Naïve | `17,54` | `28,93` | `3,76%` | — | — | — |
| | Linear Regression | `19,04` | `30,70` | `4,06%` | **`17,68`** | `30,26` | **`3,77%`** |
| | Random Forest | `41,65` | `57,96` | `9,13%` | `20,19` | `35,76` | `4,52%` |
| | XGBoost | `40,66` | `53,40` | `8,81%` | `20,09` | `32,24` | `4,43%` |
| | PriceLSTM | `25,11` | `38,30` | `5,33%` | `17,98` | **`29,10`** | `3,87%` |
| **Gạo 5% tấm Thái Lan** (`777 tháng`) | Naïve | `13,84` | `22,42` | `3,92%` | — | — | — |
| | **Linear Regression** | `13,66` | `21,78` | `3,84%` | **`13,33`** | **`21,35`** | **`3,76%`** |
| | Random Forest | `30,19` | `47,20` | `8,12%` | `15,19` | `23,68` | `4,43%` |
| | XGBoost | `33,62` | `51,47` | `8,83%` | `16,86` | `26,33` | `5,07%` |
| | **PriceLSTM** | `24,46` | `37,70` | `6,65%` | **`13,56`** | **`21,96`** | **`3,83%`** |

</details>

### 4.6. Tinh chỉnh siêu tham số tự động (`tune_hyperparams.py`)
Thí nghiệm độc lập trên ảnh chụp dữ liệu từ Neon PostgreSQL ngày `19/12/2026` (`1.184` mẫu Train / `302` mẫu Test, tách theo thời gian 80/20, `docs/hyperparam_tuning_results.csv`):

| Mô hình | Chế độ | Siêu tham số | MAE (VND/kg) | RMSE (VND/kg) | MAPE (%) |
| :--- | :--- | :--- | :---: | :---: | :---: |
| **Random Forest** | Mặc định | `n_estimators=100, max_depth=None` | `112,66` | `170,73` | `1,44%` |
| **Random Forest** | `GridSearchCV (TimeSeriesSplit=5)` | `n_estimators=100, min_samples_split=5` | **`105,64`** | **`157,74`** | **`1,34%`** |
| **XGBoost** | Mặc định | `n_estimators=100, max_depth=6, lr=0.3` | `107,60` | `173,31` | `1,39%` |
| **XGBoost** | `GridSearchCV (TimeSeriesSplit=5)` | `n_estimators=100, max_depth=3, lr=0.1` | **`89,99`** | **`138,51`** | **`1,15%`** |
| **PriceLSTM** | Cố định `100 epochs` | `hidden=32, lr=0.005` | **`160,93`** | **`201,48`** | **`2,04%`** |
| **PriceLSTM** | `Early Stopping (patience=15)` | `avg_best_epoch=19,9` *(val 20% cuối Train)* | `558,07` | `724,20` | `6,75%` |

---

## 5. Ứng dụng Web AgriSight

* **Dashboard (Tổng quan):** Bảng giá mới nhất, mức biến động theo ngày và dự báo phiên kế tiếp cho các mặt hàng đang giao dịch.
* **Price History (Biểu đồ lịch sử):** Theo dõi chuỗi giá thực tế tương tác theo từng mặt hàng và khung thời gian.
* **Forecast & Evaluation (`ForecastPage` + `EvaluationPanel`):** So sánh dự báo của 4 mô hình, hiển thị **Bảng chỉ số sai số Walk-Forward (`75 folds`)** kèm cột `MAE trước cải tiến (Raw)`, và thông báo trạng thái rõ ràng đối với các mặt hàng đã ngừng niêm yết (như `NL CL 555`, `Tấm 3,4`).

---

## 6. Cấu trúc thư mục

```text
├── backend/                   # FastAPI REST API & SQLAlchemy models (Neon PostgreSQL)
│   └── app/api/               # prices.py, forecasts.py
├── data/
│   ├── external/              # Dữ liệu World Bank (CMO-Historical-Data-Monthly.xlsx, CSV)
│   ├── raw/                   # Dữ liệu giá thu thập thô (rice/coffee/pepper CSV)
│   └── processed/             # Dữ liệu đã xử lý
├── frontend/                  # ReactJS (Vite) + Recharts
│   └── src/
│       ├── components/        # EvaluationPanel/, PriceBoard/, PriceChart/, ComparisonTable/...
│       └── pages/             # Dashboard, PricePage, TrendPage, ForecastPage
├── ml/
│   ├── features/              # build_features.py — tải dữ liệu từ DB & tạo đặc trưng
│   ├── models/                # train_baseline.py (5 mô hình) & generate_forecast.py
│   └── experiments/           # enhanced_features, evaluate_walk_forward,
│                              # evaluate_differencing, evaluate_worldbank_benchmark,
│                              # tune_hyperparams, test_weather_*
├── scripts/
│   ├── crawler/               # Smart crawlers (rice/pepper/coffee) & run_all_crawlers.bat
│   ├── db/                    # create_tables.py & load_crawler_data.py (batch -> PostgreSQL)
│   └── data_external/         # fetch_weather_data.py (NASA POWER) & process_worldbank_data.py
└── docs/                      # DATA_SOURCES.md, CSV kết quả thực nghiệm & figures/
```

---

## 7. Hướng dẫn cài đặt & tái lập thực nghiệm

### Yêu cầu môi trường
* Windows 11 (khuyến nghị), Python `3.10+` (`3.11–3.14`), Node.js `18+`, PostgreSQL (Neon Cloud).
* Hạt giống ngẫu nhiên cố định: `SEED = 42`.

### Bước 1: Cài đặt thư viện & cấu hình `.env`
```bash
git clone https://github.com/TuyenMinh-dev/ai-agri-price-forecast.git
cd ai-agri-price-forecast

pip install -r requirements.txt
pip install torch
```
Tạo file `.env` từ `.env.example` ở thư mục gốc và khai báo chuỗi kết nối CSDL:
```env
DATABASE_URL=postgresql://<user>:<password>@<host>/<db>?sslmode=require
```

### Bước 2: Chạy Pipeline dữ liệu & Tái lập toàn bộ thí nghiệm
```bash
# Pipeline tự động hằng ngày (crawl giá, nạp DB, lấy thời tiết, sinh dự báo)
scripts\crawler\run_all_crawlers.bat

# Các lệnh dưới chạy từ thư mục gốc dự án:

# 1. Huấn luyện & đối sánh 5 mô hình (80/20)
python ml/models/train_baseline.py

# 2. Thẩm định Walk-Forward (6 folds/mặt hàng)
python ml/experiments/evaluate_walk_forward.py

# 3. Thực nghiệm đối chứng bộ đặc trưng mở rộng
python ml/experiments/enhanced_features.py

# 4. Thực nghiệm dự báo sai phân bậc 1 (75 folds)
python ml/experiments/evaluate_differencing.py

# 5. Đối chứng dài hạn trên dữ liệu World Bank
python ml/experiments/evaluate_worldbank_benchmark.py

# 6. Tinh chỉnh siêu tham số tự động (TimeSeriesSplit & Early Stopping)
python ml/experiments/tune_hyperparams.py
```

### Bước 3: Khởi chạy ứng dụng Web AgriSight
```bash
# Terminal 1 — Backend (http://127.0.0.1:8000)
cd backend
python -m uvicorn app.main:app --reload

# Terminal 2 — Frontend (http://localhost:5173)
cd frontend
npm install
npm run dev
```
