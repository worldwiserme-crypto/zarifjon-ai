"""Yo'lchi Bot — asosiy fayl."""
import asyncio
import html
import logging
import os
import re
import time
from datetime import datetime

from aiohttp import web
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    Message, CallbackQuery, LabeledPrice, PreCheckoutQuery,
    InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo,
    BufferedInputFile, InputMediaPhoto,
)
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application

import admin_panel
import drafts
import payment_fsm
import ustav_flow
from config import (
    BOT_TOKEN, WEBHOOK_HOST, WEBHOOK_SECRET, PAYMENT_WEBHOOK_SECRET, PORT,
    DOC_PRICE, MAX_TOPUP, TEMP_DIR, PENDING_TTL_SECONDS, MAX_PHOTO_B64_LEN,
    stars_for_price,
)
from database import (
    init_db, dispose_db, get_or_create_user, get_user,
    topup_balance, deduct_balance, refund_balance,
    save_template, get_default_template,
    save_document, get_user_documents,
)
from generator import generate
from preview import generate_preview
from payment_fsm import payment_router
from admin_panel import admin_router
from ustav_flow import ustav_router
from ai_flow import ai_router
from security import validate_init_data

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

bot = Bot(token=BOT_TOKEN or "0:invalid", default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()
router = Router()
dp.include_router(admin_router)
dp.include_router(payment_router)
dp.include_router(ustav_router)
dp.include_router(ai_router)
dp.include_router(router)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
HTML_PATH = os.path.join(BASE_DIR, "index.html")

_MONTHS_UZ = {1: "yan", 2: "fev", 3: "mar", 4: "apr", 5: "may", 6: "iyn",
              7: "iyl", 8: "avg", 9: "sen", 10: "okt", 11: "noy", 12: "dek"}

# To'lov kutayotgan hujjatlar (Production'da Redis tavsiya etiladi)
_pending_docs: dict[int, dict] = {}
_busy_users: set[int] = set()          # hujjati hozir tayyorlanayotgan foydalanuvchilar
_bg_tasks: set[asyncio.Task] = set()   # task'lar GC bo'lib ketmasligi uchun


def price_text(amount: int) -> str:
    return f"{amount:,}".replace(",", " ") + " so'm"


def fmt_date(dt: datetime) -> str:
    return f"{dt.day} {_MONTHS_UZ[dt.month]} {dt.year}"


def _safe_filename(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", name or "").strip() or "obektivka"
    return name[:80]


def _remove_file(path: str | None):
    if path:
        try:
            os.remove(path)
        except OSError:
            pass


def _store_pending(tg_id: int, pending: dict):
    old = _pending_docs.get(tg_id)
    if old and old.get("docx_path") != pending.get("docx_path"):
        _remove_file(old.get("docx_path"))
    _pending_docs[tg_id] = pending


# ── Narx: foydalanuvchining eng so'nggi kutayotgan hujjatiga qarab ──

def _price_for(tg_id: int) -> int:
    """Obektivka (DOC_PRICE) yoki ustav paketi (USTAV_PRICE) — qaysi biri oxirgi yaratilgan bo'lsa."""
    cands = [p for p in (_pending_docs.get(tg_id), ustav_flow.pending.get(tg_id)) if p]
    if not cands:
        return DOC_PRICE
    return max(cands, key=lambda p: p["created_at"]).get("price", DOC_PRICE)


payment_fsm.price_for = _price_for


async def _after_topup(tg_id: int):
    """Hisob to'ldirilgach — eng so'nggi kutayotgan hujjatni avtomatik beradi."""
    p_obj = _pending_docs.get(tg_id)
    p_ust = ustav_flow.pending.get(tg_id)
    if p_ust and (not p_obj or p_ust["created_at"] >= p_obj["created_at"]):
        await ustav_flow.try_deliver(tg_id)
    else:
        await _try_deliver_pending(tg_id)


# ══════════ 1. KIRISH ══════════

@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    await get_or_create_user(message.from_user.id, username=message.from_user.username,
                             full_name=message.from_user.full_name)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Boshlash", callback_data="main_menu")]])
    await message.answer(
        "<b>Assalomu alaykum!</b>\n\n"
        "Yo'lchi bot sizga rasmiy hujjatlarni bir necha daqiqada tayyorlab beradi.\n\n"
        "📝  Obektivka (ma'lumotnoma)\n"
        "🏢  MChJ ustav fondini oshirish (qaror + ustav)\n"
        "📄  Word va PDF formatda, chop etishga tayyor\n"
        "⚡  Bir necha daqiqada tayyor",
        reply_markup=kb,
    )


@router.callback_query(F.data.in_({"main_menu", "back_main"}))
async def show_main_menu(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    tg_id = callback.from_user.id
    await callback.answer()

    user = await get_or_create_user(tg_id, username=callback.from_user.username,
                                    full_name=callback.from_user.full_name)
    if not user:
        await callback.message.answer("<b>Vaqtinchalik nosozlik</b>\n\nBir ozdan so'ng qayta urinib ko'ring.")
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏢 Ustav fondini oshirish",
                              web_app=WebAppInfo(url=f"{WEBHOOK_HOST}/ustav"))],
        [InlineKeyboardButton(text="📝 Obektivka yaratish",
                              web_app=WebAppInfo(url=f"{WEBHOOK_HOST}/app?tg_id={tg_id}"))],
        [InlineKeyboardButton(text="💰 Balansim", callback_data="my_balance")],
        [InlineKeyboardButton(text="📄 Hujjatlarim", callback_data="my_docs")],
    ])
    await callback.message.answer(
        f"<b>Tayyor!</b>\n\nQuyidagi tugmalardan birini tanlang.\n\n"
        f"Sizning balansingiz: <b>{price_text(user.balance)}</b>",
        reply_markup=kb,
    )


