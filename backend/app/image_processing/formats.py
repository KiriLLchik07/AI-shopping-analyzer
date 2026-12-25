import warnings
from io import BytesIO

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

from backend.app.core.config import image_settings
from backend.app.core.exceptions import InvalidReceiptImageError

register_heif_opener(
    decode_threads=1, thumbnails=False, depth_images=False, aux_images=False
)

HEIF_EXTENSIONS = (".heic", ".heif")


def open_receipt_image(data: bytes) -> Image.Image:
    """Открывает изображение чека по содержимому."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        return Image.open(BytesIO(data), formats=list(image_settings.formats))


def validate_receipt_image(image: Image.Image) -> None:
    """Проверяет размеры и число кадров до декодирования снимка."""
    if image.width * image.height > image_settings.max_pixels:
        raise InvalidReceiptImageError(
            f"Image must not exceed {image_settings.max_pixels} pixels"
        )
    if getattr(image, "n_frames", 1) != 1:
        raise InvalidReceiptImageError(
            "Animated and multi-frame images are not supported"
        )


def render_receipt_preview(data: bytes) -> bytes:
    """Создаёт совместимый с браузером JPEG без метаданных исходника."""
    try:
        with open_receipt_image(data) as image:
            validate_receipt_image(image)
            with (
                ImageOps.exif_transpose(image) as oriented,
                oriented.convert("RGB") as rgb,
            ):
                rgb.thumbnail((2400, 2400), Image.Resampling.LANCZOS)
                rgb.info.clear()
                with BytesIO() as output:
                    rgb.save(output, format="JPEG", quality=90)
                    return output.getvalue()
    except (
        OSError,
        SyntaxError,
        ValueError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as error:
        raise InvalidReceiptImageError(
            "File is not a valid image or is corrupted"
        ) from error
