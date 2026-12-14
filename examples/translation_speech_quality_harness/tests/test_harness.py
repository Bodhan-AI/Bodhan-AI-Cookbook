import json
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

from bodhan_eval.formatting import (
    check_latex_delimiters,
    check_markdown_fences,
    check_markdown_tables,
)
from bodhan_eval.numbers import check_numbers
from bodhan_eval.script_check import check_script
from bodhan_eval.units import check_units
from bodhan_eval.speech_text import speech_differences, word_error_rate
from bodhan_eval.entities import check_glossary

class CheckTests(unittest.TestCase):
    def test_clock_formatting(self):
        self.assertEqual(check_numbers("09:30", "৯:৩০"), [])
        self.assertTrue(check_numbers("09:30", "৯:৩৫"))
        self.assertTrue(check_numbers("ID 007", "ID 7"))

    def test_unclosed_markdown_fence(self):
        self.assertEqual(check_markdown_fences("```python\nprint(1)\n```"), [])
        flags = check_markdown_fences("Example:\n```python\nprint(1)")
        self.assertEqual(flags[0]["category"], "format")
        self.assertEqual(flags[0]["span"], [9, 12])

    def test_speech_alignment(self):
        expected = "open your book"
        transcript = "open your your book"
        self.assertAlmostEqual(word_error_rate(expected, transcript), 1 / 3)
        differences = speech_differences(expected, transcript)
        self.assertEqual(differences[0]["candidate_category"], "speech_repetition")
        start, end = differences[0]["transcript_span"]
        self.assertEqual(transcript[start:end], "your")

    def test_latex_delimiters(self):
        source = r"Use \(A = l \times w\) for the area."

        self.assertEqual(
            check_latex_delimiters(source, r"\(A = l \times w\)"),
            [],
        )

        broken = r"Area: \(A = l \times w"
        flag, = check_latex_delimiters(source, broken)
        self.assertEqual(flag["field"], "translation")
        start, end = flag["span"]
        self.assertEqual(broken[start:end], r"\(")

        flag, = check_latex_delimiters(source, "Use the area formula.")
        self.assertEqual(flag["field"], "source")

        code_example = "```python\n" + r'print("\(")' + "\n```\n"
        self.assertEqual(
            check_latex_delimiters(source, code_example + r"\(A = l \times w\)"),
            [],
        )

    def test_markdown_tables(self):
        source = "| Item | Count |\n| --- | ---: |\n| Pens | 4 |"
        intact = "| Supply | Total |\n| --- | ---: |\n| Writing pens | 4 |"
        self.assertEqual(check_markdown_tables(source, intact), [])

        broken = "| Supply | Total |\n| --- | ---: |\n| Writing pens |"
        flag, = check_markdown_tables(source, broken)
        start, end = flag["span"]
        self.assertEqual(flag["field"], "translation")
        self.assertEqual(broken[start:end], "| Writing pens |")

        flag, = check_markdown_tables(source, "Writing pens: 4")
        self.assertEqual(flag["field"], "source")
        self.assertEqual(check_markdown_tables(source, f"```\n{intact}\n```")[0]["field"], "source")

    def test_unit_preservation(self):
        self.assertEqual(check_units("Keep 30 cm clear.", "३० cm"), [])
        self.assertEqual(check_units("Keep 30 cm clear.", "30 centimeters"), [])
        self.assertEqual(check_units("Heat to 100 °C.", "१०० डिग्री सेल्सियस"), [])

        changed = "Keep 30 m clear."
        flag, = check_units("Keep 30 cm clear.", changed)
        start, end = flag["span"]
        self.assertEqual(flag["check"], "unit_preservation")
        self.assertEqual(changed[start:end], "m")

        self.assertEqual(check_units("12 m and 5 cm", "5 cm and 12 m"), [])
        self.assertEqual(check_units("30 cm and 30 m", "30 m and 30 cm"), [])

    def test_script_preservation(self):
        source = "Bring your notebook to class on Monday."
        hindi = "सोमवार को अपनी नोटबुक कक्षा में लाएँ।"
        bengali = "সোমবার ক্লাসে তোমার নোটবুক নিয়ে এসো।"

        self.assertEqual(check_script(source, hindi, "hi"), [])
        self.assertEqual(check_script(source, hindi + " PDF", "hi"), [])

        copied, = check_script(source, source, "hi")
        self.assertEqual(copied["category"], "wrong_language_or_script")

        wrong_script, = check_script(source, "  " + bengali, "hi")
        start, end = wrong_script["span"]
        self.assertEqual(("  " + bengali)[start:end], bengali[:-1])

        self.assertEqual(check_script(source, "`" + source + "`", "hi"), [])

    def test_glossary_preservation(self):
        source = "Mira handed the folder to Arjun."
        glossary = {"Arjun": ["Arjun", "अर्जुन"], "Ravi": ["रवि"]}

        self.assertEqual(check_glossary(source, "अर्जुन", glossary), [])
        self.assertEqual(check_glossary(source, "Arjun", glossary), [])

        flag, = check_glossary(source, "रवि", glossary)
        self.assertEqual(flag["category"], "entity")
        self.assertEqual(flag["field"], "source")
        start, end = flag["span"]
        self.assertEqual(source[start:end], "Arjun")

        self.assertEqual(check_glossary(source, "रवि", None), [])





