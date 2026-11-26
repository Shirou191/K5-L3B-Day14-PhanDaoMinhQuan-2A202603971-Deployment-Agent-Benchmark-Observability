# Day 14 Lab — Mission Answers

> Môi trường chạy: Windows 11 + WSL2 Ubuntu (Python 3.12 trong venv), Docker Desktop 29.9.3 bật WSL integration.
> Mọi output dưới đây là output thật từ các lệnh đã chạy (đã bỏ bớt header `date:` / `server:` cho gọn, token đã che).

---

## Part 1: Localhost vs Production

### Exercise 1.1: Anti-patterns trong `01-localhost-vs-production/develop/app.py`

| # | Anti-pattern | Dòng | Hậu quả |
|---|---|---|---|
| 1 | Hardcode secret: `OPENAI_API_KEY = "sk-hardcoded-..."` và `DATABASE_URL` có mật khẩu `password123` | 17–18 | Push lên GitHub là lộ key/mật khẩu; đổi key phải sửa code và deploy lại |
| 2 | Log ra secret: `print(f"[DEBUG] Using key: {OPENAI_API_KEY}")` | 34 | Key nằm trong log của platform, ai đọc được log là lấy được key |
| 3 | Dùng `print()` thay vì logging có cấu trúc, không có level | 33, 38 | Không lọc/tìm kiếm được trong log aggregator, không tắt được log debug |
| 4 | Config cố định trong code: `DEBUG = True`, `MAX_TOKENS = 500` | 21–22 | Muốn đổi giữa dev/staging/prod phải sửa code |
| 5 | Không có `/health` (và `/ready`) | 42 | Platform không biết app chết để restart, load balancer không biết khi nào route traffic |
| 6 | `host="localhost"` | 51 | Trong container chỉ nghe loopback → bên ngoài container không gọi được |
| 7 | Port cố định `port=8000` | 52 | Railway/Render cấp port qua biến `PORT`, app không nghe đúng port → deploy fail |
| 8 | `reload=True` | 53 | Chế độ dev: tốn tài nguyên theo dõi file, không dùng cho production |
| 9 | Không xử lý shutdown | — | Khi platform gửi SIGTERM, request đang chạy có thể bị cắt ngang |
| 10 | `question` nhận qua query string, không có validation độ dài | 31 | Câu hỏi nằm trong URL (bị log bởi proxy), không giới hạn input |

### Exercise 1.2: Chạy bản develop

```text
$ curl -X POST "http://localhost:8000/ask?question=Hello"
HTTP/1.1 200 OK
{"answer":"Đây là câu trả lời từ AI agent (mock). Trong production, đây sẽ là response từ OpenAI/Anthropic."}

$ curl http://localhost:8000/health
HTTP/1.1 404 Not Found
{"detail":"Not Found"}

$ curl -X POST localhost:8000/ask -H "Content-Type: application/json" -d '{"question":"Hello"}'
HTTP/1.1 422 Unprocessable Entity
{"detail":[{"type":"missing","loc":["query","question"],"msg":"Field required","input":null}]}
```

Log server cho thấy secret bị in ra:

```text
[DEBUG] Got question: Hello
[DEBUG] Using key: sk-hardcoded-fake-key-never-do-this
```

Nó chạy được nhưng chưa production-ready: không có health check, lộ secret trong log, chỉ nghe `localhost`.

### Exercise 1.3: So sánh develop và production

Chạy bản production (`cp .env.example .env`, `python app.py`):

```text
$ curl -i http://localhost:8000/health
HTTP/1.1 200 OK
{"status":"ok","uptime_seconds":0.7,"version":"1.0.0","environment":"development","timestamp":"2026-11-26T08:32:07.190170+00:00"}

$ curl -i http://localhost:8000/ready
HTTP/1.1 200 OK
{"ready":true}

$ curl -i -X POST localhost:8000/ask -H "Content-Type: application/json" -d '{"question":"Hello"}'
HTTP/1.1 200 OK
{"question":"Hello","answer":"Agent đang hoạt động tốt! (mock response) Hỏi thêm câu hỏi đi nhé.","model":"gpt-4o-mini"}

$ kill -TERM <pid>
exit code: 0
```

