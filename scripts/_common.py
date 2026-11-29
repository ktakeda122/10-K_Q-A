"""Shared setup for the scripts: settings, companies, and the loaded data."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from finqa.companies import load_companies  # noqa: E402
from finqa.config import get_settings  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
settings = get_settings()
companies = load_companies(settings.companies_csv)
