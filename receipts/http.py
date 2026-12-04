"""Small HTTP helper with retry/backoff for public, rate-limited APIs."""
from __future__ import annotations

import time
from typing import Any

import requests

USER_AGENT = "receipts-agent/0.1 (+longtail hackathon)"


class FetchError(RuntimeError):
    pass


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
    return s


_SESSION = _session()


def get_json(url: str, headers: dict | None = None, timeout: float = 30.0, retries: int = 4) -> Any:
    return _request("GET", url, headers=headers, timeout=timeout, retries=retries)


def post_json(url: str, payload: dict, headers: dict | None = None, timeout: float = 30.0,
              retries: int = 4) -> Any:
    return _request("POST", url, headers=headers, json=payload, timeout=timeout, retries=retries)


def _request(method: str, url: str, retries: int, **kw) -> Any:
    delay = 2.0
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = _SESSION.request(method, url, **kw)
            if resp.status_code == 429 or resp.status_code >= 500:
                wait = float(resp.headers.get("Retry-After", delay))
                last = FetchError(f"{resp.status_code} from {url.split('?')[0]}")
                if attempt < retries:
                    time.sleep(min(wait, 30.0))
                    delay *= 2
                    continue
                raise last
            if resp.status_code >= 400:
                raise FetchError(f"{resp.status_code} from {url.split('?')[0]}: {resp.text[:200]}")
            data = resp.json()
            # JSON-RPC rate limits come back as 200 with an error object on some RPCs
            if isinstance(data, dict) and isinstance(data.get("error"), dict) \
                    and data["error"].get("code") == 429 and attempt < retries:
                time.sleep(delay)
                delay *= 2
                last = FetchError("RPC 429")
                continue
            return data
        except (requests.ConnectionError, requests.Timeout) as e:
            last = e
            if attempt < retries:
                time.sleep(delay)
                delay *= 2
                continue
            raise FetchError(f"network error for {url.split('?')[0]}: {e}") from e
    raise FetchError(str(last))
