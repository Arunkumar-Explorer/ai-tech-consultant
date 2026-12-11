import os
from pathlib import Path
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[2]
load_dotenv(ROOT_DIR / ".env")

ANTHROPIC_API_KEY: str = os.getenv("ANTHROPIC_API_KEY", "")
CLAUDE_FAST_MODEL: str = os.getenv("CLAUDE_FAST_MODEL", "claude-haiku-4-5")
CLAUDE_SMART_MODEL: str = os.getenv("CLAUDE_SMART_MODEL", "claude-sonnet-4-6")

DATA_DIR = ROOT_DIR / "task1-knowledge-brain" / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "knowledge_brain.sqlite"
CHROMA_DIR = DATA_DIR / "chroma_db"

DEFAULT_SITEMAP_URL = "https://support.brilliantdirectories.com/support/sitemap.xml"

# Approximate USD per 1M tokens (converted at 86 INR/USD) for live telemetry
MODEL_PRICING_USD_PER_1M: dict[str, tuple[float, float]] = {
    "haiku": (1.00, 5.00),
    "sonnet": (3.00, 15.00),
}
USD_TO_INR = 86.0


def estimate_cost_inr(model: str, input_tokens: int, output_tokens: int) -> float:
    tier = "sonnet" if "sonnet" in model.lower() else "haiku"
    in_rate, out_rate = MODEL_PRICING_USD_PER_1M[tier]
    usd = (input_tokens * in_rate + output_tokens * out_rate) / 1_000_000
    return round(usd * USD_TO_INR, 4)
