import logging
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponseNotModified, StreamingHttpResponse
from ninja import Form, Router, Status, UploadedFile
from ninja.errors import HttpError

from api.auth import browser_csrf
from api.schemas import MessageSchema
from media_service.constants import IMAGE_ALLOWED_FORMAT
from media_service.services.image import AsyncImageService
from moments.auth import require_moment_admin
from moments.models import PrivateImage
from moments.schemas import MomentImageUploadRequest, MomentImageUploadResponse
from moments.services import PrivateImageService, etag_matches
from moments.storage import (
    PrivateObjectNotFound,
    PrivateStorageError,
    get_private_media_storage,
)
from web.cache import private_media_response

logger = logging.getLogger(__name__)

router = Router()

PRIVATE_MEDIA_CACHE_CONTROL = "private, no-cache"


@router.post(
    "/images",
    auth=browser_csrf,
    response={
        201: MomentImageUploadResponse,
        400: MessageSchema,
        401: MessageSchema,
        403: MessageSchema,
        503: MessageSchema,
    },
)
async def upload_moment_image(
    request: HttpRequest,
    file: UploadedFile,
    data: Form[MomentImageUploadRequest],
):
    identity = await require_moment_admin(request)

    if file.content_type not in IMAGE_ALLOWED_FORMAT:
        return Status(400, {"message": "not allowed image types"})

    if file.size is None or file.size > settings.IMAGE_UPLOAD_MAX_SIZE:
        return Status(400, {"message": "image size exceeds maximum limit"})

    filename = file.name or "image"
    alt_text = data.alt_text

    if data.visibility == "public":
        try:
            img, img_res, _ = await AsyncImageService.upload_image(
                content=file,
                filename=filename,
                alt_text=alt_text,
                uploader=identity.guest,
                metadata={
                    "uploaded_via": "moments",
                    "uploader_type": "api.guest",
                    "uploader_id": str(identity.guest_id),
                },
            )
        except ValidationError as exc:
            return Status(400, {"message": "; ".join(exc.messages)})

        return Status(
            201,
            MomentImageUploadResponse(
                visibility="public",
                image_id=img.id,
                private_image_uid=None,
                url=img_res.file.url,
                width=img_res.width,
                height=img_res.height,
                size=img_res.size,
                mime_type=img_res.mime_type,
                original_name=img.original_name,
                alt_text=img.alt_text,
            ),
        )

    try:
        private_image, _ = await PrivateImageService.aupload_image(
            content=file,
            filename=filename,
            uploader=identity.guest,
            alt_text=alt_text,
        )
    except ValidationError as exc:
        return Status(400, {"message": "; ".join(exc.messages)})
    except PrivateStorageError:
        logger.exception("Private moment image upload failed")
        return Status(503, {"message": "Private media storage temporarily unavailable"})

    return Status(
        201,
        MomentImageUploadResponse(
            visibility="private",
            image_id=None,
            private_image_uid=private_image.uid,
            url=private_image.proxy_url,
            width=private_image.width,
            height=private_image.height,
            size=private_image.size,
            mime_type=private_image.mime_type,
            original_name=private_image.original_name,
            alt_text=alt_text or private_image.alt_text,
        ),
    )


@router.get("/media/private/{uid}")
async def serve_private_moment_image(request: HttpRequest, uid: UUID):
    await require_moment_admin(request)

    private_image = await PrivateImage.objects.filter(uid=uid).afirst()
    if private_image is None:
        raise HttpError(404, "Private image not found")

    etag = private_image.http_etag
    if etag_matches(request.headers.get("If-None-Match"), etag):
        response = HttpResponseNotModified()
        _apply_private_media_headers(response, etag=etag)
        return response

    storage = get_private_media_storage()
    try:
        stream = await storage.aopen_stream(private_image.storage_key)
    except PrivateObjectNotFound as exc:
        raise HttpError(404, "Private image not found") from exc
    except PrivateStorageError as exc:
        logger.exception("Private moment image stream open failed for %s", uid)
        raise HttpError(503, "Private media storage temporarily unavailable") from exc

    response = StreamingHttpResponse(
        stream,
        content_type=private_image.mime_type,
    )
    _apply_private_media_headers(response, etag=etag)
    response["Content-Disposition"] = "inline"
    content_length = stream.size if stream.size is not None else private_image.size
    if content_length is not None:
        response["Content-Length"] = str(content_length)
    return response


def _apply_private_media_headers(response, *, etag: str) -> None:
    response["ETag"] = etag
    response["X-Content-Type-Options"] = "nosniff"
    response["Vary"] = "Cookie"
    private_media_response(response, cache_control=PRIVATE_MEDIA_CACHE_CONTROL)