| Feature | Develop | Production | Tại sao quan trọng? |
|---|---|---|---|
| Config | Hardcode trong code (`DEBUG = True`, key, DB URL) | `config.py` đọc từ env (`os.getenv`), có `validate()` fail-fast khi thiếu `AGENT_API_KEY` ở production | Cùng một code/image chạy ở mọi môi trường; secret không nằm trong git |
| Secrets | Hardcode + in ra log | Lấy từ env, không log secret (chỉ log `question_length`) | Lộ key = mất tiền / bị tấn công |
| Host / Port | `localhost:8000` cố định | `HOST=0.0.0.0`, `PORT` từ env | Container và cloud platform cần bind `0.0.0.0` và port do platform cấp |
| Health check | Không có (404) | `/health` (liveness) + `/ready` (readiness, 503 khi chưa sẵn sàng) | Platform tự restart khi app chết; LB chỉ gửi traffic khi app sẵn sàng |
| Logging | `print()` | JSON qua `logging` (`{"time":..,"level":..,"msg":..}`) | Log aggregator parse/lọc được; có level |
| Shutdown | Đột ngột | `lifespan` dọn dẹp + handler SIGTERM, uvicorn chờ request đang chạy | Không cắt ngang request khi deploy/scale down |
| Reload | `reload=True` luôn bật | Chỉ bật khi `DEBUG=true` | Reload chỉ dùng khi dev |
| CORS | Không có | `ALLOWED_ORIGINS` từ env | Chỉ cho phép frontend hợp lệ gọi API |

Quan sát thêm khi chạy: dòng `WARNING:root:OPENAI_API_KEY not set — using mock LLM` in ra ở dạng text thường, không phải JSON. Lý do là `config.py` gọi `logging.warning()` lúc import, trước khi `app.py` gọi `logging.basicConfig(format=JSON)`, nên root logger đã có handler mặc định và `basicConfig` không còn tác dụng. Đây là lý do ở Part 6 mình tự gắn handler + `JsonFormatter` cho logger riêng của app thay vì dựa vào `basicConfig`.

---

## Part 2: Docker

### Exercise 2.1: Câu hỏi về `02-docker/develop/Dockerfile`

1. **Base image:** `python:3.11` (bản đầy đủ, có cả compiler và nhiều thư viện hệ thống, nên nặng).
2. **Working directory:** `/app` (`WORKDIR /app`).
3. **Vì sao `COPY requirements.txt` trước:** Docker cache theo từng layer. Copy `requirements.txt` rồi `pip install` trước khi copy code, nên khi chỉ sửa code thì layer cài dependencies vẫn dùng lại từ cache, build chỉ mất vài giây. Nếu `COPY . .` trước thì mỗi lần sửa code đều phải cài lại toàn bộ dependencies.
4. **CMD vs ENTRYPOINT:** `ENTRYPOINT` là chương trình luôn chạy khi container start; `CMD` là lệnh/tham số mặc định, bị thay thế khi truyền lệnh khác vào `docker run <image> <cmd>`. Khi dùng cả hai, `CMD` trở thành tham số cho `ENTRYPOINT`. Dùng dạng exec (`["python", "app.py"]`) để process là PID 1 và nhận được SIGTERM.

### Exercise 2.2: Build và chạy bản develop

```text
$ docker build -f 02-docker/develop/Dockerfile -t my-agent:develop .
$ docker run -p 8000:8000 my-agent:develop

$ curl -X POST "http://localhost:8000/ask?question=What%20is%20Docker%3F"
HTTP/1.1 200 OK
{"answer":"Container là cách đóng gói app để chạy ở mọi nơi. Build once, run anywhere!"}

$ curl http://localhost:8000/health
{"status":"ok","uptime_seconds":0.7,"container":true}
```

### Exercise 2.3: Multi-stage build và kích thước image

- **Stage 1 (builder):** từ `python:3.11-slim`, cài `gcc`, `libpq-dev`, rồi `pip install --user` các dependencies vào `/root/.local`.
- **Stage 2 (runtime):** từ `python:3.11-slim` sạch, tạo user non-root `appuser`, chỉ copy `/root/.local` (package đã cài) và source code sang, có `HEALTHCHECK`, chạy uvicorn 2 workers.
- **Vì sao nhỏ hơn:** image cuối không chứa compiler, header, cache apt/pip của stage builder, và dùng base `slim` thay vì bản đầy đủ.

