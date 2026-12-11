from app.audio.windows_defaults import SoundDefaults, fix_targets, match_name, needs_fix

SPEAKERS = "Speakers (Realtek(R) Audio)"
ASUS_OUT = "AI Noise-cancelling Output (ASUS Utility)"
CABLE_IN = "CABLE Input (VB-Audio Virtual Cable)"
CABLE_16 = "CABLE In 16ch (VB-Audio Virtual Cable)"
MIC = "Microphone Array (Realtek(R) Audio)"
ASUS_IN = "AI Noise-cancelling Input (ASUS Utility)"
CABLE_OUT = "CABLE Output (VB-Audio Virtual Cable)"
# This laptop's devices, in the order Windows lists them (measured 2026-12-09)
OUTPUTS = [CABLE_16, SPEAKERS, CABLE_IN, ASUS_OUT]
INPUTS = [ASUS_IN, CABLE_OUT, MIC]


def test_match_name_prefers_exact_then_substring():
    assert match_name(SPEAKERS, OUTPUTS) == SPEAKERS
    assert match_name("speakers", OUTPUTS) == SPEAKERS
    assert match_name("Speakers (Realtek(R) Audio) with a longer name", OUTPUTS) == SPEAKERS
    assert match_name("CABLE In", [CABLE_IN, CABLE_16]) == CABLE_IN
    assert match_name("", OUTPUTS) is None and match_name("Headphones", OUTPUTS) is None


def test_only_vb_cable_defaults_need_fixing():
    assert not needs_fix(SoundDefaults(SPEAKERS, MIC))
    assert not needs_fix(SoundDefaults(ASUS_OUT, ASUS_IN))  # unusual, but the user's choice
    assert needs_fix(SoundDefaults(CABLE_IN, MIC)) and needs_fix(SoundDefaults(SPEAKERS, CABLE_OUT))


def test_fix_after_the_vb_cable_installer_picks_real_speakers_and_mic():
    current = SoundDefaults(CABLE_IN, CABLE_OUT)
    assert fix_targets(OUTPUTS, INPUTS, current) == (SPEAKERS, MIC)  # not the ASUS ones listed first


def test_fix_uses_the_devices_chosen_in_the_window():
    current = SoundDefaults(CABLE_IN, CABLE_OUT)
    assert fix_targets(OUTPUTS, INPUTS, current, ASUS_OUT, ASUS_IN) == (ASUS_OUT, ASUS_IN)
    # a VB-Cable choice (or nothing) falls back to a real device
    assert fix_targets(OUTPUTS, INPUTS, current, CABLE_16, "") == (SPEAKERS, MIC)


def test_fix_leaves_a_real_default_alone():
    assert fix_targets(OUTPUTS, INPUTS, SoundDefaults(ASUS_OUT, CABLE_OUT)) == (None, MIC)
    assert fix_targets(OUTPUTS, INPUTS, SoundDefaults(CABLE_IN, MIC)) == (SPEAKERS, None)
    assert fix_targets(OUTPUTS, INPUTS, SoundDefaults(SPEAKERS, MIC)) == (None, None)


def test_fix_without_real_devices_offers_nothing():
    assert fix_targets([CABLE_IN], [CABLE_OUT], SoundDefaults(CABLE_IN, CABLE_OUT)) == (None, None)
    assert fix_targets(["USB Audio Device"], [], SoundDefaults("", "")) == ("USB Audio Device", None)
