"""Ustav fondini oshirish (MChJ, yagona ishtirokchi):
WebApp forma -> tekshiruv -> namuna (watermark) -> to'lov -> PDF + Word.

Maxfiy ma'lumot (pasport, JShShIR, manzil) bazaga YOZILMAYDI. U faqat tayyor hujjat
ichida, xotirada (pending) turadi va to'lovdan keyin yoki 2 soatdan so'ng o'chadi."""
import asyncio
import html
import logging
import os
import re
import tempfile
from datetime import datetime

from aiohttp import web
from aiogram import Router, F
from aiogram.enums import ParseMode
from aiogram.types import (
    CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup,
    BufferedInputFile, InputMediaPhoto,
)

import drafts
from config import (
    BOT_TOKEN, DOC_PRICE, USTAV_PRICE, TEMPLATES_DIR, PENDING_TTL_SECONDS,
    MAX_PDF_BYTES, stars_for_price,
)
from database import (
    get_or_create_user, get_user, deduct_balance, refund_balance, save_document,
    save_entity, list_entities, create_case, set_case_status,
)
from docgen import ValidationError, from_webapp, validate, entity_data, render_package, fmt_sum
from facts import form_prefill
from preview import render_pdf_and_preview
from security import validate_init_data

logger = logging.getLogger(__name__)
ustav_router = Router(name="ustav")

HTML_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ustav.html")

_bot = None
pending: dict[int, dict] = {}          # to'lov kutayotgan paketlar (xotirada)
_busy: set[int] = set()
_tasks: set[asyncio.Task] = set()


def setup(bot) -> None:
    global _bot
    _bot = bot


def _template_path(filename: str) -> str:
    """Shablonni avval templates/ papkasidan, topilmasa loyiha ildizidan qidiradi.
    Topilmasa — mavjud .docx fayllar ro'yxati bilan aniq xato beradi."""
    base = os.path.dirname(os.path.abspath(__file__))
    for p in (os.path.join(TEMPLATES_DIR, filename), os.path.join(base, filename)):
        if os.path.isfile(p):
            return p
    found = []
    for root, _dirs, files in os.walk(base):
        found += [os.path.relpath(os.path.join(root, f), base) for f in files if f.lower().endswith(".docx")]
    raise FileNotFoundError(
        f"Shablon topilmadi: {filename}. Qidirilgan joylar: templates/ va ildiz. "
        f"Loyihadagi .docx fayllar: {found or 'yo`q'}")


def _price_text(n: int) -> str:
    return f"{n:,}".replace(",", " ") + " so'm"


def _safe(name: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n\t«»]+', "_", name or "").strip(" _.")
    return s[:60] or "hujjat"


# ══════════ WEB: forma, saqlangan korxonalar, yuborish ══════════

async def serve_ustav(request: web.Request):
    with open(HTML_PATH, "r", encoding="utf-8") as f:
        text = f.read()
    return web.Response(text=text, content_type="text/html", headers={"Cache-Control": "no-store"})


async def api_entities(request: web.Request):
    uid = validate_init_data(request.headers.get("X-Init-Data", ""), BOT_TOKEN)
    if not uid:
        return web.json_response({"ok": False, "items": []}, status=403)
    items = await list_entities(uid, limit=20)
    return web.json_response({"ok": True, "items": [
        {"id": e.id, "name": e.name, "stir": e.stir, "data": e.data} for e in items]})


async def api_draft(request: web.Request):
    """Suhbatdan yig'ilgan qoralama (maxfiy maydonlarsiz) — forma oldindan to'ldiriladi."""
    uid = validate_init_data(request.headers.get("X-Init-Data", ""), BOT_TOKEN)
    if not uid:
        return web.json_response({"ok": False, "data": None}, status=403)
    d = drafts.get(uid)
    return web.json_response({"ok": True, "data": form_prefill(d) if d else None})


