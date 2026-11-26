# Benchmark & Observability Report — Day 14

> Mọi con số lấy từ report JSON (`reports/`), CSV của Locust (`benchmark-results/`) và output Prometheus/Jaeger thật.

**Họ tên:** Phan Đào Minh Quân
**Ngày chạy:** 2026-11-26
**Môi trường:** Laptop Windows 11, WSL2 Ubuntu (12 vCPU, 3,7 GB RAM cấp cho WSL), Python 3.12; Docker Desktop 29.9.3 (stack production: mỗi container agent giới hạn 0,5 CPU / 256 MB).

---

## 1. SLO của agent

| SLI | SLO | Lý do chọn ngưỡng này |
|---|---|---|
| p95 latency `/ask` | < 500 ms (load test develop) · < 1 s (alert production) | Mock LLM mất ~120–180 ms/call, p95 bình thường đo được ~220–265 ms. 500 ms chừa gấp đôi cho jitter; production đo qua Nginx và có thêm tail latency nên alert đặt 1 s để không báo động giả |
| Error rate `/ask` | < 2 % (load test) · < 5 % (alert) | Mock có 1 % lỗi upstream mặc định. 2 % là mức "vẫn bình thường"; alert ở 5 % trong 1 phút để chỉ báo khi thật sự có sự cố |
| Accuracy trên golden dataset | ≥ 85 % (CI chặn merge), mục tiêu 100 % trước khi release | Dưới 85 % nghĩa là trả lời sai > 3/23 câu; mọi câu trong dataset đều có tài liệu trong KB nên bản release phải đạt 100 % và không có regression |

---

## 2. Benchmark hiệu năng (develop, `load_test.py`)

### 2.1 Concurrency vs latency (agent v2, 300 request mỗi mức)

| Concurrency | RPS | p50 (ms) | p95 (ms) | p99 (ms) | Error rate | SLO |
|---|---|---|---|---|---|---|
| 1 | 4.22 | 192.6 | 230.3 | 1706.0 | 0.67 % | ✅ PASS |
| 10 | 46.44 | 191.6 | 221.9 | 1662.3 | 0.33 % | ✅ PASS |
| 50 | 120.22 | 193.8 | 265.6 | 1708.6 | 1.33 % | ✅ PASS |
| 100 | 67.35 | 395.7 | 2387.7 | 2989.9 | 0.33 % | ❌ FAIL (p95) |

Nguồn: `reports/load_v2_c1.json`, `load_v2_c10.json`, `load_v2_c50.json`, `load_v2_c100.json`.

**Nhận xét:** RPS chỉ tăng gần tuyến tính ở mức thấp. Từ 1 → 10, RPS tăng ~11 lần (4,22 → 46,44) đúng như định luật Little: RPS ≈ concurrency / latency = 10 / 0,212 s ≈ 47. Từ 10 → 50, RPS chỉ tăng 2,6 lần (lý thuyết ~5 lần) và p95 bắt đầu tăng: agent chạy 1 process uvicorn, một event loop xử lý mọi request (parse JSON, ghi log JSON đồng bộ ra file, đo metric), nên tới một mức nó thành nút thắt và request phải xếp hàng. Ở 100, hệ thống quá tải: RPS **giảm** còn 67, p50 tăng gấp đôi (395,7 ms) và p95 vượt SLO (2,4 s) vì request chờ trong hàng đợi lâu hơn thời gian xử lý thật. Ngoài ra mỗi mức chỉ có 300 request, ở concurrency 100 cả lượt chạy chỉ kéo dài 4,45 s nên giai đoạn khởi động/kết thúc chiếm tỉ lệ lớn. Muốn tăng throughput phải scale ngang (nhiều process/instance), không phải tăng concurrency phía client.

p99 ~1,7 s ở mọi mức là do `MOCK_SLOW_RATE=0.03`: 3 % request bị cộng thêm 1,5 s, nên p99 luôn rơi vào nhóm request chậm, trong khi p95 không bị ảnh hưởng.

### 2.2 Tail latency (300 request, concurrency 20)

| `MOCK_SLOW_RATE` | avg (ms) | p95 (ms) | p99 (ms) |
|---|---|---|---|
| 0 | 197.8 | 251.9 | 273.8 |
| 0.03 (mặc định) | 223.3 | 224.6 | 1683.2 |
| 0.1 | 318.3 | 1686.7 | 1714.0 |

