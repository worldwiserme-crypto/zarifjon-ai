"""Yo'lchi Bot — ma'lumotlar bazasi modellari (PostgreSQL + SQLAlchemy async)."""
from sqlalchemy import (
    Column, BigInteger, Integer, String, DateTime, Boolean, ForeignKey, Index,
    UniqueConstraint, func
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, relationship


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    tg_id = Column(BigInteger, primary_key=True)
    username = Column(String(64), nullable=True)
    full_name = Column(String(200), nullable=True)
    balance = Column(Integer, default=0, nullable=False)
    docs_count = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=func.now(), nullable=False)
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now())

    # "noload": har bir User o'qilganda barcha tranzaksiya/shablon/hujjatlarni
    # yuklab yubormaslik uchun (oldin lazy="selectin" — bazani sekinlashtirardi)
    transactions = relationship("Transaction", back_populates="user", lazy="noload")
    templates = relationship("Template", back_populates="user", lazy="noload")
    documents = relationship("Document", back_populates="user", lazy="noload")

    def has_enough_balance(self, price: int) -> bool:
        return self.balance >= price


class Transaction(Base):
    __tablename__ = "transactions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_tg_id = Column(BigInteger, ForeignKey("users.tg_id"), nullable=False, index=True)
    tx_type = Column(String(20), nullable=False)          # topup / purchase / refund
    amount = Column(Integer, nullable=False)
    provider = Column(String(30), nullable=True)
    provider_tx_id = Column(String(200), nullable=True)
    status = Column(String(20), default="pending", nullable=False)
    description = Column(String(500), nullable=True)
    created_at = Column(DateTime, default=func.now(), nullable=False)

    user = relationship("User", back_populates="transactions")

    __table_args__ = (
        Index("ix_tx_status", "status"),
        Index("ix_tx_created", "created_at"),
        Index("ix_tx_provider_txid", "provider", "provider_tx_id"),
    )


class Template(Base):
    __tablename__ = "templates"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_tg_id = Column(BigInteger, ForeignKey("users.tg_id"), nullable=False, index=True)
    name = Column(String(200), nullable=True)
    data = Column(JSONB, nullable=False)
    is_default = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=func.now(), nullable=False)
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now())

    user = relationship("User", back_populates="templates")


class Document(Base):
    __tablename__ = "documents"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_tg_id = Column(BigInteger, ForeignKey("users.tg_id"), nullable=False, index=True)
    file_id = Column(String(500), nullable=False)
    file_name = Column(String(300), nullable=True)
    fullname = Column(String(200), nullable=True)
    script = Column(String(5), default="lat")
    price_paid = Column(Integer, default=0)
    created_at = Column(DateTime, default=func.now(), nullable=False)

    user = relationship("User", back_populates="documents")

    __table_args__ = (
        Index("ix_doc_user_created", "user_tg_id", "created_at"),
    )


class Entity(Base):
    """Korxona (MChJ) ma'lumotlari — keyingi safar qayta kiritmaslik uchun.
    DIQQAT: bu yerda ishtirokchining pasport/JShShIR/manzili SAQLANMAYDI."""
    __tablename__ = "entities"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_tg_id = Column(BigInteger, ForeignKey("users.tg_id"), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    stir = Column(String(9), nullable=True)
    data = Column(JSONB, nullable=False)
    created_at = Column(DateTime, default=func.now(), nullable=False)
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("user_tg_id", "stir", name="uq_entity_user_stir"),
    )


class Case(Base):
    """Buyurtma (ish): holati va narxi. Maxfiy ma'lumot saqlanmaydi."""
    __tablename__ = "cases"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_tg_id = Column(BigInteger, ForeignKey("users.tg_id"), nullable=False, index=True)
    entity_id = Column(Integer, ForeignKey("entities.id"), nullable=True)
    kind = Column(String(30), nullable=False)               # ustav_oshirish
    status = Column(String(20), default="preview", nullable=False)  # preview/paid/delivered/failed
    price = Column(Integer, default=0, nullable=False)
    meta = Column(JSONB, nullable=True)                     # korxona nomi, summalar (maxfiy emas)
    created_at = Column(DateTime, default=func.now(), nullable=False)
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now())

    __table_args__ = (
        Index("ix_case_user_created", "user_tg_id", "created_at"),
    )
