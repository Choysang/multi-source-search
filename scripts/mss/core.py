"""Configuration, bounded HTTP, and the shared result contract."""

from __future__ import annotations

import copy
import ipaddress
import json
import os
import re
import socket
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from mss import profiles

try:
    import tomllib
except ImportError as exc:
    raise SystemExit("Python 3.11 or newer is required for TOML configuration") from exc

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = {
    "regions": ["CN", "Global"],
    "enabled_sources": ["github", "hacker_news", "stack_exchange"],
    "hard_disabled_sources": [],
    "web_provider": "duckduckgo_web",
    "limits": {"max_sources_per_wave": 3, "max_waves": 2, "max_backend_calls": 12,
               "results_per_source": 5, "read_items": 5, "comments_per_item": 20},
    "sources": {},
    "providers": {},
    "network_profile": None,
    "routing_mode": "auto",
    "scenarios": ["general"],
}


class RetrievalError(Exception):
    def __init__(self, status: str, message: str, hint: str | None = None):
        super().__init__(message)
        self.status, self.message, self.hint = status, message, hint


def load_config(path: str | None = None, profile_override: str | None = None) -> tuple[dict, str | None]:
    location = path or os.environ.get("MSS_CONFIG")
    candidate = Path(location).expanduser() if location else Path.home() / ".config" / "multi-source-search" / "config.toml"
    config = copy.deepcopy(DEFAULT_CONFIG)
    config_path = None
    if candidate.exists():
        with candidate.open("rb") as handle:
            user = tomllib.load(handle)
        if not isinstance(user, dict):
            raise RetrievalError("invalid_config", "Configuration root must be a table")
        for key, value in user.items():
            if key in ("limits", "sources", "providers") and isinstance(value, dict):
                config[key].update(value)
            else:
                config[key] = value
        config_path = str(candidate)
    elif location:
        raise RetrievalError("invalid_config", "Requested configuration file does not exist")
    _validate_config(config)
    try:
        profile, selected_path = profiles.load_profile(location, profile_override)
    except (ValueError, json.JSONDecodeError) as exc:
        raise RetrievalError("invalid_config", "Network profile is invalid") from exc
    if profile:
        config["network_profile"] = profile["network"]
        config["routing_mode"] = profile["routing"]
        config["scenarios"] = profile["scenarios"]
        config["source_selection_complete"] = profile["version"] in {2, 3}
        config["enabled_sources"] = [source for source in profile.get("sources", [])
                                     if source not in profiles.WEB_INDEX_SOURCES]
        config["profile_version"] = profile["version"]
    else:
        # Legacy region settings never prove the user has selected a network mode.
        config["network_profile"] = None
        config["source_selection_complete"] = False
        config["enabled_sources"] = []
        config["profile_version"] = None
    config.pop("authorized_sources", None)
    config["auth_policy"] = "anonymous_first"
    config["profile_path"] = str(selected_path)
    _validate_config(config)
    return config, config_path


def _validate_config(config: dict) -> None:
    for name in ("regions", "enabled_sources", "hard_disabled_sources"):
        value = config.get(name)
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise RetrievalError("invalid_config", f"{name} must be a list of strings")
    for name in ("limits", "sources", "providers"):
        if not isinstance(config.get(name), dict):
            raise RetrievalError("invalid_config", f"{name} must be a table")
    for name, value in config["limits"].items():
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise RetrievalError("invalid_config", f"limits.{name} must be a positive integer")
    for name in ("results_per_source", "read_items", "comments_per_item"):
        if config["limits"].get(name, 1) > 100:
            raise RetrievalError("invalid_config", f"limits.{name} must not exceed 100")


def web_provider(config: dict) -> str | None:
    """Resolve the web index separately from the user's saved platform choices."""
    if config.get("network_profile") != "international" or config.get("source_selection_complete") is False:
        return None
    provider = config.get("web_provider")
    if provider not in ("duckduckgo_web", "host_web"):
        return None
    if provider == "duckduckgo_web":
        regions = {region.lower() for region in config.get("regions", ["CN", "Global"])}
        if "global" not in regions or provider in config.get("hard_disabled_sources", []):
            return "host_web"
    return provider


def enabled(config: dict, source: str, once: bool = False) -> bool:
    if source == "duckduckgo_web":
        return once or web_provider(config) == source
    hard_disabled = source in config.get("hard_disabled_sources", [])
    return bool(once or (not hard_disabled and source in config.get("enabled_sources", [])))


