"""统一 HTTP 客户端（仅标准库）：超时、重试、退避、UA。"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


class SourceError(Exception):
    """数据源错误（网络/解析/限流）"""


class RateLimited(SourceError):
    """被数据源限流，调用方应退避"""


def get_text(
    url: str,
    *,
    timeout: float = 10.0,
    encoding: str = "utf-8",
    referer: str | None = None,
    retries: int = 2,
    backoff: float = 0.8,
) -> str:
    headers = {
        "User-Agent": DEFAULT_UA,
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    if referer:
        headers["Referer"] = referer
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
            return raw.decode(encoding, errors="replace")
        except urllib.error.HTTPError as e:
            # 4xx 一般是参数问题，不重试
            raise SourceError(f"HTTP {e.code} {url[:120]}") from e
        except Exception as e:  # noqa: BLE001 网络类异常一律重试
            last = e
            if attempt < retries:
                time.sleep(backoff * (attempt + 1))
    raise SourceError(f"request failed after {retries + 1} attempts: {last} :: {url[:120]}")


def get_json(url: str, **kw):
    text = get_text(url, **kw)
    return parse_json(text, url)


def parse_json(text: str, url: str = ""):
    s = text.strip()
    if not s or s in ("null", "NULL", "[]"):
        return None
    try:
        return json.loads(s)
    except json.JSONDecodeError as e:
        low = s[:200]
        if "受限" in s or "forbidden" in low.lower() or "busy" in low.lower():
            raise RateLimited(f"rate limited by source: {low[:80]}")
        raise SourceError(f"bad json from {url[:100]}: {low}") from e


def post_json(url: str, payload: dict, *, timeout: float = 20.0, headers: dict | None = None):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "application/json", "User-Agent": DEFAULT_UA, **(headers or {})},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        raise SourceError(f"POST failed {url}: {e}") from e


def encode(params: dict) -> str:
    return urllib.parse.urlencode(params)