Nguồn: `reports/load_v2_slow_0.json`, `load_v2_slow_0.03.json`, `load_v2_slow_0.1.json` (ba lượt chạy liên tiếp trong cùng điều kiện máy). p50 gần như không đổi ở cả 3 mức (194,2 / 194,7 / 195,7 ms). RPS giảm 97,65 → 63,85 → 52,42.

**Nhận xét:** Chỉ số nhạy nhất là **p99**, sau đó là p95; avg kém nhạy nhất.

- 0 → 0,03: chỉ 3 % request chậm thêm 1,5 s. avg tăng ~13 % (197,8 → 223,3 ms) và trông vẫn "ổn", p95 thậm chí không đổi (vì 3 % < 5 %), nhưng **p99 tăng hơn 6 lần** (273,8 → 1683,2 ms).
- 0,03 → 0,1: 10 % request chậm đã vượt ngưỡng 5 %, nên **p95 nhảy từ 224,6 lên 1686,7 ms** và vi phạm SLO 500 ms, trong khi avg chỉ là 318,3 ms, vẫn thấp hơn SLO.

Average trộn 90–97 % request nhanh với vài request rất chậm, nên che mất trải nghiệm của nhóm người dùng bị chậm. Nếu đặt SLO theo average (vd < 500 ms) thì cả ba trường hợp đều "đạt", dù ở mức 0,1 cứ 10 người lại có 1 người chờ gần 1,7 s. Vì vậy SLO đặt theo **p95/p99**: nó trả lời câu hỏi "95 %/99 % người dùng chờ tối đa bao lâu", và phát hiện được tail latency ngay khi nó xuất hiện.

---

## 3. Benchmark chất lượng (develop, `eval/run_eval.py`)

| Chỉ số | Agent v1 | Agent v2 | Agent v2 (sau khi sửa KB) |
|---|---|---|---|
| Accuracy | 4.3 % (1/23) | 91.3 % (21/23) | 100 % (23/23) |
| Avg tokens / câu | 57.1 | 109.0 | 116.3 |
| Tổng cost (USD) | 0.000404 | 0.000760 | 0.000813 |
| Cost / câu đúng (USD) | 0.00040395 | 0.00003619 | 0.00003534 |
| Latency p95 (ms) | 198.8 | 238.1 | 219.0 |
| Quality gate | ❌ FAIL (exit 1) | ✅ PASS (ngưỡng 80 %) | ✅ PASS (`--min-accuracy 1.0`, 0 regression) |

Nguồn: `reports/eval_v1.json`, `eval_v2.json`, `eval_v2_fixed.json`.

**Những câu v2 trả lời sai ban đầu và cách sửa:**

| ID | Keyword bị thiếu | Đã sửa gì |
|---|---|---|
| security-02 | `token`, `hết hạn`, `chữ ký` | KB không có tài liệu về JWT nên v2 không retrieve được gì, rơi về câu trả lời chung chung. Thêm mục KB (từ khoá `jwt`, `json web token`, `api key`): so sánh API key (chuỗi bí mật cố định, không hết hạn) với JWT (token có chữ ký số và thời gian hết hạn) |
| scaling-03 | `cpu`, `memory`, `custom metrics` | KB không có tài liệu về Kubernetes HPA. Thêm mục KB (từ khoá `hpa`, `horizontal pod autoscaler`, `kubernetes`, `autoscal`): HPA scale theo CPU, memory hoặc custom metrics |

Chỉ sửa `KNOWLEDGE_BASE` trong `utils/mock_llm.py`, không sửa `golden_dataset.jsonl`. Eval lại với `--baseline reports/eval_v2.json`: 2 câu được cải thiện, 0 regression.

**Quality gate trong CI:** `.github/workflows/eval.yml` chạy agent v2 rồi `python eval/run_eval.py --min-accuracy 0.85`. `run_eval.py` trả exit code 1 khi accuracy < ngưỡng hoặc có câu bị regression so với `--baseline`, làm step fail, job fail. Bật branch protection "Require status checks to pass" cho job `quality-gate` thì PR không merge được. Ví dụ thật: eval v1 trả `exit=1`, eval v2 và v2-fixed trả `exit=0`.

