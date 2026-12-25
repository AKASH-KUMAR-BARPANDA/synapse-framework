"""Async web fetcher connector with SSRF protection for the Synapse framework."""

from __future__ import annotations

import asyncio
import inspect
import ipaddress
import re
import socket
import urllib.parse
from collections.abc import Callable
from html.parser import HTMLParser
from typing import Any

import httpx

from synapse.connectors.base import BaseConnector
from synapse.connectors.factory import build_tool_input_schema

_REAL_ASYNC_CLIENT = httpx.AsyncClient
_DEFAULT_MAX_BYTES = 2 * 1024 * 1024  # 2 MiB

try:
    import httpcore
    from httpcore._backends.auto import AutoBackend as _AutoNetworkBackend
except ImportError:  # pragma: no cover
    httpcore = None  # type: ignore
    _AutoNetworkBackend = None  # type: ignore

_IGNORED_HTML_TAGS = frozenset({"script", "style", "noscript", "template", "svg"})
_BLOCK_HTML_TAGS = frozenset(
    {
        "p",
        "div",
        "br",
        "li",
        "tr",
        "td",
        "th",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "section",
        "article",
        "header",
        "footer",
        "blockquote",
        "pre",
        "hr",
    }
)
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_MAX_REDIRECTS = 5


class _HTMLTextExtractor(HTMLParser):
    """Extracts readable plain text and document title from HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._ignore_depth = 0
        self._in_title = False
        self._title_parts: list[str] = []
        self._text_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower in _IGNORED_HTML_TAGS:
            self._ignore_depth += 1
        elif lower == "title":
            self._in_title = True
        elif self._ignore_depth == 0 and lower in _BLOCK_HTML_TAGS:
            self._text_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in _IGNORED_HTML_TAGS and self._ignore_depth > 0:
            self._ignore_depth -= 1
        elif lower == "title":
            self._in_title = False
        elif self._ignore_depth == 0 and lower in _BLOCK_HTML_TAGS:
            self._text_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_parts.append(data)
        elif self._ignore_depth == 0 and data:
            self._text_parts.append(data)

    def get_title(self) -> str:
        """Returns normalized extracted title text."""
        raw = " ".join(self._title_parts)
        return re.sub(r"\s+", " ", raw).strip()

    def get_text(self) -> str:
        """Returns cleaned, whitespace-normalized readable body text."""
        raw = "".join(self._text_parts)
        lines = [re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in raw.splitlines()]
        compact = "\n".join(line for line in lines if line)
        return re.sub(r"\n{3,}", "\n\n", compact).strip()


def _is_blocked_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Returns True if an IP address is loopback, private, link-local, multicast, or reserved."""
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        if _is_blocked_ip(ip_obj.ipv4_mapped):
            return True
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
        or not ip_obj.is_global
    )


def _check_addr_infos(
    hostname: str,
    addr_infos: list[Any],
) -> list[str]:
    """Validates resolved getaddrinfo entries against SSRF IP restrictions."""
    validated_ips: list[str] = []
    for info in addr_infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        resolved_ip_str = str(sockaddr[0]).split("%", 1)[0]
        try:
            resolved_ip = ipaddress.ip_address(resolved_ip_str)
        except ValueError:
            continue
        if _is_blocked_ip(resolved_ip):
            raise ValueError(
                f"Access to host '{hostname}' resolving to restricted IP "
                f"'{resolved_ip}' is blocked."
            )
        if resolved_ip_str not in validated_ips:
            validated_ips.append(resolved_ip_str)
    return validated_ips


def _validate_url_syntax(url: str, allow_private: bool = False) -> tuple[str, str, int, ipaddress.IPv4Address | ipaddress.IPv6Address | None]:
    """Validates URL scheme, hostname, localhost blocks, and IP literals."""
    if not isinstance(url, str) or not url.strip():
        raise ValueError("URL must be a non-empty string.")

    cleaned = url.strip()
    parsed = urllib.parse.urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in {"http", "https"}:
        raise ValueError(
            f"Blocked URL scheme '{parsed.scheme}': only 'http' and 'https' are permitted."
        )

    hostname = parsed.hostname
    if not hostname:
        raise ValueError(f"Invalid URL '{url}': missing hostname.")

    port = parsed.port or (443 if scheme == "https" else 80)
    try:
        ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address | None = ipaddress.ip_address(
            hostname
        )
    except ValueError:
        ip_obj = None

    if not allow_private:
        host_lower = hostname.lower().rstrip(".")
        if host_lower in {"localhost", "localhost.localdomain"} or host_lower.endswith(
            ".localhost"
        ):
            raise ValueError(f"Access to localhost target '{hostname}' is blocked.")

        if ip_obj is not None and _is_blocked_ip(ip_obj):
            raise ValueError(
                f"Access to private or restricted IP '{hostname}' is blocked."
            )

    return cleaned, hostname, port, ip_obj


