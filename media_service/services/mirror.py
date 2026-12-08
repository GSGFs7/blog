import asyncio
import ipaddress
import re
import socket
import warnings
from collections.abc import Callable
from contextlib import ExitStack, aclosing, closing
from dataclasses import dataclass
from io import BytesIO
from time import monotonic
from typing import NamedTuple, TypedDict
from urllib.parse import unquote, urljoin, urlsplit

import httpx2
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import Storage, default_storage
from django.db import IntegrityError
from PIL import Image as PILImage
from PIL import ImageOps, ImageSequence

from core.hash import calculate_blake3_hash
from core.r2 import RateLimited, StorageUnavailable
from media_service.color import is_rgb_icc_profile, prepare_rgb_image_for_encoding
from media_service.constants import allowed_pil_formats
from media_service.inspection import inspect_image
from media_service.models import MirroredImage

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
HostResolver = Callable[[str, int], list[IPAddress]]

__all__ = [
    "AVATAR_PROFILE",
    "COMMENT_IMAGE_PROFILE",
    "ImageMirrorError",
    "ImageMirrorRetryableError",
    "ImageMirrorService",
    "ImageMirrorValidationError",
    "MirrorProfile",
]

# RFC 6052
_NAT64_WELL_KNOWN_NETWORK = ipaddress.IPv6Network("64:ff9b::/96")
_IPV4_TRANSLATED_NETWORK = ipaddress.IPv6Network("::ffff:0:0:0/96")
_CHECKSUM_PATH_RE = re.compile(r"^[0-9a-f]{2}/[0-9a-f]{2}/([0-9a-f]{64})\.webp$")


class _Redirect(NamedTuple):
    url: str


class _NormalizedImage(NamedTuple):
    data: bytes
    width: int
    height: int
    is_animated: bool


class _ClientKwargs(TypedDict):
    timeout: float
    follow_redirects: bool
    trust_env: bool
    limits: httpx2.Limits


@dataclass(frozen=True, slots=True)
class MirrorProfile:
    max_size: int
    max_bytes: int = 15 * 1024 * 1024
    square_crop: bool = False
    preserve_animation: bool = False
    webp_quality: int = 85
    max_frames: int = 120
    max_total_pixels: int = 50_000_000


AVATAR_PROFILE = MirrorProfile(
    max_size=160,
    max_bytes=5 * 1024 * 1024,
    square_crop=True,
    preserve_animation=False,
    webp_quality=85,
)

COMMENT_IMAGE_PROFILE = MirrorProfile(
    max_size=1920,
    max_bytes=15 * 1024 * 1024,
    square_crop=False,
    preserve_animation=True,
    webp_quality=85,
)


class ImageMirrorError(Exception):
    pass


class ImageMirrorValidationError(ImageMirrorError):
    pass


class ImageMirrorRetryableError(ImageMirrorError):
    pass


