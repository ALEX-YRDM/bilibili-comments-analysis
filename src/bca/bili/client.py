from __future__ import annotations

import asyncio
import random
import re
import time
from collections.abc import Mapping
from typing import Any, Self

import httpx

from bca.config import ClientConfig
from bca.utils import safe_int

from .wbi import mixin_key_from_nav, sign_params

API_BASE = "https://api.bilibili.com"
WBI_KEY_TTL = 10 * 60  # seconds


class BiliError(Exception):
    """Base error for API access."""


class BiliNetworkError(BiliError):
    def __init__(self, message: str) -> None:
        super().__init__(message)


class BiliAPIError(BiliError):
    def __init__(self, code: int, message: str, url: str = "") -> None:
        self.code = code
        self.api_message = message
        self.url = url
        super().__init__(f"Bilibili API error {code}: {message or '(no message)'}")


class BiliWbiError(BiliAPIError):
    """WBI signature rejected; refresh keys and retry."""


class BiliRiskControlError(BiliAPIError):
    """Rate limited or flagged (-352/-412/-509). Slow down and retry."""


class _RetryableHTTP(BiliError):
    def __init__(self, status: int, retry_after: float | None = None) -> None:
        self.status = status
        self.retry_after = retry_after
        super().__init__(f"retryable HTTP {status}")


