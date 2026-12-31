"""Offline test for the player builder: data embedded safely, audio matched to questions, timer set."""

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import player  # noqa: E402

PAPER = {
    "lang": "en",
    "instructions": ["SOCIAL SCIENCE <Code> 087", "Time Allowed: 3 Hours Maximum Marks: 80"],
    "sections": [{"name": "A", "title": "HISTORY (20 marks)", "questions": [
        {"number": 1, "marks": 1, "lines": ["Which </script> is right?"], "options": ["A. x"], "vi_lines": [], "vi_replaces": None},
        {"number": 2, "marks": None, "lines": ["Identify the leader"], "options": [], "vi_lines": ["Why the Swaraj party?"], "vi_replaces": "question"},
    ]}],
}
AUDIO = {"questions": [{"number": 1, "vi": False, "file": "audio/q01.wav"}, {"number": 2, "vi": True, "file": "audio/q02_vi.wav"}]}


def test_build_embeds_data_safely(tmp_path):
    (tmp_path / "paper.json").write_text(json.dumps(PAPER))
    (tmp_path / "audio.json").write_text(json.dumps(AUDIO))
    page = player.build(tmp_path).read_text()
    assert "<title>SOCIAL SCIENCE &lt;Code&gt; 087</title>" in page
    blob = re.search(r'<script type="application/json" id="paper">(.*?)</script>', page, re.S).group(1)
    data = json.loads(blob.replace("<\\/", "</"))
    assert data["minutes"] == 240  # 3 hours + 60 minutes compensatory time
    q1, q2 = data["questions"]
    assert (q1["audio"], q1["vi_audio"]) == ("audio/q01.wav", None)
    assert (q2["audio"], q2["vi_audio"], q2["vi_replaces"]) == (None, "audio/q02_vi.wav", "question")
    assert "__" not in page.split("<script>")[0]  # every placeholder filled
