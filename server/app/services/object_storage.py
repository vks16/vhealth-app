"""S3-compatible object storage for payment-proof screenshots.

Works with Cloudflare R2, AWS S3 or any S3 API: only OBJECT_STORAGE_ENDPOINT differs (blank = AWS).
Disabled until bucket and keys are set; the "I have paid" form then asks for details only.
Files are never served from our domains: admins open a short-lived signed URL on the storage host.
"""
from __future__ import annotations

from functools import lru_cache

from app.core.config import get_settings
from app.core.errors import VhealthError

MAX_PROOF_BYTES = 5 * 1024 * 1024
# Magic bytes -> (extension, content type). The browser's content type isn't trusted.
_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "png", "image/png"),
    (b"\xff\xd8\xff", "jpg", "image/jpeg"),
    (b"%PDF-", "pdf", "application/pdf"),
)


def enabled() -> bool:
    """Whether bucket and keys are set (screenshots are then required with "I have paid")."""
    s = get_settings()
    return bool(s.object_storage_bucket and s.object_storage_access_key_id and s.object_storage_secret_access_key)


@lru_cache(maxsize=1)
def _client():
    """The boto3 S3 client for the configured endpoint (created once)."""
    import boto3

    s = get_settings()
    return boto3.client(
        "s3",
        endpoint_url=s.object_storage_endpoint or None,
        region_name=s.object_storage_region or "auto",
        aws_access_key_id=s.object_storage_access_key_id,
        aws_secret_access_key=s.object_storage_secret_access_key,
    )


def sniff(data: bytes) -> tuple[str, str]:
    """(extension, content type) for an accepted proof file, else 422."""
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    for magic, ext, ctype in _SIGNATURES:
        if data.startswith(magic):
            return ext, ctype
    raise VhealthError(422, "invalid_file", "Upload a PNG, JPEG or WebP screenshot, or a PDF receipt")


def put(key: str, data: bytes, content_type: str) -> None:
    """Store a file under ``key``. Raises VhealthError(502, "upload_failed") if storage can't be reached."""
    try:
        _client().put_object(Bucket=get_settings().object_storage_bucket, Key=key, Body=data, ContentType=content_type)
    except Exception as exc:  # network or credentials; the customer can retry
        raise VhealthError(502, "upload_failed", "Couldn't store the screenshot. Try again in a minute.") from exc


def signed_url(key: str, content_type: str, expires_seconds: int = 300) -> str:
    """A short-lived link on the storage host (another origin), with the type we sniffed at upload."""
    return _client().generate_presigned_url(
        "get_object",
        Params={"Bucket": get_settings().object_storage_bucket, "Key": key,
                "ResponseContentType": content_type, "ResponseContentDisposition": "inline"},
        ExpiresIn=expires_seconds,
    )
