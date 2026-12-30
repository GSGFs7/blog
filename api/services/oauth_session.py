import time
from typing import Any

from django.contrib.auth import alogout
from django.contrib.sessions.backends.base import SessionBase
from django.http import HttpRequest
from django.middleware import csrf

from accounts.services.login_flow import aclear_auth_flow
from api.models import OAuthIdentity

OAUTH_FLOW_SESSION_KEY = "oauth_flows"
OAUTH_IDENTITY_SESSION_KEY = "oauth_identity_id"
OAUTH_FLOW_TTL = 600


def clear_oauth_session(session: SessionBase) -> None:
    session.pop(OAUTH_IDENTITY_SESSION_KEY, None)
    session.pop(OAUTH_FLOW_SESSION_KEY, None)


async def aclear_oauth_session(session: SessionBase) -> None:
    await session.apop(OAUTH_IDENTITY_SESSION_KEY, None)
    await session.apop(OAUTH_FLOW_SESSION_KEY, None)


async def astore_oauth_flow(
    session: SessionBase,
    state: str,
    flow: dict[str, Any],
) -> None:
    # try get the key from session (in redis)
    flows_old = await session.aget(OAUTH_FLOW_SESSION_KEY, {})
    if not isinstance(flows_old, dict):
        flows_old = {}

    # delete expired oauth flow
    now = int(time.time())
    flows = {}
    for key, value in flows_old.items():
        if (
            isinstance(value, dict)
            and now - int(value.get("created_at", 0)) <= OAUTH_FLOW_TTL
        ):
            flows[key] = value

    # add a new flow
    flows[state] = flow
    await session.aset(OAUTH_FLOW_SESSION_KEY, flows)


async def atake_oauth_flow(
    session: SessionBase,
    state: str,
) -> dict[str, Any] | None:
    # try get flows
    flows = await session.aget(OAUTH_FLOW_SESSION_KEY, {})
    if not isinstance(flows, dict):
        return None

    # consume the flow
    flow = flows.pop(state, None)
    if flows:
        await session.aset(OAUTH_FLOW_SESSION_KEY, flows)
    else:
        await session.apop(OAUTH_FLOW_SESSION_KEY, None)
    if not isinstance(flow, dict):
        return None

    # expired?
    try:
        if int(time.time()) - int(flow["created_at"]) > OAUTH_FLOW_TTL:
            return None
    except KeyError, TypeError, ValueError:
        return None
    return flow


async def aestablish_oauth_session(request: HttpRequest, identity_id: int) -> None:
    user = await request.auser()
    if user.is_authenticated:
        await alogout(request)
    else:
        await aclear_oauth_session(request.session)
        await aclear_auth_flow(request.session)
    await request.session.acycle_key()
    await request.session.aset(OAUTH_IDENTITY_SESSION_KEY, identity_id)
    csrf.rotate_token(request)


def session_identity(session: SessionBase) -> OAuthIdentity | None:
    identity_id = session.get(OAUTH_IDENTITY_SESSION_KEY)
    if not isinstance(identity_id, int):
        return None

    identity = (
        OAuthIdentity.objects.select_related("guest", "guest__avatar", "provider")
        .defer("access_token", "refresh_token", "extra_data")
        .filter(pk=identity_id)
        .first()
    )
    if identity is None:
        session.pop(OAUTH_IDENTITY_SESSION_KEY, None)
    return identity


async def asession_identity(session: SessionBase) -> OAuthIdentity | None:
    identity_id = await session.aget(OAUTH_IDENTITY_SESSION_KEY)
    if not isinstance(identity_id, int):
        return None

    identity = await (
        OAuthIdentity.objects.select_related("guest", "guest__avatar", "provider")
        .defer("access_token", "refresh_token", "extra_data")
        .filter(pk=identity_id)
        .afirst()
    )
    if identity is None:
        await session.apop(OAUTH_IDENTITY_SESSION_KEY, None)
    return identity