# ══════════ 2. BALANS VA TO'LOV ══════════

async def _send_balance(chat_id: int, tg_id: int):
    user = await get_or_create_user(tg_id)
    if not user:
        await bot.send_message(chat_id, "<b>Vaqtinchalik nosozlik</b>\n\nBir ozdan so'ng qayta urinib ko'ring.")
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💳 To'ldirish", callback_data="topup_menu")],
        [InlineKeyboardButton(text="← Bosh menyu", callback_data="main_menu")],
    ])
    await bot.send_message(
        chat_id,
        f"<b>Balansingiz</b>\n\nHozirgi balans: <b>{price_text(user.balance)}</b>\n"
        f"Yaratilgan hujjatlar: <b>{user.docs_count} ta</b>",
        reply_markup=kb,
    )


@router.callback_query(F.data == "my_balance")
async def show_balance(callback: CallbackQuery):
    await callback.answer()
    await _send_balance(callback.from_user.id, callback.from_user.id)


@router.message(Command("balance"))
async def cmd_balance(message: Message):
    await _send_balance(message.chat.id, message.from_user.id)


@router.callback_query(F.data == "topup_menu")
async def topup_menu(callback: CallbackQuery):
    await callback.answer()
    price = _price_for(callback.from_user.id)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"💳 Karta · {price_text(price)}", callback_data="p2p_pay"),
         InlineKeyboardButton(text=f"⭐ Stars · {stars_for_price(price)}", callback_data="topup_stars")],
        [InlineKeyboardButton(text="← Ortga", callback_data="my_balance")],
    ])
    await callback.message.answer(
        "<b>Hisobni to'ldirish</b>\n\nQuyidagi usullardan birini tanlang.\n\n"
        "Karta orqali to'lov admin tomonidan 5–15 daqiqada tasdiqlanadi. "
        "Telegram Stars esa darhol tasdiqlanadi.",
        reply_markup=kb,
    )


@router.callback_query(F.data == "topup_stars")
async def topup_with_stars(callback: CallbackQuery):
    await callback.answer()
    tg_id = callback.from_user.id
    price = _price_for(tg_id)
    # Hisobga yoziladigan so'm miqdori payload ichida: topup_<tg_id>_<so'm>_<vaqt>
    await bot.send_invoice(
        chat_id=tg_id,
        title="Hujjat uchun to'lov",
        description="Hujjat tayyorlash xizmati uchun to'lov",
        payload=f"topup_{tg_id}_{price}_{int(time.time())}",
        currency="XTR",
        prices=[LabeledPrice(label="Hujjat", amount=stars_for_price(price))],
    )


