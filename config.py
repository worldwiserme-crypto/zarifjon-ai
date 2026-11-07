"""Yo'lchi Bot — konfiguratsiya va narxlar."""
import hashlib
import os

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
# Oxiridagi "/" olib tashlanadi (aks holda "https://x.app//webhook" bo'lib qoladi)
WEBHOOK_HOST = os.getenv("WEBHOOK_HOST", "").strip().rstrip("/")
PORT = int(os.getenv("PORT", 8080))
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql+asyncpg://user:pass@localhost/obektivka")

# Telegram webhook maxfiy tokeni (ixtiyoriy env; berilmasa BOT_TOKEN dan hosil qilinadi)
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET") or hashlib.sha256(
    ("wh:" + BOT_TOKEN).encode()).hexdigest()[:64]
# Click/Payme callback himoyasi. Bo'sh bo'lsa /payment/callback o'chirilgan hisoblanadi.
PAYMENT_WEBHOOK_SECRET = os.getenv("PAYMENT_WEBHOOK_SECRET", "")

DOC_PRICE = 5000
MIN_TOPUP = 5000
MAX_TOPUP = 500_000
STARS_PER_DOC = 30

PREVIEW_DPI = 110
WATERMARK_TEXT = "NAMUNA"

TEMP_DIR = "/tmp/obj"
PENDING_TTL_SECONDS = 2 * 60 * 60      # to'lanmagan hujjat 2 soatdan keyin o'chiriladi
MAX_PHOTO_B64_LEN = 8 * 1024 * 1024    # base64 uzunligi chegarasi (~6 MB rasm)

ADMIN_GROUP_ID = int(os.getenv("ADMIN_GROUP_ID", "0"))
ADMIN_LIST = [int(x.strip()) for x in os.getenv("ADMIN_LIST", "").split(",") if x.strip().isdigit()]
