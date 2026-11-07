"""Yo'lchi Bot — Admin panel."""
import asyncio
import html
import logging
from datetime import datetime
from typing import Awaitable, Callable, Optional, Set

from aiogram import Router, F, Bot
from aiogram.filters import Command, BaseFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from sqlalchemy import select, func

from config import ADMIN_GROUP_ID, ADMIN_LIST
from database import get_session, get_user, topup_balance
from models import User, Transaction, Document

logger = logging.getLogger(__name__)
admin_router = Router(name="admin_panel")

_processing_payments: Set[int] = set()

# bot.py shu yerga _try_deliver_pending ni o'rnatadi (circular import bo'lmasligi uchun):
# admin to'lovni tasdiqlagach, kutib turgan hujjat avtomatik yuboriladi
after_topup_hook: Optional[Callable[[int], Awaitable[None]]] = None

_DONE_MARKERS = ("TASDIQLANDI", "RAD QILINDI")


def price_text(amount: int) -> str:
    return f"{amount:,}".replace(",", " ") + " so'm"


class IsAdmin(BaseFilter):
    async def __call__(self, event: Message | CallbackQuery, bot: Bot) -> bool:
        user_id = event.from_user.id
        if user_id in ADMIN_LIST:
            return True
        if not ADMIN_GROUP_ID:
            return False
        try:
            member = await bot.get_chat_member(ADMIN_GROUP_ID, user_id)
            return member.status in ("creator", "administrator", "member")
        except (TelegramBadRequest, TelegramForbiddenError):
            return False
        except Exception as e:
            logger.warning(f"IsAdmin check xatosi: {e}")
            return False


class AdminStates(StatesGroup):
    broadcast_waiting_message = State()
    broadcast_confirm = State()
    find_user_waiting_id = State()


# ══════════ CHEK → ADMIN GURUH ══════════

async def send_receipt_to_admin_group(bot: Bot, user_id: int, user_full_name: str,
                                      username: str | None, file_id: str, file_type: str,
                                      amount: int, file_name: str | None = None) -> int | None:
    if not ADMIN_GROUP_ID:
        logger.critical("ADMIN_GROUP_ID sozlanmagan!")
        return None

    file_label = "📄 PDF/Fayl" if file_type == "document" else "🖼 Rasm"
    caption = (
        f"<b>Yangi to'lov cheki</b>\n\n"
        f"Foydalanuvchi: <b>{html.escape(user_full_name)}</b>\n"
        f"ID: <code>{user_id}</code>\n"
        f"Username: @{html.escape(username or '—')}\n"
        f"Summa: <b>{price_text(amount)}</b>\n"
        f"Format: {file_label}"
        + (f" ({html.escape(file_name)})" if file_name else "")
        + f"\nVaqt: {datetime.now().strftime('%d.%m.%Y %H:%M')}"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Tasdiqlash", callback_data=f"adm_approve:{user_id}:{amount}"),
        InlineKeyboardButton(text="❌ Rad qilish", callback_data=f"adm_reject:{user_id}:{amount}"),
    ]])
    try:
        if file_type == "photo":
            msg = await bot.send_photo(ADMIN_GROUP_ID, photo=file_id, caption=caption, reply_markup=kb)
        else:
            msg = await bot.send_document(ADMIN_GROUP_ID, document=file_id, caption=caption, reply_markup=kb)
        return msg.message_id
    except Exception as e:
        logger.error(f"Guruhga chek yuborib bo'lmadi: {e}", exc_info=True)
        return None


def _parse_payment_cb(data: str) -> tuple[str, int, int] | None:
    try:
        parts = data.split(":")
        return parts[0].replace("adm_", ""), int(parts[1]), int(parts[2])
    except (IndexError, ValueError):
        return None


def _admin_mention(callback: CallbackQuery) -> str:
    u = callback.from_user
    return html.escape(f"@{u.username}" if u.username else u.full_name)