**Nhận xét về trade-off chất lượng / chi phí / latency giữa v1 và v2:** v2 thêm bước retrieval nên prompt dài gấp đôi (57 → 109 token/câu), tổng cost tăng ~1,9 lần và p95 tăng ~40 ms (bước retrieval ~20 ms + prompt dài hơn). Đổi lại accuracy tăng từ 4,3 % lên 91,3 %, nên **cost cho mỗi câu trả lời đúng giảm ~11 lần** (0,000404 → 0,0000362 USD). So theo "cost / câu" thì v1 rẻ hơn, nhưng đó là chi phí cho câu trả lời sai; "cost / câu đúng" mới phản ánh giá trị thật. Bản sửa KB tăng thêm ~7 token/câu (+7 % cost) để đạt 100 %, cost / câu đúng còn giảm nhẹ.

---

## 4. Observability stack (production)

Stack chạy bằng `docker compose -p k5-day14-observability up -d --build` (agent x2 + Nginx + Prometheus + Grafana + Jaeger + Locust), tải nền Locust 30 user.

Ghi chú: Dockerfile có sẵn của stack này không chạy được (container agent restart liên tục với `ModuleNotFoundError: No module named 'uvicorn'`). Nguyên nhân là `useradd -d /app` đặt HOME của user `agent` là `/app`, nên Python tìm package cài kiểu `--user` ở `/app/.local`, trong khi package được copy vào `/home/agent/.local`. Đã sửa bằng một dòng `ENV PYTHONUSERBASE=/home/agent/.local`.

Unit test alert rules: `promtool test rules /p/alert_rules_test.yml` → `SUCCESS`.

### 4.1 Screenshot

- [ ] Dashboard Grafana khi đang có tải (thấy rõ Golden Signals): `screenshots/grafana-dashboard.png`
- [ ] Một trace chậm trong Jaeger (thấy span nào chiếm thời gian): `screenshots/jaeger-slow-trace.png`
- [ ] Một trace lỗi trong Jaeger (có event `exception`): `screenshots/jaeger-error-trace.png`
- [ ] Trang Alerts của Prometheus với 2 alert đang **firing** (`AgentHighErrorRate` + `AgentHighLatencyP95`): `screenshots/prometheus-alert-firing.png`

### Exercise 7.4: đọc dashboard (cấu hình mặc định, 30 user, số lấy từ Prometheus lúc 09:18:30 UTC)

1. **p95 = 293 ms, avg = 225 ms, p99 = 1789 ms.** p95 và avg gần nhau nghĩa là 95 % request khá đồng đều. Khoảng cách lớn nằm ở p99 (gấp ~8 lần avg): khoảng 3 % request bị chậm thêm 1,5 s (`MOCK_SLOW_RATE=0.03`). avg không cho thấy nhóm này.
2. **Requests/s theo instance:** `172.19.0.5` = 9,84 req/s, `172.19.0.6` = 9,63 req/s. Nginx chia gần đều (lệch ~2 %) theo round-robin.
3. **Input tokens/s (1516) > output tokens/s (806)** vì input gồm system prompt + tài liệu retrieve được (v2 nhét context vào prompt) + câu hỏi, còn output chỉ là câu trả lời ngắn. Với RAG, input thường là phần tốn token nhất.
4. **`curl http://localhost:8080/metrics` → `HTTP/1.1 404 Not Found`.** Nginx cố ý chặn `/metrics` ở cổng public, vì metrics lộ thông tin nội bộ (số request, cost, version) và không cần cho người dùng. Prometheus scrape thẳng từng container qua network nội bộ `obs_net`, không đi qua Nginx.

### 4.2 Thí nghiệm "phá hệ thống"

Đổi cấu hình bằng `.env` + `docker compose up -d --scale agent=2 agent`, giữ Locust 30 user. Thời gian đo bằng cách hỏi API `/api/v1/alerts` của Prometheus mỗi 2 giây, tính từ lúc lệnh `up` (tạo lại container) xong. Prometheus scrape và đánh giá rule mỗi 5 giây.

