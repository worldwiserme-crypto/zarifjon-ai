"""AI qatlami: ovozli yoki matnli xabardan ma'lumot ajratish.

1-BOSQICH (hozir): faqat ADMIN uchun ovozni matnga aylantirish sinovi.
Admin ovozli xabar yuboradi, bot "men eshitgan matn"ni qaytaradi. Shu bilan
o'zbekcha tanish sifatini haqiqiy ovozlarda baholaymiz."""
import html
import logging
import time
from datetime import date

from aiogram import Router, F, Bot
from aiogram.types import Message

from admin_panel import IsAdmin
from config import MAX_VOICE_SECONDS, AI_DAILY_LIMIT, STT_MODEL
from stt import STTError, transcribe_telegram_voice

logger = logging.getLogger(__name__)
ai_router = Router(name="ai")

_usage: dict[int, tuple[date, int]] = {}


def check_limit(tg_id: int) -> bool:
    """Kunlik limit: True — ruxsat bor (hisoblagich oshiriladi)."""
    today = date.today()
    d, n = _usage.get(tg_id, (today, 0))
    if d != today:
        d, n = today, 0
    if n >= AI_DAILY_LIMIT:
        return False
    _usage[tg_id] = (d, n + 1)
    return True


@ai_router.message(F.voice, IsAdmin())
async def stt_test(message: Message, bot: Bot):
    voice = message.voice
    if voice.duration and voice.duration > MAX_VOICE_SECONDS:
        await message.answer(f"<b>Ovoz juda uzun</b>\n\n{MAX_VOICE_SECONDS} soniyagacha yuboring.")
        return
    if not check_limit(message.from_user.id):
        await message.answer("<b>Bugungi limit tugadi.</b>")
        return

    status = await message.answer("🎧 Eshityapman...")
    t0 = time.time()
    try:
        buf = await bot.download(voice)
        text, langs = await transcribe_telegram_voice(buf.read())
    except STTError as e:
        await status.edit_text(f"<b>Xatolik</b>\n\n{html.escape(str(e))}")
        return
    except Exception as e:
        logger.error(f"STT sinov xatosi: {e}", exc_info=True)
        await status.edit_text("<b>Kutilmagan xatolik.</b> Loglarni tekshiring.")
        return

    dt = time.time() - t0
    shown = html.escape(text) if text else "<i>(matn bo'sh)</i>"
    await status.edit_text(
        f"🎧 <b>Men eshitdim:</b>\n\n{shown}\n\n"
        f"<i>Model: {html.escape(STT_MODEL)} · til: {html.escape(', '.join(langs) or '—')} · "
        f"{voice.duration or 0} s ovoz · {dt:.1f} s</i>")
