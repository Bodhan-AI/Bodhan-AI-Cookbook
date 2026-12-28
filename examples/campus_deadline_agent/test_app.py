"""Offline regression tests; do not require an API key."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from app import Block, Bodhan, Fixture, analyse, export_calendar, iso_dates, report_html


class AgentTests(unittest.TestCase):
    def test_fixture(self):
        fixture = Fixture(Path(__file__).parent / "sample_data/notice_fixture.json")
        report = analyse(fixture.ocr(Path("unused")), fixture, "te", source_language="te")
        self.assertEqual([c["date"] for c in report["candidates"]], ["2027-01-15", "2027-01-22"])
        self.assertEqual(len(report["review"]), 3)
        self.assertEqual(len(fixture.trace), 5)

    def test_native_digits(self):
        self.assertEqual(iso_dates("తేదీ ౨౦౨౭-౦౧-౧౫"), {"2027-01-15"})

    def test_invalid_or_ambiguous_date(self):
        self.assertEqual(iso_dates("2027-02-30 and 01/02/2027"), set())

    def test_relative_date_abstains_without_translation(self):
        client = Mock(trace=[])
        report = analyse([Block("Tomorrow")], client, "en", source_language="te")
        self.assertFalse(report["candidates"])
        client.translate.assert_not_called()

    def test_translation_date_drift(self):
        client = Mock(trace=[])
        client.translate.return_value = "Submit by 2027-01-16"
        report = analyse([Block("ముగింపు 2027-01-15")], client, "en", source_language="te")
        self.assertFalse(report["candidates"])
        self.assertIn("changed", report["review"][0]["reason"])

    def test_target_translation_drift(self):
        client = Mock(trace=[])
        client.translate.side_effect = ["Submit by 2027-01-15", "2027-01-16"]
        self.assertFalse(analyse([Block("2027-01-15")], client, "hi", source_language="te")["candidates"])

    def test_low_layout_confidence(self):
        client = Mock(trace=[])
        report = analyse([Block("Submit by 2027-01-15", confidence=0.5)], client, "en", source_language="en")
        self.assertFalse(report["candidates"])

    def test_cancellation(self):
        client = Mock(trace=[])
        report = analyse([Block("The deadline on 2027-01-15 is cancelled.")], client, "en", source_language="en")
        self.assertFalse(report["candidates"])

    def test_open_date_not_deadline(self):
        report = analyse([Block("Applications open 2027-01-15.")], Mock(trace=[]), "en", source_language="en")
        self.assertFalse(report["candidates"])

    def test_multiple_dates(self):
        client = Mock(trace=[])
        self.assertFalse(analyse([Block("Submit from 2027-01-10 by 2027-01-15.")], client, "en", source_language="en")["candidates"])

    def test_limit(self):
        with self.assertRaises(ValueError):
            analyse([Block("x")] * 13, Mock(trace=[]), "en", source_language="en")

    def test_no_key(self):
        with self.assertRaises(ValueError):
            Bodhan("")

    def test_export_requires_selected_candidate(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "test.ics"
            with self.assertRaises(ValueError):
                export_calendar({"candidates": []}, 1, path)
            self.assertFalse(path.exists())

    def test_calendar_encoding(self):
        source = "Submit by 2027-01-15, test; " + "తెలుగు" * 20
        report = analyse([Block(source)], Mock(trace=[]), "en", source_language="en")
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "test.ics"
            export_calendar(report, 1, path)
            body = path.read_bytes()
            self.assertIn(b"DTSTART;VALUE=DATE:20270115", body)
            self.assertIn(b"DTEND;VALUE=DATE:20270116", body)
            self.assertTrue(all(len(line) <= 75 for line in body.split(b"\r\n")))
            self.assertIn(b"\\,", body)

    def test_html_escape(self):
        report = analyse([Block("Submit by 2027-01-15 <script>alert(1)</script>")],
                         Mock(trace=[]), "en", source_language="en")
        report["mode"] = "fixture"
        self.assertNotIn("<script>", report_html(report))
        self.assertIn("&lt;script&gt;", report_html(report))

    def test_ocr_payload_and_fallback(self):
        client = Bodhan("dummy")
        client._post = Mock(return_value={"choices": [{"message": {"content": "hello"}}]})
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "notice.png"
            p.write_bytes(b"\x89PNG\r\n\x1a\n")
            self.assertEqual(client.ocr(p), [Block("hello")])
        endpoint, body = client._post.call_args.args
        self.assertEqual(endpoint, "/v1/chat/completions")
        self.assertEqual(body["model"], "indic-ocr")
        self.assertTrue(body["messages"][0]["content"][0]["image_url"]["url"].startswith("data:image/png;base64,"))

    def test_model_specific_keys(self):
        client = Bodhan(ocr_key="dummy-ocr", translate_key="dummy-translate")
        self.assertEqual(client.ocr_key, "dummy-ocr")
        self.assertEqual(client.translate_key, "dummy-translate")

    def test_translation_payload(self):
        client = Bodhan("dummy")
        client._post = Mock(return_value={"choices": [{"message": {"content": "hello"}}]})
        self.assertEqual(client.translate("నమస్కారం", "en"), "hello")
        client._post.assert_called_once_with("/v1/chat/completions", {"model": "indic-translate", "messages": [{"role": "user", "content": "నమస్కారం"}], "target_language_code": "en"})


if __name__ == "__main__":
    unittest.main()