| # | Thay đổi | Alert nào firing | Thời gian từ lúc đổi → firing | Panel nào phản ánh rõ nhất |
|---|---|---|---|---|
| A | `MOCK_ERROR_RATE=0.2` | `AgentHighErrorRate` | pending sau 34,0 s → **firing sau 95,1 s** | Error rate (lên ~21 %), LLM calls ok/error |
| B | `MOCK_SLOW_RATE=0.3` | `AgentHighLatencyP95` | pending sau 22,3 s → **firing sau 140,4 s** | Latency p50/p95/p99/avg: p95 lên 1,91 s, avg tăng ít hơn |
| C | `LLM_MODEL=mock-llm-large` | `LLMCostBurnRateHigh` (đã firing từ trước, xem ghi chú) | Không đo được: alert đã firing trước khi đổi | Cost USD/giờ: $2,13 → $38,08/giờ (~18 lần) trong 5 phút; LLM p95 tăng, p95 `/ask` lên ~0,71 s (dưới ngưỡng 1 s, không firing) |
| D | `docker pause` agent-1 | `AgentInstanceDown` | pending sau 13,4 s → **firing sau 47,2 s** | Instances up giảm từ 2 xuống 1 |
| E | `AGENT_VERSION=v1` | Không có alert mới (quan sát 240 s) | — | Retrieval hit ratio, tokens/s giảm, bảng version đổi sang v1 |

Ghi chú:

- **A, B, D** khớp với rule: `for: 1m` / `for: 2m` / `for: 30s` cộng thêm thời gian để cửa sổ `rate(...[1m])` đầy dữ liệu mới (~20–35 s tới pending).
- **C:** với model nhỏ và ~16–19 req/s, chi phí đã là **$2,0–2,13/giờ**, tức là vượt ngưỡng $2/giờ của `LLMCostBurnRateHigh` ngay ở cấu hình mặc định (đường Cost USD/giờ chạm $2,02 lúc 09:17, sau đó alert pending/firing). Vì vậy khi đổi sang `mock-llm-large`, alert đã firing sẵn. Thí nghiệm này vẫn cho thấy cost tăng ~18 lần (gần với "~16 lần" của bảng giá cộng thêm prompt dài hơn). Bài học: ngưỡng cost phải đặt theo lưu lượng thật, nếu không alert sẽ luôn đỏ và bị bỏ qua.
- **E:** trong lúc quan sát E, chỉ thấy `LLMCostBurnRateHigh` (còn firing từ C vì cửa sổ 5 phút chưa hết) và `AgentInstanceDown` pending 3,4 s, do container bị tạo lại khi áp `.env`; nó không chuyển sang firing. Không alert nào do v1 gây ra.
- Ảnh `prometheus-alert-firing.png` chụp ở trạng thái cuối: áp **A + B cùng lúc**, `AgentHighErrorRate` firing sau 86,4 s và `AgentHighLatencyP95` firing sau 141,8 s.

**Thí nghiệm E không làm alert nào firing. Bạn sẽ phát hiện loại sự cố này trong production bằng cách nào?**

Đây là lỗi **chất lượng**, không phải lỗi hạ tầng: v1 vẫn trả 200 nhanh và rẻ hơn, nên mọi metric "golden signal" đều xanh (eval cho thấy accuracy rơi từ 91,3 % xuống 4,3 %). Cách phát hiện:

1. **Chặn trước khi deploy:** quality gate trong CI (`run_eval.py --min-accuracy 0.85 --baseline ...`) sẽ fail với v1 (`exit=1`), nên bản này không được merge/deploy.
2. **Sau khi deploy:** chạy eval định kỳ (synthetic) với golden dataset lên môi trường production và đẩy accuracy thành metric (vd `agent_eval_accuracy`) để có alert. Theo dõi thêm metric đại diện cho chất lượng: retrieval hit ratio (v1 = 0), thumbs up/down của người dùng, tỉ lệ câu trả lời "chung chung", và đánh giá một mẫu traffic thật bằng LLM-as-judge.
3. Alert khi `agent_info{version}` đổi ngoài quy trình release.

### 4.3 Debug bằng trace

Jaeger trong stack lưu trace trong RAM, nên trace chỉ còn tới khi container Jaeger bị tạo lại. Hai trace dưới đây (cũng là trace trong ảnh chụp) lấy ở trạng thái cuối của bài 7.6 (`MOCK_ERROR_RATE=0.2`, `MOCK_SLOW_RATE=0.3`, Locust 30 user, 2 instance), tìm bằng API Jaeger (`/api/v3/traces`, service `observable-agent`, operation `POST /ask`, duration ≥ 1 s), chọn trace dài nhất trong kết quả.

**Trace chậm:**

- `trace_id`: `750017954b7c22bf136993a76145e461`
- Tổng thời gian: **1722,8 ms**
- Các span:
  - `POST /ask`: 1722,8 ms (100 %), `http.status_code = 200`
  - `agent.run`: 1720,9 ms (99,9 %)
  - `agent.retrieve_context`: 23,4 ms (1,4 %)
  - **`chat mock-llm-small`: 1697,3 ms (98,5 %)**, `gen_ai.request.model = mock-llm-small`, `gen_ai.usage.input_tokens = 95`, `gen_ai.usage.output_tokens = 55`