Kích thước đo được:

```text
$ docker images | grep my-agent
my-agent:advanced                     95f0abb98d4f        240MB         57.4MB
my-agent:develop                      717663c9caef       1.67GB          426MB

$ docker image inspect --format '{{.Size}}' (bytes)
my-agent:develop 1667792216
my-agent:advanced 239815474
```

- Develop: **1667,8 MB** (1,67 GB)
- Production: **239,8 MB**
- Chênh lệch: production nhỏ hơn **85,6 %** ((1667,8 − 239,8) / 1667,8), tức nhỏ hơn khoảng 7 lần.

### Exercise 2.4: Docker Compose stack

```text
                 :80 (:443)
   Client ───────▶ nginx ──── round-robin ───▶ agent:8000 (FastAPI, uvicorn 2 workers)
                                                 │            │
                                     redis://redis:6379   http://qdrant:6333
                                                 ▼            ▼
                                               redis        qdrant
                                     (session/rate limit)  (vector DB cho RAG)
            Tất cả nằm trong network bridge "internal"; chỉ nginx publish port ra ngoài.
```

- 4 service: `agent`, `redis`, `qdrant`, `nginx`.
- Các service gọi nhau bằng tên service qua DNS nội bộ của network `internal`. Agent không publish port, chỉ nginx mở cổng 80/443.
- `agent` `depends_on` redis và qdrant với `condition: service_healthy`, nên chỉ start khi hai service đó healthy.

Chạy `docker compose up -d --build` trong `02-docker/production/` (đã `touch .env.local`):

```text
$ docker compose ps
SERVICE   IMAGE                   STATUS                    PORTS
agent     k5-day14-docker-agent   Up 6 seconds (healthy)    8000/tcp
nginx     nginx:alpine            Up 5 seconds              0.0.0.0:80->80/tcp, 0.0.0.0:443->443/tcp
qdrant    qdrant/qdrant:v1.9.0    Up 14 seconds (healthy)   6333-6334/tcp
redis     redis:7-alpine          Up 14 seconds (healthy)   6379/tcp

$ curl -i http://localhost/health
HTTP/1.1 200 OK
Server: nginx
X-Frame-Options: DENY
X-Content-Type-Options: nosniff
X-XSS-Protection: 1; mode=block
{"status":"ok","uptime_seconds":4.2,"version":"2.0.0","timestamp":"2026-11-26T09:01:56.775321"}

$ curl -i -X POST http://localhost/ask -H "Content-Type: application/json" -d '{"question": "Explain microservices"}'
HTTP/1.1 200 OK
Server: nginx
{"answer":"Đây là câu trả lời từ AI agent (mock). Trong production, đây sẽ là response từ OpenAI/Anthropic."}
```

Response đi qua Nginx (header `Server: nginx` và các security header do Nginx thêm), agent chỉ mở `8000/tcp` trong network nội bộ, không publish ra máy host.

---

## Part 3: Cloud Deployment

### Exercise 3.1: Railway — deploy agent Part 6

- URL: **https://agent-production-3873169a.up.railway.app**
- Deploy thư mục `06-lab-complete/` (agent Part 6) bằng `railway.toml`, kèm một Redis của Railway; `AGENT_API_KEY`, `REDIS_URL`, `ENVIRONMENT` đặt bằng `railway variables`. Chi tiết trong [DEPLOYMENT.md](DEPLOYMENT.md).
- Kết quả 4 lệnh tự kiểm ở CP6:

```text
$ curl -sS -o /dev/null -w '%{http_code}\n' "$BASE/health"
200
$ curl -sS -o /dev/null -w '%{http_code}\n' "$BASE/ready"
200
$ curl -sS -o /dev/null -w '%{http_code}\n' -X POST "$BASE/ask" -H 'Content-Type: application/json' -d '{"question":"Hello"}'
401
$ curl -sS -o /dev/null -w '%{http_code}\n' -X POST "$BASE/ask" -H 'Content-Type: application/json' -H "X-API-Key: $AGENT_API_KEY" -d '{"question":"Hello"}'
200
```