def source_config(config: dict, source: str) -> dict:
    value = config.get("sources", {}).get(source, {})
    if not isinstance(value, dict):
        raise RetrievalError("invalid_config", f"sources.{source} must be a table")
    return value


def public_access_config(config: dict, source: str) -> dict:
    """Suppress optional credential references without changing saved settings."""
    if profiles.authorization_allowed(config, source):
        return config
    public = dict(config)
    public["sources"] = dict(config.get("sources", {}))
    settings = dict(source_config(config, source))
    for name in ("token_env", "api_key_env", "client_id_env", "client_secret_env"):
        settings[name] = None
    public["sources"][source] = settings
    return public


def source_routes(config: dict, source: str, action: str, defaults: list[str]) -> list[str]:
    setting = source_config(config, source)
    overrides = setting.get("actions", {})
    if not isinstance(overrides, dict):
        raise RetrievalError("invalid_config", f"sources.{source}.actions must be a table")
    if action in overrides:
        if not isinstance(overrides[action], dict):
            raise RetrievalError("invalid_config", f"Action settings for {source}/{action} must be a table")
        routes = overrides[action].get("routes", [])
    else:
        routes = setting.get("routes", defaults)
    if not isinstance(routes, list) or not all(isinstance(route, str) for route in routes):
        raise RetrievalError("invalid_config", f"Routes for {source}/{action} must be a list")
    return routes


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def result(source: str, route: str | None, action: str, *, items: list | None = None,
           status: str = "ok", scope: str | None = None, relation: str | None = None,
           has_more: bool | None = None, next_cursor: str | None = None,
           error: str | None = None, hint: str | None = None, **extra: object) -> dict:
    return {"source": source, "route": route, "action": action, "relation": relation,
            "status": status, "scope": scope, "items": items or [],
            "retrieved_count": len(items or []), "has_more": has_more,
            "next_cursor": next_cursor, "fetched_at": now(), "error": error,
            "setup_hint": hint, **extra}


def fail(source: str, route: str | None, action: str, exc: RetrievalError, **extra: object) -> dict:
    return result(source, route, action, status=exc.status, error=exc.message, hint=exc.hint, **extra)


class SafeRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urlsplit(req.full_url), urlsplit(newurl)
        sensitive = (any(k.lower() in {"authorization", "x-goog-api-key", "x-api-key", "api-key"} for k in req.headers)
                     or any(k.lower() == "user-agent" and "@" in v for k, v in req.headers.items())
                     or any(k.lower() in {"api_key", "apikey", "access_token", "token"} for k, _ in parse_qsl(old.query)))
        if new.scheme not in {"https", "http"} or (old.scheme == "https" and new.scheme != "https"):
            raise RetrievalError("blocked_redirect", "Unsafe redirect scheme")
        if getattr(req, "_mss_same_origin", False) and (old.hostname, old.port) != (new.hostname, new.port):
            raise RetrievalError("blocked_redirect", "Source-specific cross-origin redirect refused")
        if sensitive and (old.hostname, old.port) != (new.hostname, new.port):
            raise RetrievalError("blocked_redirect", "Credentialed cross-origin redirect refused")
        if old.hostname != new.hostname and _private_host(new.hostname):
            raise RetrievalError("blocked_redirect", "Redirect to a local or private host refused")
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None and getattr(req, "_mss_same_origin", False):
            redirected._mss_same_origin = True
        return redirected


def _private_host(host: str | None) -> bool:
    if not host:
        return True
    if host.lower() == "localhost" or host.lower().endswith(".localhost"):
        return True
    try:
        addresses = {row[4][0] for row in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)}
    except socket.gaierror:
        return True
    for address in addresses:
        try:
            if not ipaddress.ip_address(address.split("%")[0]).is_global:
                return True
        except ValueError:
            return True
    return False