- Span chiếm nhiều thời gian nhất: **`chat mock-llm-small` (1697,3 ms, 98,5 %)**. Request chậm do LLM upstream (request rơi vào nhóm "slow" của mock, +1,5 s), không phải do code của agent hay bước retrieval (chỉ 23 ms).
- Dòng log tương ứng (grep theo `trace_id` trong `docker logs` của agent):

```json
{"ts": "2026-11-26T10:06:34.285990+00:00", "level": "INFO", "service": "observable-agent", "instance": "aa872e6d3077", "event": "llm_call", "trace_id": "750017954b7c22bf136993a76145e461", "span_id": "57a8794aa17853be", "request_id": "b2167325b7dd", "model": "mock-llm-small", "agent_version": "v2", "input_tokens": 95, "output_tokens": 55, "cost_usd": 4.7e-05, "llm_ms": 1696.1}
{"ts": "2026-11-26T10:06:34.286357+00:00", "level": "INFO", "service": "observable-agent", "instance": "aa872e6d3077", "event": "http_request", "trace_id": "750017954b7c22bf136993a76145e461", "span_id": "57a8794aa17853be", "request_id": "b2167325b7dd", "method": "POST", "route": "/ask", "status": 200, "ms": 1722.3}
```

Log và trace khớp nhau: `llm_ms = 1696,1` ≈ span LLM 1697,3 ms, `ms = 1722,3` ≈ tổng trace 1722,8 ms.

**Trace lỗi:** `trace_id` `fdf2004a30fea2d3d3f83ba36d9e5594`, 877,8 ms, `http.status_code = 503`. Span `chat mock-llm-small` (844,4 ms) có `status.code = ERROR`, `error.type = upstream_unavailable` và event `exception` (`exception.type = utils.mock_llm.LLMError`, `exception.message = Upstream LLM error: 503 Service Unavailable (mock)`). Lỗi lan lên `agent.run` và `POST /ask`. Dòng log cùng `trace_id`:

```json
{"ts": "2026-11-26T10:06:02.270402+00:00", "level": "INFO", "service": "observable-agent", "instance": "862d22e37158", "event": "llm_error", "trace_id": "fdf2004a30fea2d3d3f83ba36d9e5594", "span_id": "385672f53a801127", "request_id": "810394382b54", "error": "Upstream LLM error: 503 Service Unavailable (mock)"}
{"ts": "2026-11-26T10:06:02.270672+00:00", "level": "INFO", "service": "observable-agent", "instance": "862d22e37158", "event": "http_request", "trace_id": "fdf2004a30fea2d3d3f83ba36d9e5594", "span_id": "385672f53a801127", "request_id": "810394382b54", "method": "POST", "route": "/ask", "status": 503, "ms": 877.2}
```

**Quan sát thêm khi tải nặng (không còn ảnh vì Jaeger đã bị tạo lại sau sự cố Docker):** trong lượt benchmark 100 user, trace dài nhất là `ddffd9f3164401c7fad45cad4c9b985c`: tổng 2971,2 ms, span `chat mock-llm-small` 2942,1 ms (99,0 %). Nhưng log của chính request đó chỉ ghi `llm_ms = 1687,8`, `ms = 1716,4`; mốc thời gian (span bắt đầu 08:42:44.110, log ghi 08:42:47.079) khớp với 2,97 s của trace. Phần chênh ~1,25 s nhiều khả năng là thời gian chờ event loop trong container bị giới hạn 0,5 CPU khi quá tải; middleware của app bắt đầu đo muộn hơn span của OpenTelemetry nên không thấy phần chờ này. Ở tải nhẹ (trace bên trên) hai con số trùng nhau. Bài học: dưới tải nặng, con số latency trong log ứng dụng có thể thấp hơn thời gian người dùng thật sự chờ; trace ở lớp ngoài cùng phản ánh đúng hơn.

---

## 5. Benchmark scaling (production, Locust headless, 100 users, 2 phút)

Số liệu dòng `POST /ask` trong `benchmark-results/scale_1_stats.csv` và `scale_3_stats.csv` (mỗi container agent giới hạn 0,5 CPU):

