import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from bodhan_eval.formatting import check_markdown_fences
from bodhan_eval.numbers import check_numbers
from bodhan_eval.speech_text import speech_differences, word_error_rate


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