async def _mark_message(callback: CallbackQuery, status_line: str):
    # callback.message.caption — oddiy matn (teglarsiz), shuning uchun escape qilinadi
    old = html.escape(callback.message.caption or "")
    new_caption = (f"{old}\n\n━━━━━━━━━━━━━\n{status_line}\n"
                   f"Admin: <b>{_admin_mention(callback)}</b>\n"
                   f"Vaqt: {datetime.now().strftime('%H:%M')}")
    try:
        await callback.message.edit_caption(caption=new_caption, reply_markup=None)
    except TelegramBadRequest as e:
        logger.warning(f"Edit caption xatosi: {e}")


def _already_handled(callback: CallbackQuery) -> bool:
    cap = callback.message.caption or ""
    return any(m in cap for m in _DONE_MARKERS)


@admin_router.callback_query(F.data.startswith("adm_approve:"), IsAdmin())
async def admin_approve_payment(callback: CallbackQuery, bot: Bot):
    parsed = _parse_payment_cb(callback.data)
    if not parsed:
        await callback.answer("Noto'g'ri format", show_alert=True)
        return
    _, user_id, amount = parsed

    # Ikkinchi admin eskirgan tugmani bossa — qayta pul qo'shilmasin
    if _already_handled(callback):
        await callback.answer("Bu chek allaqachon ko'rib chiqilgan", show_alert=True)
        return
    if user_id in _processing_payments:
        await callback.answer("Boshqa admin allaqachon ishlayapti...", show_alert=True)
        return

    _processing_payments.add(user_id)
    try:
        await callback.answer("Tasdiqlanmoqda...")

        tx = await topup_balance(
            tg_id=user_id, amount=amount, provider="p2p_card",
            provider_tx_id=f"grp_{callback.message.chat.id}_{callback.message.message_id}",
        )
        if not tx:
            # Tugma o'z joyida qoladi — admin qayta urinib ko'ra oladi
            await callback.message.reply(
                f"⚠️ Xatolik: user <code>{user_id}</code> balansini yangilab bo'lmadi "
                f"(yoki bu chek avval tasdiqlangan). Tugma saqlandi."
            )
            return

        await _mark_message(callback, "✅ <b>TASDIQLANDI</b>")

        try:
            kb_user = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="📝 Obektivkani to'ldirish", callback_data="main_menu")],
            ])
            await bot.send_message(
                user_id,
                f"<b>To'lov tasdiqlandi!</b>\n\nHisobingiz <b>{price_text(amount)}</b> "
                f"miqdorida to'ldirildi.",
                reply_markup=kb_user,
            )
        except TelegramForbiddenError:
            logger.warning(f"User {user_id} botni bloklagan.")
        except Exception as e:
            logger.error(f"Userga xabar yuborishda xato: {e}")

        # Kutib turgan hujjat bo'lsa — avtomatik yuboriladi
        if after_topup_hook:
            try:
                await after_topup_hook(user_id)
            except Exception as e:
                logger.error(f"after_topup_hook xatosi: {e}", exc_info=True)
    finally:
        _processing_payments.discard(user_id)


@admin_router.callback_query(F.data.startswith("adm_reject:"), IsAdmin())
async def admin_reject_payment(callback: CallbackQuery, bot: Bot):
    parsed = _parse_payment_cb(callback.data)
    if not parsed:
        await callback.answer("Noto'g'ri format", show_alert=True)
        return
    _, user_id, _amount = parsed

    if _already_handled(callback):
        await callback.answer("Bu chek allaqachon ko'rib chiqilgan", show_alert=True)
        return
    if user_id in _processing_payments:
        await callback.answer("Boshqa admin ishlayapti...", show_alert=True)
        return

    _processing_payments.add(user_id)
    try:
        await callback.answer("Rad qilindi")
        await _mark_message(callback, "❌ <b>RAD QILINDI</b>")
        try:
            await bot.send_message(
                user_id,
                "<b>To'lov tasdiqlanmadi</b>\n\nChekingiz qabul qilinmadi. Sabablari: summa "
                "noto'g'ri, karta raqami boshqa yoki rasm aniq emas.\n\nQaytadan urinib ko'ring.",
            )
        except TelegramForbiddenError:
            logger.warning(f"User {user_id} botni bloklagan.")
        except Exception as e:
            logger.error(f"Reject xabari: {e}")
    finally:
        _processing_payments.discard(user_id)


