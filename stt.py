"""Ovozni matnga aylantirish (STT): OpenAI Audio API (gpt-transcribe).

Telegram ovozi OGG/Opus formatida keladi. OpenAI hujjatidagi qo'llab-quvvatlanadigan
formatlar ro'yxatida OGG yo'q, shuning uchun ffmpeg bilan WAV (16 kHz, mono) ga o'giriladi.

Provayderni almashtirish uchun faqat transcribe() ichini o'zgartirish kifoya."""
import asyncio
import logging
import os
import tempfile

import aiohttp

from config import (
    OPENAI_API_KEY, STT_MODEL, STT_BASE_URL, STT_LANGUAGES, STT_USE_HINTS,
)

logger = logging.getLogger(__name__)

# Maslahatlar: tanish so'zlarni to'g'ri yozishga yordam beradi. Majburiy emas.
HINT_PROMPT = ("O'zbek tilida (lotin yozuvida) MChJ ustav fondini oshirish haqida gapirilyapti: "
               "MChJ, ustav fondi, ta'sischi, direktor, qaror raqami, so'm, million.")
HINT_KEYWORDS = ["MChJ", "ustav fondi", "ta'sischi", "JShShIR", "so'm", "million"]


class STTError(Exception):
    """Foydalanuvchiga ko'rsatish mumkin bo'lgan xato matni bilan."""


async def to_wav(raw: bytes) -> bytes:
    """Telegram OGG/Opus -> WAV 16 kHz mono (ffmpeg orqali)."""
    def _run() -> bytes:
        import subprocess
        with tempfile.TemporaryDirectory(prefix="stt_") as td:
            src, dst = os.path.join(td, "in.bin"), os.path.join(td, "out.wav")
            with open(src, "wb") as f:
                f.write(raw)
            res = subprocess.run(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", src,
                 "-ac", "1", "-ar", "16000", dst],
                capture_output=True, timeout=30)
            if res.returncode != 0 or not os.path.exists(dst):
                raise STTError("Ovozni o'qib bo'lmadi (format noto'g'ri).")
            with open(dst, "rb") as f:
                return f.read()
    try:
        return await asyncio.to_thread(_run)
    except FileNotFoundError:
        raise STTError("Serverda ffmpeg o'rnatilmagan.")
    except Exception as e:
        if isinstance(e, STTError):
            raise
        logger.error(f"ffmpeg xatosi: {e}")
        raise STTError("Ovozni qayta ishlab bo'lmadi.")


def _form(wav: bytes, with_languages: bool, with_hints: bool) -> aiohttp.FormData:
    fd = aiohttp.FormData()
    fd.add_field("file", wav, filename="voice.wav", content_type="audio/wav")
    fd.add_field("model", STT_MODEL)
    if with_hints:
        fd.add_field("prompt", HINT_PROMPT)
        for kw in HINT_KEYWORDS:
            fd.add_field("keywords[]", kw)
    if with_languages:
        for lang in STT_LANGUAGES:
            fd.add_field("languages[]", lang)
    return fd


async def transcribe(wav: bytes) -> tuple[str, list[str]]:
    """(matn, aniqlangan tillar) qaytaradi.
    Agar OpenAI ba'zi maslahat maydonlarini rad etsa (400), ularsiz qayta urinadi."""
    if not OPENAI_API_KEY:
        raise STTError("OPENAI_API_KEY sozlanmagan.")

    has_lang, hints = bool(STT_LANGUAGES), STT_USE_HINTS
    # Avval hammasi bilan; 400 bo'lsa — kamchilikni ajratish uchun: tilsiz, maslahatsiz, ikkalasisiz
    attempts = [(has_lang, hints), (False, hints), (has_lang, False), (False, False)]
    seen, ladder = set(), []
    for a in attempts:                      # takrorlarni olib tashlash
        if a not in seen:
            seen.add(a); ladder.append(a)

    headers = {"Authorization": f"Bearer {OPENAI_API_KEY}"}
    timeout = aiohttp.ClientTimeout(total=60)
    last_400 = ""
    async with aiohttp.ClientSession(timeout=timeout) as session:
        for with_lang, with_hints in ladder:
            try:
                async with session.post(f"{STT_BASE_URL}/audio/transcriptions", headers=headers,
                                        data=_form(wav, with_lang, with_hints)) as resp:
                    body = await resp.text()
                    if resp.status == 200:
                        import json
                        data = json.loads(body)
                        langs = [l.get("code", "") for l in (data.get("languages") or []) if isinstance(l, dict)]
                        return (data.get("text") or "").strip(), langs
                    low = body.lower()
                    if resp.status == 402 or "insufficient_quota" in low or "credit_balance_exhausted" in low \
                            or "billing" in low and resp.status in (400, 429):
                        logger.error(f"STT: OpenAI hisobida mablag' tugagan ({resp.status}): {body[:200]}")
                        raise STTError("OpenAI hisobida mablag' tugadi. platform.openai.com → Billing orqali to'ldiring.")
                    if resp.status == 400:
                        last_400 = body[:300]
                        logger.warning(f"STT 400 (lang={with_lang}, hints={with_hints}): {last_400}")
                        continue
                    if resp.status in (401, 403):
                        logger.error(f"STT avtorizatsiya xatosi {resp.status}")
                        raise STTError("OpenAI kaliti qabul qilinmadi yoki hisobda mablag' yo'q.")
                    if resp.status == 429:
                        raise STTError("OpenAI limiti to'ldi. Birozdan so'ng urinib ko'ring.")
                    logger.error(f"STT xatosi {resp.status}: {body[:300]}")
                    raise STTError("Ovozni matnga aylantirishda xatolik.")
            except asyncio.TimeoutError:
                raise STTError("Ovozni matnga aylantirish vaqti tugadi.")
            except aiohttp.ClientError as e:
                logger.error(f"STT tarmoq xatosi: {e}")
                raise STTError("OpenAI bilan aloqa o'rnatib bo'lmadi.")
    raise STTError(f"OpenAI so'rovni rad etdi: {last_400[:150]}")


async def transcribe_telegram_voice(raw: bytes) -> tuple[str, list[str]]:
    wav = await to_wav(raw)
    return await transcribe(wav)
