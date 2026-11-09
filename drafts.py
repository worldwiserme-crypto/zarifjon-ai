"""Suhbatdan yig'ilgan qoralamalar (xotirada, 2 soat). Faqat maxfiy bo'lmagan ma'lumot:
korxona nomi, summalar, qaror raqami, direktor va hokazo. Pasport/JShShIR bu yerga HECH QACHON tushmaydi."""
from datetime import datetime

from config import PENDING_TTL_SECONDS

_drafts: dict[int, dict] = {}


def get(uid: int) -> dict | None:
    return _drafts.get(uid)


def get_or_new(uid: int) -> dict:
    d = _drafts.get(uid)
    if d is None:
        now = datetime.now()
        d = {"facts": {}, "entity": None, "entity_for": None, "created_at": now, "updated_at": now}
        _drafts[uid] = d
    return d


def touch(uid: int) -> None:
    if uid in _drafts:
        _drafts[uid]["updated_at"] = datetime.now()


def clear(uid: int) -> None:
    _drafts.pop(uid, None)


def purge_expired() -> None:
    now = datetime.now()
    for uid, d in list(_drafts.items()):
        if (now - d["updated_at"]).total_seconds() > PENDING_TTL_SECONDS:
            _drafts.pop(uid, None)