- Screenshot: [dashboard](screenshots/dashboard.png), [running](screenshots/running.png), [test](screenshots/test.png)
- Cách xem log trên cloud: `railway logs` (mỗi dòng log của agent là một JSON object).

### Exercise 3.2: So sánh `railway.toml` với `render.yaml` (file trong `06-lab-complete/`)

| Khía cạnh | `railway.toml` | `render.yaml` |
|---|---|---|
| Định dạng / phạm vi | TOML, cấu hình **một service** (service đang deploy) | YAML Blueprint, khai báo **nhiều service** cùng lúc (web + Key Value/Redis) |
| Build | `builder = "DOCKERFILE"` + `dockerfilePath` | `runtime: docker` + `rootDir` + `dockerfilePath` |
| Health check | `healthcheckPath = "/health"`, `healthcheckTimeout` | `healthCheckPath: /health` |
| Restart | `restartPolicyType = "ON_FAILURE"`, số lần retry | Render tự quản lý, không khai báo trong file |
| Redis | Không khai báo được trong file; tạo Redis bằng `railway add --database redis` rồi đặt `REDIS_URL=${{Redis.REDIS_URL}}` | Khai báo luôn service `type: keyvalue`, `REDIS_URL` lấy bằng `fromService ... property: connectionString` |
| Secret | Không ghi trong file; đặt bằng `railway variables --set` hoặc dashboard | `generateValue: true` (Render tự sinh `AGENT_API_KEY`) hoặc `sync: false` (nhập tay trên dashboard) |
| Port | Railway cấp biến `PORT`, `CMD` trong Dockerfile đọc `${PORT:-8000}` | Giống vậy, Render cũng cấp `PORT` |

Vì sao khác: Railway coi project là nơi chứa nhiều service tạo qua CLI/dashboard, file chỉ mô tả cách build/deploy service hiện tại. Render Blueprint là "infrastructure as code" cho cả stack, nên file phải mô tả đủ service, liên kết giữa chúng và cách cấp secret.

### Exercise 3.3: Pipeline Cloud Run (`03-cloud-deployment/production-cloud-run/`)

1. **test:** Cloud Build chạy container `python:3.11-slim`, cài `requirements.txt` + pytest rồi chạy `pytest tests/`; test fail thì pipeline dừng.
2. **build:** `docker build` image, gắn 2 tag `gcr.io/$PROJECT_ID/ai-agent:$COMMIT_SHA` và `:latest`, dùng `--cache-from :latest` để tận dụng layer cache.
3. **push:** đẩy cả hai tag lên Container Registry.
4. **deploy:** `gcloud run deploy` image theo `$COMMIT_SHA` (truy vết được, rollback được) lên region `asia-southeast1`, 1–10 instance, 512Mi/1 CPU, timeout 60s, `OPENAI_API_KEY` lấy từ Secret Manager.
5. `service.yaml` mô tả cùng service ở dạng khai báo (Knative): `minScale: 1` để tránh cold start, `containerConcurrency: 80`, `livenessProbe` gọi `/health`, `startupProbe` gọi `/ready`, `AGENT_API_KEY`/`OPENAI_API_KEY` lấy từ secret.

---

## Part 4: API Security

### Exercise 4.1: API key (`04-api-gateway/develop`, chạy `AGENT_API_KEY=secret-key-123 python app.py`)

- **Check ở đâu:** dependency `verify_api_key()` đọc header `X-API-Key` bằng `APIKeyHeader(name="X-API-Key", auto_error=False)`, được gắn vào `/ask` qua `Depends(verify_api_key)`.
- **Sai key:** thiếu key → 401, có key nhưng sai → 403.
- **Rotate key:** key đọc từ biến môi trường `AGENT_API_KEY`, nên đổi biến trên platform rồi restart/redeploy, không sửa code. Muốn không downtime thì cho phép tạm thời 2 key (cũ + mới), chuyển client sang key mới rồi bỏ key cũ.

