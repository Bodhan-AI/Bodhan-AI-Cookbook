import os

from bodhan_tts import BODHAN_BASE_URL, BodhanTTS
from dotenv import load_dotenv
from livekit.agents import Agent, AgentSession, JobContext, WorkerOptions, cli
from livekit.plugins import openai, silero

load_dotenv()

LANGUAGE = os.environ.get("BODHAN_LANGUAGE", "hi")
VOICE = os.environ.get("BODHAN_VOICE", "Kavya")

INSTRUCTIONS = (
    f"You are a friendly voice assistant. Always reply in the language with ISO code '{LANGUAGE}', "
    "written in its native script. Keep every reply to one or two short sentences. "
    "Your words are spoken aloud, so never use markdown, lists, emojis or symbols."
)


class Assistant(Agent):
    def __init__(self) -> None:
        super().__init__(instructions=INSTRUCTIONS)


def build_session() -> AgentSession:
    return AgentSession(
        stt=openai.STT(
            model="indic-transcribe",
            language=LANGUAGE,
            base_url=BODHAN_BASE_URL,
            api_key=os.environ.get("BODHAN_TRANSCRIBE_KEY") or os.environ["BODHAN_API_KEY"],
            use_realtime=False,
        ),
        llm=openai.LLM(
            model=os.environ["LLM_MODEL"],
            base_url=os.environ["LLM_BASE_URL"],
            api_key=os.environ["LLM_API_KEY"],
        ),
        tts=BodhanTTS(voice=VOICE, language=LANGUAGE),
        vad=silero.VAD.load(),
    )


async def entrypoint(ctx: JobContext) -> None:
    await ctx.connect()
    session = build_session()
    await session.start(room=ctx.room, agent=Assistant())
    await session.generate_reply(instructions="Greet the user in one short sentence.")


if __name__ == "__main__":
    cli.run_app(WorkerOptions(entrypoint_fnc=entrypoint))
