"""PinnedSafeResolver and fast event-loop selector for SSRF-safe aiohttp connections."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
import html
from http.cookies import SimpleCookie
import ipaddress
import re
import socket
import ssl
import sys
import time
from typing import Any
import urllib.parse

import aiohttp
from aiohttp.abc import AbstractResolver, ResolveResult

from backend.core.circuit_breakers import is_waf_block_preview
from backend.core.config import settings
from backend.core.target_policy import (
    DestinationError,
    DestinationTimeoutError,
    origin,
    parse_target,
    resolve_addresses,
    sandbox_target,
    validate_ip_address,
)

CHUNK_SIZE_BYTES = 4096
MAX_BODY_BYTES = 4096
INVALID_HEADER_VALUE = re.compile(r"[\x00-\x1f\x7f]")
MAX_RESPONSE_BYTES = 10 * 1024 * 1024  # 10 MB hard stream abort
ASSET_DISCOVERY_MAX_BYTES = 65_536  # Bounded 64 KB HTML header/tag scan without DOM storage
MAX_EXTRACTED_ASSETS_PER_PAGE = 24
MAX_COOKIES_PER_VU = 16
MAX_COOKIE_VALUE_LEN = 1024
ERROR_PREVIEW_BYTES = 512  # Memory rule 4.3: cap stored error/WAF snippet to 512 bytes
DEFAULT_UA = "Mozilla/5.0 (compatible; PusherLoadEngine/2.0; +https://pusher.internal)"
_WAF_HEADERS = ("cf-ray", "cf-chl-bypass", "x-amzn-errortype", "x-akamai-transformed", "x-datadome")
CDN_CACHE_HIT_VALUES = frozenset({"HIT", "REFRESH_HIT", "TCP_HIT", "TCP_MEM_HIT", "TCP_IMS_HIT", "MEM_HIT", "REVALIDATED"})

_SCRIPT_SRC_RE = re.compile(r"""<script\b[^>]*\bsrc\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s"'=<>`]+))""", re.IGNORECASE)
_IMG_SRC_RE = re.compile(r"""<img\b[^>]*\bsrc\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s"'=<>`]+))""", re.IGNORECASE)
_LINK_TAG_RE = re.compile(r"""<link\b([^>]+)>""", re.IGNORECASE)
_ATTR_HREF_RE = re.compile(r"""\bhref\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s"'=<>`]+))""", re.IGNORECASE)
_ATTR_REL_RE = re.compile(r"""\brel\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s"'=<>`]+))""", re.IGNORECASE)
_ASSET_LINK_RELS = frozenset({"stylesheet", "preload", "modulepreload", "icon", "shortcut"})


def extract_same_origin_assets(
    html_snippet: str,
    page_url: str,
    base_origin: tuple[str, str, int],
    *,
    allow_local: bool,
    limit: int = MAX_EXTRACTED_ASSETS_PER_PAGE,
) -> list[str]:
    """Extract bounded same-origin script, stylesheet, preload, and image URLs from HTML."""
    candidates: list[str] = []
    for match in _SCRIPT_SRC_RE.finditer(html_snippet):
        candidates.append(next((g for g in match.groups() if g), ""))
    for match in _LINK_TAG_RE.finditer(html_snippet):
        attrs = match.group(1)
        rel_match = _ATTR_REL_RE.search(attrs)
        rel_raw = next((g for g in rel_match.groups() if g), "") if rel_match else ""
        rels = {part.strip().lower() for part in rel_raw.split() if part.strip()}
        if not rels & _ASSET_LINK_RELS:
            continue
        href_match = _ATTR_HREF_RE.search(attrs)
        if href_match:
            candidates.append(next((g for g in href_match.groups() if g), ""))
    for match in _IMG_SRC_RE.finditer(html_snippet):
        candidates.append(next((g for g in match.groups() if g), ""))

    assets: list[str] = []
    seen: set[str] = set()
    for raw in candidates:
        cleaned = html.unescape(raw).strip()
        if not cleaned or cleaned.startswith(("#", "data:", "blob:", "javascript:", "mailto:")):
            continue
        resolved = urllib.parse.urljoin(page_url, cleaned)
        try:
            parsed = parse_target(resolved, allow_local=allow_local)
        except DestinationError:
            continue
        if origin(parsed) != base_origin:
            continue
        normalized = str(parsed)
        if normalized not in seen:
            seen.add(normalized)
            assets.append(normalized)
            if len(assets) >= limit:
                break
    return assets


