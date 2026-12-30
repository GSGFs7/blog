import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from uuid import UUID, uuid5
from zipfile import BadZipFile, ZipFile

from asgiref.sync import async_to_sync
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.timezone import is_naive
from PIL import Image as PILImage
from PIL import ImageOps, UnidentifiedImageError

from api.markdown import Markdown
from api.models import Guest
from media_service.constants import allowed_pil_formats
from media_service.inspection import inspect_image
from media_service.models import Image
from media_service.services.image import SyncImageService
from moments.models import Moment, MomentImage, PrivateImage
from moments.services import PrivateImageService
from moments.signals import refresh_moment_html

MEMOS_NAMESPACE = UUID("802de5ae-9f0c-4d21-969d-6862fad70460")
INLINE_IMAGE = re.compile(r"!\[([^\]\n]*)\]\(/file/attachments/([\w-]+)\)")


class MemosExportError(ValueError):
    pass


_EXPORT_PARSE_ERRORS = (
    MemosExportError,
    KeyError,
    UnicodeDecodeError,
    json.JSONDecodeError,
    ValidationError,
    UnidentifiedImageError,
    PILImage.DecompressionBombError,
    BadZipFile,
    OSError,
)


def _downsample_jpeg(raw: bytes) -> BytesIO:
    with PILImage.open(BytesIO(raw), formats=["JPEG"]) as source:
        source.draft("RGB", (source.width // 2, source.height // 2))
        with ImageOps.exif_transpose(source) as normalized:
            result = BytesIO()
            normalized.save(result, "JPEG", quality=95)
            result.seek(0)
            return result


@dataclass(frozen=True)
class Attachment:
    path: str
    filename: str
    alt: str
    resize: bool

    def open(self, archive: ZipFile) -> BytesIO:
        raw = archive.read(self.path)
        return _downsample_jpeg(raw) if self.resize else BytesIO(raw)


@dataclass(frozen=True)
class Memo:
    uid: UUID
    content: str
    created: datetime
    updated: datetime
    visibility: str
    archived: bool
    images: dict[str, Attachment]

    @property
    def is_public_visibility(self) -> bool:
        return self.visibility == Moment.Visibility.PUBLIC

    def rewrite_content(self, urls: dict[str, str]) -> str:
        return INLINE_IMAGE.sub(
            lambda match: f"![{match[1]}]({urls[match[2]]})", self.content
        )


@dataclass(frozen=True)
class ImportPlan:
    memos: list[Memo]
    pending: list[Memo]
    existing_count: int
    public_count: int
    image_count: int
    public_image_count: int
    resize_count: int
    author: Guest | None
    blockers: list[str]


def _parse_timestamp(value: object) -> datetime:
    if not isinstance(value, str):
        raise MemosExportError("Timestamp must be an ISO string")
    try:
        result = datetime.fromisoformat(value)
    except ValueError as exc:
        raise MemosExportError(f"Invalid timestamp: {value}") from exc
    if is_naive(result):
        raise MemosExportError("Timestamp missing timezone")
    return result


def read_attachment(archive: ZipFile, item: dict, alt: str, warn) -> Attachment:
    path = item["path"]
    filename = item["filename"]
    if (
        not isinstance(path, str)
        or not isinstance(filename, str)
        or path != f"attachments/{item['uid']}/{filename}"
        or "/" in filename
        or "\\" in filename
    ):
        raise MemosExportError("Unexpected attachment path")
    size = archive.getinfo(path).file_size
    if size != item["size"] or size > settings.IMAGE_UPLOAD_MAX_SIZE:
        raise MemosExportError("Invalid attachment size")
    data = archive.read(path)
    if hashlib.sha256(data).hexdigest() != item["sha256"]:
        raise MemosExportError("Attachment SHA-256 mismatch")
    with PILImage.open(BytesIO(data), formats=allowed_pil_formats()) as image:
        resize = (
            image.format == "JPEG"
            and image.width * image.height > settings.MAX_FRAME_PIXELS
        )
        if resize and (
            max(image.size) > settings.MAX_IMAGE_SIDE
            or image.width * image.height > 4 * settings.MAX_FRAME_PIXELS
        ):
            raise MemosExportError("JPEG too large to downsample")
    attachment = Attachment(path, filename, alt, resize)
    if resize:
        warn(f"{item['uid']}: oversized JPEG, importing at half resolution")
    with _downsample_jpeg(data) if resize else BytesIO(data) as checked:
        actual = inspect_image(checked).mime_type
    if item.get("type") and actual != item["type"]:
        warn(f"{item['uid']}: declared {item['type']}, detected {actual}")
    return attachment


def read_memo(archive: ZipFile, path: str, warn) -> Memo:
    row = json.loads(archive.read(path))
    if not isinstance(row, dict):
        raise MemosExportError("Memo metadata must be a JSON object")
    uid = path.removeprefix("memos/").removesuffix(".json")
    if row["contentPath"] != f"memos/{uid}.md":
        raise MemosExportError("Unexpected memo path")
    visibility = Moment.Visibility.PRIVATE
    if (
        row.get("visibility") == "PUBLIC"
        and row.get("state", "NORMAL") in ("NORMAL", "ARCHIVED")
        and not (row.get("space") or row.get("spaceId") or row.get("shares"))
    ):
        visibility = Moment.Visibility.PUBLIC
    content = archive.read(row["contentPath"]).decode()
    refs = INLINE_IMAGE.findall(content)
    alts = {key: alt for alt, key in refs}
    if len(refs) != content.count("/file/attachments/"):
        raise MemosExportError("Unsupported attachment reference")
    if re.search(r"!\[.*?\]\(https?://|\[\[|memos://", content):
        warn(f"{uid}: review external images or Memos syntax")
    raw_attachments = row.get("attachments")
    if raw_attachments is None:
        raw_attachments = []
    elif not isinstance(raw_attachments, list):
        raise MemosExportError("Attachments must be a JSON list")
    images = {}
    for item in raw_attachments:
        if not isinstance(item, dict):
            raise MemosExportError("Attachment metadata must be a JSON object")
        key = item.get("uid")
        if key is not None and not isinstance(key, str):
            raise MemosExportError("Attachment uid must be a string")
        if key not in alts:
            continue
        if key in images:
            raise MemosExportError("Duplicate attachment")
        images[key] = read_attachment(archive, item, alts[key], warn)
    if alts.keys() - images.keys():
        raise MemosExportError("Missing inline attachment")
    if not content.strip() and not images:
        raise MemosExportError("Empty memo")
    created = _parse_timestamp(row["createTime"])
    updated = _parse_timestamp(row["updateTime"]) if row.get("updateTime") else created
    return Memo(
        uid=uuid5(MEMOS_NAMESPACE, uid),
        content=content,
        created=created,
        updated=updated,
        visibility=visibility,
        archived=row.get("state") == "ARCHIVED",
        images=images,
    )


def read_export(archive: ZipFile, warn) -> list[Memo]:
    names = archive.namelist()
    for entry in archive.infolist():
        if entry.filename.endswith((".md", ".json")) and entry.file_size > 8 * 1024**2:
            raise MemosExportError("Oversized Markdown or metadata entry")
    if len(set(names)) != len(names):
        raise MemosExportError("Duplicate ZIP entries")
    try:
        manifest = json.loads(archive.read("manifest.json"))
        header = (
            manifest["format"],
            manifest["formatVersion"],
            manifest["scope"]["kind"],
        )
        expected_count = manifest["counts"]["memos"]
    except (
        KeyError,
        TypeError,
        json.JSONDecodeError,
        UnicodeDecodeError,
        BadZipFile,
        OSError,
    ) as exc:
        raise MemosExportError(f"Invalid manifest.json: {exc}") from exc
    if header != ("memos-export", "1.0", "USER"):
        raise MemosExportError("Expected memos-export 1.0 USER archive")
    memos = []
    for path in names:
        if path.startswith("memos/") and path.endswith(".json"):
            try:
                memos.append(read_memo(archive, path, warn))
            except _EXPORT_PARSE_ERRORS as exc:
                raise MemosExportError(f"{path}: {exc}") from exc
    if len(memos) != expected_count:
        raise MemosExportError("Manifest memo count mismatch")
    return memos


def plan_import(memos: list[Memo], *, author_id: UUID | None = None) -> ImportPlan:
    existing = Moment.objects.only("uid", "visibility", "is_archived").in_bulk(
        [m.uid for m in memos], field_name="uid"
    )
    pending = [m for m in memos if m.uid not in existing]
    public = [m for m in memos if m.is_public_visibility]
    images = [a for m in memos for a in m.images.values()]
    public_image_count = sum(len(m.images) for m in public)

    blockers = []
    author = None
    if pending:
        admins = Guest.objects.filter(is_admin=True)
        if author_id is not None:
            admins = admins.filter(pk=author_id)
        try:
            author = admins.get()
        except Guest.DoesNotExist:
            blockers.append("No matching admin Guest found")
        except Guest.MultipleObjectsReturned:
            blockers.append("Multiple admin Guests found, specify --author")

    for memo in memos:
        old = existing.get(memo.uid)
        if old and (
            old.visibility != memo.visibility or old.is_archived != memo.archived
        ):
            blockers.append(
                f"Existing moment {memo.uid} has conflicting "
                "visibility or archive state"
            )

    return ImportPlan(
        memos=memos,
        pending=pending,
        existing_count=len(existing),
        public_count=len(public),
        image_count=len(images),
        public_image_count=public_image_count,
        resize_count=sum(a.resize for a in images),
        author=author,
        blockers=blockers,
    )


def _upload_public_images(
    archive: ZipFile, memo: Memo, author: Guest
) -> tuple[list[tuple[int, str, Image]], dict[str, str], bool]:
    uploaded = []
    urls = {}
    has_reused_unprocessed = False
    for position, (key, attachment) in enumerate(memo.images.items()):
        alt_text = attachment.alt[:255]
        with attachment.open(archive) as data:
            public_image, resource, created = SyncImageService.upload_image(
                data,
                attachment.filename,
                uploader=author,
                alt_text=alt_text,
                metadata={"uploaded_via": "import_memos"},
            )
        if not created and not resource.is_processed:
            has_reused_unprocessed = True
        uploaded.append((position, alt_text, public_image))
        urls[key] = resource.file.url
    return uploaded, urls, has_reused_unprocessed


def _upload_private_images(
    archive: ZipFile, memo: Memo, author: Guest
) -> tuple[list[tuple[int, str, PrivateImage]], dict[str, str]]:
    uploaded = []
    urls = {}
    for position, (key, attachment) in enumerate(memo.images.items()):
        alt_text = attachment.alt[:255]
        with attachment.open(archive) as data:
            private_image, _ = async_to_sync(PrivateImageService.aupload_image)(
                data,
                attachment.filename,
                uploader=author,
                alt_text=alt_text,
            )
        uploaded.append((position, alt_text, private_image))
        urls[key] = private_image.proxy_url
    return uploaded, urls


def import_memo(
    archive: ZipFile,
    memo: Memo,
    author: Guest,
    renderer: Markdown | None = None,
) -> bool:
    if Moment.objects.filter(uid=memo.uid).exists():
        return False

    markdown = renderer or Markdown()
    if memo.is_public_visibility:
        with transaction.atomic():
            moment, created = Moment.objects.get_or_create(
                uid=memo.uid,
                defaults={
                    "author": author,
                    "visibility": memo.visibility,
                    "is_archived": memo.archived,
                    "published_at": memo.created,
                },
            )
            if not created:
                return False
            uploaded, urls, has_reused_unprocessed = _upload_public_images(
                archive, memo, author
            )
            if uploaded:
                MomentImage.objects.bulk_create(
                    [
                        MomentImage(
                            moment=moment,
                            position=position,
                            is_inline=True,
                            alt_text=alt_text,
                            public_image=public_image,
                        )
                        for position, alt_text, public_image in uploaded
                    ]
                )
            content = memo.rewrite_content(urls)
            Moment.objects.filter(pk=moment.pk).update(
                content=content,
                content_html=markdown.render(content),
                created_at=memo.created,
                updated_at=memo.updated,
            )
            if has_reused_unprocessed:
                transaction.on_commit(
                    lambda moment_id=moment.pk: refresh_moment_html(
                        moment_id, renderer=markdown
                    ),
                    robust=True,
                )
        return True

    uploaded, urls = _upload_private_images(archive, memo, author)
    content = memo.rewrite_content(urls)
    content_html = markdown.render(content)
    with transaction.atomic():
        moment, created = Moment.objects.get_or_create(
            uid=memo.uid,
            defaults={
                "author": author,
                "content": content,
                "content_html": content_html,
                "visibility": memo.visibility,
                "is_archived": memo.archived,
                "published_at": memo.created,
            },
        )
        if not created:
            return False
        if uploaded:
            MomentImage.objects.bulk_create(
                [
                    MomentImage(
                        moment=moment,
                        position=position,
                        is_inline=True,
                        alt_text=alt_text,
                        private_image=private_image,
                    )
                    for position, alt_text, private_image in uploaded
                ]
            )
        Moment.objects.filter(pk=moment.pk).update(
            created_at=memo.created,
            updated_at=memo.updated,
        )
    return True
