"""HTTP client used by the thin UI and command line, never a direct domain fallback."""

from __future__ import annotations

import time
from urllib.parse import urlparse

import httpx

from .config import Settings


class APIError(RuntimeError):
    pass


class APIClient:
    def __init__(self, config: Settings):
        self.config = config
        self.base = config.business_url.rstrip("/")
        if urlparse(self.base).hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise APIError("业务接口必须是本机地址")

    def request(self, method: str, path: str, **kwargs):
        if not path.startswith("/") or path.startswith("//"):
            raise APIError("业务路径无效")
        headers = {}
        if path != "/health":
            try:
                headers["Authorization"] = f"Bearer {self.config.token}"
            except RuntimeError as exc:
                raise APIError("请先启动业务 API，初始化本地令牌") from exc
        try:
            with httpx.Client(timeout=35, trust_env=False, headers=headers) as client:
                response = client.request(method, self.base + path, **kwargs)
            if response.is_error:
                try:
                    detail = response.json()
                    message = (
                        detail.get("error", {}).get("message")
                        or detail.get("detail")
                        or str(response.status_code)
                    )
                except ValueError:
                    message = f"HTTP {response.status_code}"
                raise APIError(str(message)[:2000])
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise APIError("业务服务连接或响应失败，请检查 API 启动终端") from exc

    def get(self, path: str, **params):
        return self.request("GET", path, params=params)

    def post(self, path: str, body: dict):
        return self.request("POST", path, json=body)

    def wait(self, key: str, progress=lambda *_: None) -> dict:
        previous = None
        while True:
            row = self.get(f"/jobs/{key}")
            current = row.get("model_activity", {}).get("current") or {}
            signature = (
                row["status"],
                row["stage"],
                row["processed"],
                row["total"],
                current.get("phase"),
                current.get("retry_count"),
                int(time.monotonic() // 10),
            )
            if signature != previous:
                progress(row)
                previous = signature
            if row["status"] in {"succeeded", "failed", "interrupted", "cancelled"}:
                return row
            time.sleep(1)