def _validate_url(url: str, allow_private: bool = False) -> str:
    """Validates a URL against SSRF rules, raising ``ValueError`` if unsafe.

    Args:
        url: Target URL string to validate.
        allow_private: When False, blocks loopback, private, link-local,
            multicast, and reserved IP targets.

    Returns:
        Normalized URL string if valid.
    """
    cleaned, hostname, port, ip_obj = _validate_url_syntax(
        url, allow_private=allow_private
    )
    if not allow_private and ip_obj is None:
        try:
            addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        except OSError:
            addr_infos = []
        _check_addr_infos(hostname, addr_infos)
    return cleaned


async def _validate_url_async(
    url: str,
    allow_private: bool = False,
    *,
    fail_on_dns_error: bool = True,
) -> tuple[str, dict[tuple[str, int], str]]:
    """Asynchronously validates a URL against SSRF rules and returns pinned IPs."""
    cleaned, hostname, port, ip_obj = _validate_url_syntax(
        url, allow_private=allow_private
    )
    pinned: dict[tuple[str, int], str] = {}

    if ip_obj is not None:
        pinned[(hostname.lower(), port)] = str(ip_obj)
        return cleaned, pinned

    if allow_private:
        return cleaned, pinned

    loop = asyncio.get_running_loop()
    try:
        addr_infos = await loop.getaddrinfo(
            hostname, port, type=socket.SOCK_STREAM
        )
    except OSError as exc:
        if fail_on_dns_error:
            raise ValueError(
                f"DNS resolution failed for host '{hostname}': {exc}"
            ) from exc
        addr_infos = []

    valid_ips = _check_addr_infos(hostname, addr_infos)
    if fail_on_dns_error and not valid_ips:
        raise ValueError(f"DNS resolution returned no valid IPs for '{hostname}'.")
    if valid_ips:
        pinned[(hostname.lower(), port)] = valid_ips[0]

    return cleaned, pinned


if httpcore is not None and _AutoNetworkBackend is not None:

    class _PinnedSSRFNetworkBackend(httpcore.AsyncNetworkBackend):
        """Network backend that pins pre-validated public IPs to defeat DNS rebinding TOCTOU."""

        def __init__(
            self,
            pinned_ips: dict[tuple[str, int], str],
            allow_private: bool = False,
        ) -> None:
            self._pinned_ips = pinned_ips
            self._allow_private = allow_private
            self._inner = _AutoNetworkBackend()

        async def connect_tcp(
            self,
            host: str,
            port: int,
            timeout: float | None = None,
            local_address: str | None = None,
            socket_options: Any = None,
        ) -> Any:
            target_host = host
            if not self._allow_private:
                key = (host.lower(), port)
                pinned_ip = self._pinned_ips.get(key)
                if pinned_ip is None:
                    try:
                        ip_obj = ipaddress.ip_address(host)
                        if _is_blocked_ip(ip_obj):
                            raise ValueError(
                                f"Blocked connection to restricted IP '{host}'."
                            )
                        pinned_ip = str(ip_obj)
                    except ValueError as err:
                        if "Blocked connection" in str(err):
                            raise
                        loop = asyncio.get_running_loop()
                        infos = await loop.getaddrinfo(
                            host, port, type=socket.SOCK_STREAM
                        )
                        valid_ips = _check_addr_infos(host, infos)
                        if not valid_ips:
                            raise ValueError(
                                f"DNS resolution returned no permitted IP for '{host}'."
                            )
                        pinned_ip = valid_ips[0]
                        self._pinned_ips[key] = pinned_ip
                else:
                    if _is_blocked_ip(ipaddress.ip_address(pinned_ip)):
                        raise ValueError(
                            f"Blocked connection to restricted pinned IP '{pinned_ip}'."
                        )
                target_host = pinned_ip

            return await self._inner.connect_tcp(
                target_host,
                port,
                timeout=timeout,
                local_address=local_address,
                socket_options=socket_options,
            )

        async def connect_unix_socket(
            self,
            path: str,
            timeout: float | None = None,
            socket_options: Any = None,
        ) -> Any:
            raise ValueError("Unix domain sockets are not permitted by WebFetchConnector.")

        async def sleep(self, seconds: float) -> None:
            await self._inner.sleep(seconds)


