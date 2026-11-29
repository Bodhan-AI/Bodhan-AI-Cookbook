"""The only module that talks to Bodhan. One method per model, with caching and readable errors.

Route notes (November 2026): POST /translate and POST /transliterate return 404 (cookbook issue #34).
Both models answer on /v1/chat/completions, so the client tries the documented route once and switches
for the rest of the session. On the chat route indic-transliterate ignores `language`/`script`, so the
target script is named in the message instead.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import time
from pathlib import Path

import requests
from PIL import Image

from . import config


class BodhanError(RuntimeError):
    def __init__(self, status: int, code: str | None, message: str, request_id: str | None = None):
        self.status, self.code, self.request_id = status, code, request_id
        super().__init__(f"{status} {code or ''}: {message}" + (f" (request_id={request_id})" if request_id else ""))


class OcrFailed(BodhanError):
    """indic-ocr could not transcribe the page (usually a 502 'recognizer … truncated')."""


def _pixel_key(png: bytes) -> bytes:
    """Cache key from the decoded pixels, not the PNG bytes (encoders differ between Pillow versions)."""
    try:
        im = Image.open(io.BytesIO(png))
        im.load()
        return f"{im.mode}{im.size}".encode() + im.tobytes()
    except Exception:  # noqa: BLE001 - not an image we can decode: fall back to the raw bytes
        return png


def _error_from(resp: requests.Response) -> BodhanError:
    try:
        err = resp.json().get("error") or {}
        msg, code, rid = err.get("message") or resp.text, err.get("code"), err.get("request_id")
    except ValueError:
        msg, code, rid = resp.text[:300], None, None
    cls = OcrFailed if resp.status_code == 502 else BodhanError
    return cls(resp.status_code, str(code) if code else None, str(msg)[:400], rid)


class BodhanClient:
    def __init__(self, session: requests.Session | None = None, cache_dir: Path | None = config.CACHE,
                 sleep=time.sleep):
        self.session = session or requests.Session()
        self.cache_dir = cache_dir
        self.sleep = sleep
        self._chat_route = {"translate": False, "transliterate": False}
        self._memo: dict[str, str] = {}
        self._memo_file = cache_dir / "text_cache.json" if cache_dir else None
        if cache_dir:
            cache_dir.mkdir(parents=True, exist_ok=True)
            if self._memo_file.exists():
                try:
                    self._memo = json.loads(self._memo_file.read_text(encoding="utf-8"))
                except ValueError:
                    self._memo = {}

    def ephemeral(self) -> BodhanClient:
        """A client that keeps nothing on disk, for anything derived from a person's answers (PII)."""
        c = BodhanClient(session=self.session, cache_dir=None, sleep=self.sleep)
        c._chat_route = self._chat_route  # share what we learned about the routes
        return c

    def _remember(self, key: str, value: str) -> str:
        """Translations/transliterations are cached on disk: questions repeat across forms and sessions."""
        self._memo[key] = value
        if self._memo_file:
            self._memo_file.write_text(json.dumps(self._memo, ensure_ascii=False), encoding="utf-8")
        return value

    # ------------------------------------------------------------------ plumbing
    def _post(self, capability: str, path: str, **kwargs) -> requests.Response:
        headers = {"Authorization": f"Bearer {config.api_key(capability)}"}
        if "json" in kwargs:
            headers["Content-Type"] = "application/json"
        timeout = config.TIMEOUT if capability in ("ocr", "speak") else 60
        backoff = (8.0, 20.0)  # model-level 429s ("Maximum rate limit reached for the model") carry no Retry-After
        for attempt in range(len(backoff) + 1):
            try:
                resp = self.session.post(config.BASE_URL + path, headers=headers, timeout=timeout, **kwargs)
            except requests.Timeout as e:
                raise BodhanError(504, "timeout", f"{config.MODELS[capability]} did not answer in {timeout}s") from e
            if resp.status_code != 429 or attempt == len(backoff) or "budget" in resp.text.lower():
                return resp  # an exhausted budget does not recover by waiting
            # Back off (bounded, two waits at most), then surface the error rather than looping.
            wait = float(resp.headers.get("Retry-After") or backoff[attempt])
            self.sleep(min(wait, 30.0))
        return resp

    def _cache_path(self, kind: str, payload: bytes, suffix: str) -> Path | None:
        if not self.cache_dir:
            return None
        return self.cache_dir / f"{kind}_{hashlib.sha256(payload).hexdigest()[:20]}{suffix}"

    def _chat(self, capability: str, body: dict) -> str:
        resp = self._post(capability, "/v1/chat/completions", json={"model": config.MODELS[capability], **body})
        if not resp.ok:
            raise _error_from(resp)
        choice = resp.json()["choices"][0]
        return (choice["message"].get("content") or "").strip()

    # ---------------------------------------------------------------------- OCR
    def ocr_cached(self, png: bytes) -> dict | None:
        """A previously stored OCR result for exactly this image, without calling the API."""
        cached = self._cache_path("ocr", _pixel_key(png), ".json")
        if cached and cached.exists():
            data = json.loads(cached.read_text(encoding="utf-8"))
            return None if "failed" in data else data
        return None

    def ocr(self, png: bytes, table_format: str = "html") -> dict:
        """One page image (PNG bytes) -> {'markdown', 'blocks': [...]}. Cached by image hash, failures too."""
        cached = self._cache_path("ocr", _pixel_key(png), ".json")
        if cached and cached.exists():
            data = json.loads(cached.read_text(encoding="utf-8"))
            if "failed" in data:  # this exact image made indic-ocr fail before: don't pay for it again
                raise OcrFailed(502, "ocr_failed", data["failed"] + " (cached)")
            return data
        url = "data:image/png;base64," + base64.b64encode(png).decode()
        resp = self._post("ocr", "/v1/chat/completions", json={
            "model": config.MODELS["ocr"], "table_format": table_format,
            "messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": url}}]}],
        })
        if not resp.ok:
            err = _error_from(resp)
            if isinstance(err, OcrFailed) and cached:
                cached.write_text(json.dumps({"failed": str(err)[:300]}), encoding="utf-8")
            raise err
        data = resp.json()
        result = {"markdown": data["choices"][0]["message"].get("content") or "", "blocks": data.get("blocks", [])}
        if cached:
            cached.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        return result

    # ---------------------------------------------------------------- translate
    def translate(self, text: str, target_language: str) -> str:
        text = text.strip()
        if not text:
            return text
        key = json.dumps(["translate", text, target_language], ensure_ascii=False)
        if key in self._memo:
            return self._memo[key]
        out = None
        if not self._chat_route["translate"]:
            resp = self._post("translate", "/translate", json={"text": text, "target_language": target_language})
            if resp.status_code == 404:
                self._chat_route["translate"] = True
            elif not resp.ok:
                raise _error_from(resp)
            else:
                out = resp.json()["translation"]
        if out is None:
            out = self._chat("translate", {"target_language": target_language,
                                           "messages": [{"role": "user", "content": text}]})
        return self._remember(key, out)

    # ------------------------------------------------------------ transliterate
    def transliterate(self, text: str, language: str, script: str = "roman") -> str:
        """Change script, not language. `language` is the language of the text, `script` is what you want out."""
        text = text.strip()
        if not text:
            return text
        key = json.dumps(["transliterate", text, language, script], ensure_ascii=False)
        if key in self._memo:
            return self._memo[key]
        out = None
        if not self._chat_route["transliterate"]:
            resp = self._post("transliterate", "/transliterate",
                              json={"text": text, "language": language, "script": script})
            if resp.status_code == 404:
                self._chat_route["transliterate"] = True
            elif not resp.ok:
                raise _error_from(resp)
            else:
                out = resp.json()["transliteration"]
        if out is None:
            target = "roman" if script == "roman" else config.SCRIPT_NAMES.get(language, language)
            instruction = f"Transliterate into {target} script: "
            out = self._chat("transliterate", {"messages": [{"role": "user", "content": instruction + text}]})
            if out.lower().startswith(instruction.lower()):  # the model occasionally echoes the instruction
                out = out[len(instruction):]
        return self._remember(key, out.strip())

    # -------------------------------------------------------------------- speak
    def speak(self, text: str, voice: str, lang: str, style: str | None = config.SPEAK_STYLE) -> bytes:
        """Text (a sentence or two) -> WAV bytes (PCM16, 24 kHz, mono). Cached by (text, voice, lang, style)."""
        instructions = {"lang": lang, **({"style": style} if style else {})}
        body = {"model": config.MODELS["speak"], "input": text, "voice": voice, "instructions": json.dumps(instructions)}
        cached = self._cache_path("tts", json.dumps(body, ensure_ascii=False, sort_keys=True).encode(), ".wav")
        if cached and cached.exists():
            return cached.read_bytes()
        resp = self._post("speak", "/v1/audio/speech", json=body)
        if not resp.ok:
            raise _error_from(resp)
        if cached:
            cached.write_bytes(resp.content)
        return resp.content  # WAV, even though the response is labelled audio/mpeg

    # --------------------------------------------------------------- transcribe
    def transcribe(self, wav: bytes, language: str | None = None, filename: str = "answer.wav") -> str:
        data = {"model": config.MODELS["transcribe"], **({"language": language} if language else {})}
        resp = self._post("transcribe", "/v1/audio/transcriptions",
                          files={"file": (filename, wav, "audio/wav")}, data=data)
        if not resp.ok:
            raise _error_from(resp)
        return (resp.json().get("text") or "").strip()
