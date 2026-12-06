"""Shared resilient async HTTP helper with bounded retries and backoff."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

_RETRYABLE_STATUS_CODES = {408, 500, 502, 503, 504}


async def get_with_retry(
    client: httpx.AsyncClient,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    max_retries: int = 2,
    base_delay_seconds: float = 0.4,
) -> httpx.Response:
    """Execute an HTTP GET with short exponential backoff on transient failures."""
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            resp = await client.get(url, params=params, headers=headers)
            if resp.status_code not in _RETRYABLE_STATUS_CODES or attempt == max_retries:
                return resp
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_exc = exc
            if attempt == max_retries:
                raise
        await asyncio.sleep(base_delay_seconds * (2**attempt))

    if last_exc is not None:
        raise last_exc
    raise RuntimeError(f"Unreachable retry exit for {url}")
