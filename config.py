import os

from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))


class Config:
    APP_VERSION = os.environ.get("APP_VERSION", "1.0.0")  # shown in Settings > About (no version was defined before)
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-change-me-in-production")
    # MySQL example: mysql+pymysql://woundscan:password@localhost/woundscan
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL", "sqlite:///" + os.path.join(BASE_DIR, "woundscan.db")
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
    UPLOAD_FOLDER = os.environ.get("UPLOAD_FOLDER", os.path.join(BASE_DIR, "uploads"))
    MAX_CONTENT_LENGTH = 20 * 1024 * 1024  # 20 MB per upload
    UNET_WEIGHTS = os.environ.get(
        "UNET_WEIGHTS", os.path.join(BASE_DIR, "ml", "weights", "unet_wound.pt")
    )
    DEFAULT_PX_PER_CM = float(os.environ.get("DEFAULT_PX_PER_CM", "40"))
    # Size of the plain calibration sticker patients are given (diameter of a round one / side of a square one).
    # A detected sticker only *suggests* this scale; the patient confirms (or corrects) it before it is used.
    REFERENCE_STICKER_CM = float(os.environ.get("REFERENCE_STICKER_CM", "2.0"))
    # OpenRouter - AI image analysis and assistant
    OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
    OPENROUTER_MODEL = os.environ.get("OPENROUTER_MODEL", "anthropic/claude-sonnet-5.5")
    OPENROUTER_BASE_URL = os.environ.get("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")
    OPENROUTER_TIMEOUT = int(os.environ.get("OPENROUTER_TIMEOUT", "120"))
    # Comma-separated backups OpenRouter tries in order when the main model is busy or rate-limited.
    OPENROUTER_FALLBACK_MODELS = [m.strip() for m in os.environ.get("OPENROUTER_FALLBACK_MODELS", "").split(",") if m.strip()]
    # Reasoning ("thinking") models spend tokens before answering: give them room and keep thinking short.
    OPENROUTER_MAX_TOKENS = int(os.environ.get("OPENROUTER_MAX_TOKENS", "0")) or None
    OPENROUTER_REASONING_EFFORT = os.environ.get("OPENROUTER_REASONING_EFFORT", "")

    # Firebase web config (public client identifiers; access is controlled by Firebase security rules)
    FIREBASE_CONFIG = {
        "apiKey": os.environ.get("FIREBASE_API_KEY", ""),
        "authDomain": os.environ.get("FIREBASE_AUTH_DOMAIN", ""),
        "projectId": os.environ.get("FIREBASE_PROJECT_ID", ""),
        "storageBucket": os.environ.get("FIREBASE_STORAGE_BUCKET", ""),
        "messagingSenderId": os.environ.get("FIREBASE_MESSAGING_SENDER_ID", ""),
        "appId": os.environ.get("FIREBASE_APP_ID", ""),
        "measurementId": os.environ.get("FIREBASE_MEASUREMENT_ID", ""),
    }

    FIREBASE_CLOCK_SKEW_SECONDS = int(os.environ.get("FIREBASE_CLOCK_SKEW_SECONDS", "60"))

    # Support staff: accounts (by e-mail, comma-separated) that may read and answer patients' support requests at
    # /support/tickets. Empty = nobody; requests are still saved and visible to the patient who sent them.
    SUPPORT_STAFF_EMAILS = [e.strip().lower() for e in os.environ.get("SUPPORT_STAFF_EMAILS", "").split(",") if e.strip()]

    ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "bmp", "webp", "tif", "tiff"}
