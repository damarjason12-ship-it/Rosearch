import os

def env_int(name: str, default: int = 0) -> int:
    value = os.getenv(name, "")
    try:
        return int(value) if value else default
    except ValueError:
        return default

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

NORMAL_CHANNEL_ID = env_int("NORMAL_CHANNEL_ID")
TINY_CHANNEL_ID = env_int("TINY_CHANNEL_ID")
PRIORITY_CHANNEL_ID = env_int("PRIORITY_CHANNEL_ID")
GC_REVIEW_CHANNEL_ID = env_int("GC_REVIEW_CHANNEL_ID")

DB_PATH = os.getenv("DB_PATH", "rosearch.db")
SCAN_INTERVAL_MINUTES = env_int("SCAN_INTERVAL_MINUTES", 2)
CCU_TRACK_INTERVAL_MINUTES = env_int("CCU_TRACK_INTERVAL_MINUTES", 30)
MAX_POSTS_PER_SCAN = env_int("MAX_POSTS_PER_SCAN", 1)