```text
$ Không có key
HTTP/1.1 401 Unauthorized
{"detail":"Missing API key. Include header: X-API-Key: <your-key>"}

$ Sai key (X-API-Key: wrong-key)
HTTP/1.1 403 Forbidden
{"detail":"Invalid API key."}

$ Có key (X-API-Key: secret-key-123)
HTTP/1.1 200 OK
{"question":"Hello","answer":"Agent đang hoạt động tốt! (mock response) Hỏi thêm câu hỏi đi nhé."}
```

### Exercise 4.2: JWT (`04-api-gateway/production`)

Flow: `POST /auth/token` với username/password → server ký JWT (HS256) chứa `sub`, `role`, `iat`, `exp` (60 phút) → client gửi `Authorization: Bearer <token>` → `verify_token()` kiểm tra chữ ký và hạn, lấy ra `username`, `role` mà không cần tra database.

```text
$ curl -i -X POST localhost:8000/auth/token -H "Content-Type: application/json" -d '{"username":"student","password":"demo123"}'
HTTP/1.1 200 OK
{"access_token":"<TOKEN>","token_type":"bearer","expires_in_minutes":60,"hint":"Include in header: Authorization: Bearer <TOKEN>"}

$ Không có token
HTTP/1.1 401 Unauthorized
www-authenticate: Bearer
{"detail":"Authentication required. Include: Authorization: Bearer <token>"}

$ Token sai (Authorization: Bearer abc.def.ghi)
HTTP/1.1 403 Forbidden
{"detail":"Invalid token."}

$ Có token
HTTP/1.1 200 OK
{"question":"Explain JWT","answer":"Đây là câu trả lời từ AI agent (mock). Trong production, đây sẽ là response từ OpenAI/Anthropic.","usage":{"requests_remaining":9,"budget_remaining_usd":2.1e-05}}
```

### Exercise 4.3: Rate limiting

- **Thuật toán:** sliding window log. Mỗi user có một `deque` timestamp; mỗi request bỏ các timestamp cũ hơn 60 giây rồi đếm.
- **Giới hạn:** user thường 10 request/phút (`rate_limiter_user`), admin 100 request/phút (`rate_limiter_admin`).
- **Bypass cho admin:** không bypass hoàn toàn mà chọn limiter theo role trong token: `limiter = rate_limiter_admin if role == "admin" else rate_limiter_user`. Tài khoản `teacher` có role admin nên được 100/phút.
- **Hạn chế:** state nằm trong RAM của process, nên chạy nhiều instance/worker thì mỗi nơi đếm riêng, restart là mất. Part 6 mình chuyển sang Redis sorted set.

Gọi liên tục 20 lần bằng cùng token (request "Có token" ở 4.2 đã tính là request thứ nhất trong cửa sổ, nên tới request thứ 10 của vòng lặp là đủ 10 request/phút):

```text
Request 1: HTTP 200
Request 2: HTTP 200
...
Request 9: HTTP 200
Request 10: HTTP 429
Request 11: HTTP 429
...
Request 20: HTTP 429

$ Response đầy đủ khi bị chặn
HTTP/1.1 429 Too Many Requests
x-ratelimit-limit: 10
x-ratelimit-remaining: 0
x-ratelimit-reset: 1795681930
retry-after: 59
{"detail":{"error":"Rate limit exceeded","limit":10,"window_seconds":60,"retry_after_seconds":59}}

$ GET /me/usage
{"user_id":"student","date":"2026-11-26","requests":10,"input_tokens":40,"output_tokens":308,"cost_usd":0.000191,"budget_usd":1.0,"budget_remaining_usd":0.999809,"budget_used_pct":0.0}
```

### Exercise 4.4: Cost guard

Bản mẫu trong `04-api-gateway/production/cost_guard.py` lưu usage trong RAM (`dict` theo user), budget $1/ngày/user và $10/ngày toàn hệ thống: vượt budget user → 402, vượt budget toàn cục → 503.

Cách mình làm trong Part 6 (`06-lab-complete/app/cost_guard.py`):

