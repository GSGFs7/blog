import asyncio
import os
import posixpath
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Protocol

from django.conf import settings
from django.core.exceptions import SuspiciousFileOperation
from django.core.files.utils import validate_file_name

from core.r2 import AsyncR2Client, ObjectNotFound, ObjectStoreError


class PrivateStorageError(Exception):
    pass


class PrivateObjectNotFound(PrivateStorageError):
    pass


class PrivateStorageUnavailable(PrivateStorageError):
    pass


class PrivateStorageNotConfigured(PrivateStorageUnavailable):
    pass


_BACKGROUND_CLOSERS: set[asyncio.Task[None]] = set()


class AsyncPrivateStream:
    def __init__(
        self,
        iterator_factory: Callable[[], AsyncIterator[bytes]],
        *,
        close_callback: Callable[[], Awaitable[None]],
        sync_close_callback: Callable[[], None] | None = None,
        size: int | None = None,
        etag: str | None = None,
    ):
        self._iterator_factory = iterator_factory
        self._close_callback = close_callback
        self._sync_close_callback = sync_close_callback
        self._closed = False
        try:
            self._owner_loop: asyncio.AbstractEventLoop | None = (
                asyncio.get_running_loop()
            )
        except RuntimeError:
            self._owner_loop = None
        self.size = size
        self.etag = etag

    async def aclose(self) -> None:
        if not self._closed:
            self._closed = True
            await self._close_callback()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._sync_close_callback is not None:
            self._sync_close_callback()
            return
        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None

        if current_loop is not None and (
            self._owner_loop is None or current_loop is self._owner_loop
        ):
            task = current_loop.create_task(self._close_callback())
            _BACKGROUND_CLOSERS.add(task)
            task.add_done_callback(_BACKGROUND_CLOSERS.discard)
            return

        if self._owner_loop is not None and self._owner_loop.is_running():
            future = asyncio.run_coroutine_threadsafe(
                self._close_callback(),
                self._owner_loop,
            )
            future.result(timeout=5)
            return

        asyncio.run(self._close_callback())

    async def aiter_bytes(self) -> AsyncIterator[bytes]:
        try:
            async for chunk in self._iterator_factory():
                yield chunk
        finally:
            await self.aclose()

    def __aiter__(self) -> AsyncIterator[bytes]:
        return self.aiter_bytes()


class AsyncPrivateMediaStorage(Protocol):
    async def aput(self, key: str, data: bytes, *, content_type: str) -> str: ...

    async def aexists(self, key: str) -> bool: ...

    async def adelete(self, key: str) -> None: ...

    async def aread_bytes(self, key: str) -> bytes: ...

    async def aopen_stream(
        self,
        key: str,
        *,
        chunk_size: int = 64 * 1024,
    ) -> AsyncPrivateStream: ...


def normalize_private_key(key: str) -> str:
    key = str(key).replace("\\", "/")
    if not key or key.startswith("/") or ".." in key.split("/"):
        raise SuspiciousFileOperation(f"Invalid private media key: {key}")
    normalized = posixpath.normpath(key)
    if normalized in {"", "."} or normalized.startswith("/"):
        raise SuspiciousFileOperation(f"Invalid private media key: {key}")
    validate_file_name(normalized, allow_relative_path=True)
    return normalized


class LocalPrivateMediaStorage:
    def __init__(self, root: Path | str | None = None):
        self.root = Path(
            settings.PRIVATE_MEDIA_ROOT if root is None else root
        ).resolve()

    def _resolve_path(self, key: str) -> Path:
        normalized = normalize_private_key(key)
        resolved = (self.root / normalized).resolve()
        if not resolved.is_relative_to(self.root):
            raise SuspiciousFileOperation(
                f"Private media path escapes root directory: {key}"
            )
        return resolved

    def _write_sync(self, key: str, data: bytes) -> None:
        target = self._resolve_path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_path = tempfile.mkstemp(dir=target.parent)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            os.replace(temp_path, target)
        except Exception:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
            raise

    async def aput(self, key: str, data: bytes, *, content_type: str) -> str:
        try:
            await asyncio.to_thread(self._write_sync, key, data)
        except OSError as exc:
            raise PrivateStorageUnavailable(
                "Failed to write private media file"
            ) from exc
        return ""

    async def aexists(self, key: str) -> bool:
        target = self._resolve_path(key)
        return await asyncio.to_thread(target.is_file)

    async def adelete(self, key: str) -> None:
        target = self._resolve_path(key)

        def _unlink():
            try:
                target.unlink()
            except FileNotFoundError:
                pass

        try:
            await asyncio.to_thread(_unlink)
        except OSError as exc:
            raise PrivateStorageUnavailable(
                "Failed to delete private media file"
            ) from exc

    async def aread_bytes(self, key: str) -> bytes:
        target = self._resolve_path(key)
        try:
            return await asyncio.to_thread(target.read_bytes)
        except FileNotFoundError as exc:
            raise PrivateObjectNotFound(key) from exc
        except OSError as exc:
            raise PrivateStorageUnavailable(
                "Failed to read private media file"
            ) from exc

    async def aopen_stream(
        self,
        key: str,
        *,
        chunk_size: int = 64 * 1024,
    ) -> AsyncPrivateStream:
        target = self._resolve_path(key)

        def _open():
            handle = target.open("rb")
            size = os.fstat(handle.fileno()).st_size
            return handle, size

        try:
            handle, size = await asyncio.to_thread(_open)
        except FileNotFoundError as exc:
            raise PrivateObjectNotFound(key) from exc
        except OSError as exc:
            raise PrivateStorageUnavailable(
                "Failed to open private media file"
            ) from exc

        async def _close() -> None:
            await asyncio.to_thread(handle.close)

        async def _chunks() -> AsyncIterator[bytes]:
            while True:
                chunk = await asyncio.to_thread(handle.read, chunk_size)
                if not chunk:
                    break
                yield chunk

        return AsyncPrivateStream(
            _chunks,
            close_callback=_close,
            sync_close_callback=handle.close,
            size=size,
        )


