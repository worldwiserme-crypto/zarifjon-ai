"""AI yordamchi: ovozli yoki matnli xabar -> faktlar -> qoralama -> oldindan to'ldirilgan forma.

Oqim:  ovoz (STT) yoki matn -> maxfiy raqamlar yashiriladi -> AI maydonlarni ajratadi ->
kod tekshiradi, birlashtiradi va hisoblaydi -> bot yetishmaganini so'raydi ->
foydalanuvchi pasport/JShShIR'ni FORMADA kiritadi (chatda emas)."""
import html
import logging
from datetime import date

from aiogram import Router, F, Bot
from aiogram.filters import StateFilter
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo,
)

import drafts
import facts
from admin_panel import IsAdmin
from config import WEBHOOK_HOST, MAX_VOICE_SECONDS, AI_DAILY_LIMIT, AI_PUBLIC
from database import list_entities
from docgen import clean_text
from extract import extract, ExtractError
from stt import STTError, transcribe_telegram_voice

logger = logging.getLogger(__name__)
ai_router = Router(name="ai")

_usage: dict[int, tuple[date, int]] = {}
MIN_TEXT_LEN = 6

HELP = ("<b>AI yordamchi</b>\n\nOddiy matn yoki ovozli xabar bilan ayting, masalan:\n"
        "<i>«GRAND BUILD ustav fondini 10 milliondan 50 milliongacha oshiryapmiz, "
        "qaror 5-raqamli, direktor Karimov Rustam Xasanovich»</i>\n\n"
        "Pasport va JShShIR kabi maxfiy ma'lumotlarni aytmang: ularni formada kiritasiz.")
UNSUPPORTED = ("<b>Bu amal hozircha qo'llab-quvvatlanmaydi</b>\n\nHozir faqat <b>MChJ ustav fondini "
               "oshirish</b> hujjatlarini tayyorlayman. Boshqa amallar keyin qo'shiladi.")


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


async def _allowed(message: Message, bot: Bot) -> bool:
    if AI_PUBLIC:
        return True
    try:
        return bool(await IsAdmin()(message, bot))
    except Exception:
        return False