async def submit_ustav(request: web.Request):
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Noto'g'ri so'rov"}, status=400)

    # tg_id ni mijoz yuborganiga ishonmaymiz — Telegram imzosidan olamiz
    tg_id = validate_init_data(str(body.get("initData", "")), BOT_TOKEN)
    if not tg_id:
        return web.json_response(
            {"ok": False, "error": "Avtorizatsiya xatosi. Ilovani bot ichidagi tugma orqali oching."},
            status=403)

    try:
        data = from_webapp(body.get("data"))
        errors = validate(data)
    except ValidationError as e:
        errors = [str(e)]
    if errors:
        return web.json_response({"ok": False, "error": "; ".join(errors)})

    if tg_id in _busy:
        return web.json_response({"ok": False, "error": "Oldingi hujjat hali tayyorlanmoqda. Biroz kuting."})

    _busy.add(tg_id)
    drafts.clear(tg_id)                    # forma yuborildi — suhbat qoralamasi endi kerak emas
    task = asyncio.create_task(_process(tg_id, data))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return web.json_response({"ok": True})


def register_routes(app: web.Application) -> None:
    app.router.add_get("/ustav", serve_ustav)
    app.router.add_get("/api/entities", api_entities)
    app.router.add_get("/api/draft", api_draft)
    app.router.add_post("/submit_ustav", submit_ustav)


# ══════════ HUJJATLARNI TAYYORLASH VA NAMUNA ══════════

def _pay_keyboard(balance: int, price: int) -> InlineKeyboardMarkup:
    if balance >= price:
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"✓ Hisobdan to'lash · {_price_text(price)}", callback_data="ustav_pay")],
            [InlineKeyboardButton(text="✕ Bekor qilish", callback_data="ustav_cancel")],
        ])
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"💳 Karta · {_price_text(price)}", callback_data="p2p_pay"),
         InlineKeyboardButton(text=f"⭐ Stars · {stars_for_price(price)}", callback_data="topup_stars")],
        [InlineKeyboardButton(text="✕ Bekor qilish", callback_data="ustav_cancel")],
    ])


