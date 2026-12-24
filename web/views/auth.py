"""
"/login" is unified login page.

guest(OAuth) & staff(passwd) identity can't hold together.
it's intentional, not a bug.

DO NOT login guest as a User. keep it as a AnonymousUser.
get guest from "request.guest". (privide by OAuthGuestMiddleware middleware)
"""

import json

from django.conf import settings
from django.contrib.auth import logout as django_logout
from django.contrib.auth.base_user import AbstractBaseUser
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import (
    require_GET,
    require_POST,
)

from accounts.forms import AdminLoginForm
from accounts.services.login_flow import (
    VERIFY_NEXT_SESSION_KEY,
    begin_preauth,
    clear_auth_flow,
    finish_login,
)
from accounts.services.login_throttle import (
    LoginThrottle,
    is_passkey_options_rate_limited,
)
from accounts.services.otp import (
    has_authenticator,
    is_otp_verified,
)
from accounts.services.passkey import PasskeyService, passkeys_enabled, require_passkeys
from accounts.services.redirects import safe_next_url
from accounts.services.webauthn import WebAuthnError
from api.models import OAuthProvider
from api.services import OAuthError, safe_oauth_return_url
from api.services.oauth_session import clear_oauth_session, session_identity
from web.cache import private_page_response

OAUTH_ERROR_MESSAGES: dict[OAuthError, str] = {
    OAuthError.AUTHORIZATION_REJECTED: "OAuth authorization was canceled.",
    OAuthError.INVALID_REQUEST: "Invalid OAuth login request. Please try again.",
    OAuthError.PROVIDER_UNAVAILABLE: (
        "This OAuth login method is temporarily unavailable."
    ),
    OAuthError.PROVIDER_ERROR: (
        "The OAuth service could not complete the login. Please try again later."
    ),
    OAuthError.SESSION_EXPIRED: "The OAuth login session expired. Please try again.",
}


@never_cache
@require_POST
def logout(request: HttpRequest) -> HttpResponse:
    django_logout(request)
    return private_page_response(redirect("index"))


@never_cache
@require_GET
def login(request: HttpRequest) -> HttpResponse:
    if response := _redirect_authenticated_admin(request):
        return response

    return _render_login_page(request, AdminLoginForm(request))


# asynchronization will produce multiple thread switches.
# keep it sync is enough.
@never_cache
@require_POST
def admin_login(request: HttpRequest) -> HttpResponse:
    if response := _redirect_authenticated_admin(request):
        return response

    username = request.POST.get("username", "")
    throttle = LoginThrottle(request, username=username)
    throttle_locked = throttle.is_locked()
    form = AdminLoginForm(
        request,
        data=request.POST,
        throttle_locked=throttle_locked,
    )
    if form.is_valid():
        throttle.reset()
        return _begin_admin_login(request, form.get_user())
    if not throttle_locked:
        throttle.record_failure()

    # render admin login error
    return _render_login_page(request, form)


@never_cache
@require_POST
def admin_passkey_options(request: HttpRequest) -> HttpResponse:
    require_passkeys()
    requested_next = None
    if request.body:
        try:
            body = json.loads(request.body.decode("utf-8"))
        except UnicodeDecodeError, json.JSONDecodeError:
            body = None
        if isinstance(body, dict) and isinstance(body.get("admin_next"), str):
            requested_next = body["admin_next"]

    admin_next = (
        safe_next_url(request, requested_next)
        if requested_next
        else _admin_next_url(request)
    )

    if request.user.is_authenticated and request.user.is_staff:
        clear_oauth_session(request.session)
        if is_otp_verified(request.user):
            return private_page_response(JsonResponse({"redirect_url": admin_next}))

    if LoginThrottle(request).is_locked() or is_passkey_options_rate_limited(request):
        return private_page_response(
            JsonResponse(
                {"error": "Too many login attempts. Please try again later."},
                status=429,
            )
        )

    options = PasskeyService(request).begin_authentication(admin_next)
    return private_page_response(JsonResponse({"options": options}))


