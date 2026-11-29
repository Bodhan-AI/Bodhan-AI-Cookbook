import json

import pytest
from form_saathi.bodhan_client import BodhanClient, BodhanError, OcrFailed


class Resp:
    def __init__(self, status=200, body=None, content=b"", headers=None):
        self.status_code, self._body, self.content, self.headers = status, body, content, headers or {}
        self.ok = status < 400
        self.text = json.dumps(body) if body is not None else ""

    def json(self):
        return self._body


class Session:
    def __init__(self, responses):
        self.responses, self.urls = list(responses), []

    def post(self, url, **kw):
        self.urls.append((url, kw.get("json")))
        return self.responses.pop(0)


def chat(text):
    return Resp(200, {"choices": [{"message": {"content": text}}]})


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setenv("BODHAN_API_KEY", "placeholder-for-tests")


def test_translate_falls_back_to_chat_route_once():
    s = Session([Resp(404, {"detail": "Not Found"}), chat("உங்கள் பெயர் என்ன?"), chat("வணக்கம்")])
    c = BodhanClient(session=s, cache_dir=None)
    assert c.translate("What is your name?", "ta") == "உங்கள் பெயர் என்ன?"
    assert c.translate("Hello", "ta") == "வணக்கம்"
    assert [u.rsplit("/", 1)[-1] for u, _ in s.urls] == ["translate", "completions", "completions"]


def test_transliterate_chat_route_names_the_script_and_strips_echo():
    s = Session([Resp(404, {}), chat("Transliterate into roman script: Sunitha Devi")])
    c = BodhanClient(session=s, cache_dir=None)
    assert c.transliterate("சுனிதா தேவி", "ta") == "Sunitha Devi"
    assert s.urls[1][1]["messages"][0]["content"].startswith("Transliterate into roman script:")


def test_rate_limit_backs_off_then_succeeds():
    waits = []
    s = Session([Resp(429, {"detail": "Maximum rate limit reached for the model"}), chat("ok")])
    c = BodhanClient(session=s, cache_dir=None, sleep=waits.append)
    c._chat_route["translate"] = True
    assert c.translate("ok", "hi") == "ok"
    assert waits == [8.0]


def test_rate_limit_gives_up_after_two_waits():
    waits = []
    s = Session([Resp(429, {"error": {"message": "limit"}})] * 3)
    c = BodhanClient(session=s, cache_dir=None, sleep=waits.append)
    c._chat_route["translate"] = True
    with pytest.raises(BodhanError) as e:
        c.translate("ok", "hi")
    assert e.value.status == 429 and waits == [8.0, 20.0]


def test_ocr_502_is_an_ocr_failure():
    s = Session([Resp(502, {"error": {"message": "the recognizer did not return a usable transcription", "code": "502"}})])
    with pytest.raises(OcrFailed):
        BodhanClient(session=s, cache_dir=None).ocr(b"png")


def test_ephemeral_client_never_writes_answers_to_disk(tmp_path):
    s = Session([Resp(404, {}), chat("Ramesh Kumar")])
    c = BodhanClient(session=s, cache_dir=tmp_path).ephemeral()
    c.transliterate("ரமேஷ் குமார்", "ta")
    assert list(tmp_path.iterdir()) == []