# ══════════ DASHBOARD ══════════

async def _fetch_dashboard_stats() -> dict:
    async with get_session() as session:
        total_users = await session.scalar(select(func.count(User.tg_id)))
        paid_users = await session.scalar(
            select(func.count(func.distinct(Transaction.user_tg_id)))
            .where(Transaction.tx_type == "topup", Transaction.status == "success"))
        total_revenue = await session.scalar(
            select(func.coalesce(func.sum(Transaction.amount), 0))
            .where(Transaction.tx_type == "topup", Transaction.status == "success"))
        total_docs = await session.scalar(select(func.count(Document.id)))
    return {"total_users": total_users or 0, "paid_users": paid_users or 0,
            "total_revenue": int(total_revenue or 0), "total_docs": total_docs or 0}


def _dashboard_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📢 Broadcast", callback_data="adm_broadcast")],
        [InlineKeyboardButton(text="🔍 Foydalanuvchi qidirish", callback_data="adm_find_user")],
        [InlineKeyboardButton(text="🔄 Yangilash", callback_data="adm_refresh")],
        [InlineKeyboardButton(text="✕ Yopish", callback_data="adm_close")],
    ])


def _fmt(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def _dashboard_text(s: dict) -> str:
    conv = (s["paid_users"] / s["total_users"] * 100) if s["total_users"] else 0
    return (
        f"<b>Admin Dashboard</b>\n\n"
        f"Jami foydalanuvchilar: <b>{_fmt(s['total_users'])}</b>\n"
        f"To'lov qilganlar: <b>{_fmt(s['paid_users'])}</b> ({conv:.1f}%)\n"
        f"Umumiy tushum: <b>{price_text(s['total_revenue'])}</b>\n"
        f"Yaratilgan hujjatlar: <b>{_fmt(s['total_docs'])}</b>\n\n"
        f"<i>Yangilangan: {datetime.now().strftime('%H:%M:%S')}</i>"
    )


@admin_router.message(Command("admin"), IsAdmin())
async def cmd_admin(message: Message):
    try:
        await message.answer(_dashboard_text(await _fetch_dashboard_stats()),
                             reply_markup=_dashboard_keyboard())
    except Exception as e:
        logger.error(f"Dashboard xatosi: {e}", exc_info=True)
        await message.answer("<b>Xato</b>\n\nStatistikani olishda muammo yuz berdi.")


@admin_router.callback_query(F.data == "adm_refresh", IsAdmin())
async def dashboard_refresh(callback: CallbackQuery):
    await callback.answer("Yangilanmoqda...")
    try:
        await callback.message.edit_text(_dashboard_text(await _fetch_dashboard_stats()),
                                         reply_markup=_dashboard_keyboard())
    except TelegramBadRequest:
        pass
    except Exception as e:
        logger.error(f"Refresh xatosi: {e}")


@admin_router.callback_query(F.data == "adm_close", IsAdmin())
async def dashboard_close(callback: CallbackQuery):
    await callback.answer("Yopildi")
    try:
        await callback.message.delete()
    except Exception:
        pass


@admin_router.callback_query(F.data == "adm_find_user", IsAdmin())
async def find_user_start(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.set_state(AdminStates.find_user_waiting_id)
    await callback.message.answer("<b>Foydalanuvchi qidirish</b>\n\nTelegram ID ni yuboring (faqat raqam).")


@admin_router.message(AdminStates.find_user_waiting_id, IsAdmin())
async def find_user_process(message: Message, state: FSMContext):
    await state.clear()
    if not message.text or not message.text.strip().isdigit():
        await message.answer("<b>Noto'g'ri ID</b>\n\nFaqat raqam kiriting.")
        return
    user_id = int(message.text.strip())
    user = await get_user(user_id)
    if not user:
        await message.answer(f"<b>Topilmadi</b>\n\nFoydalanuvchi <code>{user_id}</code> mavjud emas.")
        return
    await message.answer(
        f"<b>Foydalanuvchi topildi</b>\n\n"
        f"ID: <code>{user.tg_id}</code>\n"
        f"Ism: <b>{html.escape(user.full_name or '—')}</b>\n"
        f"Username: @{html.escape(user.username or '—')}\n"
        f"Balans: <b>{price_text(user.balance)}</b>\n"
        f"Hujjatlar: <b>{user.docs_count} ta</b>\n"
        f"Ro'yxatdan o'tgan: {user.created_at.strftime('%d.%m.%Y')}"
    )


# ══════════ BROADCAST ══════════

@admin_router.callback_query(F.data == "adm_broadcast", IsAdmin())
async def broadcast_start(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.set_state(AdminStates.broadcast_waiting_message)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✕ Bekor qilish", callback_data="adm_broadcast_cancel")]])
    await callback.message.answer(
        "<b>Broadcast yuborish</b>\n\nYubormoqchi bo'lgan xabarni shu yerga yozing. "
        "Matn, rasm, video yoki fayl bo'lishi mumkin.", reply_markup=kb)


@admin_router.callback_query(F.data == "adm_broadcast_cancel", IsAdmin())
async def broadcast_cancel(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer("Bekor qilindi")
    await callback.message.answer("<b>Broadcast bekor qilindi</b>")


@admin_router.message(AdminStates.broadcast_waiting_message, IsAdmin())
async def broadcast_preview(message: Message, state: FSMContext):
    await state.update_data(from_chat_id=message.chat.id, message_id=message.message_id)
    await state.set_state(AdminStates.broadcast_confirm)
    async with get_session() as session:
        total = await session.scalar(select(func.count(User.tg_id))) or 0
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"✓ Yuborish ({_fmt(total)} ga)", callback_data="adm_broadcast_confirm")],
        [InlineKeyboardButton(text="✕ Bekor qilish", callback_data="adm_broadcast_cancel")]])
    await message.answer(
        f"<b>Tasdiqlash</b>\n\nYuqoridagi xabar <b>{_fmt(total)}</b> foydalanuvchiga yuboriladi.",
        reply_markup=kb)


