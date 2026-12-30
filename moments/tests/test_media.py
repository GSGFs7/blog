import asyncio
import shutil
import tempfile
import uuid
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from asgiref.sync import sync_to_async
from django.core.exceptions import SuspiciousFileOperation
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from django.http import JsonResponse, StreamingHttpResponse
from django.test import (
    AsyncClient,
    RequestFactory,
    TransactionTestCase,
    override_settings,
)
from PIL import Image as PILImage

from api.models import Guest, OAuthIdentity, OAuthProvider
from api.services.oauth_session import OAUTH_IDENTITY_SESSION_KEY
from core.middleware import HeadersMiddleware
from core.r2 import ObjectMetadata, ObjectNotFound, ObjectPutResult
from media_service.models import Image, ImageResource
from moments.models import PrivateImage
from moments.services import PrivateImageService
from moments.storage import (
    AsyncPrivateStream,
    LocalPrivateMediaStorage,
    PrivateObjectNotFound,
    R2PrivateMediaStorage,
    normalize_private_key,
)

TEST_STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}


def _make_png_bytes(size=(64, 48), color=(30, 120, 220)) -> bytes:
    buf = BytesIO()
    PILImage.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_with_exif_bytes(orientation: int = 6) -> bytes:
    buf = BytesIO()
    img = PILImage.new("RGB", (60, 40), (200, 50, 50))
    exif = img.getexif()
    exif[0x0112] = orientation
    exif[0x010F] = "CameraMakeSecret"
    img.save(buf, format="JPEG", exif=exif)
    return buf.getvalue()


