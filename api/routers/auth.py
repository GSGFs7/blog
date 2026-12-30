import secrets
import time
from typing import Any
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import alogout
from django.http import HttpRequest, HttpResponseRedirect
from django.middleware import csrf
from django.urls import reverse
from ninja import Router, Status
from ninja.security import APIKeyCookie

from accounts.services.login_flow import aclear_auth_flow
from api.auth import ApiClientAuth
from api.models import OAuthIdentity, OAuthProvider
from api.schemas import (
    ClientIdSchema,
    MessageSchema,
    OAuthProviderSchema,
    OAuthSessionSchema,
)
from api.services import (
    OAuthError,
    OAuthHandoff,
    OAuthProviderResponseError,
    OAuthProviderUnavailable,
    OAuthService,
    safe_oauth_return_url,
)
from api.services.oauth_flow import pkce_pair
from api.services.oauth_session import (
    OAUTH_FLOW_SESSION_KEY,
    OAUTH_IDENTITY_SESSION_KEY,
    aclear_oauth_session,
    aestablish_oauth_session,
    astore_oauth_flow,
    atake_oauth_flow,
)

router = Router()


@router.get("/me", auth=ApiClientAuth(), response={200: ClientIdSchema})
async def get_client_id(request: HttpRequest) -> dict[str, str]:
    return {"client_id": str(request.auth)}


# --- OAuth ---

# oauth_router -> "/api/auth/oauth"
oauth_router = Router()
router.add_router("/oauth", oauth_router)


# require Django session cookie
class OAuthSessionCookie(APIKeyCookie):
    param_name = settings.SESSION_COOKIE_NAME

    def authenticate(
        self,
        request: HttpRequest,
        key: str | None,
    ) -> str | None:
        return key


oauth_session = OAuthSessionCookie()


@oauth_router.get("/providers", response=list[OAuthProviderSchema])
async def oauth_providers(request: HttpRequest) -> list[OAuthProvider]:
    return [
        provider
        async for provider in OAuthProvider.objects.filter(is_active=True).order_by(
            "name"
        )
    ]


"""OAuth handoff

0. moments start handoff: set a binding cookie, save hash in Redis, redirect to blog
1. blog start a normal OAuth
2. OAuth provider redirects back to blog
3. blog verify OAuth, issue one-time ticket, redirect back to moments
4. moments verify ticket against binding cookie and binds OAuth session
5. moments redirect to return_to
"""


@oauth_router.get(
    "/handoff/start",
    response={302: None},
)
async def oauth_handoff_start(
    request: HttpRequest,
    provider_key: str,
    return_to: str = "/",
) -> HttpResponseRedirect:
    return await OAuthHandoff.start(request, provider_key, return_to)


@oauth_router.get(
    "/handoff/complete",
    response={302: None},
)
async def oauth_handoff_complete(
    request: HttpRequest,
    ticket: str = "",
) -> HttpResponseRedirect:
    return await OAuthHandoff.complete(request, ticket)


@oauth_router.get(
    "/{provider_key}/login",
    response={302: None},
)
async def oauth_login(
    request: HttpRequest,
    provider_key: str,
    return_to: str = "/",
    handoff_id: str | None = None,
) -> HttpResponseRedirect:
    if handoff_id is not None:
        return await OAuthHandoff.login(request, provider_key, handoff_id)

    # 0. create the service instance
    try:
        service = await OAuthService.for_provider(provider_key)
    except OAuthProviderUnavailable:
        return _oauth_error_redirect(
            OAuthError.PROVIDER_UNAVAILABLE,
            safe_oauth_return_url(request, return_to),
        )

    user = await request.auser()
    if user.is_authenticated:
        await alogout(request)
    else:
        await aclear_oauth_session(request.session)
        await aclear_auth_flow(request.session)
    await request.session.acycle_key()

    # random
    state = secrets.token_urlsafe(32)
    # PKCE
    verifier, challenge = pkce_pair()
    # "/api/auth/oauth/github/login" -> "/api/auth/oauth/github/callback"
    callback_path = request.path.removesuffix("/login") + "/callback"
    # absolute it, "https://gsgfs.moe/api/auth/oauth/github/callback"
    redirect_uri = request.build_absolute_uri(callback_path)
    # update state
    await astore_oauth_flow(
        request.session,
        state,
        {
            "provider_key": provider_key,
            "code_verifier": verifier,
            "redirect_uri": redirect_uri,
            "return_to": safe_oauth_return_url(request, return_to),
            "created_at": int(time.time()),
        },
    )

    # add provider id e.g.
    redirect = service.authorization_url(
        redirect_uri=redirect_uri,
        state=state,
        code_challenge=challenge,
    )
    return HttpResponseRedirect(redirect)


