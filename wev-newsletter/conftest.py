import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# The newsletter borrows the scraper's Tavily, LLM and database helpers.
sys.path[:0] = [str(ROOT / "wev-newsletter"), str(ROOT / "wev-scraper")]