class _RemoteImageDownloader:
    MAX_BYTES = COMMENT_IMAGE_PROFILE.max_bytes
    DEFAULT_TIMEOUT = 10.0
    MAX_REDIRECTS = 3

    REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
    RETRYABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})

    def __init__(
        self,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        max_bytes: int = MAX_BYTES,
        allow_http: bool = False,
        resolver: HostResolver | None = None,
        transport: httpx2.BaseTransport | None = None,
        async_transport: httpx2.AsyncBaseTransport | None = None,
    ):
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.allow_http = allow_http
        self._resolver = resolver
        self._transport = transport
        self._async_transport = async_transport

    @staticmethod
    def is_public_ip(ip: IPAddress) -> bool:
        if isinstance(ip, ipaddress.IPv6Address):
            if ip.scope_id is not None:
                # e.g.: %eth0
                return False
            # ipv4
            if ip.ipv4_mapped is not None:
                ip = ip.ipv4_mapped
            elif ip in _NAT64_WELL_KNOWN_NETWORK or ip in _IPV4_TRANSLATED_NETWORK:
                ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        return ip.is_global and not ip.is_multicast

    @staticmethod
    def _resolve_host_ips(hostname: str, port: int) -> list[IPAddress]:
        try:
            return [ipaddress.ip_address(hostname)]
        except ValueError:
            pass

        try:
            infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise ImageMirrorRetryableError("Failed to resolve image host") from exc

        ips: list[IPAddress] = []
        for info in infos:
            sockaddr = info[4]
            if sockaddr:
                ips.append(ipaddress.ip_address(sockaddr[0]))

        if not ips:
            raise ImageMirrorRetryableError("Image host resolved to no addresses")
        return ips

    def _resolve_remote_url(self, url: str) -> tuple[httpx2.URL, list[IPAddress]]:
        try:
            authority = urlsplit(url).netloc
            parsed = httpx2.URL(url)
        except (ValueError, httpx2.InvalidURL) as exc:
            raise ImageMirrorValidationError("Image URL is invalid") from exc
        allowed_schemes = {"https", "http"} if self.allow_http else {"https"}
        if parsed.scheme not in allowed_schemes:
            raise ImageMirrorValidationError("Image URL scheme is not allowed")
        if not parsed.raw_host or parsed.userinfo or "@" in authority:
            raise ImageMirrorValidationError("Image URL is invalid")

        port = parsed.port
        if port is None:
            port = 443 if parsed.scheme == "https" else 80
        if not 1 <= port <= 65535:
            raise ImageMirrorValidationError("Image URL port is invalid")

        resolver = self._resolver or self._resolve_host_ips
        ips = resolver(parsed.raw_host.decode("ascii"), port)
        if not ips or any(not self.is_public_ip(ip) for ip in ips):
            raise ImageMirrorValidationError("Image host is not allowed")

        return parsed, list(dict.fromkeys(ips))

    @staticmethod
    def _remaining_timeout(deadline: float) -> float:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise ImageMirrorRetryableError("Image download timed out")
        return remaining

    @staticmethod
    def _build_request(
        client: httpx2.Client | httpx2.AsyncClient,
        url: httpx2.URL,
        ip: IPAddress,
        timeout: float,
    ) -> httpx2.Request:
        return client.build_request(
            "GET",
            url.copy_with(host=str(ip)),
            headers={"Accept": "image/*", "Host": url.netloc.decode("ascii")},
            extensions={"sni_hostname": url.raw_host.decode("ascii")},
            timeout=timeout,
        )

    def _send_request(
        self,
        client: httpx2.Client,
        url: httpx2.URL,
        ips: list[IPAddress],
        deadline: float,
    ) -> httpx2.Response:
        last_error = None
        for ip in ips:
            request = self._build_request(
                client, url, ip, self._remaining_timeout(deadline)
            )
            try:
                return client.send(request, stream=True)
            except (httpx2.ConnectError, httpx2.ConnectTimeout) as exc:
                last_error = exc
        self._remaining_timeout(deadline)
        raise ImageMirrorRetryableError(
            "Failed to connect to image host"
        ) from last_error

    async def _asend_request(
        self,
        client: httpx2.AsyncClient,
        url: httpx2.URL,
        ips: list[IPAddress],
        deadline: float,
    ) -> httpx2.Response:
        last_error = None
        for ip in ips:
            request = self._build_request(
                client, url, ip, self._remaining_timeout(deadline)
            )
            try:
                return await client.send(request, stream=True)
            except (httpx2.ConnectError, httpx2.ConnectTimeout) as exc:
                last_error = exc
        self._remaining_timeout(deadline)
        raise ImageMirrorRetryableError(
            "Failed to connect to image host"
        ) from last_error

    def _check_response_headers(
        self, response: httpx2.Response, max_bytes: int
    ) -> None:
        if (
            response.status_code in self.RETRYABLE_STATUS_CODES
            or response.status_code >= 500
        ):
            raise ImageMirrorRetryableError(
                f"Upstream image error: HTTP {response.status_code}"
            )
        if response.status_code != 200:
            raise ImageMirrorValidationError(
                f"Unexpected image status: HTTP {response.status_code}"
            )

        content_length = response.headers.get("content-length")
        if content_length is None:
            return
        try:
            if int(content_length) > max_bytes:
                raise ImageMirrorValidationError("Image exceeds maximum size")
        except ValueError:
            return

    @staticmethod
    def _resolve_redirect_url(original_url: httpx2.URL, location: str) -> str:
        try:
            return urljoin(str(original_url), location)
        except ValueError as exc:
            raise ImageMirrorValidationError("Image redirect URL is invalid") from exc

    def _client_kwargs(self) -> _ClientKwargs:
        return {
            "timeout": self.timeout,
            "follow_redirects": False,
            "trust_env": False,
            "limits": httpx2.Limits(max_keepalive_connections=0),
        }

    def _get_redirect_url(
        self, original_url: httpx2.URL, response: httpx2.Response
    ) -> str | None:
        if response.status_code not in self.REDIRECT_STATUS_CODES:
            return None
        location = response.headers.get("location")
        if not location:
            raise ImageMirrorValidationError("Image redirect missing location")
        return self._resolve_redirect_url(original_url, location)

    def _append_chunk(
        self, buffer: BytesIO, chunk: bytes, deadline: float, max_bytes: int
    ) -> None:
        self._remaining_timeout(deadline)
        if buffer.tell() + len(chunk) > max_bytes:
            raise ImageMirrorValidationError("Image exceeds maximum size")
        buffer.write(chunk)

    def _finalize_body(self, buffer: BytesIO, deadline: float) -> bytes:
        self._remaining_timeout(deadline)
        if buffer.tell() == 0:
            raise ImageMirrorValidationError("Image response is empty")
        return buffer.getvalue()

    def _read_response_body(
        self, response: httpx2.Response, deadline: float, max_bytes: int
    ) -> bytes:
        buffer = BytesIO()
        for chunk in response.iter_bytes():
            self._append_chunk(buffer, chunk, deadline, max_bytes)
        return self._finalize_body(buffer, deadline)

    async def _aread_response_body(
        self, response: httpx2.Response, deadline: float, max_bytes: int
    ) -> bytes:
        buffer = BytesIO()
        async for chunk in response.aiter_bytes():
            self._append_chunk(buffer, chunk, deadline, max_bytes)
        return self._finalize_body(buffer, deadline)

    def _fetch_once(
        self, client: httpx2.Client, url: str, deadline: float, max_bytes: int
    ) -> bytes | _Redirect:
        self._remaining_timeout(deadline)
        original_url, ips = self._resolve_remote_url(url)
        try:
            with closing(
                self._send_request(client, original_url, ips, deadline)
            ) as response:
                self._remaining_timeout(deadline)
                if next_url := self._get_redirect_url(original_url, response):
                    return _Redirect(next_url)
                self._check_response_headers(response, max_bytes)
                return self._read_response_body(response, deadline, max_bytes)
        except httpx2.HTTPError as exc:
            raise ImageMirrorRetryableError("Failed to download image") from exc

    async def _afetch_once(
        self, client: httpx2.AsyncClient, url: str, deadline: float, max_bytes: int
    ) -> bytes | _Redirect:
        self._remaining_timeout(deadline)
        original_url, ips = await asyncio.to_thread(self._resolve_remote_url, url)
        try:
            async with aclosing(
                await self._asend_request(client, original_url, ips, deadline)
            ) as response:
                self._remaining_timeout(deadline)
                if next_url := self._get_redirect_url(original_url, response):
                    return _Redirect(next_url)
                self._check_response_headers(response, max_bytes)
                return await self._aread_response_body(response, deadline, max_bytes)
        except httpx2.HTTPError as exc:
            raise ImageMirrorRetryableError("Failed to download image") from exc

    def download(self, url: str, *, max_bytes: int | None = None) -> bytes:
        limit = self.max_bytes if max_bytes is None else max_bytes
        deadline = monotonic() + self.timeout
        current_url = url
        with httpx2.Client(
            **self._client_kwargs(), transport=self._transport
        ) as client:
            for _ in range(self.MAX_REDIRECTS + 1):
                result = self._fetch_once(client, current_url, deadline, limit)
                if isinstance(result, bytes):
                    return result
                client.cookies.clear()
                current_url = result.url

        raise ImageMirrorValidationError("Too many image redirects")

    async def adownload(self, url: str, *, max_bytes: int | None = None) -> bytes:
        limit = self.max_bytes if max_bytes is None else max_bytes
        deadline = monotonic() + self.timeout
        current_url = url
        async with httpx2.AsyncClient(
            **self._client_kwargs(), transport=self._async_transport
        ) as client:
            for _ in range(self.MAX_REDIRECTS + 1):
                result = await self._afetch_once(client, current_url, deadline, limit)
                if isinstance(result, bytes):
                    return result
                client.cookies.clear()
                current_url = result.url

        raise ImageMirrorValidationError("Too many image redirects")


