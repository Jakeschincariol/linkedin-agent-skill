import os
from pathlib import Path


APP_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.getenv("JOB_PORTAL_DATA_DIR", APP_ROOT / "data")).expanduser()
DATABASE_PATH = Path(os.getenv("JOB_PORTAL_DATABASE", DATA_DIR / "jobs.sqlite3")).expanduser()
UPLOAD_DIR = DATA_DIR / "resumes"
GENERATED_DIR = DATA_DIR / "generated"
CONFIG_DIR = APP_ROOT / "config"

POLL_INTERVAL_MINUTES = int(os.getenv("POLL_INTERVAL_MINUTES", "30"))
DAILY_APPLICATION_CAP = int(os.getenv("DAILY_APPLICATION_CAP", "15"))
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "").strip().lower()
LLM_MODEL = os.getenv("LLM_MODEL", "").strip()
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
GOOGLE_JOBS_API_KEY = os.getenv("GOOGLE_JOBS_API_KEY", "")
ADZUNA_APP_ID = os.getenv("ADZUNA_APP_ID", "")
ADZUNA_APP_KEY = os.getenv("ADZUNA_APP_KEY", "")


def ensure_directories() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    GENERATED_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
