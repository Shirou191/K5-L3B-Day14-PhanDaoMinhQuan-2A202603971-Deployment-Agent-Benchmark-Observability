"""
Rate limiting (tiêu chí 7).

  • Mỗi API key tối đa RATE_LIMIT_PER_MINUTE request trong 60 giây (sliding window)
  • Vượt giới hạn → HTTP 429, kèm header Retry-After
  • State lưu trong Redis (sorted set, score = timestamp) nên mọi worker / instance
    dùng chung và vẫn còn sau khi restart agent
"""
import hashlib
import math
import time
import uuid

import redis
from fastapi import HTTPException

from app.config import settings
from app.redis_client import get_redis

WINDOW_SECONDS = 60


def _bucket_key(api_key: str) -> str:
    # Không lưu API key thô trong Redis — chỉ lưu hash
    digest = hashlib.sha256(api_key.encode()).hexdigest()[:16]
    return f"ratelimit:{digest}"


def check_rate_limit(key: str) -> None:
    limit = settings.rate_limit_per_minute
    client = get_redis()
    bucket = _bucket_key(key)
    now = time.time()
    member = f"{now:.6f}-{uuid.uuid4().hex[:8]}"

    try:
        # MULTI/EXEC: 4 lệnh chạy nguyên khối, các worker không chen ngang nhau
        pipe = client.pipeline(transaction=True)
        pipe.zremrangebyscore(bucket, 0, now - WINDOW_SECONDS)  # bỏ request ngoài cửa sổ
        pipe.zadd(bucket, {member: now})                         # ghi request hiện tại
        pipe.zcard(bucket)                                       # đếm request trong cửa sổ
        pipe.expire(bucket, WINDOW_SECONDS + 1)                  # tự dọn key khi không dùng
        _, _, count, _ = pipe.execute()

        if count > limit:
            # Request này không được tính, xoá khỏi cửa sổ
            client.zrem(bucket, member)
            oldest = client.zrange(bucket, 0, 0, withscores=True)
            retry_after = WINDOW_SECONDS
            if oldest:
                retry_after = max(1, math.ceil(oldest[0][1] + WINDOW_SECONDS - now))
            raise HTTPException(
                status_code=429,
                detail=f"Rate limit exceeded: {limit} requests per {WINDOW_SECONDS}s",
                headers={"Retry-After": str(retry_after)},
            )
    except redis.RedisError:
        raise HTTPException(status_code=503, detail="Rate limiter unavailable")