def _credit_from_payload(payload: str, tg_id: int) -> int:
    """Stars to'lovida hisobga yoziladigan so'm. Eski ('obektivka_...') invoyslar uchun DOC_PRICE."""
    m = re.fullmatch(r"topup_(\d+)_(\d+)_\d+", payload or "")
    if m and int(m.group(1)) == tg_id and 0 < int(m.group(2)) <= MAX_TOPUP:
        return int(m.group(2))
    return DOC_PRICE


@router.pre_checkout_query()
async def process_pre_checkout(pre_checkout: PreCheckoutQuery):
    await pre_checkout.answer(ok=True)


@router.message(F.successful_payment)
async def process_successful_payment(message: Message):
    tg_id = message.from_user.id
    payment = message.successful_payment
    amount = _credit_from_payload(payment.invoice_payload, tg_id)
    tx = await topup_balance(tg_id=tg_id, amount=amount, provider="telegram_stars",
                             provider_tx_id=payment.telegram_payment_charge_id)
    if not tx:
        logger.critical(f"STARS to'lov balansga yozilmadi! user={tg_id} "
                        f"charge={payment.telegram_payment_charge_id}")
        await message.answer("<b>To'lov qabul qilindi, ammo hisobga yozishda nosozlik bo'ldi.</b>\n\n"
                             "Iltimos, /help orqali admin bilan bog'laning.")
        return
    await message.answer(f"<b>To'lov qabul qilindi!</b>\n\nHisobingiz <b>{price_text(amount)}</b> "
                         f"miqdorida to'ldirildi.")
    await _after_topup(tg_id)


# ─── Click/Payme webhook (maxfiy kalit bilan himoyalangan) ───

async def payment_webhook(request: web.Request):
    if not PAYMENT_WEBHOOK_SECRET:
        return web.json_response({"error": -1, "error_note": "disabled"}, status=503)
    if request.headers.get("X-Webhook-Secret", "") != PAYMENT_WEBHOOK_SECRET:
        return web.json_response({"error": -1, "error_note": "forbidden"}, status=403)
    try:
        body = await request.json()
        action = body.get("action")
        tg_id = int(body.get("merchant_trans_id", 0))
        amount = int(body.get("amount", 0))
        tx_id = body.get("click_trans_id") or body.get("id")

        if action == "prepare":
            if not await get_user(tg_id):
                return web.json_response({"error": -5, "error_note": "User not found"})
            return web.json_response({"error": 0, "error_note": "Success"})

        if action == "complete":
            if not (0 < amount <= MAX_TOPUP) or not tx_id:
                return web.json_response({"error": -2, "error_note": "Invalid amount/id"})
            tx = await topup_balance(tg_id, amount, provider="click", provider_tx_id=str(tx_id))
            if tx:
                try:
                    await bot.send_message(tg_id, f"<b>Hisob to'ldirildi!</b>\n\n"
                                                  f"Balansingizga <b>{price_text(amount)}</b> qo'shildi.")
                    await _after_topup(tg_id)
                except Exception:
                    pass
            return web.json_response({"error": 0, "error_note": "Success"})

        return web.json_response({"error": -3, "error_note": "Unknown action"})
    except Exception as e:
        logger.error(f"Payment webhook xatosi: {e}", exc_info=True)
        return web.json_response({"error": -1, "error_note": "internal"})


# ══════════ 3. WEBAPP (obektivka) ══════════

async def serve_app(request: web.Request):
    raw = request.rel_url.query.get("tg_id", "")
    tg_id = raw if raw.isdigit() else ""        # JS ichiga faqat raqam tushadi (XSS himoyasi)
    with open(HTML_PATH, "r", encoding="utf-8") as f:
        html_text = f.read().replace("__TG_ID__", tg_id)
    return web.Response(text=html_text, content_type="text/html",
                        headers={"Cache-Control": "no-store"})


async def serve_template(request: web.Request):
    uid = validate_init_data(request.headers.get("X-Init-Data", ""), BOT_TOKEN)
    if not uid:
        return web.json_response({"ok": False, "data": None}, status=403)
    return web.json_response({"ok": True, "data": await get_default_template(uid)})


