"""Settings, loaded from the .env file next to this script."""
import os
from pathlib import Path

BASE = Path(__file__).resolve().parent


def _load_env():
    p = BASE / ".env"
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env()


def env(key, default=""):
    return os.environ.get(key, default)


def save_env(key, value):
    """Change one setting in .env (used by Telegram commands, so no SSH is needed)."""
    p = BASE / ".env"
    lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
    out, found = [], False
    for line in lines:
        if line.strip().startswith(key + "="):
            out.append(f"{key}={value}")
            found = True
        else:
            out.append(line)
    if not found:
        out.append(f"{key}={value}")
    p.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.environ[key] = str(value)


# Telegram
TELEGRAM_TOKEN = env("TELEGRAM_TOKEN")
ALLOWED_CHAT_ID = env("ALLOWED_CHAT_ID")

# Main (cheap) model - any OpenAI-compatible API
LLM_BASE_URL = env("LLM_BASE_URL", "https://api.deepseek.com/v1")
LLM_API_KEY = env("LLM_API_KEY")
LLM_MODEL = env("LLM_MODEL", "deepseek-chat")
PRICE_IN = float(env("PRICE_IN", "0.08"))     # USD per 1M input tokens
PRICE_OUT = float(env("PRICE_OUT", "0.64"))   # USD per 1M output tokens

# Backup (stronger) model, used only when the main one gets stuck
FALLBACK_BASE_URL = env("FALLBACK_BASE_URL", "https://api.anthropic.com/v1")
FALLBACK_API_KEY = env("FALLBACK_API_KEY")
FALLBACK_MODEL = env("FALLBACK_MODEL", "claude-haiku-5-5")
FALLBACK_PRICE_IN = float(env("FALLBACK_PRICE_IN", "0.10"))
FALLBACK_PRICE_OUT = float(env("FALLBACK_PRICE_OUT", "0.50"))

# Agent
MAX_STEPS = int(env("MAX_STEPS", "40"))
HEADLESS = env("HEADLESS", "false").lower() == "true"
LIVE_VIEW_URL = env("LIVE_VIEW_URL", "(live view not set up)")
ANSWER_TIMEOUT = int(env("ANSWER_TIMEOUT", "1800"))     # seconds to wait for your reply
APPROVAL_TIMEOUT = int(env("APPROVAL_TIMEOUT", "3600"))

# Paths
DATA_DIR = BASE / "data"
DATA_DIR.mkdir(exist_ok=True)
PROFILE_PATH = BASE / "profile.json"
BROWSER_DIR = DATA_DIR / "chrome-profile"
DB_PATH = DATA_DIR / "tracker.db"