def _parse_set_cookie_pairs(raw_headers: Sequence[str]) -> list[tuple[str, str]]:
    """Extract compact name=value cookie pairs without retaining full cookie metadata."""
    pairs: list[tuple[str, str]] = []
    for raw in raw_headers[:MAX_COOKIES_PER_VU]:
        jar = SimpleCookie()
        try:
            jar.load(raw)
        except Exception:
            continue
        for name, morsel in jar.items():
            val = str(morsel.value or "")
            if name and len(val) <= MAX_COOKIE_VALUE_LEN and not INVALID_HEADER_VALUE.search(val):
                pairs.append((name, val))
    return pairs[:MAX_COOKIES_PER_VU]


def get_fast_loop_factory():
    """Return winloop (Windows) or uvloop (POSIX) event-loop factory when installed."""
    try:
        if sys.platform == "win32":
            import winloop

            return winloop.new_event_loop
        import uvloop

        return uvloop.new_event_loop
    except Exception:
        return None


class PinnedSafeResolver(AbstractResolver):
    """Custom aiohttp resolver enforcing SSRF IP checks with a 60s DNS cache."""

    def __init__(self, is_sandbox: bool = False, dns_cache_ttl: float = 60.0) -> None:
        self.is_sandbox = is_sandbox
        self.dns_cache_ttl = dns_cache_ttl
        self._dns_cache: dict[tuple[str, int], tuple[float, list[str]]] = {}
        self._dns_locks: dict[tuple[str, int], asyncio.Lock] = {}

    async def _resolve_ips(self, host: str, port: int) -> list[str]:
        if self.dns_cache_ttl <= 0:
            return await resolve_addresses(host, port, self.is_sandbox)
        key = (host, port)
        now = time.monotonic()
        cached = self._dns_cache.get(key)
        if cached is not None and cached[0] > now:
            return cached[1]
        lock = self._dns_locks.setdefault(key, asyncio.Lock())
        async with lock:
            now = time.monotonic()
            cached = self._dns_cache.get(key)
            if cached is not None and cached[0] > now:
                return cached[1]
            addresses = await resolve_addresses(host, port, self.is_sandbox)
            self._dns_cache[key] = (time.monotonic() + self.dns_cache_ttl, addresses)
            return addresses

    async def resolve(
        self,
        host: str,
        port: int = 0,
        family: socket.AddressFamily = socket.AF_INET,
    ) -> list[ResolveResult]:
        try:
            addresses = await self._resolve_ips(host, port)
        except DestinationTimeoutError as exc:
            raise TimeoutError(str(exc)) from exc
        results: list[ResolveResult] = []
        for ip in addresses:
            addr_family = socket.AF_INET6 if ":" in ip else socket.AF_INET
            if family in (socket.AF_UNSPEC, 0) or addr_family == family or addr_family in (socket.AF_INET, socket.AF_INET6):
                results.append({
                    "hostname": host,
                    "host": ip,
                    "port": port,
                    "family": addr_family,
                    "proto": socket.IPPROTO_TCP,
                    "flags": socket.AI_NUMERICHOST,
                })
        return results

    async def close(self) -> None:
        self._dns_cache.clear()
        self._dns_locks.clear()


# Alias preserving prototype naming while matching PinnedSafeResolver rule docs
SSRFPinnedResolver = PinnedSafeResolver


