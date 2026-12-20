"""HTTP 上报客户端：指数退避重试，失败只记录不阻塞业务线程。"""

from __future__ import annotations

import time
from typing import Any

import httpx


class CollectorClient:
    """向 TraceLens Collector 批量上报 trace。"""

    def __init__(
        self,
        endpoint: str,
        api_key: str,
        *,
        timeout: float = 5.0,
        retries: int = 3,
        dry_run: bool = False,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.endpoint = endpoint.rstrip("/")
        self.api_key = api_key
        self.dry_run = dry_run
        self.retries = max(1, retries)
        self.last_error: str | None = None
        self._client = httpx.Client(
            base_url=self.endpoint,
            timeout=timeout,
            headers={"X-API-Key": api_key, "Content-Type": "application/json"},
            transport=transport,
        )

    def post_traces(self, traces: list[dict[str, Any]]) -> bool:
        """发送一批 trace；成功返回 True。重试耗尽返回 False（降级丢弃）。"""
        if not traces:
            return True
        if self.dry_run:
            print(f"[tracelens][dry-run] would send {len(traces)} trace(s):")
            for item in traces:
                print(
                    f"  - {item.get('name')} ({item.get('id')}) spans={len(item.get('spans', []))}"
                )
            return True

        delay = 0.2
        for attempt in range(self.retries):
            try:
                response = self._client.post("/v1/traces", json={"traces": traces})
            except httpx.HTTPError as exc:  # 网络错误 / 超时
                self.last_error = f"{type(exc).__name__}: {exc}"
            else:
                if 200 <= response.status_code < 300:
                    self.last_error = None
                    return True
                self.last_error = f"HTTP {response.status_code}: {response.text[:200]}"
            if attempt < self.retries - 1:
                time.sleep(delay)
                delay *= 2
        return False

    def close(self) -> None:
        self._client.close()