@override_settings(SECURE_SSL_REDIRECT=False)
class MomentMediaEndpointTest(TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.base_dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base_dir, ignore_errors=True)
        self.media_root = self.base_dir / "media"
        self.private_media_root = self.base_dir / "private_media"

        self.settings_override = override_settings(
            USE_S3=False,
            MEDIA_ROOT=self.media_root,
            PRIVATE_MEDIA_ROOT=self.private_media_root,
            STORAGES=TEST_STORAGES,
        )
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)

        self.process_image_patch = patch("media_service.signals.process_image.delay")
        self.mock_process_image = self.process_image_patch.start()
        self.addCleanup(self.process_image_patch.stop)

        self.provider = OAuthProvider.objects.create(
            provider_key="github",
            name="GitHub",
            client_id="cid",
            client_secret="csec",
            authorization_url="https://github.example/authorize",
            token_url="https://github.example/token",
            userinfo_url="https://github.example/user",
        )
        self.admin_guest = Guest.objects.create(
            name="Admin",
            email="admin@example.com",
            is_admin=True,
        )
        self.admin_identity = OAuthIdentity.objects.create(
            guest=self.admin_guest,
            provider=self.provider,
            user_id="admin-1",
        )
        self.visitor_guest = Guest.objects.create(
            name="Visitor",
            email="visitor@example.com",
            is_admin=False,
        )
        self.visitor_identity = OAuthIdentity.objects.create(
            guest=self.visitor_guest,
            provider=self.provider,
            user_id="visitor-1",
        )

    async def _client_for_identity(
        self,
        identity: OAuthIdentity | None,
        *,
        enforce_csrf: bool = True,
    ) -> tuple[AsyncClient, str]:
        client = AsyncClient(enforce_csrf_checks=enforce_csrf)
        if identity is not None:
            session = await client.asession()
            session[OAUTH_IDENTITY_SESSION_KEY] = identity.pk
            await session.asave()
            me = await client.get("/api/auth/oauth/me")
            self.assertEqual(me.status_code, 200)
            csrf_token = client.cookies["csrftoken"].value
            return client, csrf_token
        return client, ""

    async def test_upload_requires_csrf_and_admin(self):
        # Unauthenticated with CSRF disabled -> 401
        anon_client = AsyncClient(enforce_csrf_checks=False)
        resp = await anon_client.post(
            "/api/moments/images",
            {
                "file": SimpleUploadedFile("a.png", _make_png_bytes(), "image/png"),
                "visibility": "private",
            },
        )
        self.assertEqual(resp.status_code, 401)

        # Admin without CSRF token -> 403
        admin_client, _ = await self._client_for_identity(self.admin_identity)
        resp = await admin_client.post(
            "/api/moments/images",
            {
                "file": SimpleUploadedFile("a.png", _make_png_bytes(), "image/png"),
                "visibility": "private",
            },
        )
        self.assertEqual(resp.status_code, 403)

        # Non-admin OAuth guest with valid CSRF -> 403
        visitor_client, visitor_csrf = await self._client_for_identity(
            self.visitor_identity
        )
        resp = await visitor_client.post(
            "/api/moments/images",
            {
                "file": SimpleUploadedFile("a.png", _make_png_bytes(), "image/png"),
                "visibility": "private",
            },
            headers={"X-CSRFToken": visitor_csrf},
        )
        self.assertEqual(resp.status_code, 403)

    async def test_private_upload_and_streaming_proxy_isolation(self):
        admin_client, csrf_token = await self._client_for_identity(self.admin_identity)
        raw_jpeg = _make_jpeg_with_exif_bytes(orientation=6)

        resp = await admin_client.post(
            "/api/moments/images",
            {
                "file": SimpleUploadedFile("photo.jpg", raw_jpeg, "image/jpeg"),
                "visibility": "private",
                "alt_text": "Private shot",
            },
            headers={"X-CSRFToken": csrf_token},
        )
        self.assertEqual(resp.status_code, 201)
        payload = resp.json()
        self.assertEqual(payload["visibility"], "private")
        self.assertIsNone(payload["image_id"])
        self.assertTrue(payload["url"].startswith("/api/moments/media/private/"))
        # Rotated 60x40 with orientation=6 -> 40x60
        self.assertEqual(payload["width"], 40)
        self.assertEqual(payload["height"], 60)
        self.assertEqual(payload["mime_type"], "image/jpeg")

        # No public ImageResource or Media file created
        self.assertEqual(await ImageResource.objects.acount(), 0)
        self.assertEqual(await Image.objects.acount(), 0)
        self.mock_process_image.assert_not_called()

        private_image = await PrivateImage.objects.aget(
            uid=payload["private_image_uid"]
        )
        stored_path = self.private_media_root / private_image.storage_key
        self.assertTrue(stored_path.is_file())
        self.assertFalse(
            stored_path.resolve().is_relative_to(self.media_root.resolve())
        )

        # Anonymous and non-admin cannot read private image
        anon_client = AsyncClient()
        anon_resp = await anon_client.get(payload["url"])
        self.assertEqual(anon_resp.status_code, 401)

        visitor_client, _ = await self._client_for_identity(self.visitor_identity)
        visitor_resp = await visitor_client.get(payload["url"])
        self.assertEqual(visitor_resp.status_code, 403)

        # Admin streams image with expected headers and stripped EXIF
        stream_resp = await admin_client.get(payload["url"])
        self.assertEqual(stream_resp.status_code, 200)
        self.assertEqual(stream_resp["Cache-Control"], "private, no-cache")
        self.assertEqual(
            stream_resp["Cloudflare-CDN-Cache-Control"], "private, no-store"
        )
        self.assertEqual(stream_resp["X-Page-Cache"], "private")
        self.assertEqual(stream_resp["X-Content-Type-Options"], "nosniff")
        self.assertEqual(stream_resp["ETag"], private_image.http_etag)
        self.assertEqual(stream_resp["Content-Type"], "image/jpeg")
        self.assertEqual(stream_resp["Vary"], "Cookie")

        chunks = [chunk async for chunk in stream_resp.streaming_content]
        body = b"".join(chunks)
        self.assertEqual(body, stored_path.read_bytes())
        self.assertNotIn(b"CameraMakeSecret", body)

        # If-None-Match -> 304 with consistent cache policy
        not_modified = await admin_client.get(
            payload["url"],
            headers={"If-None-Match": private_image.http_etag},
        )
        self.assertEqual(not_modified.status_code, 304)
        self.assertEqual(not_modified["ETag"], private_image.http_etag)
        self.assertEqual(not_modified["Cache-Control"], "private, no-cache")
        self.assertEqual(
            not_modified["Cloudflare-CDN-Cache-Control"], "private, no-store"
        )
        self.assertEqual(not_modified["X-Page-Cache"], "private")
        self.assertEqual(not_modified["Vary"], "Cookie")
        self.assertEqual(not_modified["X-Content-Type-Options"], "nosniff")

        # Revoking admin takes effect immediately even on conditional revalidation
        self.admin_guest.is_admin = False
        await self.admin_guest.asave(update_fields=["is_admin"])
        revoked_resp = await admin_client.get(
            payload["url"],
            headers={"If-None-Match": private_image.http_etag},
        )
        self.assertEqual(revoked_resp.status_code, 403)
        self.admin_guest.is_admin = True
        await self.admin_guest.asave(update_fields=["is_admin"])

        # Missing UID -> 404
        missing_resp = await admin_client.get(
            f"/api/moments/media/private/{uuid.uuid4()}"
        )
        self.assertEqual(missing_resp.status_code, 404)

    async def test_no_cross_visibility_deduplication_and_private_dedup(self):
        admin_client, csrf_token = await self._client_for_identity(self.admin_identity)
        png_bytes = _make_png_bytes()

        # Upload public first
        pub_resp = await admin_client.post(
            "/api/moments/images",
            {
                "file": SimpleUploadedFile("same.png", png_bytes, "image/png"),
                "visibility": "public",
                "alt_text": "Public copy",
            },
            headers={"X-CSRFToken": csrf_token},
        )
        self.assertEqual(pub_resp.status_code, 201)
        pub_payload = pub_resp.json()
        self.assertEqual(pub_payload["visibility"], "public")
        self.assertIsNotNone(pub_payload["image_id"])
        self.assertIsNone(pub_payload["private_image_uid"])
        self.assertEqual(await ImageResource.objects.acount(), 1)
        self.assertEqual(await PrivateImage.objects.acount(), 0)

        # Upload identical bytes as private -> isolated PrivateImage created
        priv_resp1 = await admin_client.post(
            "/api/moments/images",
            {
                "file": SimpleUploadedFile("same.png", png_bytes, "image/png"),
                "visibility": "private",
            },
            headers={"X-CSRFToken": csrf_token},
        )
        self.assertEqual(priv_resp1.status_code, 201)
        self.assertEqual(await PrivateImage.objects.acount(), 1)

        # Upload identical bytes as private again -> deduped within private bucket
        priv_resp2 = await admin_client.post(
            "/api/moments/images",
            {
                "file": SimpleUploadedFile("same-copy.png", png_bytes, "image/png"),
                "visibility": "private",
            },
            headers={"X-CSRFToken": csrf_token},
        )
        self.assertEqual(priv_resp2.status_code, 201)
        self.assertEqual(await PrivateImage.objects.acount(), 1)
        self.assertEqual(
            priv_resp1.json()["private_image_uid"],
            priv_resp2.json()["private_image_uid"],
        )

    async def test_rejects_disallowed_mime_type(self):
        admin_client, csrf_token = await self._client_for_identity(self.admin_identity)
        resp = await admin_client.post(
            "/api/moments/images",
            {
                "file": SimpleUploadedFile("bad.svg", b"<svg></svg>", "image/svg+xml"),
                "visibility": "private",
            },
            headers={"X-CSRFToken": csrf_token},
        )
        self.assertEqual(resp.status_code, 400)

    async def test_r2_private_storage_streaming_and_cleanup(self):
        png_bytes = _make_png_bytes()

        class FakeBody:
            def __init__(self, payload: bytes):
                self.payload = payload
                self.metadata = ObjectMetadata(
                    key="private/images/aa/bb/test.png",
                    size=len(payload),
                    etag='"r2-etag"',
                )
                self.closed = False

            async def aiter_bytes(self, chunk_size=65536):
                yield self.payload[:16]
                yield self.payload[16:]

            async def aclose(self):
                self.closed = True

        fake_body = FakeBody(png_bytes)
        fake_client = MagicMock()
        fake_client.__aenter__ = AsyncMock(return_value=fake_client)
        fake_client.__aexit__ = AsyncMock(return_value=None)
        fake_client.aclose = AsyncMock()
        fake_client.put = AsyncMock(
            return_value=ObjectPutResult(
                key="private/images/aa/bb/test.png", etag='"r2-etag"'
            )
        )
        fake_client.get = AsyncMock(return_value=fake_body)

        storage = R2PrivateMediaStorage(
            bucket_name="moments-private",
            endpoint_url="https://account.r2.cloudflarestorage.com",
            access_key="ak",
            secret_key="sk",
        )

        with (
            override_settings(S3_BUCKET_NAME="moments-public"),
            patch("moments.storage.AsyncR2Client", return_value=fake_client),
        ):
            etag = await storage.aput(
                "private/images/aa/bb/test.png",
                png_bytes,
                content_type="image/png",
            )
            self.assertEqual(etag, '"r2-etag"')

            stream = await storage.aopen_stream("private/images/aa/bb/test.png")
            data = b"".join([chunk async for chunk in stream.aiter_bytes()])
            self.assertEqual(data, png_bytes)
            self.assertTrue(fake_body.closed)
            fake_client.aclose.assert_awaited_once()

            fake_client.get = AsyncMock(side_effect=ObjectNotFound("missing"))
            with self.assertRaises(PrivateObjectNotFound):
                await storage.aopen_stream("private/images/aa/bb/missing.png")

    def test_private_key_traversal_rejected(self):
        storage = LocalPrivateMediaStorage(root=self.private_media_root)
        for bad_key in ("../secret.png", "/etc/passwd", "a/../../b.png", ""):
            with self.assertRaises(SuspiciousFileOperation):
                normalize_private_key(bad_key)
            with self.assertRaises(SuspiciousFileOperation):
                storage._resolve_path(bad_key)

    async def test_public_upload_uses_inspected_extension_and_mime(self):
        admin_client, csrf_token = await self._client_for_identity(self.admin_identity)
        png_bytes = _make_png_bytes()

        resp = await admin_client.post(
            "/api/moments/images",
            {
                "file": SimpleUploadedFile("disguised.jpg", png_bytes, "image/jpeg"),
                "visibility": "public",
            },
            headers={"X-CSRFToken": csrf_token},
        )
        self.assertEqual(resp.status_code, 201)
        payload = resp.json()
        self.assertEqual(payload["mime_type"], "image/png")
        self.assertEqual(payload["original_name"], "disguised.jpg")
        img = await Image.objects.select_related("resource").aget(
            id=payload["image_id"]
        )
        self.assertTrue(img.resource.file.name.endswith(".png"))

    async def test_upload_rejects_alt_text_over_255_chars(self):
        admin_client, csrf_token = await self._client_for_identity(self.admin_identity)
        png_bytes = _make_png_bytes()
        too_long = "x" * 256

        for visibility in ("private", "public"):
            resp = await admin_client.post(
                "/api/moments/images",
                {
                    "file": SimpleUploadedFile("a.png", png_bytes, "image/png"),
                    "visibility": visibility,
                    "alt_text": too_long,
                },
                headers={"X-CSRFToken": csrf_token},
            )
            self.assertEqual(resp.status_code, 422)

    async def test_failed_competing_upload_retains_committed_private_object(self):
        png_bytes = _make_png_bytes()
        first, created = await PrivateImageService.aupload_image(
            BytesIO(png_bytes),
            "first.png",
            uploader=self.admin_guest,
        )
        self.assertTrue(created)
        stored_path = self.private_media_root / first.storage_key
        self.assertTrue(stored_path.is_file())

        # Simulate a concurrent uploader that saw no DB row, wrote the same key,
        # and then encountered a non-IntegrityError DB failure.
        with (
            patch.object(
                PrivateImage.objects,
                "filter",
                return_value=MagicMock(afirst=AsyncMock(return_value=None)),
            ),
            patch.object(
                PrivateImage.objects,
                "acreate",
                new=AsyncMock(side_effect=RuntimeError("db connection lost")),
            ),
        ):
            with self.assertRaises(RuntimeError):
                await PrivateImageService.aupload_image(
                    BytesIO(png_bytes),
                    "competing.png",
                    uploader=self.admin_guest,
                )

        # Shared object owned by the committed record must still exist
        self.assertTrue(stored_path.is_file())

    async def test_non_checksum_integrity_error_is_preserved(self):
        png_bytes = _make_png_bytes()
        with patch.object(
            PrivateImage.objects,
            "acreate",
            new=AsyncMock(side_effect=IntegrityError("fk violation")),
        ):
            with self.assertRaises(IntegrityError):
                await PrivateImageService.aupload_image(
                    BytesIO(png_bytes),
                    "err.png",
                    uploader=self.admin_guest,
                )

    async def test_stream_closes_across_normal_interrupted_and_unstarted_paths(self):
        # 1. Normal completion
        close_normal = AsyncMock()

        async def _chunks_normal():
            yield b"a"
            yield b"b"

        stream_normal = AsyncPrivateStream(_chunks_normal, close_callback=close_normal)
        resp_normal = StreamingHttpResponse(stream_normal, content_type="image/png")
        data = b"".join([chunk async for chunk in resp_normal.streaming_content])
        resp_normal.close()
        self.assertEqual(data, b"ab")
        close_normal.assert_awaited_once()

        # 2. Interrupted iteration
        close_interrupted = AsyncMock()

        async def _chunks_interrupted():
            yield b"first"
            yield b"second"

        stream_interrupted = AsyncPrivateStream(
            _chunks_interrupted, close_callback=close_interrupted
        )
        resp_interrupted = StreamingHttpResponse(
            stream_interrupted, content_type="image/png"
        )
        gen = resp_interrupted.streaming_content
        first = await anext(gen)
        self.assertEqual(first, b"first")
        await gen.aclose()
        resp_interrupted.close()
        await asyncio.sleep(0)
        close_interrupted.assert_awaited_once()

        # 3. Unstarted StreamingHttpResponse closed before iteration
        close_unstarted = AsyncMock()

        async def _chunks_unstarted():
            yield b"never-read"

        stream_unstarted = AsyncPrivateStream(
            _chunks_unstarted, close_callback=close_unstarted
        )
        resp_unstarted = StreamingHttpResponse(
            stream_unstarted, content_type="image/png"
        )
        resp_unstarted.close()
        await asyncio.sleep(0)
        close_unstarted.assert_awaited_once()

        # 4. ASGI worker-thread close via sync_to_async runs on owning event loop
        owner_loop = asyncio.get_running_loop()
        done_future = owner_loop.create_future()
        owner_loop.call_later(0.01, done_future.set_result, None)
        closed_on_owner: list[bool] = []

        async def _close_asgi():
            closed_on_owner.append(asyncio.get_running_loop() is owner_loop)
            await done_future

        async def _chunks_asgi():
            yield b"asgi"

        stream_asgi = AsyncPrivateStream(_chunks_asgi, close_callback=_close_asgi)
        resp_asgi = StreamingHttpResponse(stream_asgi, content_type="image/png")
        await sync_to_async(resp_asgi.close)()
        self.assertEqual(closed_on_owner, [True])

    def test_headers_middleware_keeps_default_no_store_for_regular_api(self):
        factory = RequestFactory()
        response = JsonResponse({"ok": True})
        response.headers["Cache-Control"] = "private, max-age=3600"
        middleware = HeadersMiddleware(lambda req: response)

        result = middleware(factory.get("/api/regular"))

        self.assertEqual(result.headers["Cache-Control"], "private, no-store")
        self.assertEqual(
            result.headers["Cloudflare-CDN-Cache-Control"], "private, no-store"
        )