@never_cache
@require_POST
def admin_passkey_verify(request: HttpRequest) -> HttpResponse:
    require_passkeys()
    if request.user.is_authenticated and request.user.is_staff:
        clear_oauth_session(request.session)
        if is_otp_verified(request.user):
            return private_page_response(
                JsonResponse({"redirect_url": _admin_next_url(request)})
            )

    throttle = LoginThrottle(request)
    if throttle.is_locked():
        return private_page_response(
            JsonResponse(
                {"error": "Too many login attempts. Please try again later."},
                status=429,
            )
        )

    try:
        body = json.loads(request.body.decode("utf-8"))
    except UnicodeDecodeError, json.JSONDecodeError:
        throttle.record_failure()
        return private_page_response(
            JsonResponse({"error": "Invalid passkey payload."}, status=400)
        )

    if not isinstance(body, dict):
        throttle.record_failure()
        return private_page_response(
            JsonResponse({"error": "Invalid passkey payload."}, status=400)
        )

    try:
        auth_result = PasskeyService(request).complete_authentication(
            body.get("credential"),
        )
    except WebAuthnError:
        throttle.record_failure()
        return private_page_response(
            JsonResponse(
                {"error": "Passkey verification failed. Please try again."},
                status=400,
            )
        )

    throttle.reset()
    if request.user.is_authenticated:
        django_logout(request)
    else:
        clear_oauth_session(request.session)
        clear_auth_flow(request.session)

    backend = settings.AUTHENTICATION_BACKENDS[0]
    finish_login(request, auth_result.device.user, backend, auth_result.device)
    return private_page_response(
        JsonResponse({"redirect_url": auth_result.destination})
    )


# --- helper ---


def _redirect_authenticated_admin(
    request: HttpRequest,
) -> HttpResponse | None:
    """auto redirect to 2FA (if necessary)"""

    if not request.user.is_authenticated or not request.user.is_staff:
        return None

    clear_oauth_session(request.session)
    admin_next = _admin_next_url(request)
    if is_otp_verified(request.user):
        return private_page_response(redirect(admin_next))
    if has_authenticator(request.user):
        request.session[VERIFY_NEXT_SESSION_KEY] = admin_next
        return private_page_response(redirect("accounts:verify"))
    return private_page_response(redirect("accounts:setup"))


def _begin_admin_login(
    request: HttpRequest,
    user: AbstractBaseUser,
) -> HttpResponse:
    """sign a pre-auth session. (next step: 2FA)"""

    # clean session
    if request.user.is_authenticated:
        django_logout(request)
    else:
        clear_oauth_session(request.session)
        clear_auth_flow(request.session)

    begin_preauth(request, user, _admin_next_url(request))
    destination = "accounts:verify" if has_authenticator(user) else "accounts:setup"
    return private_page_response(redirect(destination))


def _render_login_page(
    request: HttpRequest,
    form: AdminLoginForm,
) -> HttpResponse:
    admin_next = _admin_next_url(request)
    oauth_return_to = _oauth_return_url(request)
    providers = (
        OAuthProvider.objects.filter(is_active=True)
        .only("provider_key", "name")
        .order_by("name")
    )
    context = {
        "form": form,
        "admin_next": admin_next,
        "passkeys_enabled": passkeys_enabled(),
        "oauth_return_to": oauth_return_to,
        "oauth_providers": providers,
        "oauth_identity": session_identity(request.session),
        "oauth_error": _oauth_error_message(request.GET.get("oauth_error")),
    }
    return private_page_response(
        render(request, "web/pages/login.html", context),
    )


def _admin_next_url(request: HttpRequest) -> str:
    requested = (
        request.POST.get("admin_next")
        or request.POST.get("next")
        or request.GET.get("next")
    )
    return safe_next_url(request, requested)


def _oauth_return_url(request: HttpRequest) -> str:
    requested = (
        request.POST.get("oauth_return_to")
        or request.GET.get("return_to")
        or request.GET.get("next")
    )
    return safe_oauth_return_url(request, requested)


def _oauth_error_message(value: str | None) -> str | None:
    try:
        error = OAuthError(value)
    except TypeError, ValueError:
        return None
    return OAUTH_ERROR_MESSAGES[error]
