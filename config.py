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

DOC_PRICE = 5000                       # obektivka narxi
# Ustav fondini oshirish paketi (qaror + ustav) narxi. DIQQAT: bu vaqtincha qiymat —
# Render'da USTAV_PRICE o'zgaruvchisi bilan o'zingizning narxingizni qo'ying.
USTAV_PRICE = int(os.getenv("USTAV_PRICE", "30000"))
MIN_TOPUP = 5000
MAX_TOPUP = 500_000
STARS_PER_DOC = 30                     # DOC_PRICE so'mga teng Stars soni


def stars_for_price(price: int) -> int:
    """Istalgan narxni Stars ga aylantiradi (yuqoriga yaxlitlab)."""
    return max(1, -(-price * STARS_PER_DOC // DOC_PRICE))


PREVIEW_DPI = 110
WATERMARK_TEXT = "NAMUNA"

TEMP_DIR = "/tmp/obj"
PENDING_TTL_SECONDS = 2 * 60 * 60      # to'lanmagan hujjat 2 soatdan keyin o'chiriladi
MAX_PHOTO_B64_LEN = 8 * 1024 * 1024    # base64 uzunligi chegarasi (~6 MB rasm)

# Ustav fondini oshirish oqimi
TEMPLATES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")
MAX_PDF_BYTES = 10 * 1024 * 1024       # ro'yxatdan o'tkazuvchi sayt chegarasi: 10 MB

# ── AI qatlami: ovozni matnga aylantirish (OpenAI) ──
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
STT_MODEL = os.getenv("STT_MODEL", "gpt-transcribe")          # OpenAI tavsiya qilgan joriy model
STT_BASE_URL = os.getenv("STT_BASE_URL", OPENAI_BASE_URL).rstrip("/")
STT_LANGUAGES = [x.strip() for x in os.getenv("STT_LANGUAGES", "uz").split(",") if x.strip()]
STT_USE_HINTS = os.getenv("STT_USE_HINTS", "1") != "0"        # prompt/keywords maslahatlari
MAX_VOICE_SECONDS = int(os.getenv("MAX_VOICE_SECONDS", "60"))
AI_DAILY_LIMIT = int(os.getenv("AI_DAILY_LIMIT", "30"))       # bir foydalanuvchiga kuniga AI xabar soni
# Ma'lumot ajratish modeli. Kichik va arzon: gpt-6-luna. Aniqlik yetmasa: gpt-6-astra.
EXTRACT_MODEL = os.getenv("EXTRACT_MODEL", "gpt-6-luna")
# AI yordamchi hamma foydalanuvchiga ochiqmi? Sinov davrida faqat adminlar (0). Ochish: AI_PUBLIC=1
AI_PUBLIC = os.getenv("AI_PUBLIC", "0") == "1"

ADMIN_GROUP_ID = int(os.getenv("ADMIN_GROUP_ID", "0"))
ADMIN_LIST = [int(x.strip()) for x in os.getenv("ADMIN_LIST", "").split(",") if x.strip().isdigit()]
