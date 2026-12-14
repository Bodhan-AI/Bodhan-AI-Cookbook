import struct
import tempfile
import unittest
import wave
from pathlib import Path

from bodhan_eval.speech import (
    longest_silent_span,
    strongest_clipping_window,
    wav_duration_seconds,
)


class AudioTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "fixture.wav"

    def write_wav(self, samples):
        with wave.open(str(self.path), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(1000)
            audio.writeframes(struct.pack(f"<{len(samples)}h", *samples))

    def test_duration(self):
        self.write_wav([1000] * 1000)
        self.assertAlmostEqual(wav_duration_seconds(self.path), 1.0)

    def test_silent_gap(self):
        self.write_wav([1000] * 200 + [0] * 1200 + [1000] * 200)
        start, end = longest_silent_span(self.path)
        self.assertAlmostEqual(start, 0.2)
        self.assertAlmostEqual(end, 1.4)

    def test_clipping_window(self):
        self.write_wav([1000] * 200 + [32767] * 100 + [1000] * 200)
        start, end, fraction = strongest_clipping_window(self.path)
        self.assertAlmostEqual(start, 0.2)
        self.assertAlmostEqual(end, 0.3)
        self.assertAlmostEqual(fraction, 1.0)

    def test_invalid_wav(self):
        self.path.write_bytes(b"not a WAV file")
        with self.assertRaises(ValueError):
            wav_duration_seconds(self.path)