- **Lưu trong Redis**, không lưu trong RAM, để mọi worker/instance dùng chung và không mất khi restart.
- Hai key theo thời gian (UTC): `cost:daily:YYYY-MM-DD` (TTL 2 ngày) và `cost:monthly:YYYY-MM` (TTL 32 ngày). Key đổi tên theo ngày/tháng nên **tự reset đầu ngày/đầu tháng** mà không cần cron, TTL dọn key cũ.
- `check_budget()` gọi **trước** khi gọi LLM: đọc cả hai key bằng một lệnh `MGET`; tổng ngày ≥ `DAILY_BUDGET_USD` hoặc tổng tháng ≥ `MONTHLY_BUDGET_USD` (nếu > 0) → **HTTP 402**.
- `record_cost()` gọi **sau** khi LLM trả lời: tính cost theo token (`input/1000 × $0.00015 + output/1000 × $0.0006`) rồi `INCRBYFLOAT` cả hai key trong một transaction (`MULTI/EXEC`).
- Redis lỗi khi check → 503 (fail closed, không gọi LLM khi không kiểm soát được chi phí). Redis lỗi khi ghi → vẫn trả câu trả lời đã sinh.
- Kết quả script chấm: `Khi chạy: hết budget → 402 — 402 ở request thứ 1` (budget đặt 0.000001 USD).

Rate limit bảo vệ **tốc độ** (một client không spam được), cost guard bảo vệ **tiền** (nhiều client hợp lệ cộng lại vẫn không vượt ngân sách). Cần cả hai vì 1.000 user mỗi người gửi 9 request/phút đều qua rate limit nhưng vẫn có thể đốt hết budget.

---

## Part 5: Scaling & Reliability

### Exercise 5.1: Health check (`05-scaling-reliability/develop`)

- `/health` (liveness): process còn sống thì trả 200, kèm uptime và % RAM. Fail → platform restart container.
- `/ready` (readiness): trả 503 khi `_is_ready = False` (đang khởi động hoặc đang shutdown), 200 khi sẵn sàng, kèm số request đang xử lý. Fail → load balancer ngừng gửi traffic tới instance đó nhưng không restart.

```text
$ curl http://localhost:8000/health
HTTP/1.1 200 OK
{"status":"ok","uptime_seconds":0.8,"version":"1.0.0","environment":"development","timestamp":"2026-11-26T08:31:13.191532+00:00","checks":{"memory":{"status":"ok","used_percent":28.9}}}

$ curl http://localhost:8000/ready
HTTP/1.1 200 OK
{"ready":true,"in_flight_requests":1}
```

Ở Part 6, `/health` luôn 200 còn `/ready` ping Redis: Redis chết thì `/ready` trả 503 để LB không gửi request vào instance không làm được việc, nhưng `/health` vẫn 200 để platform không restart vô ích (restart không làm Redis sống lại).

### Exercise 5.2: Graceful shutdown

Gửi request rồi `kill -TERM` ngay sau 0,05 giây:

```text
[08:31:13.269] kill -TERM 3185
HTTP/1.1 200 OK
{"answer":"Tôi là AI agent được deploy lên cloud. Câu hỏi của bạn đã được nhận."}
[client] request hoàn thành, HTTP 200, 3.015166s
[08:31:16.812] process đã thoát
exit code: 0
```

Log server:

```text
INFO:     Shutting down
INFO:     Waiting for application shutdown.
2026-11-26 08:31:16,361 INFO 🔄 Graceful shutdown initiated...
2026-11-26 08:31:16,363 INFO ✅ Shutdown complete
INFO:     Finished server process [3185]
2026-11-26 08:31:16,366 INFO Received signal 15 — uvicorn will handle graceful shutdown
```

Request đang chạy vẫn nhận được 200, process tự thoát với exit code 0. Uvicorn bắt SIGTERM, ngừng nhận kết nối mới, chờ request đang xử lý xong rồi mới chạy phần shutdown của `lifespan`. Dòng `Received signal 15` của handler tự viết in ra **sau cùng**: uvicorn thay handler trong lúc chạy và chỉ gọi lại handler cũ sau khi đã tắt xong. Vì vậy handler tự viết không được chặn hay `sys.exit()` sớm, nếu không sẽ phá cơ chế của uvicorn.

### Exercise 5.3: Stateless

