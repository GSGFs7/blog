from pathlib import Path

from django.conf import settings
from django.core.checks import Error, Tags, Warning, register


def _paths_overlap(path_a: Path, path_b: Path) -> bool:
    resolved_a = path_a.resolve()
    resolved_b = path_b.resolve()
    return (
        resolved_a == resolved_b
        or resolved_a.is_relative_to(resolved_b)
        or resolved_b.is_relative_to(resolved_a)
    )


@register(Tags.security)
def check_private_media_settings(app_configs, **kwargs):
    errors = []
    if settings.USE_S3:
        public_bucket = getattr(settings, "S3_BUCKET_NAME", "")
        private_bucket = getattr(settings, "S3_PRIVATE_BUCKET_NAME", "")
        if private_bucket and public_bucket and private_bucket == public_bucket:
            errors.append(
                Error(
                    "S3_PRIVATE_BUCKET_NAME must not be the same as S3_BUCKET_NAME.",
                    id="moments.E001",
                )
            )
    else:
        media_root = Path(settings.MEDIA_ROOT)
        private_root = Path(settings.PRIVATE_MEDIA_ROOT)
        if _paths_overlap(private_root, media_root):
            errors.append(
                Error(
                    "PRIVATE_MEDIA_ROOT must be outside MEDIA_ROOT to prevent "
                    "serving private images via /media/.",
                    id="moments.E002",
                )
            )
    return errors


@register(Tags.security, deploy=True)
def check_private_media_deploy_settings(app_configs, **kwargs):
    warnings = []
    if (
        not settings.DEBUG
        and settings.USE_S3
        and not getattr(settings, "S3_PRIVATE_BUCKET_NAME", "")
    ):
        warnings.append(
            Warning(
                "S3_PRIVATE_BUCKET_NAME is not configured while USE_S3 is enabled; "
                "private moment media uploads and reads will fail until it is set.",
                id="moments.W001",
            )
        )
    return warnings
