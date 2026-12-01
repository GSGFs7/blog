from media_service.models import MirroredImage
from media_service.services.mirror import (
    AVATAR_PROFILE,
    ImageMirrorError,
    ImageMirrorRetryableError,
    ImageMirrorService,
    ImageMirrorValidationError,
    MirrorProfile,
)

AvatarTransferError = ImageMirrorError
AvatarValidationError = ImageMirrorValidationError
AvatarRetryableError = ImageMirrorRetryableError

__all__ = [
    "AvatarRetryableError",
    "AvatarService",
    "AvatarTransferError",
    "AvatarValidationError",
]


class AvatarService(ImageMirrorService):
    def mirror(
        self,
        url: str,
        *,
        profile: MirrorProfile = AVATAR_PROFILE,
    ) -> MirroredImage:
        return super().mirror(url, profile=profile)

    async def amirror(
        self,
        url: str,
        *,
        profile: MirrorProfile = AVATAR_PROFILE,
    ) -> MirroredImage:
        return await super().amirror(url, profile=profile)
