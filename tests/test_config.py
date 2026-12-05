import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _source(tmp_path, env_lines):
    (tmp_path / ".env").write_text("\n".join(env_lines) + "\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != "RECEIPTS_SIGNING_KEY"}
    env["PYTHONPATH"] = str(ROOT)
    out = subprocess.run([sys.executable, "-c", "import receipts.app as a; print(a.SIGNING_KEY_SOURCE)"],
                         cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


def test_signing_key_is_read_from_local_dotenv(tmp_path):
    # regression: the key used to be read before .env was loaded, so it was silently ignored
    assert _source(tmp_path, ["RECEIPTS_SIGNING_KEY=test-only-value-not-a-secret"]) == "configured"


def test_without_key_each_process_uses_its_own(tmp_path):
    assert _source(tmp_path, ["RECEIPTS_CACHE_TTL=90"]) == "per-process"