`05-scaling-reliability/production/app.py` lưu session/history trong Redis (`session:<id>`, TTL 1 giờ) thay vì dict trong RAM. Mỗi instance có RAM riêng: nếu history nằm trong RAM, request 2 của cùng user rơi vào instance khác sẽ không thấy history. Lưu ở Redis thì instance nào cũng đọc được, có thể thêm/bớt instance hoặc restart mà không mất dữ liệu.

### Exercise 5.4 + 5.5: Load balancing và test stateless

Trong `05-scaling-reliability/production/`: `docker compose -p k5-day14-scaling up -d --build --scale agent=3`.

```text
$ docker compose ps
NAME                       STATUS
k5-day14-scaling-agent-1   Up 16 seconds (healthy)
k5-day14-scaling-agent-2   Up 16 seconds (healthy)
k5-day14-scaling-agent-3   Up 16 seconds (healthy)
k5-day14-scaling-nginx-1   Up 15 seconds
k5-day14-scaling-redis-1   Up 26 seconds (healthy)

$ for i in {1..10}: POST http://localhost:8080/chat
Request 1 → instance-bb4597 | storage: redis
Request 2 → instance-04aef3 | storage: redis
Request 3 → instance-bb4597 | storage: redis
Request 4 → instance-92a2e2 | storage: redis
Request 5 → instance-04aef3 | storage: redis
Request 6 → instance-bb4597 | storage: redis
Request 7 → instance-92a2e2 | storage: redis
Request 8 → instance-04aef3 | storage: redis
Request 9 → instance-bb4597 | storage: redis
Request 10 → instance-92a2e2 | storage: redis
```

Nginx phân tán request cho cả 3 instance (mỗi instance 3–4 request). Thứ tự không lặp đúng chu kỳ 1-2-3 vì `upstream agent_cluster { server agent:8000; }` trỏ tới tên DNS `agent`, Docker DNS trả về 3 IP và Nginx round-robin trên danh sách đó cùng các kết nối keepalive.

```text
$ python test_stateless.py
Session ID: 664b386f-5d28-4dc8-acba-8e5a5176a3f8

Request 1: [instance-04aef3]   Q: What is Docker?
Request 2: [instance-bb4597]   Q: Why do we need containers?
Request 3: [instance-92a2e2]   Q: What is Kubernetes?
Request 4: [instance-04aef3]   Q: How does load balancing work?
Request 5: [instance-bb4597]   Q: What is Redis used for?
------------------------------------------------------------
Total requests: 5
Instances used: {'instance-04aef3', 'instance-92a2e2', 'instance-bb4597'}
✅ All requests served despite different instances!

--- Conversation History ---
Total messages: 10
  [user]: What is Docker?...
  [assistant]: Container là cách đóng gói app để chạy ở mọi nơi. Build once...
  ...
  [user]: What is Redis used for?...
  [assistant]: Tôi là AI agent được deploy lên cloud. Câu hỏi của bạn đã đư...

✅ Session history preserved across all instances via Redis!
```

**Giải thích:** 5 câu của cùng một session lần lượt rơi vào cả 3 instance khác nhau, nhưng history đọc lại vẫn đủ 10 message (5 user + 5 assistant) đúng thứ tự. Mỗi instance không giữ gì trong RAM: trước khi trả lời, nó đọc `session:<id>` từ Redis, thêm message rồi ghi lại. Nếu history nằm trong dict của từng process thì mỗi instance chỉ thấy phần nó tự xử lý (vd instance-04aef3 chỉ thấy câu 1 và 4).

Thêm: tắt hẳn 1 instance (`docker stop k5-day14-scaling-agent-1`) rồi gửi tiếp 6 request:

```text
Request 1 → HTTP 200, served_by=instance-04aef3
Request 2 → HTTP 200, served_by=instance-bb4597
Request 3 → HTTP 200, served_by=instance-04aef3
Request 4 → HTTP 200, served_by=instance-bb4597
Request 5 → HTTP 200, served_by=instance-04aef3
Request 6 → HTTP 200, served_by=instance-bb4597
```

