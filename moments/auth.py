from django.http import HttpRequest
from ninja.errors import HttpError

from api.models import OAuthIdentity


async def require_moment_admin(request: HttpRequest) -> OAuthIdentity:
    if request.session.session_key is None:
        raise HttpError(401, "Authentication required")
    identity = await request.aoauth_identity()
    if identity is None:
        raise HttpError(401, "Authentication required")
    if not identity.guest.is_admin:
        raise HttpError(403, "Admin permission required")
    return identity