class Client:
    def __init__(self, maximum: int = 12, timeout: int = 18, state_path: str | None = None):
        self.maximum = maximum
        self.calls = 0
        self.bytes = 0
        self.waves = 0
        self.timeout = timeout
        self.state_path = Path(state_path).expanduser() if state_path else None
        self.checks = {}
        if self.state_path and self.state_path.exists():
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
            if state.get("kind") != "multi-source-search-run" or state.get("version") != 1:
                raise RetrievalError("invalid_run_state", "Run-state file is not a multi-source-search state")
            self.calls = int(state.get("calls", 0))
            self.bytes = int(state.get("bytes", 0))
            self.waves = int(state.get("waves", 0))
            self.checks = state.get("checks", {})
        self.opener = build_opener(SafeRedirect())
        self.cache: dict[tuple, tuple[bytes, dict]] = {}

    def _save(self):
        if not self.state_path:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        state = {"kind": "multi-source-search-run", "version": 1, "calls": self.calls,
                 "bytes": self.bytes, "waves": self.waves, "checks": self.checks}
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.state_path.parent, delete=False) as handle:
            json.dump(state, handle, ensure_ascii=False)
            name = handle.name
        os.replace(name, self.state_path)

    def consume(self, count: int = 1):
        if count < 0 or self.calls + count > self.maximum:
            raise RetrievalError("budget_exhausted", "Backend call budget exhausted")
        self.calls += count
        self._save()

    def account(self, received: int):
        self.bytes += received
        self._save()

    def next_wave(self, maximum: int):
        if self.waves >= maximum:
            raise RetrievalError("budget_exhausted", "Search-wave budget exhausted")
        self.waves += 1
        self._save()

    def request(self, url: str, *, params: dict | None = None, headers: dict | None = None,
                data: bytes | None = None, max_bytes: int = 2_000_000, same_origin: bool = False) -> tuple[bytes, dict]:
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
            raise RetrievalError("invalid_target", "Target must be an HTTP(S) URL without embedded credentials")
        if params:
            url += ("&" if parts.query else "?") + urlencode({k: v for k, v in params.items() if v is not None})
        request_headers = {"User-Agent": "multi-source-search/1.0 (read-only)", "Accept": "application/json, text/html;q=0.9, */*;q=0.5"}
        request_headers.update(headers or {})
        sensitive = (any(k.lower() in {"authorization", "x-goog-api-key", "x-api-key", "api-key"} for k in request_headers)
                     or any(k.lower() in {"api_key", "apikey", "access_token", "token"} for k, _ in parse_qsl(urlsplit(url).query)))
        if sensitive and parts.scheme != "https":
            raise RetrievalError("invalid_config", "Credentialed API requests require HTTPS")
        # Cache is request-local and includes the credential-bearing header only in memory.
        cache_key = (url, tuple(sorted(request_headers.items())), data, same_origin, max_bytes)
        if cache_key in self.cache:
            return self.cache[cache_key]
        self.consume()
        req = Request(url, data=data, headers=request_headers)
        if same_origin:
            req._mss_same_origin = True
        try:
            with self.opener.open(req, timeout=self.timeout) as response:
                raw = response.read(max_bytes + 1)
                if len(raw) > max_bytes:
                    raise RetrievalError("response_too_large", "Response exceeded the configured byte limit")
                self.account(len(raw))
                received = (raw, {k.lower(): v for k, v in response.headers.items()})
                self.cache[cache_key] = received
                return received
        except HTTPError as exc:
            status = {401: "authentication_required", 403: "access_denied", 404: "not_found", 429: "rate_limited"}.get(exc.code, "backend_error")
            # Never expose response body or URL: these can contain credentials.
            raise RetrievalError(status, f"HTTP {exc.code} returned by backend") from exc
        except (URLError, TimeoutError, socket.timeout, OSError) as exc:
            raise RetrievalError("network_error", f"Backend connection failed ({type(exc).__name__})") from exc

    def json(self, url: str, **kwargs) -> tuple[object, dict]:
        raw, headers = self.request(url, **kwargs)
        try:
            return json.loads(raw.decode("utf-8")), headers
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RetrievalError("invalid_response", "Backend did not return valid UTF-8 JSON") from exc


def env_value(name: str | None) -> str | None:
    if not name:
        return None
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        raise RetrievalError("invalid_config", "Credential reference must be an environment variable name")
    if name in os.environ:
        return os.environ[name] or None
    return _windows_user_env(name)


def _windows_user_env(name: str) -> str | None:
    """Allow a long-running Windows host to see newly configured user variables."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, kind = winreg.QueryValueEx(key, name)
        if kind in {winreg.REG_SZ, winreg.REG_EXPAND_SZ} and isinstance(value, str):
            return value or None
        return None
    except (ImportError, FileNotFoundError, OSError):
        return None


def page_from_cursor(cursor: str | None) -> int:
    if cursor is None:
        return 1
    if not cursor.isdigit() or not 1 <= int(cursor) <= 1000:
        raise RetrievalError("invalid_cursor", "Expected a numeric page cursor")
    return int(cursor)
