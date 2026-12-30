import hashlib
import hmac
import posixpath
import re
import secrets
import time
from dataclasses import dataclass
from typing import Any, TypedDict
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

from django.conf import settings
from django.core.cache import cache
from django.http import HttpRequest, HttpResponseRedirect
from django.urls import reverse
from ninja.errors import HttpError

from api.models import OAuthIdentity
from api.services.oauth import (
    OAuthProviderResponseError,
    OAuthProviderUnavailable,
    OAuthService,
)
from api.services.oauth_flow import (
    OAUTH_BLOCKED_RETURN_PATHS,
    OAuthError,
    pkce_pair,
    safe_oauth_return_url,
)
from api.services.oauth_session import aestablish_oauth_session

__all__ = ("OAuthHandoff",)


class HandoffInit(TypedDict):
    provider_key: str
    target_origin: str
    return_path: str
    binding_id: str
    bind_hash: str
    created_at: int


class HandoffState(TypedDict):
    provider_key: str
    code_verifier: str
    redirect_uri: str
    target_origin: str
    return_path: str
    binding_id: str
    bind_hash: str
    created_at: int


class HandoffTicket(TypedDict):
    identity_id: int
    target_origin: str
    return_path: str
    binding_id: str
    bind_hash: str
    created_at: int


@dataclass(frozen=True, slots=True)
class _HandoffContext:
    target_origin: str
    return_path: str
    binding_id: str
    bind_hash: str