async def _process(tg_id: int, data: dict):
    loading = None
    try:
        # Log: faqat korxona nomi. Pasport/JShShIR loglanmaydi.
        logger.info("Ustav submit: tg_id=%s korxona=%s", tg_id, data.get("korxona_nomi"))
        loading = await _bot.send_message(
            tg_id, "<b>Hujjatlar tayyorlanmoqda...</b>\n\nQaror va ustav yaratilmoqda, "
                   "namuna tayyorlanmoqda. Bir necha soniya kuting.")

        with tempfile.TemporaryDirectory(prefix="ustav_") as tmp:
            q_path, u_path = await asyncio.to_thread(
                render_package, data,
                _template_path("qaror_shablon.docx"),
                _template_path("ustav_shablon.docx"), tmp)
            q_pdf, q_imgs = await render_pdf_and_preview(q_path)
            u_pdf, u_imgs = await render_pdf_and_preview(u_path)
            with open(q_path, "rb") as f:
                q_docx = f.read()
            with open(u_path, "rb") as f:
                u_docx = f.read()

        if len(q_pdf) > MAX_PDF_BYTES or len(u_pdf) > MAX_PDF_BYTES:
            raise RuntimeError("PDF 10 MB dan katta chiqdi")

        ent = await save_entity(tg_id, data["stir"], data["korxona_nomi"], entity_data(data))
        case = await create_case(
            tg_id, "ustav_oshirish", USTAV_PRICE, entity_id=ent.id if ent else None,
            meta={"korxona": data["korxona_nomi"], "eski_fond": data["eski_fond"], "hissa": data["hissa"]})

        user = await get_or_create_user(tg_id)
        if not user:
            raise RuntimeError("Foydalanuvchini bazadan olib bo'lmadi")

        safe = _safe(data["korxona_nomi"])
        pending[tg_id] = {
            "kind": "ustav", "price": USTAV_PRICE, "created_at": datetime.now(),
            "case_id": case.id if case else None,
            "korxona": data["korxona_nomi"],
            "yangi": fmt_sum(data["eski_fond"] + data["hissa"]),
            "files": [   # (fayl nomi, baytlar, arxivdagi nomi) — avval PDF, keyin Word
                (f"Qaror_{safe}.pdf", q_pdf, "Qaror (PDF)"),
                (f"Ustav_{safe}.pdf", u_pdf, "Ustav (PDF)"),
                (f"Qaror_{safe}.docx", q_docx, "Qaror (Word)"),
                (f"Ustav_{safe}.docx", u_docx, "Ustav (Word)"),
            ],
        }

        try:
            await _bot.delete_message(tg_id, loading.message_id)
        except Exception:
            pass
        loading = None

        imgs = []
        if q_imgs:
            imgs.append(q_imgs[0])
        if u_imgs:
            imgs.append(u_imgs[1] if len(u_imgs) > 1 else u_imgs[0])   # 1-sahifa titul varag'i

        caption = (
            f"<b>Namuna tayyor!</b>\n\n«{html.escape(data['korxona_nomi'])}»: qaror va yangi tahrirdagi ustav.\n"
            f"Yangi ustav fondi: <b>{fmt_sum(data['eski_fond'] + data['hissa'])} so'm</b>\n\n"
            "⚠️ Bu <b>standart ustav</b> shabloni. Korxonangizning amaldagi ustavida maxsus bandlar "
            "bo'lsa, ular bu yerda yo'q. Topshirishdan oldin solishtiring.")
        kb = _pay_keyboard(user.balance, USTAV_PRICE)
        if imgs:
            media = [InputMediaPhoto(media=BufferedInputFile(img, filename=f"namuna_{i + 1}.jpg"),
                                     caption=caption if i == 0 else None,
                                     parse_mode=ParseMode.HTML if i == 0 else None)
                     for i, img in enumerate(imgs)]
            await _bot.send_media_group(tg_id, media=media)
            await _bot.send_message(
                tg_id, f"Yakuniy PDF va Word fayllarni olish uchun to'lov qiling: "
                       f"<b>{_price_text(USTAV_PRICE)}</b>", reply_markup=kb)
        else:
            await _bot.send_message(tg_id, caption + f"\n\nNarx: <b>{_price_text(USTAV_PRICE)}</b>", reply_markup=kb)

    except Exception as e:
        logger.error(f"Ustav submit xatosi: {e}", exc_info=True)
        if loading:
            try:
                await _bot.delete_message(tg_id, loading.message_id)
            except Exception:
                pass
        pending.pop(tg_id, None)
        try:
            await _bot.send_message(tg_id, "<b>Xatolik yuz berdi</b>\n\nHujjatlarni tayyorlab bo'lmadi. "
                                           "Iltimos, /start orqali qayta urinib ko'ring.")
        except Exception:
            pass
    finally:
        _busy.discard(tg_id)


# ══════════ TO'LOV VA YETKAZISH ══════════

def _delivery_caption(p: dict) -> str:
    return (
        f"<b>Hujjatlar tayyor!</b>\n\n«{html.escape(p['korxona'])}»: ustav fondini oshirish "
        f"(qaror va yangi tahrirdagi ustav).\n\n"
        "• <b>PDF</b>: ro'yxatdan o'tkazuvchi saytga yuklash uchun (10 MB dan oshmaydi)\n"
        "• <b>Word</b>: tahrirlash uchun\n\n"
        "PDF'ga elektron imzo qo'ying yoki chop etib imzolang va skaner qiling. "
        "Topshirishdan oldin summa, ism va pasport ma'lumotlarini qayta tekshiring.")


async def _deliver(tg_id: int, p: dict) -> bool:
    try:
        for i, (name, content, label) in enumerate(p["files"]):
            msg = await _bot.send_document(
                tg_id, document=BufferedInputFile(content, filename=name),
                caption=_delivery_caption(p) if i == 0 else None)
            if msg.document:
                await save_document(
                    tg_id=tg_id, file_id=msg.document.file_id, file_name=name,
                    fullname=f"{p['korxona']} — {label}"[:190], script="lat",
                    price_paid=p["price"] if i == 0 else 0)
    except Exception as e:
        logger.error(f"Ustav fayllarini yuborish xatosi: {e}", exc_info=True)
        return False

    user = await get_user(tg_id)
    if user:
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🏠 Bosh menyu",
                                                                         callback_data="main_menu")]])
        try:
            await _bot.send_message(tg_id, f"Qoldiq balans: <b>{_price_text(user.balance)}</b>", reply_markup=kb)
        except Exception:
            pass
    return True


