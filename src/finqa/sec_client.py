"""Polite SEC EDGAR client: declared User-Agent, at most ~8 requests/second, disk cache.

SEC fair-access policy: declare a User-Agent with a name and contact e-mail and
stay under 10 requests per second. https://www.sec.gov/os/accessing-edgar-data
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

import requests

MIN_INTERVAL_S = 0.125  # 8 requests/second, under the SEC limit of 10


class SecClient:
    def __init__(self, user_agent: str, cache_dir: Path):
        if not user_agent or "@" not in user_agent:
            raise ValueError(
                "SEC_USER_AGENT must hold your name and contact e-mail, "
                'e.g. SEC_USER_AGENT="Jane Doe jane@example.com" (SEC fair-access policy).'
            )
        self.session = requests.Session()
        self.session.headers.update(
            {"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"}
        )
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._last = 0.0

    def _wait_turn(self) -> None:
        with self._lock:
            delay = self._last + MIN_INTERVAL_S - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            self._last = time.monotonic()

    def _cache_path(self, url: str) -> Path:
        return self.cache_dir / (hashlib.sha256(url.encode()).hexdigest()[:32] + ".bin")

    def get_bytes(self, url: str, use_cache: bool = True) -> bytes:
        path = self._cache_path(url)
        if use_cache and path.exists():
            return path.read_bytes()
        for attempt in range(5):
            self._wait_turn()
            resp = self.session.get(url, timeout=60)
            if resp.status_code == 429 or resp.status_code >= 500:
                time.sleep(2 ** attempt)
                continue
            resp.raise_for_status()
            path.write_bytes(resp.content)
            return resp.content
        raise RuntimeError(f"SEC request kept failing: {url}")

    def get_json(self, url: str, use_cache: bool = True) -> dict:
        return json.loads(self.get_bytes(url, use_cache=use_cache))

    def get_text(self, url: str, use_cache: bool = True) -> str:
        return self.get_bytes(url, use_cache=use_cache).decode("utf-8", errors="replace")


TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc_nodash}/{doc}"
