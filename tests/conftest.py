import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from receipts.config import Settings  # noqa: E402
from receipts.sources import CoinGecko, SolanaRPC  # noqa: E402

FIX = Path(__file__).parent / "fixtures" / "bonk"
BONK = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


class FakeHTTP:
    """Serves recorded fixtures by URL shape; records every call."""

    def __init__(self, overrides=None):
        self.data = {
            "token": load("gt_token.json"),
            "info": load("gt_info.json"),
            "pools": load("gt_pools.json"),
            "contract": load("cg_contract.json"),
            "getAccountInfo": load("rpc_account.json"),
            "getTokenLargestAccounts": load("rpc_largest.json"),
        }
        for k, fn in (overrides or {}).items():
            self.data[k] = fn(copy.deepcopy(self.data[k]))
        self.calls = []

    def get(self, url, headers=None, timeout=30):
        self.calls.append((url, dict(headers or {})))
        path = url.split("?")[0]
        if path.endswith("/info"):
            return self.data["info"]
        if path.endswith("/pools"):
            return self.data["pools"]
        if "/coins/solana/contract/" in path:
            return self.data["contract"]
        if "/tokens/" in path:
            return self.data["token"]
        raise AssertionError(f"unexpected URL {url}")

    def post(self, url, payload, timeout=30, retries=4):
        self.calls.append((url, payload))
        res = self.data[payload["method"]]
        return res


@pytest.fixture
def settings(tmp_path):
    return Settings(state_dir=str(tmp_path / "state"), cache_ttl=0)


@pytest.fixture
def fake():
    return FakeHTTP()


def clients(settings, fake):
    return CoinGecko(settings, get=fake.get), SolanaRPC(settings, post=fake.post)
