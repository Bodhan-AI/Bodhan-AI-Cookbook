"""Offline regression tests. Never read real inputs or credentials."""

import io
import json
import os
import tempfile
import unittest
import wave
from argparse import Namespace
from pathlib import Path
from unittest.mock import Mock, patch

import app
import study


def wav():
    data = io.BytesIO()
    with wave.open(data, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(b"\x00\x10\x00\xf0" * 400)
    return data.getvalue()


def result(text, english):
    choice = {"finish_reason": "stop", "message": {"content": english}}
    transcript = Mock(status_code=200)
    transcript.json.return_value = {"text": text}
    translation = Mock(status_code=200)
    translation.json.return_value = {"choices": [choice]}
    return [transcript, translation, Mock(status_code=200, content=wav())]


class RecipeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        template = Path(__file__).with_name("listener.html").resolve()
        os.chdir(temp.name)
        Path("listener.html").write_bytes(template.read_bytes())
        Path("sample_data").mkdir()
        for case in study.CASES:
            Path(f"sample_data/{case}.wav").write_bytes(wav())
        self.run_args = Namespace(command="run", allow_api=True)
        self.replay_args = Namespace(command="replay", replace=("लाभ", "लैब"), allow_api=True)
        env = patch.dict(os.environ, {"BODHAN_API_KEY": "example"}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        network = patch("app.requests.post")
        self.post = network.start()
        self.addCleanup(network.stop)

    def test_replay_and_blinding(self):
        self.post.side_effect = (
            result("लाभ चार बजे", "Benefit at four")
            + result("लाभ तीन बजे", "Profit at three")
            + result("", "Lab at four")[1:]
            + result("", "Lab at three")[1:]
        )
        os.environ["BODHAN_TRANSLATE_KEY"] = "translation-only"
        app.generate(self.run_args)
        app.generate(self.replay_args)
        calls = self.post.call_args_list
        self.assertEqual(len(calls), 10)
        self.assertEqual(calls[0].kwargs["data"]["language"], "hi")
        self.assertEqual(calls[6].kwargs["headers"]["Authorization"], "Bearer translation-only")
        self.assertEqual(calls[6].kwargs["json"]["messages"][0]["content"], "लैब चार बजे")
        self.assertEqual(calls[7].kwargs["json"]["input"], "Lab at four")
        self.assertIn("लाभ", Path("outputs/original/A.json").read_text(encoding="utf-8"))
        study.prepare(4)
        assignments = json.loads(Path("outputs/assignments.json").read_text())
        self.assertCountEqual(
            assignments.values(), [[g, o] for g in ("original", "replay") for o in ("AB", "BA")]
        )
        pages = list(Path("outputs/send").glob("*.html"))
        self.assertEqual(len(pages), 4)
        for page in pages:
            html = page.read_text(encoding="utf-8")
            self.assertNotRegex(html, "लाभ|Benefit|Lab at|translation-only|__PACK__")
        with self.assertRaises(ValueError):
            study.prepare(4)

    def test_preflight_validates_both_clips_before_billing(self):
        self.run_args.allow_api = False
        with self.assertRaises(ValueError):
            app.generate(self.run_args)
        self.run_args.allow_api = True
        Path("sample_data/B.wav").write_bytes(wav()[:-10])
        with self.assertRaises(ValueError):
            app.generate(self.run_args)
        self.post.assert_not_called()

    def test_ambiguous_edit_makes_no_calls(self):
        self.post.side_effect = result("लाभ", "Benefit") + result("लाभ लाभ", "Benefit benefit")
        app.generate(self.run_args)
        with self.assertRaisesRegex(ValueError, "exactly one"):
            app.generate(self.replay_args)
        self.assertEqual(self.post.call_count, 6)
        self.assertFalse(Path("outputs/replay").exists())

    def test_no_retry_when_rate_limited(self):
        self.post.return_value.status_code = 429
        with self.assertRaisesRegex(ValueError, "limit"):
            app.generate(self.run_args)
        self.post.assert_called_once()

    def test_score_respects_order_and_separates_uncertainty(self):
        assignments = {"x": ["original", "BA"], "y": ["original", "AB"]}
        a = {"event": "lab", "hour": "4"}
        b = {"event": "laboratory", "hour": "3"}
        replies = [
            {"id": "x", "answers": [b, a]},
            {"id": "y", "answers": [b, {"event": "unclear", "hour": "ask"}]},
        ]
        counts = study.summarize(assignments, replies)["original"]
        self.assertEqual((counts["joint"], counts["pair"], counts["wrong"], counts["ask"]), (2, 1, 1, 1))
        self.assertEqual(counts["cases"]["B"]["ask"], 1)
        for invalid in ([], replies * 2, [{"id": "x", "answers": [a]}], [{"id": "z", "answers": [b, a]}]):
            with self.assertRaises(ValueError):
                study.summarize(assignments, invalid)