@admin_router.callback_query(F.data == "adm_broadcast_confirm", IsAdmin())
async def broadcast_execute(callback: CallbackQuery, state: FSMContext, bot: Bot):
    data = await state.get_data()
    await state.clear()
    from_chat_id, source_msg_id = data.get("from_chat_id"), data.get("message_id")
    if not from_chat_id or not source_msg_id:
        await callback.answer("Ma'lumot yo'qolgan", show_alert=True)
        return

    await callback.answer("Yuborish boshlandi...")
    status_msg = await callback.message.answer("<b>Broadcast boshlandi...</b>")

    async with get_session() as session:
        user_ids = [row[0] for row in (await session.execute(select(User.tg_id))).all()]

    total, sent, failed, blocked = len(user_ids), 0, 0, 0
    for i, uid in enumerate(user_ids, 1):
        try:
            await bot.copy_message(chat_id=uid, from_chat_id=from_chat_id, message_id=source_msg_id)
            sent += 1
        except TelegramForbiddenError:
            blocked += 1
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after)
            try:
                await bot.copy_message(chat_id=uid, from_chat_id=from_chat_id, message_id=source_msg_id)
                sent += 1
            except Exception:
                failed += 1
        except Exception as e:
            failed += 1
            logger.debug(f"Broadcast xatosi uid={uid}: {e}")
        await asyncio.sleep(0.05)

        if i % 25 == 0:
            try:
                await status_msg.edit_text(
                    f"<b>Broadcast davom etmoqda</b>\n\nJarayon: <b>{i} / {total}</b>\n"
                    f"Yuborildi: <b>{sent}</b>\nBloklangan: <b>{blocked}</b>\nXato: <b>{failed}</b>")
            except TelegramBadRequest:
                pass
    try:
        await status_msg.edit_text(
            f"<b>Broadcast yakunlandi!</b>\n\nJami: <b>{total}</b>\nYuborildi: <b>{sent}</b>\n"
            f"Bloklangan: <b>{blocked}</b>\nXato: <b>{failed}</b>")
    except Exception:
        pass