def _keyboard(show_form: bool) -> InlineKeyboardMarkup:
    rows = []
    if show_form:
        rows.append([InlineKeyboardButton(text="✅ Formani ochish (to'ldirilgan)",
                                          web_app=WebAppInfo(url=f"{WEBHOOK_HOST}/ustav?draft=1"))])
    rows.append([InlineKeyboardButton(text="🗑 Qayta boshlash", callback_data="ai_reset")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


_ENTITY_KEYS = ("hudud", "direktor_fio", "stir", "yuridik_manzil", "kadastr_raqami",
                "asosiy_faoliyat", "qoshimcha_faoliyat")


async def _match_entity(uid: int, d: dict) -> None:
    """Gapdagi korxona nomiga mos saqlangan korxonani topib, qoralamaga biriktiradi.
    Saqlangan korxonadan to'ldirilgan, lekin foydalanuvchi aytmagan qiymatlar nom o'zgarsa tozalanadi."""
    name = d["facts"].get("korxona_nomi")
    if not name or d.get("entity_for") == name:
        return
    for k in d.get("from_entity", ()):
        d["facts"].pop(k, None)
    d["from_entity"] = set()
    d["entity"], d["entity_for"] = None, name
    ent = facts.match_entity(name, await list_entities(uid, limit=20))
    if not ent:
        return
    data = dict(ent.data or {})
    data["stir"] = ent.stir or data.get("stir")
    d["entity"] = data
    canon = data.get("korxona_nomi") or ent.name
    d["facts"]["korxona_nomi"] = canon
    d["entity_for"] = canon
    for k in _ENTITY_KEYS:                      # foydalanuvchi o'zi aytganini bosib ketmaymiz
        val = data.get(k)
        if val and not d["facts"].get(k):
            d["facts"][k] = val
            d["from_entity"].add(k)


def _missing_text(critical: list[str]) -> str:
    names = []
    for k in critical:
        names.append({"eski_fond": "amaldagi ustav fondi",
                      "hissa": "qo'shimcha hissa yoki yangi ustav fondi"}.get(k, facts.LABELS[k].lower()))
    return ", ".join(names)


async def process_text(message: Message, text: str, heard: str | None = None) -> None:
    """Matnni (yozilgan yoki ovozdan o'girilgan) qayta ishlaydi va javob beradi."""
    uid = message.from_user.id
    text = clean_text(text, 1000)
    red, had_secret = facts.redact(text)
    draft = drafts.get(uid)
    known = {k: v for k, v in (draft["facts"] if draft else {}).items() if v is not None}

    try:
        obj = await extract(red, known, date.today())
    except ExtractError as e:
        await message.answer(f"<b>Xatolik</b>\n\n{html.escape(str(e))}")
        return

    new, notes = facts.sanitize(obj, red)
    intent = obj.get("intent")
    about_fund = any(k in new for k in ("eski_fond", "yangi_fond", "hissa"))
    if not draft and intent == "boshqa_amal":
        await message.answer(UNSUPPORTED)
        return
    if not new or (not draft and intent != "ustav_oshirish" and not about_fund):
        extra = ("\n\n⚠️ " + "\n⚠️ ".join(html.escape(n) for n in notes)) if notes else ""
        await message.answer(HELP + extra)
        return

    d = drafts.get_or_new(uid)
    changed = facts.merge(d["facts"], new)
    d.setdefault("from_entity", set()).difference_update(changed)
    drafts.touch(uid)
    await _match_entity(uid, d)

    view = facts.build_view(d["facts"])
    critical, extra_missing = facts.missing(view)
    ready = facts.is_ready(view)

    parts = []
    if heard:
        parts.append(f"🎧 <i>Men eshitdim:</i> «{html.escape(heard)}»\n")
    if had_secret:
        parts.append("⚠️ Pasport/JShShIR raqamlarini chatda aytmang. Ular yashirildi va hech qayerga yuborilmadi. "
                     "Ularni formada kiritasiz.\n")
    parts.append("📋 <b>Tushunganlarim:</b>\n" + facts.render_summary(view, bool(d.get("entity"))))
    if view["conflict"]:
        parts.append(f"\n⚠️ {html.escape(view['conflict'])}")
    for n in notes:
        parts.append(f"\n⚠️ {html.escape(n)}")

    if critical:
        parts.append(f"\n❓ <b>Yetishmaydi:</b> {html.escape(_missing_text(critical))}.")
    elif ready:
        parts.append("\n✅ <b>Asosiy ma'lumotlar tayyor.</b>")
        if extra_missing:
            parts.append("Xohlasangiz, hozir ayting: " + html.escape(", ".join(
                facts.LABELS[k].lower() for k in extra_missing)) + ". Yoki formada to'ldirasiz.")
        parts.append("Pasport, JShShIR va manzilni formada kiritasiz.")
    await message.answer("\n".join(parts), reply_markup=_keyboard(ready))


@ai_router.message(StateFilter(None), F.voice)
async def on_voice(message: Message, bot: Bot):
    if not await _allowed(message, bot):
        await message.answer("<b>AI yordamchi hozircha sinov rejimida.</b>\n\nHujjatni /start orqali forma bilan tayyorlang.")
        return
    voice = message.voice
    if voice.duration and voice.duration > MAX_VOICE_SECONDS:
        await message.answer(f"<b>Ovoz juda uzun</b>\n\n{MAX_VOICE_SECONDS} soniyagacha yuboring.")
        return
    if not check_limit(message.from_user.id):
        await message.answer("<b>Bugungi AI limiti tugadi.</b>\n\nErtaga yana urinib ko'ring yoki formadan foydalaning.")
        return

    status = await message.answer("🎧 Eshityapman...")
    try:
        buf = await bot.download(voice)
        text, _langs = await transcribe_telegram_voice(buf.read())
    except STTError as e:
        await status.edit_text(f"<b>Xatolik</b>\n\n{html.escape(str(e))}")
        return
    except Exception as e:
        logger.error(f"Ovoz xatosi: {e}", exc_info=True)
        await status.edit_text("<b>Kutilmagan xatolik.</b> Qayta urinib ko'ring.")
        return
    if not text:
        await status.edit_text("<b>Ovozdan matn chiqmadi.</b>\n\nIltimos, aniqroq va sekinroq gapiring.")
        return
    try:
        await status.delete()
    except Exception:
        pass
    await process_text(message, text, heard=text)


@ai_router.message(StateFilter(None), F.text, ~F.text.startswith("/"))
async def on_text(message: Message, bot: Bot):
    if not await _allowed(message, bot):
        return                              # sinov rejimida oddiy matnga jim turamiz (eski xulq)
    text = clean_text(message.text, 1000)
    if len(text) < MIN_TEXT_LEN:
        await message.answer(HELP)
        return
    if not check_limit(message.from_user.id):
        await message.answer("<b>Bugungi AI limiti tugadi.</b>\n\nErtaga yana urinib ko'ring yoki formadan foydalaning.")
        return
    await process_text(message, text)


@ai_router.callback_query(F.data == "ai_reset")
async def ai_reset(callback: CallbackQuery):
    drafts.clear(callback.from_user.id)
    await callback.answer("Qayta boshlandi")
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await callback.message.answer("🗑 Qoralama o'chirildi. Yangidan ayting yoki yozing.")