class _SSRFCheckedTCPConnector(aiohttp.TCPConnector):
    """TCPConnector validating literal IP destinations instead of bypassing AbstractResolver."""

    def __init__(self, *, is_sandbox: bool, dns_cache_ttl: float, **kwargs: Any) -> None:
        self._ssrf_is_sandbox = is_sandbox
        self._ssrf_resolver = PinnedSafeResolver(is_sandbox=is_sandbox, dns_cache_ttl=dns_cache_ttl)
        super().__init__(
            resolver=self._ssrf_resolver,
            use_dns_cache=dns_cache_ttl > 0,
            ttl_dns_cache=int(dns_cache_ttl) if dns_cache_ttl > 0 else None,
            **kwargs,
        )

    async def _resolve_host(
        self,
        host: str,
        port: int,
        traces: Sequence[Any] | None = None,
    ) -> list[ResolveResult]:
        stripped = host.strip("[]")
        try:
            ipaddress.ip_address(stripped)
            is_literal = True
        except ValueError:
            is_literal = False

        if is_literal:
            validate_ip_address(stripped, self._ssrf_is_sandbox)
            addr_family = socket.AF_INET6 if ":" in stripped else socket.AF_INET
            return [{
                "hostname": host,
                "host": stripped,
                "port": port,
                "family": addr_family,
                "proto": socket.IPPROTO_TCP,
                "flags": socket.AI_NUMERICHOST,
            }]
        return await super()._resolve_host(host, port, traces=traces)


def is_cdn_cache_hit(headers: Mapping[str, str]) -> bool:
    """Inspect common CDN response headers for signs of edge cache hits."""
    lowered = {str(k).lower(): str(v).strip() for k, v in headers.items()}
    for hdr in ("cf-cache-status", "x-cache", "x-vercel-cache", "x-fastly-cache-status", "x-cache-status"):
        val = lowered.get(hdr, "").upper()
        if val in CDN_CACHE_HIT_VALUES or ("HIT" in val and "MISS" not in val):
            return True
    raw_hits = lowered.get("x-cache-hits", "")
    if raw_hits:
        try:
            if any(int(part.strip()) > 0 for part in raw_hits.split(",") if part.strip().isdigit()):
                return True
        except ValueError:
            pass
    age_val = lowered.get("age", "")
    if age_val.isdigit() and int(age_val) > 0:
        if any("MISS" not in lowered.get(h, "").upper() and lowered.get(h) for h in ("cf-cache-status", "x-cache", "x-vercel-cache")):
            return True
    return False


