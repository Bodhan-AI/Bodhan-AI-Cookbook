from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace

import httpx2 as httpx
import openai
from livekit.agents import (
    APIConnectionError,
    APIConnectOptions,
    APIStatusError,
    APITimeoutError,
    tts,
)
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, NOT_GIVEN, NotGivenOr
from livekit.agents.utils import is_given

BODHAN_BASE_URL = "https://api.bodhan.ai/v1"
SAMPLE_RATE = 24000
NUM_CHANNELS = 1

SUPPORTED_LANGUAGES = frozenset(
    {
        "as", "bn", "brx", "doi", "en", "gu", "hi", "kn", "kok", "ks", "mai", "ml",
        "mni", "mr", "ne", "or", "pa", "sa", "sat", "sd", "ta", "te", "ur",
    }
)


@dataclass
class _TTSOptions:
    model: str
    voice: str
    language: str
    style: str | None


class BodhanTTS(tts.TTS):
    def __init__(
        self,
        *,
        voice: str = "Kavya",
        language: str = "hi",
        style: NotGivenOr[str] = NOT_GIVEN,
        model: str = "indic-speak",
        base_url: str = BODHAN_BASE_URL,
        api_key: NotGivenOr[str] = NOT_GIVEN,
        client: openai.AsyncClient | None = None,
    ) -> None:
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=False),
            sample_rate=SAMPLE_RATE,
            num_channels=NUM_CHANNELS,
        )
        _check_language(language)
        key = (
            api_key
            if is_given(api_key)
            else os.environ.get("BODHAN_SPEAK_KEY") or os.environ.get("BODHAN_API_KEY")
        )
        if client is None and not key:
            raise ValueError(
                "Bodhan API key is required: pass api_key or set BODHAN_SPEAK_KEY or BODHAN_API_KEY"
            )
        self._opts = _TTSOptions(
            model=model,
            voice=voice,
            language=language,
            style=style if is_given(style) else None,
        )
        self._owns_client = client is None
        self._client = client or openai.AsyncClient(
            max_retries=0,
            api_key=key,
            base_url=base_url,
            http_client=httpx.AsyncClient(
                timeout=httpx.Timeout(connect=15.0, read=30.0, write=5.0, pool=5.0),
                follow_redirects=True,
            ),
        )

    @property
    def model(self) -> str:
        return self._opts.model

    @property
    def provider(self) -> str:
        return "Bodhan"

    def update_options(
        self,
        *,
        voice: NotGivenOr[str] = NOT_GIVEN,
        language: NotGivenOr[str] = NOT_GIVEN,
        style: NotGivenOr[str | None] = NOT_GIVEN,
    ) -> None:
        if is_given(voice):
            self._opts.voice = voice
        if is_given(language):
            _check_language(language)
            self._opts.language = language
        if is_given(style):
            self._opts.style = style

    def synthesize(
        self, text: str, *, conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS
    ) -> BodhanChunkedStream:
        return BodhanChunkedStream(tts=self, input_text=text, conn_options=conn_options)

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.close()


class BodhanChunkedStream(tts.ChunkedStream):
    def __init__(self, *, tts: BodhanTTS, input_text: str, conn_options: APIConnectOptions) -> None:
        super().__init__(tts=tts, input_text=input_text, conn_options=conn_options)
        self._tts: BodhanTTS = tts
        self._opts = replace(tts._opts)

    async def _run(self, output_emitter: tts.AudioEmitter) -> None:
        instructions = {"lang": self._opts.language}
        if self._opts.style:
            instructions["style"] = self._opts.style
        try:
            async with self._tts._client.audio.speech.with_streaming_response.create(
                input=self.input_text,
                model=self._opts.model,
                voice=self._opts.voice,
                instructions=json.dumps(instructions),
                response_format="wav",
                timeout=httpx.Timeout(30, connect=self._conn_options.timeout),
            ) as response:
                output_emitter.initialize(
                    request_id=response.request_id or "",
                    sample_rate=SAMPLE_RATE,
                    num_channels=NUM_CHANNELS,
                    mime_type="audio/wav",
                )
                async for chunk in response.iter_bytes():
                    output_emitter.push(chunk)
            output_emitter.flush()
        except openai.APITimeoutError:
            raise APITimeoutError() from None
        except openai.APIStatusError as e:
            raise APIStatusError(
                e.message,
                status_code=e.status_code,
                request_id=e.request_id,
                body=e.body,
                retryable=e.status_code == 429 or e.status_code >= 502,
            ) from None
        except Exception as e:
            raise APIConnectionError() from e


def _check_language(language: str) -> None:
    if language not in SUPPORTED_LANGUAGES:
        raise ValueError(
            f"Bodhan TTS does not support language {language!r}; "
            f"use one of {sorted(SUPPORTED_LANGUAGES)}"
        )