async def charge_and_deliver(tg_id: int, description: str) -> str:
    """Qaytaradi: no_pending | no_funds | failed | ok.
    pending darhol pop qilinadi: qo'sh bosishda ikki marta pul yechilmaydi.
    Yetkazib bo'lmasa pul qaytariladi."""
    p = pending.pop(tg_id, None)
    if not p:
        return "no_pending"

    tx = await deduct_balance(tg_id, p["price"], description=description)
    if not tx:
        pending.setdefault(tg_id, p)
        return "no_funds"
    await set_case_status(p.get("case_id"), "paid")

    if await _deliver(tg_id, p):
        await set_case_status(p.get("case_id"), "delivered")
        return "ok"

    await refund_balance(tg_id, p["price"], description="Fayl yetkazilmadi — qaytarildi")
    await set_case_status(p.get("case_id"), "failed")
    pending.setdefault(tg_id, p)          # qayta urinish mumkin
    return "failed"


async def try_deliver(tg_id: int):
    """Hisob to'ldirilgach kutib turgan paketni avtomatik beradi."""
    p = pending.get(tg_id)
    if not p:
        return
    user = await get_user(tg_id)
    if not user or not user.has_enough_balance(p["price"]):
        return
    status = await charge_and_deliver(tg_id, "Ustav fondini oshirish (auto)")
    if status == "failed":
        await _bot.send_message(tg_id, "<b>Fayllarni yuborib bo'lmadi</b>\n\nHisobingizdan summa yechilmadi. "
                                       "Namuna ostidagi tugma orqali qayta urinib ko'ring.")


@ustav_router.callback_query(F.data == "ustav_pay")
async def ustav_pay(callback: CallbackQuery):
    tg_id = callback.from_user.id
    await callback.answer()
    status = await charge_and_deliver(tg_id, "Ustav fondini oshirish")
    if status == "ok":
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
    elif status == "no_pending":
        await callback.message.answer("<b>Hujjat topilmadi</b>\n\nKutayotgan namuna mavjud emas "
                                      "(2 soatdan keyin o'chiriladi). Qayta yarating: /start")
    elif status == "no_funds":
        user = await get_user(tg_id)
        bal = user.balance if user else 0
        await callback.message.answer(
            f"<b>Mablag' yetarli emas</b>\n\nHozirgi balans: <b>{_price_text(bal)}</b>\n"
            f"Kerak: <b>{_price_text(USTAV_PRICE)}</b>")
    else:
        await callback.message.answer("<b>Fayllarni yuborib bo'lmadi</b>\n\nHisobingizdan summa yechilmadi. "
                                      "Qayta urinib ko'ring.")


@ustav_router.callback_query(F.data == "ustav_cancel")
async def ustav_cancel(callback: CallbackQuery):
    p = pending.pop(callback.from_user.id, None)
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    if p:
        await set_case_status(p.get("case_id"), "cancelled")
        await callback.answer("Bekor qilindi")
        text = "<b>Bekor qilindi</b>\n\nHujjatlar o'chirildi. Hech qanday summa yechilmadi."
    else:
        await callback.answer()
        text = "<b>Bu amal allaqachon yakunlangan</b>"
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="← Bosh menyu", callback_data="main_menu")]])
    await callback.message.answer(text, reply_markup=kb)


def purge_expired() -> None:
    """Eskirgan (2 soat) to'lanmagan paketlarni xotiradan o'chiradi."""
    now = datetime.now()
    for uid, p in list(pending.items()):
        if (now - p["created_at"]).total_seconds() > PENDING_TTL_SECONDS:
            pending.pop(uid, None)