class BiliClient:
    """Small async client with polite rate limiting and WBI signing."""

    def __init__(self, config: ClientConfig) -> None:
        self.config = config
        self._http = httpx.AsyncClient(
            timeout=config.timeout,
            follow_redirects=True,
        )
        self._mixin_key: str | None = None
        self._mixin_key_at: float = 0.0
        self._key_lock = asyncio.Lock()
        self._rate_lock = asyncio.Lock()
        self._last_request_at = 0.0

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    async def close(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------------
    # low-level
    # ------------------------------------------------------------------
    def _headers(self, referer: str | None = None, origin: str | None = None) -> dict[str, str]:
        headers = {
            "User-Agent": self.config.user_agent,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Referer": referer or "https://www.bilibili.com/",
            "Origin": origin or "https://www.bilibili.com",
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-site",
            "x-bili-locale-json": (
                '{"c_locale":{"language":"zh","script":"Hans"},'
                '"always_translate":false}'
            ),
            "x-bili-device-req-json": (
                '{"platform":"web","device":"pc","spmid":"333.1368","mobi_app":"web_cn"}'
            ),
        }
        cookie = self.config.cookie.strip()
        if cookie.lower().startswith("cookie:"):
            cookie = cookie.split(":", 1)[1].strip()
        if cookie:
            headers["Cookie"] = cookie
        return headers

    async def _throttle(self) -> None:
        """Global serialized rate limiter with jitter."""
        async with self._rate_lock:
            interval = 1.0 / max(self.config.rate, 0.05)
            loop = asyncio.get_running_loop()
            wait = interval - (loop.time() - self._last_request_at)
            if wait > 0:
                await asyncio.sleep(wait + random.uniform(0.05, 0.35))
            self._last_request_at = asyncio.get_running_loop().time()

    async def _request_once(
        self,
        method: str,
        path: str,
        params: Mapping[str, Any] | None = None,
        *,
        referer: str | None = None,
        origin: str | None = None,
        allow_codes: frozenset[int] = frozenset(),
    ) -> dict[str, Any]:
        url = path if path.startswith("http") else API_BASE + path
        await self._throttle()
        try:
            response = await self._http.request(
                method,
                url,
                params=dict(params or {}),
                headers=self._headers(referer, origin),
            )
        except httpx.RequestError as exc:
            raise BiliNetworkError(f"{type(exc).__name__}: {exc}") from exc

        if response.status_code == 429:
            retry_after = response.headers.get("Retry-After")
            raise _RetryableHTTP(429, float(retry_after) if retry_after else None)
        if response.status_code >= 500:
            raise _RetryableHTTP(response.status_code)
        if not 200 <= response.status_code < 300:
            raise BiliError(f"HTTP {response.status_code}: {response.text[:200]}")

        try:
            payload = response.json()
        except ValueError as exc:
            raise BiliError(f"response is not JSON: {response.text[:200]}") from exc

        code = safe_int(payload.get("code"))
        if code == 0 or code in allow_codes:
            return payload

        message = str(payload.get("message") or "")
        if code in (-352, -412, -509):
            raise BiliRiskControlError(code, message, url)
        if code == -403:
            raise BiliWbiError(code, message, url)
        raise BiliAPIError(code, message, url)

    # ------------------------------------------------------------------
    # public request helpers
    # ------------------------------------------------------------------
    async def request(
        self,
        method: str,
        path: str,
        params: Mapping[str, Any] | None = None,
        *,
        wbi: bool = False,
        referer: str | None = None,
        origin: str | None = None,
        allow_codes: frozenset[int] = frozenset(),
        retries: int | None = None,
    ) -> dict[str, Any]:
        attempts = self.config.max_retries if retries is None else max(1, retries)
        base_params = dict(params or {})
        last_error: BiliError | None = None

        for attempt in range(attempts):
            try:
                send_params: Mapping[str, Any] = base_params
                if wbi:
                    key = await self.get_mixin_key(
                        force=isinstance(last_error, BiliWbiError)
                    )
                    send_params = sign_params(base_params, key)
                return await self._request_once(
                    method,
                    path,
                    send_params,
                    referer=referer,
                    origin=origin,
                    allow_codes=allow_codes,
                )
            except BiliWbiError as exc:
                last_error = exc
                self._mixin_key = None
                if attempt == attempts - 1:
                    raise
                await asyncio.sleep(0.5 + random.uniform(0, 0.5))
            except BiliRiskControlError as exc:
                last_error = exc
                if attempt == attempts - 1:
                    raise
                wait = min(120.0, 30.0 * (2**attempt)) + random.uniform(0, 5)
                if self.config.verbose:
                    print(f"[wbi] risk control {exc.code}; sleeping {wait:.1f}s")
                await asyncio.sleep(wait)
                self._mixin_key = None
            except _RetryableHTTP as exc:
                last_error = exc
                if attempt == attempts - 1:
                    raise
                wait = exc.retry_after or min(30.0, 2.0**attempt)
                await asyncio.sleep(wait + random.uniform(0, 1))
            except BiliNetworkError as exc:
                last_error = exc
                if attempt == attempts - 1:
                    raise
                await asyncio.sleep(min(20.0, 2.0**attempt) + random.uniform(0, 1))

        raise last_error or BiliError("request failed")

    async def get_json(
        self,
        path: str,
        params: Mapping[str, Any] | None = None,
        *,
        referer: str | None = None,
        origin: str | None = None,
        allow_codes: frozenset[int] = frozenset(),
    ) -> dict[str, Any]:
        return await self.request(
            "GET",
            path,
            params,
            referer=referer,
            origin=origin,
            allow_codes=allow_codes,
        )

    async def get_wbi(
        self,
        path: str,
        params: Mapping[str, Any] | None = None,
        *,
        referer: str | None = None,
        origin: str | None = None,
    ) -> dict[str, Any]:
        return await self.request(
            "GET",
            path,
            params,
            wbi=True,
            referer=referer,
            origin=origin,
        )

    # ------------------------------------------------------------------
    # nav / WBI keys
    # ------------------------------------------------------------------
    async def get_nav(self) -> dict[str, Any]:
        return await self.request(
            "GET",
            "/x/web-interface/nav",
            allow_codes=frozenset({-101}),
        )

    async def get_mixin_key(self, *, force: bool = False) -> str:
        now = time.monotonic()
        if (
            not force
            and self._mixin_key
            and now - self._mixin_key_at < WBI_KEY_TTL
        ):
            return self._mixin_key

        async with self._key_lock:
            now = time.monotonic()
            if (
                not force
                and self._mixin_key
                and now - self._mixin_key_at < WBI_KEY_TTL
            ):
                return self._mixin_key

            payload = await self.get_nav()
            data = payload.get("data") or {}
            key = mixin_key_from_nav(data)
            self._mixin_key = key
            self._mixin_key_at = time.monotonic()
            return key

    async def check_login(self) -> tuple[bool, str]:
        payload = await self.get_nav()
        data = payload.get("data") or {}
        return bool(data.get("isLogin")), str(data.get("uname") or "")

    async def expand_url(self, url: str) -> str:
        """Follow b23.tv short links. Returns the final URL (best effort)."""
        await self._throttle()
        try:
            response = await self._http.get(url, headers=self._headers())
        except httpx.RequestError:
            return url
        final = str(response.url)
        if "b23.tv" not in final:
            return final
        # Some short links use an HTML/meta redirect rather than 30x.
        match = re.search(r"URL=([^\"'];+)", response.text, re.IGNORECASE)
        if match:
            return match.group(1)
        match = re.search(r"location\.href\s*=\s*[\"']([^\"']+)", response.text)
        if match:
            return match.group(1)
        return final
