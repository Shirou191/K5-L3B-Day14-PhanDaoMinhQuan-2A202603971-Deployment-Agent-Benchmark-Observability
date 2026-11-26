# Deployment Information

## Public URL

https://agent-production-3873169a.up.railway.app

## Platform

Railway (region `iad`). Service `agent` chạy agent Part 6 (code trong `06-lab-complete/`), build bằng `Dockerfile` theo `railway.toml` (builder `DOCKERFILE`, `healthcheckPath = "/health"`). Service Redis của Railway (`Redis-YbQ4`) giữ state rate limit và cost guard.

```text
Project:  day14-agent   Environment: production
agent       ● Online · https://agent-production-3873169a.up.railway.app
Redis-YbQ4  ● Online · volume redis-volume-pChg
```

## Các bước đã làm

```bash
railway login --browserless
railway init                                   # project day14-agent
railway add --database redis                   # Redis
railway add --service agent && railway service agent
railway variables --set "AGENT_API_KEY=<secret>" --set "ENVIRONMENT=production" \
                  --set 'REDIS_URL=${{Redis-YbQ4.REDIS_URL}}'
railway up                                     # build Dockerfile của 06-lab-complete
railway domain
```

Ghi chú khi deploy:

- Railway CLI cài trong WSL bằng script chính thức (`bash <(curl -fsSL cli.new)`); bản cài qua npm của Windows không chạy được trong WSL vì thiếu `node`.
- Build lần đầu lỗi `header key "exclude-patterns" contains value with non-printable ASCII characters`. Nguyên nhân: `.dockerignore` có comment tiếng Việt có dấu (UTF-8), và repo checkout trên Windows nên các file ignore dùng CRLF. Đã viết lại `06-lab-complete/.dockerignore` chỉ dùng ASCII (các pattern giữ nguyên) và deploy từ một bản copy của `06-lab-complete/` (cùng code) ngoài repo git để builder không đọc các file ignore CRLF của repo.
- Lần đầu chọn nhầm service khi `railway link` nên image agent bị deploy đè lên service Redis. Đã xoá service Redis đó, tạo Redis mới (`Redis-YbQ4`) và trỏ `REDIS_URL` của agent sang Redis mới.

## Test Commands

`BASE` là URL public, `AGENT_API_KEY` là key đã đặt trên Railway (không ghi key vào repo). Mỗi lệnh chỉ in mã HTTP:

```bash
export BASE=https://agent-production-3873169a.up.railway.app
curl -sS -o /dev/null -w '%{http_code}\n' "$BASE/health"
curl -sS -o /dev/null -w '%{http_code}\n' "$BASE/ready"
curl -sS -o /dev/null -w '%{http_code}\n' -X POST "$BASE/ask" -H 'Content-Type: application/json' -d '{"question":"Hello"}'
curl -sS -o /dev/null -w '%{http_code}\n' -X POST "$BASE/ask" -H 'Content-Type: application/json' -H "X-API-Key: $AGENT_API_KEY" -d '{"question":"Hello"}'
```

Kết quả:

```text
200    # /health
200    # /ready (Redis kết nối được)
401    # /ask không có key
200    # /ask có key
```

`python check_production_ready.py --static-only --public-url "$BASE"` (chạy trong `06-lab-complete/`):

```text
✅ Public URL: GET https://agent-production-3873169a.up.railway.app/health → 200
Result: ... 29/29 checks passed
```

### Health check

```bash
curl "$BASE/health"
# {"status":"ok","environment":"production"}
```

### API test (có xác thực)

```bash
curl -X POST "$BASE/ask" \
  -H "X-API-Key: $AGENT_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"user_id": "test", "question": "Hello"}'
```

## Environment Variables Set (trên Railway, không ghi trong code)

| Biến | Giá trị |
|---|---|
| `AGENT_API_KEY` | secret ngẫu nhiên (`openssl rand -hex 24`), đặt bằng `railway variables` |
| `REDIS_URL` | `${{Redis-YbQ4.REDIS_URL}}` → `redis://default:***@redis-ybq4.railway.internal:6379` (mạng private của Railway) |
| `ENVIRONMENT` | `production` |
| `PORT` | Railway tự cấp; `CMD` trong Dockerfile đọc `${PORT:-8000}` |
| `RATE_LIMIT_PER_MINUTE`, `DAILY_BUDGET_USD` | không đặt → dùng mặc định trong `app/config.py` (10 req/phút, 1,0 USD/ngày) |

## Screenshots

- [Deployment dashboard](screenshots/dashboard.png)
- [Service running](screenshots/running.png)
- [Test results](screenshots/test.png)
