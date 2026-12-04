import numpy as np
from bodhan_eval.audio import WavData
from bodhan_eval.checks.speech_asr import asr_alignment_flags, words

SR = 24_000
TEXT = "one two three four five six seven eight nine ten।"  # 10 words


def _wav(voiced_s: float, tail_silence_s: float = 0.5, amplitude: float = 0.1) -> WavData:
    voiced = np.full(int(SR * voiced_s), amplitude, dtype=np.float32)
    return WavData(np.concatenate([voiced, np.zeros(int(SR * tail_silence_s), dtype=np.float32)]), SR)


def test_numbers_are_masked_so_spoken_words_do_not_count_as_errors():
    assert words("Price 1,500 and ४५") == ["price", "num", "and", "num"]


def test_perfect_transcript_has_no_flags():
    assert asr_alignment_flags(TEXT, "one two three four five six seven eight nine ten", _wav(4)) == []


def test_tail_truncation_is_a_strong_speech_omission_with_tail_span():
    wav = _wav(4)
    flags = asr_alignment_flags(TEXT, "one two three four five six", wav)
    omission = [f for f in flags if f.category == "speech_omission" and f.detectors == ["asr_alignment"]]
    assert len(omission) == 1
    flag = omission[0]
    assert flag.suppressed_reason is None
    assert flag.evidence["position"] == "tail" and flag.evidence["deleted_words"] == 4
    start, end = flag.audio_span_s
    assert 2.0 < start < 3.0 and end == wav.duration_s  # proportional estimate, runs to file end
    assert flag.evidence["audio_span_is_estimate"] is True


def test_one_missing_word_is_ordinary_asr_noise():
    assert asr_alignment_flags(TEXT, "one two three four five six seven eight nine", _wav(4)) == []


def test_two_word_tail_loss_is_a_finding_for_short_text():
    flags = asr_alignment_flags(TEXT, "one two three four five six seven eight", _wav(4))
    assert flags and flags[0].suppressed_reason is None


def test_small_middle_deletion_run_is_a_suppressed_candidate_not_a_finding():
    long_text = " ".join(f"w{i}" for i in range(30)) + "।"
    hyp = " ".join(f"w{i}" for i in range(30) if i not in (10, 11, 12))
    flags = asr_alignment_flags(long_text, hyp, _wav(10))
    assert [f.category for f in flags if f.detectors == ["asr_alignment"]] == ["speech_omission"]
    assert flags[0].suppressed_reason == "single_noisy_signal"
    assert flags[0].evidence["position"] == "middle"


def test_empty_transcript_and_too_short_text_abstain_from_alignment():
    assert [f for f in asr_alignment_flags(TEXT, "", _wav(4)) if f.detectors == ["asr_alignment"]] == []
    assert asr_alignment_flags("two words।", "two", _wav(1)) == []


def test_silent_audio_is_left_to_the_silence_check():
    assert asr_alignment_flags(TEXT, "one two", _wav(0.0, 2.0)) == []


def test_unrelated_transcript_is_a_suppressed_garbled_candidate():
    flags = asr_alignment_flags(TEXT, "alpha beta gamma delta epsilon zeta eta theta iota kappa", _wav(4))
    garbled = [f for f in flags if f.category == "garbled"]
    assert garbled and garbled[0].detectors == ["asr_wer"]
    assert garbled[0].suppressed_reason == "single_noisy_signal"


def test_abrupt_end_needs_corroboration_to_be_a_finding():
    wav = _wav(4, tail_silence_s=0.0)
    alone = asr_alignment_flags(TEXT, "one two three four five six seven eight nine ten", wav)
    abrupt = [f for f in alone if f.detectors == ["abrupt_end"]]
    assert abrupt and abrupt[0].suppressed_reason == "single_noisy_signal"
    corroborated = asr_alignment_flags(TEXT, "one two three four five six", wav)
    assert any(f.detectors == ["abrupt_end"] and f.suppressed_reason is None for f in corroborated)


def test_text_without_final_punctuation_is_not_called_abrupt():
    flags = asr_alignment_flags(TEXT.rstrip("।"), "one two three four five six seven eight nine ten",
                                _wav(4, tail_silence_s=0.0))
    assert not [f for f in flags if f.detectors == ["abrupt_end"]]


def test_clipping_is_a_suppressed_garbled_candidate():
    samples = np.full(SR * 2, 0.5, dtype=np.float32)
    samples[: SR // 10] = 1.0
    flags = asr_alignment_flags(TEXT, "one two three four five six seven eight nine ten",
                                WavData(np.concatenate([samples, np.zeros(SR // 2, dtype=np.float32)]), SR))
    clipped = [f for f in flags if f.detectors == ["clipping"]]
    assert clipped and clipped[0].category == "garbled" and clipped[0].suppressed_reason
