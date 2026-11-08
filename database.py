"""Yo'lchi Bot — asinxron baza (SQLAlchemy 2.0 + asyncpg)."""
import os
import logging
import ssl as _ssl
from contextlib import asynccontextmanager
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker

from models import Base, User, Transaction, Template, Document, Entity, Case

logger = logging.getLogger(__name__)

RAW_URL = os.getenv("DATABASE_URL", "postgresql+asyncpg://user:pass@localhost:5432/obektivka")


def _normalize_url(url: str) -> tuple[str, dict]:
    """Railway 'postgres://' / 'postgresql://' beradi; asyncpg 'sslmode' ni tanimaydi."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            url = "postgresql+asyncpg://" + url[len(prefix):]
            break
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query))
    connect_args = {}
    sslmode = query.pop("sslmode", None)
    if sslmode in ("require", "verify-ca", "verify-full"):
        ctx = _ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = _ssl.CERT_NONE
        connect_args["ssl"] = ctx
    url = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))
    return url, connect_args


DATABASE_URL, _CONNECT_ARGS = _normalize_url(RAW_URL)

engine = create_async_engine(
    DATABASE_URL,
    pool_size=5,
    max_overflow=10,
    pool_timeout=30,
    pool_recycle=1800,
    pool_pre_ping=True,
    echo=False,
    connect_args=_CONNECT_ARGS,
)

async_session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)


@asynccontextmanager
async def get_session() -> AsyncSession:
    session = async_session_factory()
    try:
        yield session
        await session.commit()
    except Exception as e:
        await session.rollback()
        logger.error(f"DB session xatosi: {e}", exc_info=True)
        raise
    finally:
        await session.close()


async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("✅ DB jadvallar tayyor.")


async def dispose_db():
    await engine.dispose()
    logger.info("🔌 DB ulanishlar yopildi.")


# ══════════ USER ══════════

async def get_or_create_user(tg_id: int, username: str | None = None,
                             full_name: str | None = None) -> User | None:
    try:
        async with get_session() as session:
            user = await session.get(User, tg_id)
            if user is not None:
                if username and user.username != username:
                    user.username = username
                if full_name and user.full_name != full_name:
                    user.full_name = full_name
                return user

            user = User(tg_id=tg_id, username=username, full_name=full_name, balance=0, docs_count=0)
            session.add(user)
            await session.flush()
            logger.info(f"Yangi foydalanuvchi: tg_id={tg_id}")
            return user
    except IntegrityError:
        # Ikki so'rov bir vaqtda yaratmoqchi bo'ldi — mavjudini qaytaramiz
        return await get_user(tg_id)
    except Exception as e:
        logger.error(f"get_or_create_user xatosi: {e}", exc_info=True)
        return None


async def get_user(tg_id: int) -> User | None:
    try:
        async with get_session() as session:
            return await session.get(User, tg_id)
    except Exception as e:
        logger.error(f"get_user xatosi: {e}", exc_info=True)
        return None


# ══════════ BALANS ══════════

async def topup_balance(tg_id: int, amount: int, provider: str,
                        provider_tx_id: str | None = None) -> Transaction | None:
    """Hisobni to'ldirish. provider_tx_id takrorlansa — ikkinchi marta yozilmaydi."""
    try:
        async with get_session() as session:
            result = await session.execute(select(User).where(User.tg_id == tg_id).with_for_update())
            user = result.scalar_one_or_none()
            if not user:
                logger.warning(f"topup_balance: user topilmadi tg_id={tg_id}")
                return None

            if provider_tx_id:
                dup = await session.execute(
                    select(Transaction.id).where(
                        Transaction.provider == provider,
                        Transaction.provider_tx_id == provider_tx_id,
                        Transaction.tx_type == "topup",
                    ).limit(1)
                )
                if dup.scalar_one_or_none() is not None:
                    logger.warning(f"Takroriy topup rad etildi: {provider}/{provider_tx_id}")
                    return None

            user.balance += amount
            tx = Transaction(
                user_tg_id=tg_id, tx_type="topup", amount=amount, provider=provider,
                provider_tx_id=provider_tx_id, status="success",
                description=f"{provider} orqali {amount} so'm kiritildi",
            )
            session.add(tx)
            await session.flush()
            logger.info(f"Topup: user={tg_id}, +{amount}, provider={provider}")
            return tx
    except Exception as e:
        logger.error(f"topup_balance xatosi: {e}", exc_info=True)
        return None


async def deduct_balance(tg_id: int, price: int, description: str = "") -> Transaction | None:
    try:
        async with get_session() as session:
            result = await session.execute(select(User).where(User.tg_id == tg_id).with_for_update())
            user = result.scalar_one_or_none()
            if not user or user.balance < price:
                return None

            user.balance -= price
            user.docs_count += 1
            tx = Transaction(
                user_tg_id=tg_id, tx_type="purchase", amount=price, provider="internal",
                status="success", description=description or f"Obektivka uchun {price} so'm",
            )
            session.add(tx)
            await session.flush()
            logger.info(f"Deduct: user={tg_id}, -{price}, balance={user.balance}")
            return tx
    except Exception as e:
        logger.error(f"deduct_balance xatosi: {e}", exc_info=True)
        return None


