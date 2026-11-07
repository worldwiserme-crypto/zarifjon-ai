"""Telegram WebApp initData tekshiruvi (HMAC-SHA256)."""
import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl


def validate_init_data(init_data: str, bot_token: str, max_age: int = 86400) -> int | None:
    """initData haqiqiy bo'lsa — foydalanuvchi ID sini, aks holda None qaytaradi."""
    if not init_data or not bot_token:
        return None
    try:
        parsed = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = parsed.pop("hash", None)
        if not received_hash:
            return None

        check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
        secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
        calc = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calc, received_hash):
            return None

        auth_date = int(parsed.get("auth_date", "0"))
        if max_age and time.time() - auth_date > max_age:
            return None

        user = json.loads(parsed.get("user", "{}"))
        uid = int(user.get("id", 0))
        return uid or None
    except Exception:
        return None
