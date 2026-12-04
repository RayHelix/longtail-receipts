from receipts import http


def test_backoff_never_zero_and_honours_larger_retry_after():
    assert http._backoff("0", 1.5) == 1.5            # Retry-After: 0 must not cause instant hammering
    assert http._backoff(None, 3.0) == 3.0
    assert http._backoff("7", 1.5) == 7.0
    assert http._backoff("999", 1.5) == 20.0         # capped
    assert http._backoff("Wed, 21 Oct 2026 07:28:00 GMT", 2.0) == 2.0


def test_retries_wait_between_429s(monkeypatch):
    sleeps = []

    class Resp:
        status_code = 429
        headers = {"Retry-After": "0"}

    monkeypatch.setattr(http._SESSION, "request", lambda *a, **k: Resp())
    monkeypatch.setattr(http.time, "sleep", lambda s: sleeps.append(s))
    try:
        http.get_json("https://example.invalid/x", retries=3)
    except http.FetchError:
        pass
    assert sleeps == [1.5, 3.0, 6.0]