async def refund_balance(tg_id: int, amount: int, description: str = "") -> bool:
    """Fayl yetkazib bo'lmaganda yechilgan pulni qaytarish."""
    try:
        async with get_session() as session:
            result = await session.execute(select(User).where(User.tg_id == tg_id).with_for_update())
            user = result.scalar_one_or_none()
            if not user:
                return False
            user.balance += amount
            user.docs_count = max(0, user.docs_count - 1)
            session.add(Transaction(
                user_tg_id=tg_id, tx_type="refund", amount=amount, provider="internal",
                status="success", description=description or "Fayl yetkazilmadi — qaytarildi",
            ))
            return True
    except Exception as e:
        logger.error(f"refund_balance xatosi: {e}", exc_info=True)
        return False


# ══════════ SHABLON ══════════

async def save_template(tg_id: int, data: dict, name: str | None = None) -> Template | None:
    try:
        async with get_session() as session:
            await session.execute(
                update(Template).where(Template.user_tg_id == tg_id, Template.is_default == True)
                .values(is_default=False)
            )
            tpl = Template(user_tg_id=tg_id, name=name or data.get("fullname", "Nomsiz"),
                           data=data, is_default=True)
            session.add(tpl)
            await session.flush()
            return tpl
    except Exception as e:
        logger.error(f"save_template xatosi: {e}", exc_info=True)
        return None


async def get_default_template(tg_id: int) -> dict | None:
    try:
        async with get_session() as session:
            result = await session.execute(
                select(Template).where(Template.user_tg_id == tg_id, Template.is_default == True)
                .order_by(Template.updated_at.desc()).limit(1)
            )
            tpl = result.scalar_one_or_none()
            return tpl.data if tpl else None
    except Exception as e:
        logger.error(f"get_default_template xatosi: {e}", exc_info=True)
        return None


# ══════════ HUJJAT ARXIVI ══════════

async def save_document(tg_id: int, file_id: str, file_name: str, fullname: str,
                        script: str, price_paid: int) -> Document | None:
    try:
        async with get_session() as session:
            doc = Document(user_tg_id=tg_id, file_id=file_id, file_name=file_name,
                           fullname=fullname, script=script, price_paid=price_paid)
            session.add(doc)
            await session.flush()
            return doc
    except Exception as e:
        logger.error(f"save_document xatosi: {e}", exc_info=True)
        return None


async def get_user_documents(tg_id: int, limit: int = 20) -> list[Document]:
    try:
        async with get_session() as session:
            result = await session.execute(
                select(Document).where(Document.user_tg_id == tg_id)
                .order_by(Document.created_at.desc()).limit(limit)
            )
            return list(result.scalars().all())
    except Exception as e:
        logger.error(f"get_user_documents xatosi: {e}", exc_info=True)
        return []


# ══════════ KORXONALAR (Entity) ══════════

async def _find_entity(session, tg_id: int, stir: str) -> Entity | None:
    res = await session.execute(
        select(Entity).where(Entity.user_tg_id == tg_id, Entity.stir == stir).limit(1))
    return res.scalar_one_or_none()


async def save_entity(tg_id: int, stir: str, name: str, data: dict) -> Entity | None:
    """Korxonani saqlaydi yoki (shu STIR bo'yicha) yangilaydi."""
    for attempt in (1, 2):
        try:
            async with get_session() as session:
                ent = await _find_entity(session, tg_id, stir)
                if ent:
                    ent.name = name[:200]
                    ent.data = data
                else:
                    ent = Entity(user_tg_id=tg_id, stir=stir, name=name[:200], data=data)
                    session.add(ent)
                await session.flush()
                return ent
        except IntegrityError:
            continue        # parallel so'rov yaratib qo'ydi — qayta urinamiz (endi yangilanadi)
        except Exception as e:
            logger.error(f"save_entity xatosi: {e}", exc_info=True)
            return None
    return None


async def list_entities(tg_id: int, limit: int = 20) -> list[Entity]:
    try:
        async with get_session() as session:
            res = await session.execute(
                select(Entity).where(Entity.user_tg_id == tg_id)
                .order_by(Entity.updated_at.desc()).limit(limit))
            return list(res.scalars().all())
    except Exception as e:
        logger.error(f"list_entities xatosi: {e}", exc_info=True)
        return []


# ══════════ BUYURTMA (Case) ══════════

async def create_case(tg_id: int, kind: str, price: int, entity_id: int | None = None,
                      meta: dict | None = None) -> Case | None:
    try:
        async with get_session() as session:
            case = Case(user_tg_id=tg_id, kind=kind, price=price, entity_id=entity_id,
                        meta=meta, status="preview")
            session.add(case)
            await session.flush()
            return case
    except Exception as e:
        logger.error(f"create_case xatosi: {e}", exc_info=True)
        return None


async def set_case_status(case_id: int | None, status: str) -> None:
    if not case_id:
        return
    try:
        async with get_session() as session:
            await session.execute(update(Case).where(Case.id == case_id).values(status=status))
    except Exception as e:
        logger.error(f"set_case_status xatosi: {e}", exc_info=True)
