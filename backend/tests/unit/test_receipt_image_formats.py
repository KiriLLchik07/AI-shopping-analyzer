from io import BytesIO

import pytest
from PIL import Image

from backend.app.core.config import image_settings
from backend.app.core.exceptions import InvalidReceiptImageError, UploadTooLargeError
from backend.app.services.receipt.receipt_upload_service import ReceiptUploadService


def image_bytes(format: str, *, orientation: int = 1, multiple: bool = False) -> bytes:
    with Image.new("RGB", (72, 48), "white") as image, BytesIO() as output:
        image.getexif()[274] = orientation
        image.save(
            output,
            format=format,
            exif=image.getexif().tobytes(),
            save_all=multiple,
            append_images=[image] if multiple else [],
        )
        return output.getvalue()


@pytest.mark.parametrize(
    ("format", "extension", "mime"),
    [
        ("HEIF", "heif", "image/heif"),
        ("JPEG", "jpg", "image/jpeg"),
        ("PNG", "png", "image/png"),
        ("WEBP", "webp", "image/webp"),
    ],
)
def test_upload_validates_image_by_content(format, extension, mime):
    assert ReceiptUploadService._validate_image(image_bytes(format)) == (
        extension,
        mime,
    )


def test_heif_preview_applies_orientation_and_discards_exif():
    with BytesIO(image_bytes("HEIF", orientation=6)) as source:
        preview = ReceiptUploadService.preview(source)
    with Image.open(BytesIO(preview)) as image:
        assert image.format == "JPEG"
        assert image.size == (48, 72)
        assert not image.getexif()


def test_preview_rejects_multiple_heif_images():
    data = image_bytes("HEIF", multiple=True)
    with pytest.raises(InvalidReceiptImageError, match="multi-frame"):
        ReceiptUploadService._validate_image(data)
    with pytest.raises(InvalidReceiptImageError, match="multi-frame"):
        ReceiptUploadService.preview(BytesIO(data))


def test_heif_limits_apply_before_preview_decode(monkeypatch):
    data = image_bytes("HEIF")
    monkeypatch.setattr(image_settings, "max_pixels", 72 * 48 - 1)
    with pytest.raises(InvalidReceiptImageError, match="pixels"):
        ReceiptUploadService.preview(BytesIO(data))


@pytest.mark.parametrize("data", [b"", b"not an image", b"\x00\x00\x00\x18ftypheic"])
def test_preview_rejects_invalid_data(data):
    with pytest.raises(InvalidReceiptImageError):
        ReceiptUploadService.preview(BytesIO(data))


def test_upload_byte_limit_accepts_boundary_and_rejects_one_more_byte():
    limit = image_settings.max_upload_bytes
    with BytesIO(b"\x00" * limit) as source:
        assert len(ReceiptUploadService._read_file(source)) == limit
        source.write(b"\x00")
        with pytest.raises(UploadTooLargeError):
            ReceiptUploadService._read_file(source)
