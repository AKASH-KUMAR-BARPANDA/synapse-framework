"""Reusable Google OAuth 2.0 lifecycle and API service manager."""

from __future__ import annotations

import base64
import inspect
import json
import os
import re
import secrets
import threading
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

_GOOGLE_INSTALL_HINT = (
    "Google OAuth and API features require optional dependencies. "
    "Install them with: pip install 'synapse-framework[google]'"
)


def _import_google_credentials() -> Any:
    try:
        from google.oauth2.credentials import Credentials

        return Credentials
    except ImportError as exc:
        raise ImportError(_GOOGLE_INSTALL_HINT) from exc


def _import_google_request() -> Any:
    try:
        from google.auth.transport.requests import Request

        return Request
    except ImportError as exc:
        raise ImportError(_GOOGLE_INSTALL_HINT) from exc


def _import_installed_app_flow() -> Any:
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow

        return InstalledAppFlow
    except ImportError as exc:
        raise ImportError(_GOOGLE_INSTALL_HINT) from exc


def _import_google_build() -> Any:
    try:
        from googleapiclient.discovery import build

        return build
    except ImportError as exc:
        raise ImportError(_GOOGLE_INSTALL_HINT) from exc


def _write_secret_file(path: Path, text: str) -> None:
    """Atomically writes sensitive credential/token content with 0o600 permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.{secrets.token_hex(8)}.tmp"
    fd = os.open(
        tmp_path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
        os.chmod(path, 0o600)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _decode_base64url(raw_data: str) -> str:
    padded = raw_data + "=" * (-len(raw_data) % 4)
    return base64.urlsafe_b64decode(padded).decode("utf-8", errors="ignore")


class _SimpleHTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._ignore_depth = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"script", "style", "noscript"}:
            self._ignore_depth += 1
        elif self._ignore_depth == 0 and tag.lower() in {"p", "div", "br", "li", "tr"}:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style", "noscript"} and self._ignore_depth > 0:
            self._ignore_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._ignore_depth == 0 and data:
            self._parts.append(data)

    def get_text(self) -> str:
        raw = "".join(self._parts)
        return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t\r\f\v]+", " ", raw)).strip()


class GoogleOAuthService:
    """Manages Google OAuth 2.0 credentials, token refresh, and client discovery.

    Reusable across all Google-backed connectors (Gmail, Google Photos,
    Google Calendar, Google Drive).

    Attributes:
        credentials_path: Path to the Google Cloud OAuth 2.0 Client Secrets JSON.
        token_path: Path where authorized user tokens are stored.
        scopes: List of OAuth scope URIs required by the consumer connector(s).
    """

    def __init__(
        self,
        credentials_path: str | Path = "credentials.json",
        token_path: str | Path = "token.json",  # nosec B107
        scopes: list[str] | None = None,
        oauth_timeout: float = 120.0,
    ) -> None:
        """Initializes the GoogleOAuthService.

        Args:
            credentials_path: Path to credentials.json. Defaults to 'credentials.json'.
            token_path: Path to token.json. Defaults to 'token.json'.
            scopes: Optional initial list of OAuth scope URIs.
            oauth_timeout: Maximum seconds to wait for local browser OAuth flow.
        """
        self.credentials_path = Path(credentials_path).resolve()
        self.token_path = Path(token_path).resolve()
        self.scopes: list[str] = list(scopes or [])
        self.oauth_timeout = float(oauth_timeout)
        self._credentials: Any = None
        self._lock = threading.RLock()
        self._services: dict[tuple[str, str, tuple[str, ...]], Any] = {}

    def add_scopes(self, scopes: list[str]) -> None:
        """Adds additional OAuth scopes to this service."""
        for s in scopes:
            if s not in self.scopes:
                self.scopes.append(s)

    def has_credentials(self) -> bool:
        """Checks if the client secrets credentials.json exists on disk."""
        return self.credentials_path.exists()

    def is_authenticated(self) -> bool:
        """Checks if a valid, non-expired token exists on disk or in memory."""
        if not self.token_path.exists():
            return False
        try:
            credentials_cls = _import_google_credentials()
            creds = credentials_cls.from_authorized_user_file(
                str(self.token_path), self.scopes or None
            )
            return bool(creds and (creds.valid or creds.refresh_token))
        except Exception:
            return False

    def authenticate(
        self, scopes: list[str] | None = None
    ) -> Any:
        """Loads, refreshes, or initiates a browser flow to acquire valid Credentials.

        Args:
            scopes: Optional override or extension of required OAuth scopes.

        Returns:
            A valid, active `google.oauth2.credentials.Credentials` instance.

        Raises:
            FileNotFoundError: If credentials_path is missing when authorization is needed.
            ImportError: If optional Google OAuth packages are not installed.
        """
        credentials_cls = _import_google_credentials()
        request_cls = _import_google_request()
        active_scopes = list(scopes or self.scopes)

        with self._lock:
            if self.token_path.exists():
                try:
                    self._credentials = credentials_cls.from_authorized_user_file(
                        str(self.token_path), active_scopes
                    )
                except Exception:
                    self._credentials = None

            if not self._credentials or not self._credentials.valid:
                if (
                    self._credentials
                    and self._credentials.expired
                    and self._credentials.refresh_token
                ):
                    self._credentials.refresh(request_cls())
                else:
                    if not self.credentials_path.exists():
                        raise FileNotFoundError(
                            f"Missing OAuth Client Secrets file at: '{self.credentials_path}'. "
                            "Please provide a valid credentials.json from Google Cloud Console."
                        )
                    if os.getenv("SYNAPSE_HEADLESS", "").strip().lower() in {"1", "true", "yes"}:
                        raise RuntimeError(
                            "Interactive Google OAuth flow is disabled in headless mode "
                            "(SYNAPSE_HEADLESS=1). Provide a pre-authorized token.json."
                        )
                    flow_cls = _import_installed_app_flow()
                    flow = flow_cls.from_client_secrets_file(
                        str(self.credentials_path), active_scopes
                    )
                    run_kwargs: dict[str, Any] = {"port": 0}
                    try:
                        sig = inspect.signature(flow.run_local_server)
                        if "timeout_seconds" in sig.parameters and self.oauth_timeout > 0:
                            run_kwargs["timeout_seconds"] = self.oauth_timeout
                    except (TypeError, ValueError):
                        pass
                    creds = flow.run_local_server(**run_kwargs)
                    if creds is None:
                        raise TimeoutError(
                            f"Google OAuth authorization timed out after {self.oauth_timeout}s."
                        )
                    self._credentials = creds

                _write_secret_file(self.token_path, self._credentials.to_json())
                self._services.clear()

            return self._credentials

    def get_service(
        self,
        api_name: str,
        version: str,
        scopes: list[str] | None = None,
    ) -> Any:
        """Builds or returns a cached authenticated Google API Discovery Resource.

        Args:
            api_name: Google API name (e.g. 'gmail', 'photoslibrary').
            version: API version (e.g. 'v1').
            scopes: Required OAuth scopes.

        Returns:
            An authenticated Discovery Resource instance.
        """
        active_scopes = tuple(sorted(scopes or self.scopes))
        cache_key = (api_name, version, active_scopes)
        with self._lock:
            creds = self.authenticate(scopes)
            cached = self._services.get(cache_key)
            if cached is not None:
                return cached
            build_fn = _import_google_build()
            service = build_fn(api_name, version, credentials=creds)
            self._services[cache_key] = service
            return service

    def save_credentials(self, content: str | bytes | dict[str, Any]) -> Path:
        """Validates and persists uploaded OAuth Client Secrets content to disk with 0600 perms.

        Args:
            content: Raw JSON bytes, string, or parsed dictionary.

        Returns:
            Resolved Path where credentials were saved.
        """
        if isinstance(content, bytes):
            parsed = json.loads(content.decode("utf-8"))
        elif isinstance(content, str):
            parsed = json.loads(content)
        else:
            parsed = content

        if not isinstance(parsed, dict) or ("installed" not in parsed and "web" not in parsed):
            raise ValueError(
                "Invalid Google OAuth Client Secrets JSON. Expected 'installed' or 'web' root key."
            )

        _write_secret_file(self.credentials_path, json.dumps(parsed, indent=2))
        return self.credentials_path

    def disconnect(self) -> bool:
        """Deletes the stored token.json from disk and clears cached clients.

        Returns:
            True if the token was removed, False if it did not exist.
        """
        with self._lock:
            self._credentials = None
            self._services.clear()
            if self.token_path.exists():
                self.token_path.unlink()
                return True
            return False

    @staticmethod
    def decode_mime_body(payload: dict[str, Any]) -> str:
        """Decodes plain-text body from a Gmail MIME payload dictionary, supporting nested multiparts."""

        def _extract_by_mime(parts: list[dict[str, Any]], mime_type: str) -> str:
            for part in parts:
                if (
                    part.get("mimeType") == mime_type
                    and "data" in part.get("body", {})
                ):
                    try:
                        return _decode_base64url(part["body"]["data"])
                    except Exception:
                        pass  # nosec B110
                if "parts" in part and isinstance(part["parts"], list):
                    nested = _extract_by_mime(part["parts"], mime_type)
                    if nested:
                        return nested
            return ""

        if "parts" in payload and isinstance(payload["parts"], list):
            extracted = _extract_by_mime(payload["parts"], "text/plain")
            if extracted:
                return extracted
            html_body = _extract_by_mime(payload["parts"], "text/html")
            if html_body:
                parser = _SimpleHTMLTextExtractor()
                parser.feed(html_body)
                parser.close()
                return parser.get_text()

        if "body" in payload and "data" in payload.get("body", {}):
            try:
                decoded = _decode_base64url(payload["body"]["data"])
                if payload.get("mimeType") == "text/html":
                    parser = _SimpleHTMLTextExtractor()
                    parser.feed(decoded)
                    parser.close()
                    return parser.get_text()
                return decoded
            except Exception:
                pass  # nosec B110

        return ""