class _ImageNormalizer:
    def _resize_image(
        self,
        image: PILImage.Image,
        profile: MirrorProfile,
        stack: ExitStack,
    ) -> PILImage.Image:
        if profile.square_crop:
            side = min(image.width, image.height, profile.max_size)
            return stack.enter_context(
                ImageOps.fit(
                    image,
                    (side, side),
                    method=PILImage.Resampling.LANCZOS,
                )
            )

        if max(image.width, image.height) > profile.max_size:
            resized = stack.enter_context(image.copy())
            resized.thumbnail(
                (profile.max_size, profile.max_size),
                resample=PILImage.Resampling.LANCZOS,
            )
            return resized

        return image

    def _normalize_animated(
        self,
        opened: PILImage.Image,
        profile: MirrorProfile,
        stack: ExitStack,
    ) -> _NormalizedImage:
        n_frames = getattr(opened, "n_frames", 1)
        if n_frames > profile.max_frames:
            raise ImageMirrorValidationError("Image has too many animation frames")

        default_duration = opened.info.get("duration", 100)
        frames: list[PILImage.Image] = []
        durations: list[int] = []
        total_pixels = 0

        for frame in ImageSequence.Iterator(opened):
            if len(frames) >= profile.max_frames:
                raise ImageMirrorValidationError("Image has too many animation frames")
            total_pixels += frame.width * frame.height
            if total_pixels > profile.max_total_pixels:
                raise ImageMirrorValidationError(
                    "Animated image exceeds safe decoding limit"
                )
            raw_duration = frame.info.get("duration", default_duration)
            duration = (
                int(raw_duration)
                if isinstance(raw_duration, (int, float)) and raw_duration > 0
                else 100
            )
            converted = stack.enter_context(frame.convert("RGBA"))
            fitted = self._resize_image(converted, profile, stack)
            frames.append(fitted)
            durations.append(duration)

        if not frames:
            raise ImageMirrorValidationError("Image contains no frames")

        loop = opened.info.get("loop", 0)
        if not isinstance(loop, int) or loop < 0:
            loop = 0

        icc_profile = opened.info.get("icc_profile")
        output_icc = icc_profile if is_rgb_icc_profile(icc_profile) else None
        save_kwargs: dict = {
            "format": "WEBP",
            "save_all": True,
            "append_images": frames[1:],
            "duration": durations,
            "loop": loop,
            "quality": profile.webp_quality,
            "method": 4,
            "icc_profile": output_icc,
        }

        output = BytesIO()
        frames[0].save(output, **save_kwargs)
        return _NormalizedImage(
            data=output.getvalue(),
            width=frames[0].width,
            height=frames[0].height,
            is_animated=len(frames) > 1,
        )

    def normalize(self, raw_bytes: bytes, profile: MirrorProfile) -> _NormalizedImage:
        source_io = BytesIO(raw_bytes)
        try:
            inspect_image(source_io)
        except ValidationError as exc:
            raise ImageMirrorValidationError("; ".join(exc.messages)) from exc
        except Exception as exc:
            raise ImageMirrorValidationError("Invalid or corrupted image") from exc

        try:
            with ExitStack() as stack:
                stack.enter_context(warnings.catch_warnings(record=False))
                warnings.simplefilter("error", PILImage.DecompressionBombWarning)
                source_io.seek(0)
                opened = stack.enter_context(
                    PILImage.open(source_io, formats=allowed_pil_formats())
                )
                is_animated = (
                    getattr(opened, "is_animated", False)
                    and getattr(opened, "n_frames", 1) > 1
                )
                if is_animated and profile.preserve_animation:
                    return self._normalize_animated(opened, profile, stack)

                if getattr(opened, "is_animated", False):
                    opened.seek(0)
                image = ImageOps.exif_transpose(opened)
                if image is not opened:
                    stack.callback(image.close)
                prepared, output_icc, owns_prepared = prepare_rgb_image_for_encoding(
                    image, opened.info.get("icc_profile")
                )
                if owns_prepared:
                    stack.callback(prepared.close)
                has_alpha = (
                    prepared.mode in {"RGBA", "LA", "PA"}
                    or "transparency" in prepared.info
                )
                converted = stack.enter_context(
                    prepared.convert("RGBA" if has_alpha else "RGB")
                )
                fitted = self._resize_image(converted, profile, stack)

                save_kwargs: dict = {
                    "format": "WEBP",
                    "quality": profile.webp_quality,
                    "method": 4,
                    "icc_profile": output_icc,
                }
                output = BytesIO()
                fitted.save(output, **save_kwargs)
                return _NormalizedImage(
                    data=output.getvalue(),
                    width=fitted.width,
                    height=fitted.height,
                    is_animated=False,
                )
        except ImageMirrorValidationError:
            raise
        except (
            PILImage.DecompressionBombWarning,
            PILImage.DecompressionBombError,
        ) as exc:
            raise ImageMirrorValidationError(
                "Image exceeds safe decoding limit"
            ) from exc
        except Exception as exc:
            raise ImageMirrorValidationError("Failed to process image") from exc


