"""A Hindi voice agent: Bodhan hears the user, an LLM answers, Bodhan speaks.

Run it, then open http://localhost:7860 and talk to the bot:

    pip install -r requirements.txt
    python bodhan_voice_bot.py

Environment (or a .env file next to this script, see .env.example):

    BODHAN_API_KEY        a key with access to indic-transcribe and indic-speak
    BODHAN_STT_API_KEY    optional: a separate key for indic-transcribe
    BODHAN_TTS_API_KEY    optional: a separate key for indic-speak
    OPENAI_API_KEY        the LLM that writes the replies
    OPENAI_BASE_URL       optional: any OpenAI-compatible LLM API, e.g. OpenRouter
    LLM_MODEL             optional: the model name there, default "gpt-4.1"
    BOT_LANGUAGE          optional Bodhan language code, default "hi"
    BOT_VOICE             optional indic-speak voice, default "Kavya"
"""

import os

from dotenv import load_dotenv
from loguru import logger
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import LLMRunFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.workers.runner import WorkerRunner
from pipecat_bodhan_stt import BodhanSTTService
from pipecat_bodhan_tts import BodhanHttpTTSService

load_dotenv(override=True)

LANGUAGE = os.getenv("BOT_LANGUAGE", "hi")
VOICE = os.getenv("BOT_VOICE", "Kavya")
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4.1")

transport_params = {
    "webrtc": lambda: TransportParams(audio_in_enabled=True, audio_out_enabled=True),
}


def bodhan_key(model_env: str) -> str:
    """Bodhan keys are scoped to models: prefer a per-model key, else the shared one."""
    return os.getenv(model_env) or os.environ["BODHAN_API_KEY"]


async def run_bot(transport: BaseTransport, runner_args: RunnerArguments):
    stt = BodhanSTTService(
        api_key=bodhan_key("BODHAN_STT_API_KEY"),
        settings=BodhanSTTService.Settings(language=LANGUAGE),
    )

    tts = BodhanHttpTTSService(
        api_key=bodhan_key("BODHAN_TTS_API_KEY"),
        settings=BodhanHttpTTSService.Settings(
            voice=VOICE, language=LANGUAGE, style="Customer Care"
        ),
    )

    llm = OpenAILLMService(
        api_key=os.environ["OPENAI_API_KEY"],
        base_url=os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1",
        settings=OpenAILLMService.Settings(
            model=LLM_MODEL,
            # Spoken replies are short. A cap also stops providers such as
            # OpenRouter from reserving credit for the model's full output limit.
            max_tokens=300,
            system_instruction=(
                f"You are a helpful customer-care assistant in a voice conversation. "
                f"Always reply in the language with code '{LANGUAGE}', in its native "
                f"script. Your replies are spoken aloud, so answer in one or two short, "
                f"plain sentences without emojis, lists or formatting."
            ),
        ),
    )

    context = LLMContext()
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer()),
    )

    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            user_aggregator,
            llm,
            tts,
            transport.output(),
            assistant_aggregator,
        ]
    )

    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
        idle_timeout_secs=runner_args.pipeline_idle_timeout_secs,
    )

    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker)

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Client connected")
        context.add_message(
            {"role": "developer", "content": "Greet the user and ask how you can help."}
        )
        await worker.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected")
        await runner.cancel()

    await runner.run()


async def bot(runner_args: RunnerArguments):
    """Bot entry point for the Pipecat development runner."""
    transport = await create_transport(runner_args, transport_params)
    await run_bot(transport, runner_args)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