def _clean_payload(data: dict) -> dict | None:
    """Kiruvchi ma'lumotni tekshirish va hajmini cheklash."""
    if not isinstance(data, dict):
        return None
    fullname = data.get("fullname")
    if not isinstance(fullname, str) or not fullname.strip() or len(fullname) > 200:
        return None
    photo = data.get("photo_base64", "")
    if not isinstance(photo, str) or len(photo) > MAX_PHOTO_B64_LEN:
        return None
    data["work_history"] = [w for w in (data.get("work_history") or []) if isinstance(w, dict)][:60]
    data["relatives"] = [r for r in (data.get("relatives") or []) if isinstance(r, dict)][:40]
    langs = data.get("langs") or []
    data["langs"] = [x for x in langs if isinstance(x, str)][:20] if isinstance(langs, list) else []
    if not isinstance(data.get("phones"), dict):
        data["phones"] = {}
    return data


async def submit(request: web.Request):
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

    script = body.get("script", "lat")
    if script not in ("lat", "cyr"):
        script = "lat"
    data = _clean_payload(body.get("data"))
    if not data:
        return web.json_response({"ok": False, "error": "Ma'lumotlar to'liq emas yoki juda katta"})

    if tg_id in _busy_users:
        return web.json_response({"ok": False, "error": "Oldingi hujjat hali tayyorlanmoqda. Biroz kuting."})

    _busy_users.add(tg_id)
    task = asyncio.create_task(process_submission(tg_id, data, script))
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)

    # Og'ir ish fonda bajariladi — WebApp darhol javob oladi (timeout bo'lmaydi)
    return web.json_response({"ok": True})


async def process_submission(tg_id: int, data: dict, script: str):
    loading_msg = None
    docx_path = None
    try:
        logger.info(f"Submit: tg_id={tg_id}, fullname={data.get('fullname')}")
        await save_template(tg_id, {k: v for k, v in data.items() if k != "photo_base64"},
                            name=data.get("fullname"))

        loading_msg = await bot.send_message(
            tg_id, "<b>Hujjat tayyorlanmoqda...</b>\n\nMa'lumotlaringiz qabul qilindi. "
                   "Word fayl va namuna tayyorlash bir necha soniya vaqt oladi.")

        os.makedirs(TEMP_DIR, exist_ok=True)
        docx_path = f"{TEMP_DIR}/{tg_id}_{int(time.time())}.docx"
        await asyncio.to_thread(generate, data, docx_path, script)

        try:
            preview_images = await generate_preview(docx_path)
        except Exception as e:
            logger.warning(f"Preview yaratib bo'lmadi: {e}")
            preview_images = []

        try:
            await bot.delete_message(tg_id, loading_msg.message_id)
        except Exception:
            pass
        loading_msg = None

        user = await get_or_create_user(tg_id)
        if not user:
            raise RuntimeError("Foydalanuvchini bazadan olib bo'lmadi")

        _store_pending(tg_id, {"docx_path": docx_path, "data": data, "script": script,
                               "created_at": datetime.now()})
        docx_path = None  # endi pending egalik qiladi

        if user.has_enough_balance(DOC_PRICE):
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text=f"✓ Hisobdan to'lash · {price_text(DOC_PRICE)}",
                                      callback_data="pay_from_balance")],
                [InlineKeyboardButton(text="✕ Bekor qilish", callback_data="cancel_doc")],
            ])
        else:
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text=f"💳 Karta · {price_text(DOC_PRICE)}", callback_data="p2p_pay"),
                 InlineKeyboardButton(text=f"⭐ Stars · {stars_for_price(DOC_PRICE)}", callback_data="topup_stars")],
                [InlineKeyboardButton(text="✕ Bekor qilish", callback_data="cancel_doc")],
            ])

        if preview_images:
            media = []
            for i, img in enumerate(preview_images[:2]):
                caption = ("<b>Namuna tayyor!</b>\n\nYuqoridagi rasm hujjatingizning ko'rinishi. "
                           "Asl nusxani olish uchun to'lov qiling.") if i == 0 else None
                media.append(InputMediaPhoto(
                    media=BufferedInputFile(img, filename=f"preview_{i + 1}.jpg"),
                    caption=caption, parse_mode=ParseMode.HTML if caption else None))
            await bot.send_media_group(tg_id, media=media)
            await bot.send_message(tg_id, "Asl nusxani olish uchun to'lov usulini tanlang:", reply_markup=kb)
        else:
            await bot.send_message(
                tg_id, f"<b>Hujjat tayyor!</b>\n\nTo'lovdan so'ng asl nusxa yuboriladi.\n\n"
                       f"Narx: <b>{price_text(DOC_PRICE)}</b>", reply_markup=kb)

    except Exception as e:
        logger.error(f"Submit xatosi: {e}", exc_info=True)
        if loading_msg:
            try:
                await bot.delete_message(tg_id, loading_msg.message_id)
            except Exception:
                pass
        _remove_file(docx_path)
        try:
            await bot.send_message(tg_id, "<b>Xatolik yuz berdi</b>\n\nHujjatni tayyorlab bo'lmadi. "
                                          "Iltimos, /start orqali qayta urinib ko'ring.")
        except Exception:
            pass
    finally:
        _busy_users.discard(tg_id)


