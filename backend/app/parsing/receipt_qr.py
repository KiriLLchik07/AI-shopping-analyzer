import re
from datetime import datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qsl

from PIL import Image
from pydantic import ValidationError

from backend.app.schemas.parsing import FiscalReceiptQr


def parse_fiscal_qr(text: str) -> FiscalReceiptQr | None:
    """Разбирает реквизиты кассового QR без перехода по ссылкам."""
    if len(text) > 512 or not re.fullmatch(r"[a-z0-9T.=&]+", text):
        return None
    try:
        pairs = parse_qsl(text, strict_parsing=True, max_num_fields=6)
        fields = dict(pairs)
        if len(pairs) != 6 or fields.keys() != {"t", "s", "fn", "i", "fp", "n"}:
            return None
        stamp = fields["t"]
        if not re.fullmatch(r"[0-9]{8}T(?:[0-9]{4}|[0-9]{6})", stamp):
            return None
        if not re.fullmatch(r"[0-9]{1,10}\.[0-9]{2}", fields["s"]):
            return None
        qr = FiscalReceiptQr(
            purchase_datetime=datetime.fromisoformat(stamp),
            has_seconds=len(stamp) == 15,
            total_amount=Decimal(fields["s"]),
            drive=fields["fn"],
            document=fields["i"],
            sign=fields["fp"],
            operation=fields["n"],
        )
        return (
            qr
            if 0 < int(qr.document) <= 2**32 - 1 and int(qr.sign) <= 2**32 - 1
            else None
        )
    except (ValueError, ValidationError):
        return None


def read_fiscal_qr(image: bytes, weights: Path) -> FiscalReceiptQr | None:
    """Ищет однозначный фискальный QR через ZXing и локальный WeChat QRCode."""
    import zxingcpp

    with Image.open(BytesIO(image)) as source, source.convert("L") as gray:
        try:
            codes = zxingcpp.read_barcodes(gray, formats=zxingcpp.BarcodeFormat.QRCode)
            fiscal = {
                qr for code in codes if (qr := parse_fiscal_qr(code.text)) is not None
            }
        except (ValueError, RuntimeError):
            fiscal = set()
        paths = tuple(
            weights / name
            for name in (
                "detect.prototxt",
                "detect.caffemodel",
                "sr.prototxt",
                "sr.caffemodel",
            )
        )
        if not fiscal and all(path.is_file() for path in paths):
            import cv2
            import numpy as np

            try:
                detector = cv2.wechat_qrcode_WeChatQRCode(
                    *(str(path) for path in paths)
                )
                decoded, _ = detector.detectAndDecode(np.asarray(gray))
                fiscal = {
                    qr for text in decoded if (qr := parse_fiscal_qr(text)) is not None
                }
            except (cv2.error, UnicodeDecodeError):
                return None
        return fiscal.pop() if len(fiscal) == 1 else None