class R2PrivateMediaStorage:
    def __init__(
        self,
        *,
        bucket_name: str | None = None,
        endpoint_url: str | None = None,
        access_key: str | None = None,
        secret_key: str | None = None,
        timeout: float = 30.0,
        max_retries: int = 2,
    ):
        self.bucket_name = (
            getattr(settings, "S3_PRIVATE_BUCKET_NAME", "")
            if bucket_name is None
            else bucket_name
        )
        self.endpoint_url = (
            getattr(settings, "S3_ENDPOINT_URL", "")
            if endpoint_url is None
            else endpoint_url
        ).rstrip("/")
        self.access_key = (
            getattr(settings, "S3_ACCESS_KEY_ID", "")
            if access_key is None
            else access_key
        )
        self.secret_key = (
            getattr(settings, "S3_SECRET_ACCESS_KEY", "")
            if secret_key is None
            else secret_key
        )
        self.timeout = timeout
        self.max_retries = max_retries

    def _create_client(self) -> AsyncR2Client:
        if not all(
            [self.bucket_name, self.endpoint_url, self.access_key, self.secret_key]
        ):
            raise PrivateStorageNotConfigured(
                "Private R2 storage is not fully configured"
            )
        public_bucket = getattr(settings, "S3_BUCKET_NAME", "")
        if public_bucket and self.bucket_name == public_bucket:
            raise PrivateStorageNotConfigured(
                "Private R2 bucket must not be the same as the public bucket"
            )
        return AsyncR2Client(
            endpoint=self.endpoint_url,
            access_key=self.access_key,
            secret_key=self.secret_key,
            bucket=self.bucket_name,
            timeout=self.timeout,
            max_retries=self.max_retries,
        )

    async def aput(self, key: str, data: bytes, *, content_type: str) -> str:
        normalized = normalize_private_key(key)
        try:
            async with self._create_client() as client:
                result = await client.put(
                    normalized,
                    data,
                    content_type=content_type,
                    content_length=len(data),
                    cache_control="private, no-cache",
                )
                return result.etag or ""
        except PrivateStorageError:
            raise
        except ObjectStoreError as exc:
            raise PrivateStorageUnavailable("Private R2 PUT failed") from exc

    async def aexists(self, key: str) -> bool:
        normalized = normalize_private_key(key)
        try:
            async with self._create_client() as client:
                await client.stat(normalized)
                return True
        except ObjectNotFound:
            return False
        except PrivateStorageError:
            raise
        except ObjectStoreError as exc:
            raise PrivateStorageUnavailable("Private R2 STAT failed") from exc

    async def adelete(self, key: str) -> None:
        normalized = normalize_private_key(key)
        try:
            async with self._create_client() as client:
                await client.delete(normalized)
        except ObjectNotFound:
            return
        except PrivateStorageError:
            raise
        except ObjectStoreError as exc:
            raise PrivateStorageUnavailable("Private R2 DELETE failed") from exc

    async def aread_bytes(self, key: str) -> bytes:
        normalized = normalize_private_key(key)
        try:
            async with self._create_client() as client:
                async with await client.get(normalized) as body:
                    return await body.read()
        except ObjectNotFound as exc:
            raise PrivateObjectNotFound(normalized) from exc
        except PrivateStorageError:
            raise
        except ObjectStoreError as exc:
            raise PrivateStorageUnavailable("Private R2 GET failed") from exc

    async def aopen_stream(
        self,
        key: str,
        *,
        chunk_size: int = 64 * 1024,
    ) -> AsyncPrivateStream:
        normalized = normalize_private_key(key)
        client = self._create_client()
        try:
            body = await client.get(normalized)
        except ObjectNotFound as exc:
            await client.aclose()
            raise PrivateObjectNotFound(normalized) from exc
        except ObjectStoreError as exc:
            await client.aclose()
            raise PrivateStorageUnavailable("Private R2 GET failed") from exc
        except BaseException:
            await client.aclose()
            raise

        async def _close() -> None:
            try:
                await body.aclose()
            finally:
                await client.aclose()

        async def _chunks() -> AsyncIterator[bytes]:
            async for chunk in body.aiter_bytes(chunk_size=chunk_size):
                yield chunk

        return AsyncPrivateStream(
            _chunks,
            close_callback=_close,
            size=body.metadata.size,
            etag=body.metadata.etag,
        )


def get_private_media_storage() -> AsyncPrivateMediaStorage:
    if settings.USE_S3:
        return R2PrivateMediaStorage()
    return LocalPrivateMediaStorage()
