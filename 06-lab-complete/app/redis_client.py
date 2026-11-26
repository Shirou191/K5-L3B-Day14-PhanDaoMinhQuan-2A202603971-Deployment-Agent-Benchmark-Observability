"""
Kết nối Redis dùng chung cho rate limiter và cost guard.

  • Đọc REDIS_URL từ config
  • App vẫn KHỞI ĐỘNG ĐƯỢC khi Redis chưa sẵn sàng: redis.from_url() không mở kết nối
    ngay, kết nối chỉ được mở ở lệnh đầu tiên
  • redis_healthy() dùng cho GET /ready: Redis không kết nối được → False
"""
import redis
from fastapi import HTTPException

from app.config import settings

r = (
    redis.from_url(
        settings.redis_url,
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=2,
        health_check_interval=30,
    )
    if settings.redis_url
    else None
)


def get_redis() -> redis.Redis:
    """Trả client Redis; chưa cấu hình REDIS_URL → 503."""
    if r is None:
        raise HTTPException(status_code=503, detail="Redis is not configured")
    return r


def redis_healthy() -> bool:
    if r is None:
        return False
    try:
        return bool(r.ping())
    except redis.RedisError:
        return False


def close_redis() -> None:
    if r is not None:
        try:
            r.close()
        except redis.RedisError:
            pass
