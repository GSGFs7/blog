from django.conf import settings
from django.core.checks import Error, Tags, register

from api.services.oauth_handoff import OAuthHandoff


@register(Tags.security)
def check_oauth_handoff_settings(app_configs, **kwargs):
    errors = []
    raw_auth = getattr(settings, "OAUTH_HANDOFF_AUTH_ORIGIN", "")
    raw_allowed = getattr(settings, "OAUTH_HANDOFF_ALLOWED_ORIGINS", ())
    if not raw_auth and not raw_allowed:
        return errors

    auth_origin = OAuthHandoff.normalize_origin(raw_auth)
    if auth_origin is None:
        errors.append(
            Error(
                "OAUTH_HANDOFF_AUTH_ORIGIN must be a valid HTTP(S) origin "
                "when OAuth handoff is configured.",
                id="api.E001",
            )
        )
        return errors

    auth_host = OAuthHandoff.origin_hostname(auth_origin)
    for item in raw_allowed:
        normalized = OAuthHandoff.normalize_origin(item)
        if normalized is None:
            errors.append(
                Error(
                    f"OAUTH_HANDOFF_ALLOWED_ORIGINS contains invalid origin: {item!r}",
                    id="api.E002",
                )
            )
            continue
        if OAuthHandoff.origin_hostname(normalized) == auth_host:
            errors.append(
                Error(
                    f"OAUTH_HANDOFF_ALLOWED_ORIGINS entry {normalized!r} must not "
                    "share a hostname with OAUTH_HANDOFF_AUTH_ORIGIN.",
                    id="api.E003",
                )
            )
    return errors


@register(Tags.security, deploy=True)
def check_oauth_handoff_deploy_settings(app_configs, **kwargs):
    errors = []
    if settings.DEBUG:
        return errors

    raw_auth = getattr(settings, "OAUTH_HANDOFF_AUTH_ORIGIN", "")
    raw_allowed = getattr(settings, "OAUTH_HANDOFF_ALLOWED_ORIGINS", ())
    if not raw_auth and not raw_allowed:
        return errors

    auth_origin = OAuthHandoff.normalize_origin(raw_auth)
    if auth_origin is not None and not auth_origin.startswith("https://"):
        errors.append(
            Error(
                "OAUTH_HANDOFF_AUTH_ORIGIN must use HTTPS in production.",
                id="api.E004",
            )
        )

    for item in raw_allowed:
        normalized = OAuthHandoff.normalize_origin(item)
        if normalized is not None and not normalized.startswith("https://"):
            errors.append(
                Error(
                    f"OAUTH_HANDOFF_ALLOWED_ORIGINS entry {normalized!r} "
                    "must use HTTPS in production.",
                    id="api.E005",
                )
            )

    if not settings.SESSION_COOKIE_SECURE or not settings.CSRF_COOKIE_SECURE:
        errors.append(
            Error(
                "SESSION_COOKIE_SECURE and CSRF_COOKIE_SECURE must be enabled "
                "when OAuth handoff is configured in production.",
                id="api.E006",
            )
        )
    return errors