class AiohttpLoadClient:
    """Memory-bounded, SSRF-pinned aiohttp client discarding streams in 4 KB chunks."""

    def __init__(
        self,
        target_url: str,
        is_sandbox: bool = False,
        *,
        timeout: float = 5.0,
        connections: int = 100,
        dns_cache_ttl: float = 60.0,
        ssl_verify: bool = True,
    ) -> None:
        self.target_url = target_url
        self.is_sandbox = is_sandbox
        self.timeout_sec = max(1.0, float(timeout))
        self.connections = max(8, int(connections))
        self.dns_cache_ttl = max(0.0, float(dns_cache_ttl))
        self.ssl_verify = ssl_verify
        self._parsed_base = parse_target(target_url, allow_local=is_sandbox)
        self._pinned_origin = origin(self._parsed_base)
        self._local_app_sandbox = is_sandbox and self._pinned_origin[2] == settings.port
        self._connector: _SSRFCheckedTCPConnector | None = None
        self._session: aiohttp.ClientSession | None = None

    async def __aenter__(self) -> AiohttpLoadClient:
        ssl_ctx: bool | ssl.SSLContext = ssl.create_default_context() if self.ssl_verify else False
        self._connector = _SSRFCheckedTCPConnector(
            is_sandbox=self.is_sandbox,
            dns_cache_ttl=self.dns_cache_ttl,
            limit=self.connections,
            limit_per_host=self.connections,
            ssl=ssl_ctx,
        )
        client_timeout = aiohttp.ClientTimeout(total=self.timeout_sec, sock_connect=min(4.0, self.timeout_sec))
        self._session = aiohttp.ClientSession(
            connector=self._connector,
            timeout=client_timeout,
            cookie_jar=aiohttp.DummyCookieJar(),
            auto_decompress=False,
            read_bufsize=CHUNK_SIZE_BYTES,
            headers={"User-Agent": DEFAULT_UA},
        )
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None
        self._connector = None

    async def execute_request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        body: str | bytes | None = None,
        capture: bool = False,
        capture_max_bytes: int = CHUNK_SIZE_BYTES,
        extract_assets: bool = False,
        browser_headers: bool = False,
        capture_cookies: bool = False,
    ) -> dict[str, Any]:
        """Execute one HTTP request, streaming body in 4 KB chunks with 10 MB abort and 512 B error preview."""
        if self._session is None:
            raise RuntimeError("AiohttpLoadClient must be entered via async with before requests.")

        req_headers = dict(headers) if headers else {}
        if browser_headers:
            req_headers.setdefault("Accept", "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8")
            req_headers.setdefault("Accept-Encoding", "identity" if extract_assets else "gzip, deflate, br")
        else:
            req_headers.setdefault("Accept-Encoding", "identity")
        t0 = time.perf_counter()
        ttfb_ms = 0.0
        bytes_discarded = 0
        captured_buf = bytearray()
        preview_buf = bytearray()
        asset_buf = bytearray()

        try:
            parsed = parse_target(url, allow_local=self.is_sandbox)
            if origin(parsed) != self._pinned_origin:
                raise DestinationError("Cross-origin requests during load execution are prohibited.")
            if self._local_app_sandbox:
                parsed = sandbox_target(str(parsed))
            if body is not None and len(body.encode("utf-8") if isinstance(body, str) else body) > MAX_BODY_BYTES:
                raise ValueError("Rendered request body exceeds the configured cap.")
            if any(len(value) > 2048 or INVALID_HEADER_VALUE.search(value) for value in req_headers.values()):
                raise ValueError("Rendered request header is invalid.")
            async with self._session.request(
                method.upper(),
                str(parsed),
                headers=req_headers,
                data=body,
                allow_redirects=False,
            ) as resp:
                ttfb_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                cache_hit = is_cdn_cache_hit(resp.headers)
                identity_encoding = resp.headers.get("Content-Encoding", "").strip().lower() in ("", "identity")
                capture_limit = min(capture_max_bytes, CHUNK_SIZE_BYTES) if capture else 0
                is_html = extract_assets and "text/html" in resp.headers.get("Content-Type", "").lower()
                async for chunk in resp.content.iter_chunked(CHUNK_SIZE_BYTES):
                    bytes_discarded += len(chunk)
                    if bytes_discarded > MAX_RESPONSE_BYTES:
                        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                        return {
                            "ok": False,
                            "status_code": 0,
                            "latency_ms": latency_ms,
                            "ttfb_ms": ttfb_ms,
                            "bytes_discarded": bytes_discarded,
                            "cache_hit": cache_hit,
                            "error_code": "response_too_large",
                            "preview": "",
                            "captured_text": "",
                            "headers": {},
                        }
                    if not identity_encoding:
                        continue
                    if len(captured_buf) < capture_limit:
                        captured_buf.extend(chunk[:capture_limit - len(captured_buf)])
                    if is_html and resp.status < 400 and len(asset_buf) < ASSET_DISCOVERY_MAX_BYTES:
                        asset_buf.extend(chunk[:ASSET_DISCOVERY_MAX_BYTES - len(asset_buf)])
                    if resp.status >= 400 and len(preview_buf) < ERROR_PREVIEW_BYTES:
                        remaining = ERROR_PREVIEW_BYTES - len(preview_buf)
                        preview_buf.extend(chunk[:remaining])

                latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                preview_text = preview_buf.decode("utf-8", errors="ignore")[:ERROR_PREVIEW_BYTES]
                captured_text = captured_buf.decode("utf-8", errors="ignore") if capture else ""
                assets: list[str] = []
                if asset_buf:
                    assets = extract_same_origin_assets(
                        asset_buf.decode("utf-8", errors="ignore"),
                        str(parsed),
                        self._pinned_origin,
                        allow_local=self.is_sandbox,
                    )
                    asset_buf.clear()
                set_cookies = _parse_set_cookie_pairs(resp.headers.getall("Set-Cookie", [])) if capture_cookies else []
                err_code = ""
                if resp.status == 403:
                    waf = any(name in resp.headers for name in _WAF_HEADERS) or is_waf_block_preview(preview_text)
                    err_code = "http_403_waf" if waf else "http_403"
                elif resp.status == 429:
                    err_code = "http_429"
                elif 500 <= resp.status < 600:
                    err_code = "http_5xx"
                elif 400 <= resp.status < 500:
                    err_code = "http_4xx"
                elif capture and not identity_encoding:
                    err_code = "unsupported_content_encoding"

                return {
                    "ok": 200 <= resp.status < 400 and not err_code,
                    "status_code": resp.status,
                    "latency_ms": latency_ms,
                    "ttfb_ms": ttfb_ms,
                    "bytes_discarded": bytes_discarded,
                    "cache_hit": cache_hit,
                    "error_code": err_code,
                    "preview": preview_text,
                    "captured_text": captured_text,
                    "headers": {k.lower(): v for k, v in resp.headers.items()} if capture else {},
                    **({"assets": assets} if extract_assets else {}),
                    **({"set_cookies": set_cookies} if capture_cookies and set_cookies else {}),
                }
        except (asyncio.TimeoutError, TimeoutError, DestinationTimeoutError):
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return {
                "ok": False,
                "status_code": 0,
                "latency_ms": latency_ms,
                "ttfb_ms": ttfb_ms,
                "bytes_discarded": bytes_discarded,
                "cache_hit": False,
                "error_code": "timeout",
                "preview": "",
                "captured_text": "",
                "headers": {},
            }
        except DestinationError as exc:
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return {
                "ok": False,
                "status_code": 0,
                "latency_ms": latency_ms,
                "ttfb_ms": ttfb_ms,
                "bytes_discarded": bytes_discarded,
                "cache_hit": False,
                "error_code": "ssrf_blocked",
                "preview": str(exc)[:ERROR_PREVIEW_BYTES],
                "captured_text": "",
                "headers": {},
            }
        except ValueError:
            return {
                "ok": False, "status_code": 0, "latency_ms": 0.0, "ttfb_ms": 0.0,
                "bytes_discarded": 0, "cache_hit": False, "error_code": "invalid_request",
                "preview": "", "captured_text": "", "headers": {},
            }
        except aiohttp.ClientSSLError as exc:
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return {
                "ok": False,
                "status_code": 0,
                "latency_ms": latency_ms,
                "ttfb_ms": ttfb_ms,
                "bytes_discarded": bytes_discarded,
                "cache_hit": False,
                "error_code": "ssl_error",
                "preview": type(exc).__name__[:ERROR_PREVIEW_BYTES],
                "captured_text": "",
                "headers": {},
            }
        except (aiohttp.ClientConnectorError, ConnectionRefusedError, ConnectionResetError, BrokenPipeError, OSError) as exc:
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            msg = str(exc).lower()
            if isinstance(exc, ConnectionResetError) or "reset" in msg:
                err_code = "conn_reset"
            elif isinstance(exc, ConnectionRefusedError) or "refused" in msg or "cannot connect" in msg:
                err_code = "conn_refused"
            elif "name or service" in msg or "dns" in msg or "getaddrinfo" in msg:
                err_code = "dns_error"
            else:
                err_code = "network_error"
            return {
                "ok": False,
                "status_code": 0,
                "latency_ms": latency_ms,
                "ttfb_ms": ttfb_ms,
                "bytes_discarded": bytes_discarded,
                "cache_hit": False,
                "error_code": err_code,
                "preview": type(exc).__name__[:ERROR_PREVIEW_BYTES],
                "captured_text": "",
                "headers": {},
            }
        except aiohttp.ClientError as exc:
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return {
                "ok": False,
                "status_code": 0,
                "latency_ms": latency_ms,
                "ttfb_ms": ttfb_ms,
                "bytes_discarded": bytes_discarded,
                "cache_hit": False,
                "error_code": "network_error",
                "preview": type(exc).__name__[:ERROR_PREVIEW_BYTES],
                "captured_text": "",
                "headers": {},
            }