@oauth_router.get(
    "/{provider_key}/callback",
    response={302: None},
)
async def oauth_callback(
    request: HttpRequest,
    provider_key: str,
    state: str = "",
    code: str = "",
    error: str = "",
) -> HttpResponseRedirect:
    if not state:
        return _oauth_error_redirect(OAuthError.INVALID_REQUEST)

    if OAuthHandoff.is_handoff_state(state):
        return await OAuthHandoff.callback(
            request,
            provider_key,
            state,
            code,
            error,
        )

    flow = await atake_oauth_flow(request.session, state)
    if flow is None or flow.get("provider_key") != provider_key:
        return _oauth_error_redirect(OAuthError.SESSION_EXPIRED)

    if error:
        return _oauth_error_redirect(
            OAuthError.AUTHORIZATION_REJECTED,
            flow["return_to"],
        )

    if not code:
        return _oauth_error_redirect(OAuthError.INVALID_REQUEST, flow["return_to"])

    # find value
    redirect_uri = flow.get("redirect_uri", "")
    code_verifier = flow.get("code_verifier", "")
    if not redirect_uri or not code_verifier:
        return _oauth_error_redirect(OAuthError.SESSION_EXPIRED, flow["return_to"])

    # code -> user session
    try:
        service = await OAuthService.for_provider(provider_key)
        identity = await service.login(
            code=code,
            redirect_uri=redirect_uri,
            code_verifier=code_verifier,
        )
    except OAuthProviderUnavailable:
        return _oauth_error_redirect(
            OAuthError.PROVIDER_UNAVAILABLE,
            flow["return_to"],
        )
    except OAuthProviderResponseError:
        return _oauth_error_redirect(OAuthError.PROVIDER_ERROR, flow["return_to"])

    await aestablish_oauth_session(request, identity.pk)
    return HttpResponseRedirect(flow["return_to"])


# TODO: sync provider to revoke auth status?
@oauth_router.get(
    "/me",
    auth=oauth_session,
    response={200: OAuthSessionSchema, 401: MessageSchema},
)
async def oauth_me(
    request: HttpRequest,
) -> dict[str, Any] | Status[dict[str, str]]:
    identity_id = await request.session.aget(OAUTH_IDENTITY_SESSION_KEY)
    if not isinstance(identity_id, int):
        return Status(401, {"message": "Not authenticated"})

    try:
        identity = await OAuthIdentity.objects.select_related(
            "guest", "guest__avatar", "provider"
        ).aget(pk=identity_id)
    except OAuthIdentity.DoesNotExist:
        await request.session.apop(OAUTH_IDENTITY_SESSION_KEY, None)
        return Status(401, {"message": "Not authenticated"})

    csrf.get_token(request)
    return {
        "identity_id": identity.pk,
        "guest_id": identity.guest_id,
        "provider_key": identity.provider.provider_key,
        "user_id": identity.user_id,
        "name": identity.guest.name,
        "email": identity.guest.email,
        "avatar": identity.guest.avatar_url,
        "is_admin": identity.guest.is_admin,
    }


@oauth_router.post(
    "/logout",
    auth=oauth_session,
    response={204: None},
)
async def oauth_logout(request: HttpRequest) -> Status[None]:
    await request.session.apop(OAUTH_IDENTITY_SESSION_KEY, None)
    await request.session.apop(OAUTH_FLOW_SESSION_KEY, None)
    await request.session.acycle_key()
    return Status(204, None)


# if something goes wrong, back to login page and show a error message
def _oauth_error_redirect(
    error: OAuthError,
    next_url: str = "",
) -> HttpResponseRedirect:
    params = {"oauth_error": error.value}
    if next_url:
        params["next"] = next_url
    return HttpResponseRedirect(f"{reverse('login')}?{urlencode(params)}")