# ══════════ 4. TO'LOV TASDIQLASH VA FAYL BERISH (obektivka) ══════════

async def _deliver_document(tg_id: int, pending: dict) -> bool:
    """Faylni yuboradi. Muvaffaqiyatli bo'lsa True."""
    docx_path, data, script = pending["docx_path"], pending["data"], pending["script"]
    fullname = data.get("fullname", "obektivka")
    script_label = "Кирилл" if script == "cyr" else "Lotin"
    try:
        with open(docx_path, "rb") as f:
            file_data = f.read()
    except OSError as e:
        logger.error(f"Hujjat fayli topilmadi: {docx_path}: {e}")
        return False

    try:
        filename = f"{_safe_filename(fullname)}.docx"
        result = await bot.send_document(
            tg_id, document=BufferedInputFile(file_data, filename=filename),
            caption=(f"<b>Obektivkangiz tayyor!</b>\n\nAsl nusxa, watermarkasiz. Word formatda, "
                     f"{script_label} alifbosida.\n\nHujjat arxivda saqlandi — istalgan vaqtda "
                     f"\"Hujjatlarim\" bo'limidan qayta yuklab olishingiz mumkin."))
        if result.document:
            await save_document(tg_id, file_id=result.document.file_id, file_name=filename,
                                fullname=fullname, script=script, price_paid=DOC_PRICE)
    except Exception as e:
        logger.error(f"Fayl berish xatosi: {e}", exc_info=True)
        return False

    _remove_file(docx_path)
    user = await get_user(tg_id)
    if user:
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="📝 Yangi obektivka",
                                                                         callback_data="main_menu")]])
        try:
            await bot.send_message(tg_id, f"Qoldiq balans: <b>{price_text(user.balance)}</b>", reply_markup=kb)
        except Exception:
            pass
    return True


async def _charge_and_deliver(tg_id: int, description: str) -> str:
    """
    Qaytaradi: no_pending | no_funds | failed | ok.
    pending darhol pop qilinadi — qo'sh bosishda ikki marta pul yechilmaydi.
    Yetkazib bo'lmasa pul qaytariladi.
    """
    pending = _pending_docs.pop(tg_id, None)
    if not pending:
        return "no_pending"

    tx = await deduct_balance(tg_id, DOC_PRICE, description=description)
    if not tx:
        _store_pending(tg_id, pending)
        return "no_funds"

    if await _deliver_document(tg_id, pending):
        return "ok"

    await refund_balance(tg_id, DOC_PRICE, description="Fayl yetkazilmadi — qaytarildi")
    if os.path.exists(pending["docx_path"]):
        if tg_id in _pending_docs:
            _remove_file(pending["docx_path"])
        else:
            _pending_docs[tg_id] = pending     # qayta urinish mumkin
    return "failed"


