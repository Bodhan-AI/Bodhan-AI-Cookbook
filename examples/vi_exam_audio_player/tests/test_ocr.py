"""Offline tests for the OCR stage and the Bodhan client: no API calls, no key needed."""

import base64
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bodhan  # noqa: E402
import ocr  # noqa: E402

RESPONSE = {
    "choices": [{"finish_reason": "stop", "message": {"content": "..."}}],
    "blocks": [
        {"order": 2, "label": "Question", "text": "18. प्रश्न", "conf": 0.7},
        {"order": 0, "label": "Header", "text": "", "conf": 0.78},
        {"order": 1, "label": "Page-number", "text": "$$ \\frac{1}{4} = \\frac{1}{4} $$", "conf": 0.62},
        {"order": 3, "label": "Table", "text": "<table>...</table>", "conf": 0.69},
    ],
}


class FakeResponse:
    def __init__(self, status, payload=None, headers=None):
        self.status_code, self.ok = status, 200 <= status < 300
        self._payload, self.headers, self.text = payload or {}, headers or {}, ""

    def json(self):
        return self._payload


def test_content_blocks_drop_page_furniture_and_keep_order():
    assert [b["label"] for b in ocr.content_blocks(RESPONSE)] == ["Question", "Table"]


def test_ocr_page_is_cached(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(ocr, "CACHE", tmp_path)
    monkeypatch.setattr(bodhan, "post", lambda *a, **kw: calls.append(a) or FakeResponse(200, RESPONSE))
    assert ocr.ocr_page(b"page") == RESPONSE
    assert ocr.ocr_page(b"page") == RESPONSE
    assert len(calls) == 1


def test_unreadable_page_falls_back_to_lower_dpi_and_is_cached(tmp_path, monkeypatch):
    calls = []
    at_200 = "data:image/png;base64," + base64.b64encode(b"200").decode()

    def fake_post(*a, json, **kw):
        url = json["messages"][0]["content"][0]["image_url"]["url"]
        calls.append(url)
        if url == at_200:
            raise bodhan.BodhanError("502: the page was not transcribed", 502)
        return FakeResponse(200, RESPONSE)

    monkeypatch.setattr(ocr, "CACHE", tmp_path)
    monkeypatch.setattr(ocr, "render", lambda page, dpi=ocr.DPI: str(dpi).encode())
    monkeypatch.setattr(bodhan, "post", fake_post)
    assert ocr.ocr_document_page(None) == RESPONSE
    assert ocr.ocr_document_page(None) == RESPONSE  # second run comes from the cache
    assert len(calls) == 2  # one failure at 200 dpi, one success at 150


def test_budget_error_is_not_treated_as_an_unreadable_page(tmp_path, monkeypatch):
    def fake_post(*a, **kw):
        raise bodhan.BodhanError("429: Max budget limit reached.", 429)

    monkeypatch.setattr(ocr, "CACHE", tmp_path)
    monkeypatch.setattr(ocr, "render", lambda page, dpi=ocr.DPI: str(dpi).encode())
    monkeypatch.setattr(bodhan, "post", fake_post)
    try:
        ocr.ocr_document_page(None)
    except bodhan.BodhanError as e:
        assert e.status == 429
    else:
        raise AssertionError("expected BodhanError")


def test_post_backs_off_on_429_then_succeeds(monkeypatch):
    replies = [FakeResponse(429, headers={"retry-after": "0"}), FakeResponse(200, {"ok": True})]
    monkeypatch.setenv("BODHAN_OCR_API_KEY", "placeholder")
    monkeypatch.setattr(bodhan.requests, "post", lambda *a, **kw: replies.pop(0))
    assert bodhan.post("OCR", "/v1/chat/completions").json() == {"ok": True}


def test_post_does_not_retry_a_spent_budget(monkeypatch):
    calls = []
    budget = FakeResponse(429, {"error": {"code": "429", "message": "Max budget limit reached."}})
    budget.text = '{"error": {"message": "Max budget limit reached."}}'
    monkeypatch.setenv("BODHAN_OCR_API_KEY", "placeholder")
    monkeypatch.setattr(bodhan.requests, "post", lambda *a, **kw: calls.append(1) or budget)
    try:
        bodhan.post("OCR", "/v1/chat/completions")
    except RuntimeError as e:
        assert "budget" in str(e)
    assert len(calls) == 1


def test_post_gives_up_on_403_with_readable_error(monkeypatch):
    err = {"error": {"type": "permission_error", "message": "This key does not have access"}}
    monkeypatch.setenv("BODHAN_SPEAK_API_KEY", "placeholder")
    monkeypatch.setattr(bodhan.requests, "post", lambda *a, **kw: FakeResponse(403, err))
    try:
        bodhan.post("SPEAK", "/v1/audio/speech")
    except RuntimeError as e:
        assert "403 permission_error" in str(e)
    else:
        raise AssertionError("expected RuntimeError")


def test_post_waits_out_rate_limits_beyond_the_attempt_count(monkeypatch):
    limited = FakeResponse(429, {"detail": "Maximum rate limit reached for the model"}, headers={"retry-after": "0"})
    replies = [limited] * 5 + [FakeResponse(200, {"ok": True})]
    monkeypatch.setenv("BODHAN_SPEAK_API_KEY", "placeholder")
    monkeypatch.setattr(bodhan.requests, "post", lambda *a, **kw: replies.pop(0))
    assert bodhan.post("SPEAK", "/v1/audio/speech").json() == {"ok": True}


def test_post_waits_out_a_rate_limit_without_retry_after(monkeypatch):
    limited = FakeResponse(429, {"error": {"message": "litellm.RateLimitError: Maximum rate limit reached"}})
    limited.text = "litellm.RateLimitError: Maximum rate limit reached for the model"
    replies = [limited] * 4 + [FakeResponse(200, {"text": "ok"})]
    monkeypatch.setenv("BODHAN_TRANSCRIBE_API_KEY", "placeholder")
    monkeypatch.setattr(bodhan, "RATE_LIMIT_PAUSE", 0)
    monkeypatch.setattr(bodhan.requests, "post", lambda *a, **kw: replies.pop(0))
    assert bodhan.post("TRANSCRIBE", "/v1/audio/transcriptions").json() == {"text": "ok"}
