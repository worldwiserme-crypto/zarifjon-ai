"""
Preview: DOCX -> PDF -> PNG -> "NAMUNA" watermark (JPEG).
Og'ir ish subprocess'da bajariladi; asyncio.to_thread + Semaphore bilan chaqiriladi.

Ikki imkoniyat:
  generate_preview(docx)          -> faqat namuna rasmlari (obektivka uchun, eskicha)
  render_pdf_and_preview(docx)    -> (asl PDF baytlari, namuna rasmlari) — ustav oqimi uchun
"""
import asyncio
import io
import logging
import math
import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger(__name__)

WATERMARK_TEXT = "NAMUNA"
WATERMARK_COLOR = (220, 50, 50, 90)
DPI = 110                      # preview uchun yetarli; 200 dpi RAM ni 4x ko'paytirardi (Railway OOM)
LO_TIMEOUT = 120               # LibreOffice birinchi ishga tushishda sekin bo'ladi
_semaphore = asyncio.Semaphore(2)

_FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]


def _soffice_bin() -> str:
    return shutil.which("soffice") or shutil.which("libreoffice") or "soffice"


def _docx_to_pdf_file(docx_path: str, tmp_dir: str) -> str:
    """DOCX -> PDF (tmp_dir ichida). PDF yo'lini qaytaradi."""
    # Har chaqiruv uchun alohida LibreOffice profili — parallel ishlaganda
    # umumiy profil qulflanib, jarayon osilib qolmasligi uchun
    profile_dir = os.path.join(tmp_dir, f"lo_{uuid.uuid4().hex[:8]}")
    cmd = [
        _soffice_bin(),
        f"-env:UserInstallation=file://{profile_dir}",
        "--headless", "--norestore", "--nolockcheck",
        "--convert-to", "pdf", "--outdir", tmp_dir, docx_path,
    ]
    res = subprocess.run(cmd, capture_output=True, timeout=LO_TIMEOUT)
    pdf_path = os.path.join(tmp_dir, Path(docx_path).stem + ".pdf")
    if res.returncode != 0 or not os.path.exists(pdf_path):
        raise RuntimeError(
            f"LibreOffice xatosi (code={res.returncode}): "
            f"{res.stderr.decode(errors='ignore')[:500]}"
        )
    return pdf_path


def _pdf_to_pngs(pdf_path: str, tmp_dir: str, dpi: int = DPI) -> list[bytes]:
    subprocess.run(
        ["pdftoppm", "-png", "-r", str(dpi), pdf_path, os.path.join(tmp_dir, "page")],
        capture_output=True, timeout=60, check=True,
    )
    files = sorted(Path(tmp_dir).glob("page-*.png"))
    if not files:
        raise FileNotFoundError("Rasmlar yaratilmadi")
    return [f.read_bytes() for f in files]


def _convert_docx_to_images(docx_path: str, dpi: int = DPI) -> list[bytes]:
    with tempfile.TemporaryDirectory(prefix="obj_preview_") as tmp_dir:
        pdf_path = _docx_to_pdf_file(docx_path, tmp_dir)
        return _pdf_to_pngs(pdf_path, tmp_dir, dpi)


def _load_font(size: int):
    for path in _FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size)
        except (IOError, OSError):
            continue
    return ImageFont.load_default()


def _add_watermark(image_bytes: bytes) -> bytes:
    img = Image.open(io.BytesIO(image_bytes)).convert("RGBA")
    w, h = img.size

    font = _load_font(max(w // 11, 40))
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    bbox = probe.textbbox((0, 0), WATERMARK_TEXT, font=font)
    text_w, text_h = bbox[2] - bbox[0], bbox[3] - bbox[1]

    side = int(math.hypot(w, h)) + 10
    layer = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    step_x, step_y = text_w + 140, text_h + 260
    for y in range(0, side, step_y):
        for x in range(0, side, step_x):
            d.text((x, y), WATERMARK_TEXT, fill=WATERMARK_COLOR, font=font)

    layer = layer.rotate(35, resample=Image.BICUBIC)
    left, top = (side - w) // 2, (side - h) // 2
    layer = layer.crop((left, top, left + w, top + h))

    out = Image.alpha_composite(img, layer).convert("RGB")
    buf = io.BytesIO()
    out.save(buf, format="JPEG", quality=85, optimize=True)
    return buf.getvalue()


def _generate_preview_sync(docx_path: str) -> list[bytes]:
    return [_add_watermark(b) for b in _convert_docx_to_images(docx_path)]


def _pdf_and_preview_sync(docx_path: str) -> tuple[bytes, list[bytes]]:
    """Bitta LibreOffice ishga tushirish bilan ham asl PDF, ham namuna rasmlari."""
    with tempfile.TemporaryDirectory(prefix="obj_pdf_") as tmp_dir:
        pdf_path = _docx_to_pdf_file(docx_path, tmp_dir)
        pdf_bytes = Path(pdf_path).read_bytes()
        pngs = _pdf_to_pngs(pdf_path, tmp_dir)
        return pdf_bytes, [_add_watermark(b) for b in pngs]


async def generate_preview(docx_path: str) -> list[bytes]:
    """Event loop ni bloklamaydi; bir vaqtda ko'pi bilan 2 ta konvertatsiya."""
    async with _semaphore:
        try:
            return await asyncio.to_thread(_generate_preview_sync, docx_path)
        except Exception as e:
            logger.error(f"Preview yaratishda xato: {e}", exc_info=True)
            raise


async def render_pdf_and_preview(docx_path: str) -> tuple[bytes, list[bytes]]:
    """(asl PDF baytlari, watermarkli namuna rasmlari). Event loop ni bloklamaydi."""
    async with _semaphore:
        try:
            return await asyncio.to_thread(_pdf_and_preview_sync, docx_path)
        except Exception as e:
            logger.error(f"PDF/preview yaratishda xato: {e}", exc_info=True)
            raise
