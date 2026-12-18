import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

# Tests must never reach a live API or depend on a developer's .env. load_dotenv() does not
# override variables that already exist, so blanking them here also covers CLI subprocesses.
for _name in (
    "BODHAN_TRANSLATE_KEY",
    "BODHAN_SPEAK_KEY",
    "BODHAN_TRANSCRIBE_KEY",
    "BODHAN_API_KEY",
    "LLM_BASE_URL",
    "LLM_MODEL",
    "LLM_API_KEY",
):
    os.environ[_name] = ""