class _MirrorStore:
    MAX_MANAGED_URL_LENGTH = 500

    def __init__(self, *, storage: Storage | None = None):
        self._storage = storage

    @property
    def storage(self) -> Storage:
        return self._storage or default_storage

    @classmethod
    def _managed_subpath(
        cls,
        url: str,
        *,
        prefixes: tuple[str, ...] = ("mirror",),
    ) -> tuple[str, str] | None:
        if (
            not url
            or len(url) > cls.MAX_MANAGED_URL_LENGTH
            or "?" in url
            or "#" in url
            or any(c.isspace() or ord(c) <= 0x20 or ord(c) == 0x7F for c in url)
        ):
            return None

        try:
            parsed = urlsplit(url)
            media_base = urlsplit(settings.MEDIA_URL.rstrip("/"))
        except ValueError:
            return None
        if "@" in parsed.netloc or (url.startswith("//") and not parsed.netloc):
            return None

        base_origins: list[tuple[str, str, str]] = [
            (media_base.scheme.lower(), media_base.netloc.lower(), media_base.path)
        ]
        s3_domain = getattr(settings, "S3_PUBLIC_DOMAIN", "")
        if s3_domain and "://" not in s3_domain:
            s3_domain = f"https://{s3_domain}"
        for origin in (settings.IMAGE_CDN_ORIGIN, s3_domain):
            try:
                base = urlsplit(origin)
            except ValueError:
                continue
            if base.scheme in {"http", "https"} and base.netloc:
                base_origins.append(
                    (base.scheme, base.netloc.lower(), base.path.rstrip("/"))
                )

        url_origin = (parsed.scheme.lower(), parsed.netloc.lower())
        for scheme, netloc, base_path in base_origins:
            if url_origin != (scheme, netloc):
                continue
            for kind in prefixes:
                prefix = f"{base_path}/{kind}/"
                if not parsed.path.startswith(prefix):
                    continue
                subpath = parsed.path.removeprefix(prefix)
                if all(
                    "\\" not in path
                    and not any(
                        segment in {"", ".", ".."} for segment in path.split("/")
                    )
                    for path in (subpath, unquote(subpath))
                ):
                    return kind, subpath
        return None

    @classmethod
    def is_managed_url(cls, url: str) -> bool:
        return cls._managed_subpath(url, prefixes=("mirror",)) is not None

    @classmethod
    def is_site_managed_url(cls, url: str) -> bool:
        return cls._managed_subpath(url, prefixes=("mirror", "images")) is not None

    @classmethod
    def extract_managed_checksum(cls, url: str) -> str | None:
        matched = cls._managed_subpath(url, prefixes=("mirror",))
        if matched is None:
            return None
        _, subpath = matched
        checksum_match = _CHECKSUM_PATH_RE.match(subpath)
        return checksum_match.group(1) if checksum_match else None

    def get_managed(self, url: str) -> MirroredImage | None:
        checksum = self.extract_managed_checksum(url)
        if not checksum:
            return None
        return MirroredImage.objects.filter(checksum=checksum).first()

    async def aget_managed(self, url: str) -> MirroredImage | None:
        checksum = self.extract_managed_checksum(url)
        if not checksum:
            return None
        return await MirroredImage.objects.filter(checksum=checksum).afirst()

    def _upload_to_storage(self, key: str, checksum: str, data: bytes) -> str:
        target_storage = self.storage
        try:
            if not target_storage.exists(key):
                content = ContentFile(data, name=f"{checksum}.webp")
                content.content_type = "image/webp"
                key = target_storage.save(key, content)
            return key
        except (StorageUnavailable, RateLimited) as exc:
            raise ImageMirrorRetryableError("Mirror storage unavailable") from exc
        except OSError as exc:
            raise ImageMirrorRetryableError("Failed to write image to storage") from exc

    def save(self, normalized: _NormalizedImage) -> MirroredImage:
        checksum = calculate_blake3_hash(normalized.data)
        key = f"mirror/{checksum[:2]}/{checksum[2:4]}/{checksum}.webp"

        if self._storage is None:
            existing = MirroredImage.objects.filter(checksum=checksum).first()
            if existing is not None:
                return existing

        key = self._upload_to_storage(key, checksum, normalized.data)
        defaults = {
            "file": key,
            "width": normalized.width,
            "height": normalized.height,
            "file_size": len(normalized.data),
            "is_animated": normalized.is_animated,
        }
        try:
            mirrored, _ = MirroredImage.objects.get_or_create(
                checksum=checksum,
                defaults=defaults,
            )
            return mirrored
        except IntegrityError:
            return MirroredImage.objects.get(checksum=checksum)

    async def asave(self, normalized: _NormalizedImage) -> MirroredImage:
        checksum = calculate_blake3_hash(normalized.data)
        key = f"mirror/{checksum[:2]}/{checksum[2:4]}/{checksum}.webp"

        if self._storage is None:
            existing = await MirroredImage.objects.filter(checksum=checksum).afirst()
            if existing is not None:
                return existing

        key = await asyncio.to_thread(
            self._upload_to_storage, key, checksum, normalized.data
        )
        defaults = {
            "file": key,
            "width": normalized.width,
            "height": normalized.height,
            "file_size": len(normalized.data),
            "is_animated": normalized.is_animated,
        }
        try:
            mirrored, _ = await MirroredImage.objects.aget_or_create(
                checksum=checksum,
                defaults=defaults,
            )
            return mirrored
        except IntegrityError:
            return await MirroredImage.objects.aget(checksum=checksum)