| Số instance | RPS | p50 (ms) | p95 (ms) | p99 (ms) | Failures |
|---|---|---|---|---|---|
| 1 | 61.49 | 200 | 710 | 1700 | 64 / 6957 (0.92 %) |
| 3 | 62.53 | 190 | 270 | 1700 | 66 / 7112 (0.93 %) |

(Dòng Aggregated gồm cả `/health`: 67.51 RPS với 1 instance, 68.82 RPS với 3 instance.)

**Giải thích kết quả:**

- **RPS gần như không đổi** (61,5 → 62,5) vì Locust là tải "vòng kín": 100 user, mỗi user nghỉ 0,5–2 s giữa các lần gọi (`wait_time = between(0.5, 2)`). Thông lượng tối đa ≈ 100 / (thời gian nghỉ trung bình 1,25 s + latency ~0,25 s) ≈ 67 req/s, tức là bị giới hạn bởi phía client chứ không phải server. Muốn đo throughput tối đa phải tăng số user hoặc bỏ thời gian nghỉ.
- **Scale cải thiện p95 rõ rệt** (710 → 270 ms, giảm 62 %). Với 1 instance chỉ có 0,5 CPU, ~62 req/s làm agent gần bão hoà, request phải xếp hàng trong event loop nên phần đuôi phân phối dài ra. Chia cho 3 instance thì mỗi instance chỉ nhận ~21 req/s, hết xếp hàng, p95 về gần mức "không tải" (~250 ms ở load test develop).
- **p99 không đổi (1700 ms)** dù có 3 instance: đây là request "slow" do mock LLM tự cộng thêm 1,5 s (`MOCK_SLOW_RATE=0.03`). Nút thắt ở tầng này là **latency của LLM upstream**, thêm instance không giúp được. Trace chậm nhất trong lượt benchmark này (`ddffd9f3…`, mục 4.3) xác nhận: span `chat mock-llm-small` chiếm 99 % thời gian.
- Failures ~0,9 % ở cả hai lần đều là `503` do mock LLM lỗi ngẫu nhiên (`MOCK_ERROR_RATE=0.01`), không liên quan tới scale.

---

## 6. Kết luận

- 3 điều học được về benchmark & observability:
  1. **Average nói dối, percentile thì không.** Ở `MOCK_SLOW_RATE=0.1`, avg chỉ 318 ms (vẫn "đạt" SLO 500 ms) trong khi p95 là 1687 ms. SLO và alert phải đặt theo p95/p99.
  2. **"Đúng" và "nhanh" cần hai loại công cụ khác nhau.** Metrics/alert bắt được lỗi hạ tầng trong 47–140 s (thí nghiệm A, B, D), nhưng hoàn toàn mù trước lỗi chất lượng (thí nghiệm E: accuracy 91 % → 4 % mà không alert nào kêu). Phải có eval trên golden dataset làm quality gate, và so sánh bằng "cost / câu đúng" thay vì "cost / câu".
  3. **Scale ngang chỉ giải quyết nút thắt ở chính service.** Từ 1 lên 3 instance, p95 giảm 710 → 270 ms (hết xếp hàng), nhưng p99 vẫn 1700 ms vì nút thắt là LLM upstream. Trace cho thấy ngay điều này (span LLM chiếm 99 %), metric tổng hợp thì không.
- Nếu đưa agent này lên production thật, mình sẽ thêm:
  - **Metric chất lượng:** `agent_eval_accuracy` từ eval định kỳ, retrieval hit ratio, feedback người dùng; alert khi accuracy giảm hoặc retrieval hit ratio về 0.
  - **Alert cost theo lưu lượng thật:** dùng cost/request hoặc so với baseline tuần trước, thay vì ngưỡng cố định $2/giờ (đang đỏ ngay ở cấu hình mặc định). Kèm alert ngân sách ngày (% `DAILY_BUDGET_USD` đã dùng) để báo trước khi cost guard trả 402.
  - **Giám sát ở tầng ngoài:** synthetic check từ bên ngoài và metric của Nginx/load balancer (lỗi 502/504, upstream timeout), vì lỗi xảy ra trước khi request tới agent không hiện trên metric của agent.
  - **Alert theo error budget (burn rate nhiều cửa sổ, vd 5m + 1h)** thay cho ngưỡng tĩnh, để vừa nhanh vừa ít báo động giả.
  - **Saturation:** CPU throttling của container, độ dài hàng đợi/in-flight requests, latency Redis.
