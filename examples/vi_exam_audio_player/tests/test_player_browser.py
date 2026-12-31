"""Headless browser test of player.html: every key, the live-region announcements and which audio plays.

Needs Playwright and Google Chrome (skipped otherwise):  pip install playwright==1.65.3
The second test walks every built player in outputs/ (skipped if none are built).
"""

import functools
import io
import json
import struct
import sys
import threading
import wave
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import player  # noqa: E402
import tts  # noqa: E402
import voice  # noqa: E402

OUTPUTS = Path(__file__).resolve().parents[1] / "outputs"
PAPER = {
    "lang": "en",
    "instructions": ["SCIENCE", "Time Allowed: 3 Hours"],
    "sections": [{"name": "A", "title": "", "questions": [
        {"number": 1, "marks": 1, "lines": ["Pick one.", "A. x", "B. y"], "options": ["A. x", "B. y"], "vi_lines": [], "vi_replaces": None},
        {"number": 2, "marks": None, "lines": ["Look at the map."], "options": [], "vi_lines": ["Name a port."], "vi_replaces": "question"},
        {"number": 3, "marks": 3, "lines": ["Explain."], "options": [], "vi_lines": ["Part c for VI."], "vi_replaces": "part"},
        {"number": 4, "marks": 2, "lines": ["No audio here."], "options": [], "vi_lines": [], "vi_replaces": None},
    ]}],
}
FILES = [(1, False, "q01"), (2, False, "q02"), (2, True, "q02_vi"), (3, False, "q03"), (3, True, "q03_vi")]


def silence(path: Path, seconds: float = 2) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(struct.pack("<h", 0) * int(16000 * seconds))


@pytest.fixture(scope="module")
def pw():
    with sync_api.sync_playwright() as p:
        yield p


@pytest.fixture(scope="module")
def browser(pw):
    try:
        b = pw.chromium.launch(channel="chrome")
    except sync_api.Error:
        pytest.skip("Google Chrome not found")
    yield b
    b.close()


def open_player(browser, html: Path):
    page = browser.new_context().new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(html.as_uri())
    return page, errors


def playing(page) -> str:
    """Wait until audio is actually playing (or failed); return the file name."""
    page.wait_for_function("audio.currentTime > 0 || audio.error !== null")
    assert page.evaluate("audio.error") is None
    return page.evaluate("audio.src").rsplit("/", 1)[-1]


Q1_CUES = [[0.2, 0, 0], [1.5, 1, 1], [3.0, 2, 2]]  # "Pick one.", "A. x", "B. y" in a 4 s q01.wav


def built_player(tmp_path: Path) -> Path:
    (tmp_path / "audio").mkdir()
    for _, _, name in FILES:
        silence(tmp_path / "audio" / f"{name}.wav", 4 if name == "q01" else 2)
    (tmp_path / "paper.json").write_text(json.dumps(PAPER))
    (tmp_path / "audio.json").write_text(json.dumps({"questions": [
        {"number": n, "vi": vi, "file": f"audio/{name}.wav", "cues": Q1_CUES if name == "q01" else []} for n, vi, name in FILES]}))
    return player.build(tmp_path)


def sayer(page):
    live = page.locator("#live")

    def say(k, text=None, contains=None):
        page.keyboard.press(k)
        if contains is None:
            expect(live).to_have_text(text)
        else:
            expect(live).to_contain_text(contains)
    return say