async def _try_deliver_pending(tg_id: int):
    """Hisob to'ldirilgach kutib turgan obektivkani avtomatik beradi."""
    pending = _pending_docs.get(tg_id)
    if not pending:
        return
    user = await get_user(tg_id)
    if not user or not user.has_enough_balance(DOC_PRICE):
        return
    status = await _charge_and_deliver(tg_id, "Obektivka yaratish (auto)")
    if status == "failed":
        await bot.send_message(tg_id, "<b>Faylni yuborib bo'lmadi</b>\n\nHisobingizdan summa yechilmadi. "
                                      "Namuna ostidagi tugma orqali qayta urinib ko'ring.")


# bot.py -> admin_panel: karta to'lovi tasdiqlangach avtomatik yetkazish (obektivka yoki ustav)
admin_panel.after_topup_hook = _after_topup


@router.callback_query(F.data == "pay_from_balance")
async def pay_from_balance(callback: CallbackQuery):
    tg_id = callback.from_user.id
    await callback.answer()

    status = await _charge_and_deliver(tg_id, "Obektivka yaratish")
    if status == "ok":
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
    elif status == "no_pending":
        await callback.message.answer("<b>Hujjat topilmadi</b>\n\nKutayotgan namuna mavjud emas. "
                                      "Yangi obektivka yaratish uchun /start bosing.")
    elif status == "no_funds":
        user = await get_user(tg_id)
        bal = user.balance if user else 0
        await callback.message.answer(
            f"<b>Mablag' yetarli emas</b>\n\nHozirgi balans: <b>{price_text(bal)}</b>\n"
            f"Kerak: <b>{price_text(DOC_PRICE)}</b>\nYetishmaydi: <b>{price_text(max(0, DOC_PRICE - bal))}</b>")
    else:
        await callback.message.answer("<b>Faylni yuborib bo'lmadi</b>\n\nTexnik nosozlik yuz berdi. "
                                      "Hisobingizdan summa yechilmadi. Qayta urinib ko'ring.")


@router.callback_query(F.data == "cancel_doc")
async def cancel_doc(callback: CallbackQuery):
    pending = _pending_docs.pop(callback.from_user.id, None)
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass

    if pending:
        _remove_file(pending["docx_path"])
        await callback.answer("Bekor qilindi")
        text = "<b>Bekor qilindi</b>\n\nHujjat o'chirildi. Hech qanday summa yechilmadi."
    else:
        await callback.answer()
        text = "<b>Bu amal allaqachon yakunlangan</b>\n\nYangi obektivka uchun bosh menyuga qayting."
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="← Bosh menyu", callback_data="main_menu")]])
    await callback.message.answer(text, reply_markup=kb)


# ══════════ 5. HUJJATLARIM ══════════

@router.callback_query(F.data == "my_docs")
async def my_docs_handler(callback: CallbackQuery):
    await callback.answer()
    await send_docs_list(callback.from_user.id)


@router.message(Command("docs"))
async def cmd_docs(message: Message):
    await send_docs_list(message.from_user.id)


