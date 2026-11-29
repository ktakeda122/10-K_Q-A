"""Settings read from the environment (.env). One place for every knob."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env", override=True)

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    llm_provider: str
    llm_model: str
    judge_model: str
    openai_api_key: str
    openrouter_api_key: str
    embeddings: str
    retrieval: str
    local_embedding_model: str
    openai_embedding_model: str
    sec_user_agent: str
    data_dir: Path

    @property
    def companies_csv(self) -> Path:
        return ROOT / "config" / "companies.csv"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def facts_dir(self) -> Path:
        return self.data_dir / "facts"

    @property
    def filings_dir(self) -> Path:
        return self.data_dir / "filings"

    @property
    def index_dir(self) -> Path:
        return self.data_dir / "index"

    @property
    def results_dir(self) -> Path:
        return self.data_dir / "results"


def get_settings() -> Settings:
    data_dir = Path(os.getenv("DATA_DIR", "data"))
    if not data_dir.is_absolute():
        data_dir = ROOT / data_dir
    llm_model = os.getenv("LLM_MODEL", "")
    return Settings(
        llm_provider=os.getenv("LLM_PROVIDER", "openai").strip().lower(),
        llm_model=llm_model,
        judge_model=os.getenv("JUDGE_MODEL") or llm_model,
        openai_api_key=os.getenv("OPENAI_API_KEY", ""),
        openrouter_api_key=os.getenv("OPENROUTER_API_KEY", ""),
        embeddings=os.getenv("EMBEDDINGS", "local").strip().lower(),
        retrieval=os.getenv("RETRIEVAL", "hybrid").strip().lower(),
        local_embedding_model=os.getenv(
            "LOCAL_EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2"
        ),
        openai_embedding_model=os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small"),
        sec_user_agent=os.getenv("SEC_USER_AGENT", ""),
        data_dir=data_dir,
    )