def test_every_key(tmp_path, browser):
    page, errors = open_player(browser, built_player(tmp_path))
    live = page.locator("#live")
    key = page.keyboard.press
    say = sayer(page)

    assert page.evaluate("document.activeElement.id") == "app"  # keys work without clicking first
    assert page.get_attribute("#live", "aria-live") == "assertive"
    say("t", "The timer has not started. Press space to begin.")
    say("p", "This is the first question.")
    key(" ")
    assert playing(page) == "q01.wav"
    say("t", "4 hours 0 minutes left.")  # 3 hours + 60 min compensatory time
    say("o", "Options: A. x. B. y Press A, B, C or D to hear that option again.")
    key("Escape")  # leaves option choice without doing anything
    say("m", "1 mark.")
    say("3", "Speed 1.25")
    assert page.evaluate("audio.playbackRate") == 1.25

    say("n", "Question 2 of 4. Marks could not be read.")
    assert playing(page) == "q02_vi.wav"  # VI mode is on by default: the VI question replaces the map question
    expect(page.locator("#text")).not_to_contain_text("Look at the map.")
    say("o", "This question has no options.")
    say("v", "Visually impaired mode off")
    key("r")
    assert playing(page) == "q02.wav"
    say("v", "Visually impaired mode on")

    key("n")
    assert playing(page) == "q03.wav"
    page.wait_for_function("audio.src.endsWith('q03_vi.wav')")  # VI part queued after the question
    say(" ", "Paused.")
    assert page.evaluate("audio.paused")

    say("n", "Audio for this question is not available.")
    key("p")
    key("p")  # skipping on before the clip starts is not "audio not available"
    page.wait_for_timeout(300)
    expect(live).to_have_text("Question 2 of 4. Marks could not be read.")
    say("n", "Question 3 of 4. 3 marks.")
    say("n", "Audio for this question is not available.")
    say("n", "This is the last question.")

    say("g", "Type a question number, then press Enter.")
    key("9")
    key("9")
    say("Enter", "There is no question 99.")
    key("g")
    key("1")
    say("Enter", "Question 1 of 4. 1 mark.")
    key("g")
    key("Escape")
    say("n", "Question 2 of 4. Marks could not be read.")
    say("h", contains="N: next question.")

    page.reload()  # position, VI mode and speed survive a reload
    expect(page.locator("#where")).to_contain_text("Question 2 of 4")
    expect(page.locator("#speed")).to_have_text("Speed 1.25")
    page.click("#next")
    expect(live).to_have_text("Question 3 of 4. 3 marks.")  # the buttons work too
    assert errors == []


def test_captions_sentences_options_flags_and_display(tmp_path, browser):
    page, errors = open_player(browser, built_player(tmp_path))
    say = sayer(page)
    now = "document.querySelector('#text p.now')?.dataset.k"
    page.keyboard.press(" ")
    assert playing(page) == "q01.wav"

    page.evaluate("audio.currentTime = 2.8")  # captions follow the audio: "A. x" is being read
    page.wait_for_function(f"{now} === 'm1'")
    page.keyboard.press("s")  # repeat sentence: back to the start of "A. x"
    page.wait_for_function("audio.currentTime >= 1.5 && audio.currentTime < 2.5 && !audio.paused")
    page.keyboard.press("s")  # pressed again just after it starts: the sentence before
    page.wait_for_function("audio.currentTime >= 0.2 && audio.currentTime < 1.2")

    say("o", contains="Press A, B, C or D")
    page.keyboard.press("a")  # option A alone: from its cue to the next one, then stop
    page.wait_for_function("audio.paused && audio.currentTime >= 3.0 && audio.currentTime < 3.5", timeout=5000)
    assert page.evaluate(now) is None  # no highlight while paused

    say("f", "Question 1 flagged.")
    expect(page.locator("#where")).to_contain_text("flagged")
    say("d", "Question 1 marked done.")
    say("n", "Question 2 of 4. Marks could not be read.")
    say("f", "Question 2 flagged.")
    say("l", "Flagged questions: 1, 2")
    say("w", "3 questions not done: 2, 3, 4")
    say("f", "Question 2 unflagged.")
    expect(page.locator("#status")).to_have_text("Question 2 unflagged.")  # every announcement is also on screen

    say("+", "Text size 125 percent")
    say("=", "Text size 150 percent")
    say("-", "Text size 125 percent")
    say("k", "High contrast on")
    page.reload()  # flags, done, size and contrast survive a reload
    assert page.evaluate("document.documentElement.style.fontSize") == "125%"
    assert page.evaluate("document.documentElement.classList.contains('contrast')")
    say("l", "Flagged questions: 1")
    say("w", "3 questions not done: 2, 3, 4")
    assert errors == []


@pytest.mark.parametrize("html", sorted(OUTPUTS.glob("*/player.html")), ids=lambda p: p.parent.name)
def test_built_player_plays_every_question(html, browser):
    """N through the whole paper, in VI mode and out of it: each question is announced and its audio plays."""
    page, errors = open_player(browser, html)
    data = page.evaluate("D")
    said = "प्रश्न {}, कुल" if data["lang"] == "hi" else "Question {} of"
    live = page.locator("#live")
    for vi in (True, False):
        if not vi:
            page.keyboard.press("v")
        for k in ("g", "1", "Enter"):
            page.keyboard.press(k)
        for i, q in enumerate(data["questions"]):
            if i:
                page.keyboard.press("n")
            expect(live).to_contain_text(said.format(q["number"]))
            expected = q["vi_audio"] if vi and q["vi_replaces"] == "question" and q["vi_audio"] else q["audio"]
            assert expected, f"Q{q['number']} has no audio"
            assert playing(page) == expected.rsplit("/", 1)[-1]
    assert errors == []