async def send_docs_list(tg_id: int):
    docs = await get_user_documents(tg_id, limit=10)
    if not docs:
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
            text="📝 Birinchi hujjatni yaratish", callback_data="main_menu")]])
        await bot.send_message(tg_id, "<b>Hujjatlarim</b>\n\nHozircha hech qanday hujjat yaratilmagan. "
                                      "Birinchi hujjatingizni yarating — u shu yerda saqlanadi.",
                               reply_markup=kb)
        return

    text = f"<b>Hujjatlarim</b>\n\nOxirgi {len(docs)} ta hujjat:\n\n"
    buttons = []
    for i, doc in enumerate(docs, 1):
        label = "Кирилл" if doc.script == "cyr" else "Lotin"
        text += f"<b>{i}. {html.escape(doc.fullname or '—')}</b>\n{fmt_date(doc.created_at)} · {label}\n\n"
        buttons.append([InlineKeyboardButton(text=f"⬇ {i}. {(doc.fullname or 'Hujjat')[:40]}",
                                             callback_data=f"dl_doc_{doc.id}")])
    buttons.append([InlineKeyboardButton(text="← Bosh menyu", callback_data="main_menu")])
    await bot.send_message(tg_id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@router.callback_query(F.data.startswith("dl_doc_"))
async def download_doc(callback: CallbackQuery):
    tg_id = callback.from_user.id
    await callback.answer()
    try:
        doc_id = int(callback.data.replace("dl_doc_", ""))
    except ValueError:
        return
    doc = next((d for d in await get_user_documents(tg_id, limit=50) if d.id == doc_id), None)
    if not doc:
        await callback.message.answer("<b>Hujjat topilmadi</b>")
        return
    try:
        await bot.send_document(tg_id, document=doc.file_id,
                                caption=f"<b>{html.escape(doc.fullname or '')}</b>\n{fmt_date(doc.created_at)}")
    except Exception as e:
        logger.error(f"Arxivdan yuklab bo'lmadi: {e}")
        await callback.message.answer("<b>Faylni yuklab bo'lmadi</b>\n\nHujjat eskirgan bo'lishi mumkin. "
                                      "Yangisini yarating.")


# ══════════ 6. YORDAM ══════════

@router.message(Command("help"))
async def cmd_help(message: Message):
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="← Bosh menyu", callback_data="main_menu")]])
    await message.answer(
        "<b>Yordam</b>\n\nYo'lchi bot rasmiy hujjatlarni tayyorlaydi. Ma'lumotlarni to'ldirasiz, "
        "namunani ko'rasiz, to'lov qilasiz va tayyor faylni olasiz.\n\n"
        "<b>Buyruqlar:</b>\n/start — bosh menyu\n/balance — hisobingiz\n/docs — hujjatlaringiz\n\n"
        f"Narx: obektivka <b>{price_text(DOC_PRICE)}</b>.", reply_markup=kb)


# ══════════ 7. ISHGA TUSHIRISH ══════════

async def cleanup_loop():
    """To'lanmagan eskirgan hujjatlar va qolib ketgan vaqtinchalik fayllarni tozalash."""
    while True:
        await asyncio.sleep(600)
        try:
            now = datetime.now()
            for uid, p in list(_pending_docs.items()):
                if (now - p["created_at"]).total_seconds() > PENDING_TTL_SECONDS:
                    _pending_docs.pop(uid, None)
                    _remove_file(p["docx_path"])
            ustav_flow.purge_expired()
            drafts.purge_expired()
            if os.path.isdir(TEMP_DIR):
                for name in os.listdir(TEMP_DIR):
                    path = os.path.join(TEMP_DIR, name)
                    if os.path.isfile(path) and time.time() - os.path.getmtime(path) > 3 * 3600:
                        _remove_file(path)
        except Exception as e:
            logger.warning(f"Cleanup xatosi: {e}")


async def health(request: web.Request):
    return web.Response(text="ok")


async def main():
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN environment o'zgaruvchisi berilmagan")
    if not WEBHOOK_HOST.startswith("https://"):
        raise SystemExit("WEBHOOK_HOST https:// bilan boshlanishi shart (masalan https://xxx.up.railway.app)")

    await init_db()
    ustav_flow.setup(bot)

    # client_max_size: standart 1 MB — rasmli forma (base64) shundan oshib 413 xatosi berardi
    app = web.Application(client_max_size=15 * 1024 * 1024)
    app.router.add_get("/app", serve_app)
    app.router.add_get("/api/template", serve_template)
    app.router.add_post("/submit", submit)
    app.router.add_post("/payment/callback", payment_webhook)
    app.router.add_get("/health", health)
    ustav_flow.register_routes(app)

    await bot.set_webhook(
        f"{WEBHOOK_HOST}/webhook",
        allowed_updates=["message", "callback_query", "pre_checkout_query"],
        secret_token=WEBHOOK_SECRET,
        drop_pending_updates=True,
    )
    SimpleRequestHandler(dispatcher=dp, bot=bot, secret_token=WEBHOOK_SECRET).register(app, path="/webhook")
    setup_application(app, dp, bot=bot)

    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    cleanup_task = asyncio.create_task(cleanup_loop())
    logger.info(f"Bot ishlamoqda: {WEBHOOK_HOST}")
    try:
        await asyncio.Event().wait()
    finally:
        cleanup_task.cancel()
        await runner.cleanup()
        await bot.session.close()
        await dispose_db()


if __name__ == "__main__":
    asyncio.run(main())