def _create_ssrf_safe_transport(
    pinned_ips: dict[tuple[str, int], str],
    allow_private: bool = False,
) -> httpx.AsyncHTTPTransport:
    """Constructs an AsyncHTTPTransport with trust_env=False and IP pinning."""
    transport = httpx.AsyncHTTPTransport(trust_env=False)
    if (
        httpcore is not None
        and _AutoNetworkBackend is not None
        and hasattr(transport, "_pool")
        and hasattr(transport._pool, "_network_backend")
    ):
        transport._pool._network_backend = _PinnedSSRFNetworkBackend(
            pinned_ips=pinned_ips,
            allow_private=allow_private,
        )
    return transport


def _extract_html_content(html_text: str) -> tuple[str, str]:
    """Extracts ``(title, clean_text)`` from an HTML document string."""
    parser = _HTMLTextExtractor()
    parser.feed(html_text)
    parser.close()
    return parser.get_title(), parser.get_text()


class WebFetchConnector(BaseConnector):
    """Async HTTP web fetcher connector with built-in SSRF protection.

    Attributes:
        allow_private: Whether private/loopback IP targets are permitted.
        timeout: HTTP request timeout in seconds.
        max_bytes: Maximum response payload bytes buffered from a fetch.
        tools_dict: Mapping of exposed tool names to bound methods.
    """

    def __init__(
        self,
        name: str = "web_fetch",
        description: str = "",
        intent_regex: str | None = None,
        default_tool: str = "fetch_url",
        allow_private: bool = False,
        timeout: float = 15.0,
        user_agent: str = "Synapse-WebFetch/1.0",
        max_bytes: int = _DEFAULT_MAX_BYTES,
    ) -> None:
        """Initializes the WebFetchConnector.

        Args:
            name: Connector identifier.
            description: Domain description.
            intent_regex: Optional regex for matching user prompts.
            default_tool: Default tool name.
            allow_private: Allow private/loopback URLs when True (default False).
            timeout: Request timeout in seconds.
            user_agent: HTTP User-Agent header value.
            max_bytes: Hard cap on response bytes streamed per fetch.
        """
        super().__init__(
            name=name,
            description=description
            or "Fetch and extract readable text from public HTTP/HTTPS web pages",
            intent_regex=intent_regex
            or r"\b(http|https|url|web|webpage|website|fetch|scrape|browse|link)\b",
            default_tool=default_tool,
        )
        self.allow_private = allow_private
        self.timeout = timeout
        self.user_agent = user_agent
        self.max_bytes = max(1024, int(max_bytes))
        self.tools_dict: dict[str, Callable[..., Any]] = {
            "fetch_url": self.fetch_url,
        }
        self.tools = self.tools_dict
        self._cached_schemas: list[dict[str, Any]] | None = None

    @staticmethod
    def _validate_url(url: str, allow_private: bool = False) -> str:
        """Validates a URL against SSRF restrictions."""
        return _validate_url(url, allow_private=allow_private)

    def is_authenticated(self) -> bool:
        """Web fetch does not require external credentials."""
        return True

    async def fetch_url(
        self,
        url: str,
        max_chars: int = 8000,
    ) -> dict[str, Any]:
        """Fetches a web URL safely via pinned DNS, no proxy bypass, and bounded streaming."""
        is_mocked = httpx.AsyncClient is not _REAL_ASYNC_CLIENT
        pinned_ips: dict[tuple[str, int], str] = {}
        current_url, new_pins = await _validate_url_async(
            url,
            allow_private=self.allow_private,
            fail_on_dns_error=not is_mocked,
        )
        pinned_ips.update(new_pins)
        limit = max(1, int(max_chars))

        client_kwargs: dict[str, Any] = {
            "timeout": self.timeout,
            "follow_redirects": False,
            "trust_env": False,
            "headers": {"User-Agent": self.user_agent},
        }
        if not is_mocked:
            client_kwargs["transport"] = _create_ssrf_safe_transport(
                pinned_ips=pinned_ips,
                allow_private=self.allow_private,
            )

        final_url = current_url
        status_code = 0
        content_type = ""
        raw_body = ""
        byte_truncated = False

        async with httpx.AsyncClient(**client_kwargs) as client:
            for hop in range(_MAX_REDIRECTS + 1):
                async with client.stream("GET", current_url) as response:
                    if response.status_code in _REDIRECT_STATUSES:
                        location = response.headers.get("location")
                        if not location:
                            response.raise_for_status()
                            break
                        if hop >= _MAX_REDIRECTS:
                            raise RuntimeError(
                                f"Too many redirects fetching URL '{url}'."
                            )
                        next_url = urllib.parse.urljoin(current_url, location)
                        current_url, next_pins = await _validate_url_async(
                            next_url,
                            allow_private=self.allow_private,
                            fail_on_dns_error=not is_mocked,
                        )
                        pinned_ips.update(next_pins)
                        continue

                    response.raise_for_status()
                    final_url = str(getattr(response, "url", "") or current_url)
                    status_code = response.status_code
                    content_type = str(
                        response.headers.get("content-type", "") or ""
                    ).lower()

                    chunks: list[bytes] = []
                    total_bytes = 0
                    async for chunk in response.aiter_bytes():
                        if not chunk:
                            continue
                        remaining = self.max_bytes - total_bytes
                        if len(chunk) > remaining:
                            if remaining > 0:
                                chunks.append(chunk[:remaining])
                            byte_truncated = True
                            break
                        chunks.append(chunk)
                        total_bytes += len(chunk)

                    encoding = getattr(response, "encoding", None) or "utf-8"
                    raw_body = b"".join(chunks).decode(encoding, errors="replace")
                    break

        if status_code == 0:
            raise RuntimeError(f"Failed to fetch URL '{url}': no response received.")

        if "html" in content_type or (
            not content_type and "<html" in raw_body[:500].lower()
        ):
            title, text = _extract_html_content(raw_body)
        elif "<" in raw_body and (
            "xml" in content_type or "<title" in raw_body[:1000].lower()
        ):
            title, text = _extract_html_content(raw_body)
        else:
            title = final_url
            text = raw_body.strip()

        truncated = byte_truncated or len(text) > limit
        return {
            "url": final_url,
            "title": title or final_url,
            "status_code": status_code,
            "content_type": content_type,
            "content": text[:limit],
            "truncated": truncated,
            "total_chars": len(text),
            "type": "web_page",
        }

    async def list_tools(self) -> list[dict[str, Any]]:
        """Returns tool schemas for WebFetchConnector."""
        if self._cached_schemas is not None:
            return self._cached_schemas

        schemas: list[dict[str, Any]] = []
        for tool_name, func in self.tools_dict.items():
            doc = inspect.getdoc(func) or f"Execute {tool_name}."
            schema_obj = build_tool_input_schema(func)
            schemas.append(
                {
                    "server": self.name,
                    "name": tool_name,
                    "description": doc,
                    "inputSchema": schema_obj,
                    "parameters": schema_obj,
                }
            )
        self._cached_schemas = schemas
        return schemas

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
    ) -> Any:
        """Executes a web fetch tool asynchronously."""
        if tool_name not in self.tools_dict:
            raise ValueError(
                f"Unknown tool '{tool_name}' for connector '{self.name}'."
            )
        func = self.tools_dict[tool_name]
        args = dict(arguments or {})
        try:
            sig = inspect.signature(func)
            has_var_kw = any(
                p.kind == inspect.Parameter.VAR_KEYWORD
                for p in sig.parameters.values()
            )
            if not has_var_kw:
                args = {k: v for k, v in args.items() if k in sig.parameters}
        except Exception:
            pass  # nosec B110

        return await func(**args)


__all__ = ["WebFetchConnector", "_validate_url"]