class OAuthHandoff:
    STATE_PREFIX = "hf."
    COOKIE_PATH = "/api/auth/oauth/handoff/"
    BLOCKED_RETURN_PATHS = (
        *OAUTH_BLOCKED_RETURN_PATHS,
        "/api/auth/oauth/",
    )
    MAX_CLOCK_SKEW_SECONDS = 5
    _TOKEN_PATTERN = re.compile(r"[A-Za-z0-9._-]{16,128}")
    _BINDING_ID_PATTERN = re.compile(r"[0-9a-f]{16}")
    _ENCODED_SEPARATOR_PATTERN = re.compile(r"%(?:2f|5c)", re.IGNORECASE)

    @staticmethod
    def normalize_origin(value: Any) -> str | None:
        if not isinstance(value, str):
            return None
        raw = value.strip()
        if not raw:
            return None
        try:
            parts = urlsplit(raw)
            port = parts.port
            hostname = parts.hostname
        except ValueError:
            return None
        scheme = parts.scheme.lower()
        if (
            scheme not in {"http", "https"}
            or hostname is None
            or not hostname
            or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in hostname)
            or port == 0
            or parts.username is not None
            or parts.password is not None
            or parts.path not in {"", "/"}
            or parts.query
            or parts.fragment
        ):
            return None

        host = hostname.lower()
        if ":" in host:
            host = f"[{host}]"
        default_port = 80 if scheme == "http" else 443
        netloc = host if port is None or port == default_port else f"{host}:{port}"
        return f"{scheme}://{netloc}"

    @classmethod
    def origin_hostname(cls, origin: str | None) -> str | None:
        normalized = cls.normalize_origin(origin)
        if normalized is None:
            return None
        return urlsplit(normalized).hostname

    @classmethod
    def request_origin(cls, request: HttpRequest) -> str | None:
        return cls.normalize_origin(f"{request.scheme}://{request.get_host()}")

    @classmethod
    def auth_origin(cls) -> str | None:
        return cls.normalize_origin(getattr(settings, "OAUTH_HANDOFF_AUTH_ORIGIN", ""))

    @classmethod
    def allowed_origins(cls) -> frozenset[str]:
        auth_host = cls.origin_hostname(cls.auth_origin())
        raw_origins = getattr(settings, "OAUTH_HANDOFF_ALLOWED_ORIGINS", ())
        origins = set()
        for item in raw_origins:
            normalized = cls.normalize_origin(item)
            if normalized is None:
                continue
            if auth_host is not None and cls.origin_hostname(normalized) == auth_host:
                continue
            origins.add(normalized)
        return frozenset(origins)

    @classmethod
    def is_allowed_origin(cls, origin: str | None) -> bool:
        return origin is not None and origin in cls.allowed_origins()

    @classmethod
    def cookie_name(cls, binding_id: str) -> str:
        return f"{settings.OAUTH_HANDOFF_COOKIE_NAME}_{binding_id}"

    @classmethod
    def is_valid_binding_id(cls, value: Any) -> bool:
        return isinstance(value, str) and bool(cls._BINDING_ID_PATTERN.fullmatch(value))

    @classmethod
    def _is_blocked_path(cls, raw_path: str) -> bool:
        # Reject ambiguous/encoded path forms before normalization so a blocked
        # prefix or traversal cannot reappear after unquote/normpath.
        if (
            not raw_path.startswith("/")
            or raw_path.startswith("//")
            or "\\" in raw_path
            or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_path)
            or cls._ENCODED_SEPARATOR_PATTERN.search(raw_path)
        ):
            return True

        decoded = unquote(raw_path)
        if "\\" in decoded or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in decoded):
            return True

        raw_segments = raw_path.split("/")
        decoded_segments = decoded.split("/")
        if ".." in raw_segments or ".." in decoded_segments:
            return True

        normalized = posixpath.normpath(decoded)
        if not normalized.startswith("/"):
            return True

        candidates = (raw_path, decoded, normalized)
        for candidate in candidates:
            lowered = candidate.lower()
            if any(
                lowered == prefix.rstrip("/") or lowered.startswith(prefix)
                for prefix in cls.BLOCKED_RETURN_PATHS
            ):
                return True
        return False

    @classmethod
    def safe_return_path(cls, request: HttpRequest, value: str | None) -> str:
        safe_url = safe_oauth_return_url(request, value, fallback="/")
        parts = urlsplit(safe_url)
        path = parts.path or "/"
        if cls._is_blocked_path(path):
            return "/"
        return urlunsplit(("", "", path, parts.query, ""))

    @classmethod
    def safe_stored_return_path(cls, value: Any) -> str:
        if not isinstance(value, str) or not value:
            return "/"
        parts = urlsplit(value)
        path = parts.path or "/"
        if parts.scheme or parts.netloc or cls._is_blocked_path(path):
            return "/"
        return urlunsplit(("", "", path, parts.query, ""))

    @staticmethod
    def append_oauth_error(url: str, error: OAuthError) -> str:
        parts = urlsplit(url)
        params = [
            (key, value)
            for key, value in parse_qsl(parts.query, keep_blank_values=True)
            if key != "oauth_error"
        ]
        params.append(("oauth_error", error.value))
        return urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(params), parts.fragment)
        )

    @classmethod
    def error_url(
        cls,
        target_origin: str,
        return_path: str,
        error: OAuthError,
    ) -> str:
        path = cls.safe_stored_return_path(return_path)
        base = f"{target_origin}{path}" if target_origin else path
        return cls.append_oauth_error(base, error)

    @staticmethod
    def hash_binding(secret: str) -> str:
        return hashlib.sha256(secret.encode()).hexdigest()

    @classmethod
    def verify_binding(cls, secret: str, expected_hash: str) -> bool:
        if not secret or not expected_hash:
            return False
        return hmac.compare_digest(cls.hash_binding(secret), expected_hash)

    @classmethod
    def is_handoff_state(cls, state: str) -> bool:
        return state.startswith(cls.STATE_PREFIX)

    @staticmethod
    def _cache_keys(namespace: str, token: str) -> tuple[str, str]:
        return (
            f"oauth_handoff:{namespace}:{token}",
            f"oauth_handoff:{namespace}:used:{token}",
        )

    @classmethod
    async def _store_one_time(
        cls,
        namespace: str,
        token: str,
        payload: dict[str, Any],
        ttl: int,
    ) -> None:
        payload_key, _ = cls._cache_keys(namespace, token)
        await cache.aset(payload_key, payload, timeout=ttl)

    @classmethod
    async def _take_one_time(
        cls,
        namespace: str,
        token: str,
        ttl: int,
    ) -> dict[str, Any] | None:
        if not isinstance(token, str) or not cls._TOKEN_PATTERN.fullmatch(token):
            return None
        payload_key, used_key = cls._cache_keys(namespace, token)
        data = await cache.aget(payload_key)
        if not isinstance(data, dict):
            return None
        # `aadd` is the atomic consume point: only one caller can mark the token
        # used, so concurrent replays cannot both read the payload.
        if not await cache.aadd(used_key, 1, timeout=ttl):
            return None
        await cache.adelete(payload_key)
        try:
            created_at = int(data["created_at"])
        except KeyError, TypeError, ValueError:
            return None
        now = int(time.time())
        if created_at > now + cls.MAX_CLOCK_SKEW_SECONDS or now - created_at >= ttl:
            return None
        return data

    @classmethod
    async def store_init(cls, handoff_id: str, payload: HandoffInit) -> None:
        await cls._store_one_time(
            "init", handoff_id, dict(payload), settings.OAUTH_HANDOFF_TTL
        )

    @classmethod
    async def take_init(cls, handoff_id: str) -> dict[str, Any] | None:
        return await cls._take_one_time("init", handoff_id, settings.OAUTH_HANDOFF_TTL)

    @classmethod
    async def store_state(cls, state: str, payload: HandoffState) -> None:
        await cls._store_one_time(
            "state", state, dict(payload), settings.OAUTH_HANDOFF_TTL
        )

    @classmethod
    async def take_state(cls, state: str) -> dict[str, Any] | None:
        return await cls._take_one_time("state", state, settings.OAUTH_HANDOFF_TTL)

    @classmethod
    async def store_ticket(cls, ticket: str, payload: HandoffTicket) -> None:
        await cls._store_one_time(
            "ticket", ticket, dict(payload), settings.OAUTH_HANDOFF_TICKET_TTL
        )

    @classmethod
    async def take_ticket(cls, ticket: str) -> dict[str, Any] | None:
        return await cls._take_one_time(
            "ticket", ticket, settings.OAUTH_HANDOFF_TICKET_TTL
        )

    @staticmethod
    def _redirect(url: str) -> HttpResponseRedirect:
        response = HttpResponseRedirect(url)
        # Redirects carry one-time tokens; keep them out of caches and Referer.
        response["Cache-Control"] = "no-store"
        response["Referrer-Policy"] = "no-referrer"
        return response

    @classmethod
    def _fallback_error(cls, error: OAuthError) -> HttpResponseRedirect:
        params = {"oauth_error": error.value}
        auth_origin = cls.auth_origin() or ""
        return cls._redirect(f"{auth_origin}{reverse('login')}?{urlencode(params)}")

    @classmethod
    def _clear_cookie(
        cls,
        response: HttpResponseRedirect,
        cookie_name: str,
    ) -> HttpResponseRedirect:
        response.delete_cookie(
            cookie_name,
            path=cls.COOKIE_PATH,
            samesite="Lax",
        )
        return response

    @classmethod
    def _extract_context(
        cls,
        payload: dict[str, Any] | None,
        provider_key: str,
    ) -> tuple[_HandoffContext | None, HttpResponseRedirect | None]:
        if payload is None:
            return None, cls._fallback_error(OAuthError.SESSION_EXPIRED)

        target_origin = cls.normalize_origin(payload.get("target_origin"))
        binding_id = payload.get("binding_id")
        bind_hash = payload.get("bind_hash")
        if (
            target_origin is None
            or not cls.is_allowed_origin(target_origin)
            or not cls.is_valid_binding_id(binding_id)
            or not isinstance(bind_hash, str)
            or not bind_hash
        ):
            return None, cls._fallback_error(OAuthError.SESSION_EXPIRED)

        return_path = cls.safe_stored_return_path(payload.get("return_path"))
        if payload.get("provider_key") != provider_key:
            return None, cls._redirect(
                cls.error_url(target_origin, return_path, OAuthError.SESSION_EXPIRED)
            )

        return (
            _HandoffContext(
                target_origin=target_origin,
                return_path=return_path,
                binding_id=binding_id,
                bind_hash=bind_hash,
            ),
            None,
        )

    @classmethod
    async def start(
        cls,
        request: HttpRequest,
        provider_key: str,
        return_to: str = "/",
    ) -> HttpResponseRedirect:
        target_origin = cls.request_origin(request)
        auth_origin = cls.auth_origin()
        if not cls.is_allowed_origin(target_origin) or auth_origin is None:
            raise HttpError(403, "OAuth handoff is not allowed for this origin")

        return_path = cls.safe_return_path(request, return_to)
        try:
            await OAuthService.for_provider(provider_key)
        except OAuthProviderUnavailable:
            return cls._redirect(
                cls.error_url("", return_path, OAuthError.PROVIDER_UNAVAILABLE)
            )

        bind_secret = secrets.token_urlsafe(32)
        binding_id = secrets.token_hex(8)
        handoff_id = secrets.token_urlsafe(32)
        await cls.store_init(
            handoff_id,
            {
                "provider_key": provider_key,
                "target_origin": target_origin,
                "return_path": return_path,
                "binding_id": binding_id,
                "bind_hash": cls.hash_binding(bind_secret),
                "created_at": int(time.time()),
            },
        )

        login_url = (
            f"{auth_origin}/api/auth/oauth/{quote(provider_key, safe='')}/login"
            f"?{urlencode({'handoff_id': handoff_id})}"
        )
        response = cls._redirect(login_url)
        # The binding secret never leaves the initiating browser; only its hash
        # is stored in cached handoff state and checked again at complete.
        response.set_cookie(
            cls.cookie_name(binding_id),
            bind_secret,
            max_age=settings.OAUTH_HANDOFF_TTL,
            path=cls.COOKIE_PATH,
            secure=settings.SESSION_COOKIE_SECURE,
            httponly=True,
            samesite="Lax",
        )
        return response

    @classmethod
    async def login(
        cls,
        request: HttpRequest,
        provider_key: str,
        handoff_id: str,
    ) -> HttpResponseRedirect:
        if not handoff_id:
            return cls._fallback_error(OAuthError.INVALID_REQUEST)

        auth_origin = cls.auth_origin()
        if auth_origin is None or cls.request_origin(request) != auth_origin:
            return cls._fallback_error(OAuthError.INVALID_REQUEST)

        handoff = await cls.take_init(handoff_id)
        ctx, error_response = cls._extract_context(handoff, provider_key)
        if error_response is not None or ctx is None:
            return error_response or cls._fallback_error(OAuthError.SESSION_EXPIRED)

        try:
            service = await OAuthService.for_provider(provider_key)
        except OAuthProviderUnavailable:
            return cls._redirect(
                cls.error_url(
                    ctx.target_origin, ctx.return_path, OAuthError.PROVIDER_UNAVAILABLE
                )
            )

        state = f"{cls.STATE_PREFIX}{secrets.token_urlsafe(32)}"
        verifier, challenge = pkce_pair()
        callback_path = request.path.removesuffix("/login") + "/callback"
        redirect_uri = request.build_absolute_uri(callback_path)
        await cls.store_state(
            state,
            {
                "provider_key": provider_key,
                "code_verifier": verifier,
                "redirect_uri": redirect_uri,
                "target_origin": ctx.target_origin,
                "return_path": ctx.return_path,
                "binding_id": ctx.binding_id,
                "bind_hash": ctx.bind_hash,
                "created_at": int(time.time()),
            },
        )

        redirect = service.authorization_url(
            redirect_uri=redirect_uri,
            state=state,
            code_challenge=challenge,
        )
        return cls._redirect(redirect)

    @classmethod
    async def callback(
        cls,
        request: HttpRequest,
        provider_key: str,
        state: str,
        code: str,
        error: str,
    ) -> HttpResponseRedirect:
        auth_origin = cls.auth_origin()
        if auth_origin is None or cls.request_origin(request) != auth_origin:
            return cls._fallback_error(OAuthError.INVALID_REQUEST)

        flow = await cls.take_state(state)
        ctx, error_response = cls._extract_context(flow, provider_key)
        if error_response is not None or ctx is None or flow is None:
            return error_response or cls._fallback_error(OAuthError.SESSION_EXPIRED)

        if error:
            return cls._redirect(
                cls.error_url(
                    ctx.target_origin,
                    ctx.return_path,
                    OAuthError.AUTHORIZATION_REJECTED,
                )
            )

        if not code:
            return cls._redirect(
                cls.error_url(
                    ctx.target_origin, ctx.return_path, OAuthError.INVALID_REQUEST
                )
            )

        redirect_uri = flow.get("redirect_uri", "")
        code_verifier = flow.get("code_verifier", "")
        if not redirect_uri or not code_verifier:
            return cls._redirect(
                cls.error_url(
                    ctx.target_origin, ctx.return_path, OAuthError.SESSION_EXPIRED
                )
            )

        try:
            service = await OAuthService.for_provider(provider_key)
            identity = await service.login(
                code=code,
                redirect_uri=redirect_uri,
                code_verifier=code_verifier,
            )
        except OAuthProviderUnavailable:
            return cls._redirect(
                cls.error_url(
                    ctx.target_origin, ctx.return_path, OAuthError.PROVIDER_UNAVAILABLE
                )
            )
        except OAuthProviderResponseError:
            return cls._redirect(
                cls.error_url(
                    ctx.target_origin, ctx.return_path, OAuthError.PROVIDER_ERROR
                )
            )

        ticket = secrets.token_urlsafe(32)
        await cls.store_ticket(
            ticket,
            {
                "identity_id": identity.pk,
                "target_origin": ctx.target_origin,
                "return_path": ctx.return_path,
                "binding_id": ctx.binding_id,
                "bind_hash": ctx.bind_hash,
                "created_at": int(time.time()),
            },
        )
        complete_url = (
            f"{ctx.target_origin}/api/auth/oauth/handoff/complete"
            f"?{urlencode({'ticket': ticket})}"
        )
        return cls._redirect(complete_url)

    @classmethod
    async def complete(
        cls,
        request: HttpRequest,
        ticket: str = "",
    ) -> HttpResponseRedirect:
        target_origin = cls.request_origin(request)
        if not cls.is_allowed_origin(target_origin):
            raise HttpError(403, "OAuth handoff is not allowed for this origin")

        if not ticket:
            return cls._redirect(cls.error_url("", "/", OAuthError.INVALID_REQUEST))

        ticket_data = await cls.take_ticket(ticket)
        if (
            ticket_data is None
            or cls.normalize_origin(ticket_data.get("target_origin")) != target_origin
        ):
            return cls._redirect(cls.error_url("", "/", OAuthError.SESSION_EXPIRED))

        return_path = cls.safe_stored_return_path(ticket_data.get("return_path"))
        binding_id = ticket_data.get("binding_id")
        if not cls.is_valid_binding_id(binding_id):
            return cls._redirect(
                cls.error_url("", return_path, OAuthError.SESSION_EXPIRED)
            )

        cookie_name = cls.cookie_name(binding_id)
        bind_secret = request.COOKIES.get(cookie_name, "")
        bind_hash = ticket_data.get("bind_hash")
        if not isinstance(bind_hash, str) or not cls.verify_binding(
            bind_secret, bind_hash
        ):
            return cls._clear_cookie(
                cls._redirect(
                    cls.error_url("", return_path, OAuthError.INVALID_REQUEST)
                ),
                cookie_name,
            )

        identity_id = ticket_data.get("identity_id")
        if (
            isinstance(identity_id, bool)
            or not isinstance(identity_id, int)
            or not await OAuthIdentity.objects.filter(
                pk=identity_id,
                provider__is_active=True,
            ).aexists()
        ):
            return cls._clear_cookie(
                cls._redirect(
                    cls.error_url("", return_path, OAuthError.SESSION_EXPIRED)
                ),
                cookie_name,
            )

        await aestablish_oauth_session(request, identity_id)
        return cls._clear_cookie(cls._redirect(return_path), cookie_name)
