"""Job store with TTL. Render Key Value (Redis-compatible) in production; memory in dev/tests.
No user table, no accounts: a job lives 72 h and is gone."""
from __future__ import annotations

import json
import time


class MemoryStore:
    def __init__(self):
        self._d: dict[str, tuple[float, str]] = {}

    def _alive(self, k):
        v = self._d.get(k)
        if v and v[0] < time.time():
            self._d.pop(k, None)
            return None
        return v

    def get(self, key: str) -> dict | None:
        v = self._alive(key)
        return json.loads(v[1]) if v else None

    def set(self, key: str, value: dict, ttl: int) -> None:
        self._d[key] = (time.time() + ttl, json.dumps(value))

    def incr(self, key: str, ttl: int, by: int = 1) -> int:
        v = self._alive(key)
        n = (int(v[1]) if v else 0) + by
        self._d[key] = (v[0] if v else time.time() + ttl, str(n))
        return n


class RedisStore:
    def __init__(self, url: str):
        import redis  # only needed in production
        self.r = redis.Redis.from_url(url, decode_responses=True)

    def get(self, key):
        v = self.r.get(key)
        return json.loads(v) if v else None

    def set(self, key, value, ttl):
        self.r.set(key, json.dumps(value), ex=ttl)

    def incr(self, key, ttl, by=1):
        p = self.r.pipeline()
        p.incrby(key, by)
        p.expire(key, ttl, nx=True)
        return int(p.execute()[0])