class ImageMirrorService:
    MAX_BYTES = _RemoteImageDownloader.MAX_BYTES
    MAX_MANAGED_URL_LENGTH = _MirrorStore.MAX_MANAGED_URL_LENGTH
    LOGIN_TIMEOUT = 2.5
    BACKGROUND_TIMEOUT = _RemoteImageDownloader.DEFAULT_TIMEOUT
    MAX_REDIRECTS = _RemoteImageDownloader.MAX_REDIRECTS

    def __init__(
        self,
        *,
        timeout: float = BACKGROUND_TIMEOUT,
        max_bytes: int | None = None,
        allow_http: bool = False,
        storage: Storage | None = None,
        resolver: HostResolver | None = None,
        transport: httpx2.BaseTransport | None = None,
        async_transport: httpx2.AsyncBaseTransport | None = None,
    ):
        self._max_bytes_override = max_bytes
        self._downloader = _RemoteImageDownloader(
            timeout=timeout,
            max_bytes=self.MAX_BYTES if max_bytes is None else max_bytes,
            allow_http=allow_http,
            resolver=resolver,
            transport=transport,
            async_transport=async_transport,
        )
        self._normalizer = _ImageNormalizer()
        self._store = _MirrorStore(storage=storage)

    @property
    def timeout(self) -> float:
        return self._downloader.timeout

    @property
    def storage(self) -> Storage:
        return self._store.storage

    @classmethod
    def is_managed_url(cls, url: str) -> bool:
        return _MirrorStore.is_managed_url(url)

    @classmethod
    def is_site_managed_url(cls, url: str) -> bool:
        return _MirrorStore.is_site_managed_url(url)

    def mirror(
        self,
        url: str,
        *,
        profile: MirrorProfile = COMMENT_IMAGE_PROFILE,
    ) -> MirroredImage:
        if self._store.is_managed_url(url):
            # exist img
            existing = self._store.get_managed(url)
            if existing is not None:
                return existing
            raise ImageMirrorValidationError("Managed mirror image not found")

        raw_bytes = self._downloader.download(
            url,
            max_bytes=(
                profile.max_bytes
                if self._max_bytes_override is None
                else self._max_bytes_override
            ),
        )
        normalized = self._normalizer.normalize(raw_bytes, profile)
        return self._store.save(normalized)

    async def amirror(
        self,
        url: str,
        *,
        profile: MirrorProfile = COMMENT_IMAGE_PROFILE,
    ) -> MirroredImage:
        if self._store.is_managed_url(url):
            existing = await self._store.aget_managed(url)
            if existing is not None:
                return existing
            raise ImageMirrorValidationError("Managed mirror image not found")

        raw_bytes = await self._downloader.adownload(
            url,
            max_bytes=(
                profile.max_bytes
                if self._max_bytes_override is None
                else self._max_bytes_override
            ),
        )
        normalized = await asyncio.to_thread(
            self._normalizer.normalize, raw_bytes, profile
        )
        return await self._store.asave(normalized)