Cả 6 request đều 200, traffic chuyển sang 2 instance còn lại. Lý do: `resolver 127.0.0.11 valid=10s` cho Nginx hỏi lại Docker DNS (container đã stop biến mất khỏi DNS), và `proxy_next_upstream error timeout http_503` cho Nginx thử instance khác nếu một upstream lỗi. Không có request nào lỗi vì không có state nào nằm trong instance bị tắt.

---

## Part 6: Final Project

`python check_production_ready.py` (chạy đầy đủ trong WSL, có Docker):

```text
================================================================
  📋 Checklist Deliverable
     ✅ Dockerfile (multi-stage, < 500 MB)
     ✅ docker-compose.yml (agent + redis)
     ✅ .dockerignore
     ✅ Health check endpoint (GET /health)
     ✅ Readiness endpoint (GET /ready)
     ✅ API Key authentication
     ✅ Rate limiting
     ✅ Cost guard
     ✅ Config từ environment variables
     ✅ Structured logging
     ✅ Graceful shutdown
     ✅ Public URL ready (Railway / Render config)
----------------------------------------------------------------
  Result: 12/12 tiêu chí đạt · 43/43 checks passed
  🎉 PASS 12/12 — PRODUCTION READY! Deploy nào!
================================================================
```

Một số con số trong output: image 238 MB, `docker stop` thoát exit code 0 trong 0,8 giây, rate limit trả 429 sau 5 request thành công (`RATE_LIMIT_PER_MINUTE=5`), restart agent vẫn bị 429 (state nằm trong Redis).

---

## AI log

| # | Hỏi AI gì | Nhận được gì | Tự sửa / tự kiểm tra thế nào |
|---|---|---|---|
| 1 | Giải thích cấu trúc và yêu cầu của lab Day 14 | Tóm tắt 7 phần, điểm số, các lưu ý K5 (WSL2, `-p` cho compose) | Đối chiếu với README, RUBRIC, CHECKPOINTS |
| 2 | Hoàn thành các TODO Part 6 trong `06-lab-complete/` | Claude (Claude Code) viết `app/*.py`, `Dockerfile`, `docker-compose.yml`, `.dockerignore`, `.env.example`, `railway.toml`, `render.yaml` sau khi đọc `check_production_ready.py` | Chạy `check_production_ready.py` trong WSL: PASS 12/12, 43/43 checks. Thử `docker compose up`: `/ready` 200, `/ask` không key 401 |
| 3 | Exercise 7.3: vì sao v2 sai 2 câu, sửa thế nào | Thêm 2 mục `KNOWLEDGE_BASE` (JWT, Kubernetes HPA), không sửa `golden_dataset.jsonl`; job CI `.github/workflows/eval.yml` | Chạy eval: `eval_v2_fixed.json` 23/23, 0 regression |
| 4 | Exercise 7.1: thêm metric độ dài câu hỏi | Histogram `agent_question_length_chars` trong `develop/app.py` | Kiểm tra trong `/metrics` |
| 5 | Chạy các ví dụ Part 1, 2, 4, 5, load test, eval, Locust để lấy output | Claude chạy lệnh trên máy mình (WSL) và gom output vào bài này | Số liệu lấy từ file JSON/CSV/log thật trong `reports/`, `benchmark-results/`; mình đọc lại từng bảng |
| 6 | Stack `benchmark-observability/production` không chạy (agent restart liên tục) | Claude tìm ra lỗi: `useradd -d /app` làm Python tìm user site ở `/app/.local`, trong khi package nằm ở `/home/agent/.local` → thêm `ENV PYTHONUSERBASE=/home/agent/.local` vào Dockerfile | Rebuild, `import uvicorn` trong container OK, stack chạy |
| 7 | Hướng dẫn deploy Railway và sửa lỗi khi deploy | Claude hướng dẫn từng lệnh; chẩn đoán lỗi build `exclude-patterns ... non-printable ASCII` (comment UTF-8 trong `.dockerignore` + file ignore CRLF) → viết lại `.dockerignore` chỉ dùng ASCII, deploy từ bản copy ngoài repo; chẩn đoán `/ready` 503 do `REDIS_URL` trỏ vào service Redis bị deploy nhầm | Mình tự chạy các lệnh `railway` trên tài khoản của mình; kiểm tra lại bằng 4 lệnh curl: 200 / 200 / 401 / 200 |
