"""Server-side cache, rate limiter, exponential backoff, and circuit breaker."""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Callable, Dict, Optional, TypeVar

T = TypeVar("T")


class CircuitBreakerOpenError(RuntimeError):
    """Raised when a provider circuit breaker is currently open."""


class ProviderRateLimiter:
    """Thread-safe minimum-interval & per-minute limiter per provider."""

    def __init__(self, min_interval_sec: float = 0.5, max_per_minute: int = 40) -> None:
        self.min_interval_sec = max(0.0, float(min_interval_sec))
        self.max_per_minute = max(1, int(max_per_minute))
        self._lock = threading.Lock()
        self._last_ts = 0.0
        self._window_hits: list[float] = []

    def acquire(self) -> None:
        while True:
            wait_sec = 0.0
            with self._lock:
                now = time.monotonic()
                cutoff = now - 60.0
                self._window_hits = [t for t in self._window_hits if t > cutoff]
                if len(self._window_hits) >= self.max_per_minute:
                    wait_sec = max(wait_sec, (self._window_hits[0] + 60.05) - now)
                since_last = now - self._last_ts
                if since_last < self.min_interval_sec:
                    wait_sec = max(wait_sec, self.min_interval_sec - since_last)
                if wait_sec <= 0.0:
                    self._last_ts = now
                    self._window_hits.append(now)
                    return
            time.sleep(min(wait_sec, 1.0))


class CircuitBreaker:
    """Three-state circuit breaker (closed -> open -> half_open)."""

    def __init__(self, failure_threshold: int = 3, recovery_timeout_sec: float = 60.0) -> None:
        self.failure_threshold = max(1, int(failure_threshold))
        self.recovery_timeout_sec = max(1.0, float(recovery_timeout_sec))
        self._lock = threading.Lock()
        self.state = "closed"
        self.failures = 0
        self.opened_at = 0.0
        self.last_error = ""

    def allow_request(self) -> bool:
        with self._lock:
            if self.state == "closed":
                return True
            if self.state == "open":
                if (time.monotonic() - self.opened_at) >= self.recovery_timeout_sec:
                    self.state = "half_open"
                    return True
                return False
            return True

    def record_success(self) -> None:
        with self._lock:
            self.state = "closed"
            self.failures = 0
            self.last_error = ""

    def record_failure(self, err_msg: str = "") -> None:
        with self._lock:
            self.failures += 1
            self.last_error = str(err_msg or "")[:240]
            if self.state == "half_open" or self.failures >= self.failure_threshold:
                self.state = "open"
                self.opened_at = time.monotonic()

    def status(self) -> Dict[str, Any]:
        with self._lock:
            rem = 0.0
            if self.state == "open":
                rem = max(0.0, self.recovery_timeout_sec - (time.monotonic() - self.opened_at))
            return {
                "state": self.state,
                "failures": self.failures,
                "cooldownRemainingSec": round(rem, 1),
                "lastError": self.last_error,
            }


def call_with_resilience(
    fn: Callable[[], T],
    limiter: Optional[ProviderRateLimiter] = None,
    breaker: Optional[CircuitBreaker] = None,
    max_retries: int = 2,
    base_backoff_sec: float = 0.6,
) -> T:
    """Execute provider call respecting rate limit, exponential backoff, and circuit breaker."""
    if breaker and not breaker.allow_request():
        raise CircuitBreakerOpenError(f"Circuit breaker open: {breaker.last_error}")

    last_exc: Optional[Exception] = None
    for attempt in range(max_retries + 1):
        if limiter:
            limiter.acquire()
        try:
            res = fn()
            if breaker:
                breaker.record_success()
            return res
        except Exception as exc:
            last_exc = exc
            msg = str(exc).lower()
            is_rate_or_server = any(k in msg for k in ("429", "rate limit", "timeout", "502", "503", "504", "connection"))
            if attempt < max_retries and is_rate_or_server:
                delay = min(15.0, base_backoff_sec * (2 ** attempt))
                time.sleep(delay)
                continue
            break

    if breaker and last_exc is not None:
        breaker.record_failure(str(last_exc))
    assert last_exc is not None
    raise last_exc


class MatchDataCache:
    """Server-side TTL cache for live data and permanent disk cache for finished matches."""

    def __init__(self, cache_dir: str) -> None:
        self.cache_dir = cache_dir
        self.finished_dir = os.path.join(cache_dir, "finished")
        os.makedirs(self.finished_dir, exist_ok=True)
        self._lock = threading.Lock()
        self._mem: Dict[str, tuple[float, Any]] = {}

    def get_live(self, key: str, ttl_sec: float) -> Optional[Any]:
        now = time.time()
        with self._lock:
            item = self._mem.get(key)
            if item and (now - item[0]) < ttl_sec:
                return item[1]
        return None

    def set_live(self, key: str, value: Any) -> None:
        with self._lock:
            self._mem[key] = (time.time(), value)

    def invalidate_prefix(self, prefix: str) -> None:
        with self._lock:
            for k in [k for k in self._mem if k.startswith(prefix)]:
                self._mem.pop(k, None)

    def _finished_path(self, match_id: Any) -> str:
        safe = "".join(ch for ch in str(match_id) if ch.isalnum() or ch in ("-", "_"))
        return os.path.join(self.finished_dir, f"match_{safe}.json")

    def get_finished(self, match_id: Any) -> Optional[Dict[str, Any]]:
        path = self._finished_path(match_id)
        if not os.path.isfile(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None

    def set_finished(self, match_id: Any, payload: Dict[str, Any]) -> None:
        path = self._finished_path(match_id)
        try:
            tmp = f"{path}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
            os.replace(tmp, path)
        except Exception:
            pass
