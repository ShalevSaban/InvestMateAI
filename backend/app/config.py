import os

from dotenv import load_dotenv

# חייב לרוץ לפני הגדרת Config — הערכים נקראים בזמן טעינת המחלקה.
load_dotenv()


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev_secret")
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY")

    # LLM provider — any OpenAI-compatible endpoint (OpenAI, Gemini, Groq, OpenRouter).
    # Defaults keep the original OpenAI behaviour when the new vars are unset.
    LLM_API_KEY = os.getenv("LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
    # rstrip: ה-SDK הישן מוסיף "/chat/completions", ו-slash כפול מחזיר 404
    LLM_API_BASE = os.getenv("LLM_API_BASE", "https://api.openai.com/v1").rstrip("/")
    LLM_MODEL = os.getenv("LLM_MODEL", "gpt-5-mini")
    TELEGRAM_BOT_USERNAME = os.getenv("TELEGRAM_BOT_USERNAME", "InvestMateAI_bot")
    REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    MAX_CACHED_CRITERIA = int(os.getenv("MAX_CACHED_CRITERIA", "100"))
    CRITERIA_TTL_DAYS = int(os.getenv("CRITERIA_TTL_DAYS", "90"))
    MAX_CONVERSATIONS_PER_AGENT = int(os.getenv("MAX_CONVERSATIONS_PER_AGENT", "10"))
    CONVERSATION_TTL_DAYS = int(os.getenv("CONVERSATION_TTL_DAYS", "7"))
    INSIGHT_TTL_DAYS = int(os.getenv("INSIGHT_TTL_DAYS", "7"))