@pytest.mark.skipif(not list(OUTPUTS.glob("*/audio.json")), reason="no voiced papers in outputs/")
def test_bundle_works_offline(tmp_path, browser):
    """The exam bundle with the network off: the index lists every paper and each one opens and plays."""
    import main

    dest = main.bundle(tmp_path / "bundle")
    context = browser.new_context(offline=True)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto((dest / "index.html").as_uri())
    links = page.locator("a")
    names = sorted(d.parent.name for d in OUTPUTS.glob("*/audio.json"))
    assert sorted(h.split("/")[0] for h in links.evaluate_all("as => as.map(a => a.getAttribute('href'))")) == names
    expect(links.first).to_be_focused()
    for i in range(len(names)):
        page.goto((dest / "index.html").as_uri())
        page.locator("a").nth(i).focus()
        page.keyboard.press("Enter")
        page.wait_for_url("**/player.html")
        page.keyboard.press(" ")
        assert playing(page).startswith("q01")
    assert errors == []


def test_voice_commands_drive_the_player(tmp_path, browser):
    """Recognised phrases (through the test hook) press the same keys as the keyboard."""
    page, errors = open_player(browser, built_player(tmp_path))
    live = page.locator("#live")
    for said, expected in [("next question", "Question 2 of 4. Marks could not be read."),
                           ("question three", "Question 3 of 4. 3 marks."), ("[unk] previous", "Question 2 of 4. Marks could not be read."),
                           ("flag", "Question 2 flagged."), ("which are left", "4 questions not done: 1, 2, 3, 4"),
                           ("question five", "Not understood. Say it again, or press H for keys."),  # the paper has 4: not a command
                           ("[unk] [unk] tell me", "Not understood. Say it again, or press H for keys.")]:
        page.evaluate("t => window.__voice(t)", said)
        expect(live).to_have_text(expected)
    page.evaluate("window.__voice('question one')")
    page.evaluate("window.__voice('option b')")  # option B alone: from its cue to the end of the file
    page.wait_for_function("!audio.paused && audio.currentTime >= 3.0")
    page.keyboard.press("c")  # opened from disk: voice is off, and says so
    expect(live).to_have_text("Voice commands are not available. Use the keys.")
    assert errors == []


def _serve(root: Path):
    handler = functools.partial(__import__("http.server").server.SimpleHTTPRequestHandler, directory=str(root))
    handler.log_message = lambda *a: None
    server = __import__("http.server").server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.mark.skipif(not (voice.VOICE_DIR / "vosk.js").exists(), reason="run `python voice.py fetch` first")
@pytest.mark.parametrize(("lang", "said", "expected"), [
    ("en", "next question", "Question 2 of 4. Marks could not be read."),
    ("hi", "प्रश्न तीन", "प्रश्न 3, कुल 4 में से। 3 अंक।"),
])
def test_spoken_command_through_a_microphone(tmp_path, pw, lang, said, expected):
    """End to end, offline: a Bodhan-voiced command plays into a fake microphone while C is held."""
    if not tts._cache_path(said, lang).exists():
        pytest.skip("command clip not voiced yet: python eval/run_eval.py --voice")
    paper = tmp_path / "paper"
    paper.mkdir()
    built = built_player(paper)
    (paper / "paper.json").write_text(json.dumps({**PAPER, "lang": lang}))
    player.build(paper)
    (tmp_path / "voice").symlink_to(voice.VOICE_DIR)
    mic = tmp_path / "mic.wav"
    with wave.open(io.BytesIO(tts.synth(said, lang))) as w, wave.open(str(mic), "wb") as out:
        out.setparams(w.getparams())
        gap = b"\0" * (w.getframerate() * w.getsampwidth() // 2)
        out.writeframes(gap + w.readframes(w.getnframes()) + gap * 6)
        seconds = w.getnframes() / w.getframerate()
    server = _serve(tmp_path)
    try:
        b = pw.chromium.launch(channel="chrome", args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                                                       f"--use-file-for-fake-audio-capture={mic}"])
    except sync_api.Error:
        pytest.skip("Google Chrome not found")
    page = b.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"http://127.0.0.1:{server.server_port}/paper/{built.name}")
    page.wait_for_function("model", timeout=60000)  # the model loads in the background
    page.keyboard.down("c")
    expect(page.locator("#live")).to_have_text("सुन रहा हूँ।" if lang == "hi" else "Listening.")
    page.wait_for_timeout(int((seconds + 1.0) * 1000))
    page.keyboard.up("c")
    expect(page.locator("#live")).to_have_text(expected, timeout=5000)
    assert errors == []
    b.close()
    server.shutdown()
