"""Yo'lchi Bot — P2P (karta) to'lov tizimi."""
import html
import logging
import os
from datetime import datetime
from typing import Callable

from aiogram import Router, F, Bot
from aiogram.types import CallbackQuery, Message, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

from config import DOC_PRICE
from admin_panel import send_receipt_to_admin_group

logger = logging.getLogger(__name__)
payment_router = Router(name="p2p_payment")

CARD_NUMBER = os.getenv("CARD_NUMBER", "8600 1234 5678 9012")
CARD_HOLDER = os.getenv("CARD_HOLDER", "Eshmatov T.")

# bot.py shu yerga o'rnatadi: foydalanuvchining kutayotgan hujjati narxini qaytaradi
# (obektivka — DOC_PRICE, ustav paketi — USTAV_PRICE)
price_for: Callable[[int], int] = lambda tg_id: DOC_PRICE


def price_text(amount: int) -> str:
    return f"{amount:,}".replace(",", " ") + " so'm"


class PaymentState(StatesGroup):
    waiting_for_receipt = State()


def _is_not_command(message: Message) -> bool:
    return not (message.text or "").startswith("/")


@payment_router.callback_query(F.data == "p2p_pay")
async def start_p2p_payment(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    price = price_for(callback.from_user.id)
    await state.set_state(PaymentState.waiting_for_receipt)
    await state.update_data(amount=price, started_at=datetime.now().isoformat())

    cancel_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✕ Bekor qilish", callback_data="p2p_cancel")],
    ])
    await callback.message.answer(
        f"<b>Karta orqali to'lov</b>\n\n"
        f"Quyidagi kartaga <b>{price_text(price)}</b> miqdorida "
        f"o'tkazma qiling va chekni shu chatga yuboring.\n\n"
        f"<code>{html.escape(CARD_NUMBER)}</code>\n"
        f"{html.escape(CARD_HOLDER)}\n\n"
        f"📷 Chek <b>rasmini</b> (screenshot) yoki <b>PDF faylini</b> yuboring.\n\n"
        f"Admin tekshirib tasdiqlagach, hujjat avtomatik yuboriladi. "
        f"Odatda bu 5–15 daqiqa vaqt oladi.",
        reply_markup=cancel_kb,
    )


@payment_router.message(PaymentState.waiting_for_receipt, F.photo)
async def receive_receipt_photo(message: Message, state: FSMContext, bot: Bot):
    fsm_data = await state.get_data()
    msg_id = await send_receipt_to_admin_group(
        bot=bot, user_id=message.from_user.id,
        user_full_name=message.from_user.full_name or "—",
        username=message.from_user.username,
        file_id=message.photo[-1].file_id, file_type="photo",
        amount=fsm_data.get("amount", DOC_PRICE),
    )
    await _finalize_receipt(message, state, msg_id)


@payment_router.message(PaymentState.waiting_for_receipt, F.document)
async def receive_receipt_document(message: Message, state: FSMContext, bot: Bot):
    fsm_data = await state.get_data()
    doc = message.document

    allowed = {"application/pdf", "image/jpeg", "image/jpg", "image/png", "image/webp"}
    if (doc.mime_type or "").lower() not in allowed:
        await message.answer("<b>Noto'g'ri fayl turi</b>\n\nFaqat PDF yoki rasm (JPG, PNG) qabul qilinadi.")
        return
    if doc.file_size and doc.file_size > 10 * 1024 * 1024:
        await message.answer("<b>Fayl juda katta</b>\n\nChek hajmi 10 MB dan oshmasligi kerak.")
        return

    msg_id = await send_receipt_to_admin_group(
        bot=bot, user_id=message.from_user.id,
        user_full_name=message.from_user.full_name or "—",
        username=message.from_user.username,
        file_id=doc.file_id, file_type="document",
        amount=fsm_data.get("amount", DOC_PRICE), file_name=doc.file_name,
    )
    await _finalize_receipt(message, state, msg_id)


async def _finalize_receipt(message: Message, state: FSMContext, msg_id: int | None):
    if not msg_id:
        # State saqlanadi — foydalanuvchi chekni qayta yuborishi mumkin
        await message.answer(
            "<b>Vaqtinchalik nosozlik</b>\n\nChekni yetkazib bo'lmadi. "
            "Iltimos, bir oz vaqtdan so'ng chekni qayta yuboring."
        )
        return
    await state.clear()
    await message.answer(
        "<b>Chek qabul qilindi!</b>\n\n"
        "To'lovingiz admin xodimlariga yuborildi. Tekshirish odatda 5–15 daqiqa davom etadi.\n\n"
        "Tasdiqlangach, sizga xabar keladi va tayyor hujjat avtomatik yuboriladi."
    )


# Buyruqlar (/start, /help ...) bu handlerga tushmasligi kerak — aks holda
# foydalanuvchi chek kutish holatida qolib ketadi
@payment_router.message(PaymentState.waiting_for_receipt, _is_not_command)
async def receipt_wrong_format(message: Message):
    await message.answer(
        "<b>Chek qabul qilinmadi</b>\n\n"
        "Iltimos, to'lov chekining <b>rasmini</b> (screenshot) yoki <b>PDF faylini</b> yuboring."
    )


@payment_router.callback_query(F.data == "p2p_cancel")
async def cancel_payment(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer("Bekor qilindi")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="← Bosh menyu", callback_data="main_menu")],
    ])
    await callback.message.answer(
        "<b>Bekor qilindi</b>\n\nHech qanday summa yechilmadi.", reply_markup=kb)