class CliTests(unittest.TestCase):
    def test_ten_row_dataset(self):
        rows = [
            {
                "id": f"clean-{i}",
                "lang": "hi",
                "source": "100",
                "translation": "१००",
                "labels": [],
            }
            for i in range(6)
        ]
        rows.extend([
            {
                "id": "changed-number",
                "lang": "hi",
                "source": "100",
                "translation": "१०१",
                "labels": [{"type": "number", "field": "translation", "span": [0, 3]}],
            },
            {"id": "no-output", "lang": "hi", "source": "Hello."},
            {"id": "filtered", "lang": "ta", "source": "Hello."},
        ])

        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            dataset = folder / "data.jsonl"
            output = folder / "report"
            dataset.write_text(
                "invalid JSON\n" + "".join(json.dumps(row) + "\n" for row in rows),
                encoding="utf-8",
            )

            run = subprocess.run(
                [
                    sys.executable, "-m", "bodhan_eval",
                    "--dataset", str(dataset), "--langs", "hi",
                    "--out", str(output), "--max-cost-inr", "0",
                    "--no-judge", "--no-back-translate", "--no-transcribe",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            calibration = json.loads(
                (output / "calibration.json").read_text(encoding="utf-8")
            )

            self.assertEqual(summary["rows_read"], 10)
            self.assertEqual(summary["invalid_rows"], 1)
            self.assertEqual(summary["filtered_rows"], 1)
            self.assertEqual(summary["skipped_rows"], 1)
            self.assertEqual(summary["evaluated_rows"], 7)
            self.assertEqual(summary["flagged_rows"], 1)
            self.assertEqual(calibration["by_category"]["number"]["true_positive"], 1)
            self.assertEqual(calibration["false_alarms"]["reviewed_clean_rows"], 6)
            self.assertEqual(calibration["false_alarms"]["flagged_clean_rows"], 0)

    def test_silence_threshold_cli(self):
        def write_wav(path: Path, samples: list[int]) -> None:
            with wave.open(str(path), "wb") as audio:
                audio.setnchannels(1)
                audio.setsampwidth(2)
                audio.setframerate(1000)
                audio.writeframes(struct.pack(f"<{len(samples)}h", *samples))

        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            write_wav(folder / "gap_340ms.wav", [1000] * 200 + [0] * 340 + [1000] * 200)
            write_wav(folder / "gap_360ms.wav", [1000] * 200 + [0] * 360 + [1000] * 200)
            write_wav(folder / "all_silent_200ms.wav", [0] * 200)

            rows = [
                {"id": "gap-340ms", "lang": "hi", "source": "Test.", "audio": "gap_340ms.wav"},
                {"id": "gap-360ms", "lang": "hi", "source": "Test.", "audio": "gap_360ms.wav"},
                {"id": "all-silent-200ms", "lang": "hi", "source": "Test.", "audio": "all_silent_200ms.wav"},
            ]
            dataset = folder / "data.jsonl"
            output = folder / "report"
            dataset.write_text(
                "".join(json.dumps(row) + "\n" for row in rows),
                encoding="utf-8",
            )

            run = subprocess.run(
                [
                    sys.executable, "-m", "bodhan_eval",
                    "--dataset", str(dataset), "--langs", "hi",
                    "--out", str(output), "--max-cost-inr", "0",
                    "--no-judge", "--no-back-translate", "--no-transcribe",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(run.returncode, 0, run.stderr)

            items = {
                row["id"]: row
                for row in (
                    json.loads(line)
                    for line in (output / "items.jsonl").read_text(encoding="utf-8").splitlines()
                )
            }
            self.assertEqual(items["gap-340ms"]["flags"], [])
            self.assertEqual(len(items["gap-360ms"]["flags"]), 1)
            self.assertEqual(items["gap-360ms"]["flags"][0]["category"], "garbled_audio")
            self.assertEqual(len(items["all-silent-200ms"]["flags"]), 1)
            self.assertEqual(items["all-silent-200ms"]["flags"][0]["category"], "garbled_audio")