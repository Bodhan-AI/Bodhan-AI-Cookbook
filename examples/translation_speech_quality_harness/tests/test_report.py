from bodhan_eval.report import _checker_noise, _system_errors, targets_rows


def _record(flags, failed=(), degraded=()):
    return {"flags": flags, "failed_checks": list(failed), "degraded_checks": list(degraded)}


def test_checker_noise_separates_confirmed_from_suppressed_and_system_errors():
    records = [
        _record([{"detectors": ["text_length"], "suppressed_reason": "single_noisy_signal"},
                 {"detectors": ["text_numbers"], "suppressed_reason": None}]),
        _record([{"detectors": ["text_length"], "suppressed_reason": None}],
                failed=["judge_unavailable"], degraded=["roundtrip:budget_limit"]),
    ]
    assert _checker_noise(records) == {
        "text_length": {"confirmed": 1, "suppressed_candidates": 1},
        "text_numbers": {"confirmed": 1, "suppressed_candidates": 0},
    }
    assert _system_errors(records) == {"judge_unavailable": 1, "roundtrip:budget_limit": 1}


def _calibration(tp, positives, fa, clean, correct, support):
    return {"metrics": {"injector": {"hi": {
        "per_category": {"number": {"true_positives": tp, "support_positives": positives,
                                    "span_overlap_mean": 0.8, "span_support": tp}},
        "false_alarm_items": fa, "clean_items": clean,
        "category_accuracy": {"correct": correct, "support": support},
    }}}}


def test_targets_rows_report_met_missed_and_not_measured():
    rows = {r["target"]: r for r in targets_rows(_calibration(9, 10, 1, 20, 7, 9), None)}
    assert rows["Recall on seeded errors"]["status"] == "met"
    assert rows["Clean items flagged"]["status"] == "met"
    assert rows["Judge consistency"]["status"] == "not measured"
    missed = {r["target"]: r for r in targets_rows(_calibration(3, 10, 5, 20, 3, 9), None)}
    assert missed["Recall on seeded errors"]["status"] == "missed"
    assert missed["Clean items flagged"]["status"] == "missed"
    assert missed["Category correct"]["status"] == "missed"


def test_zero_support_is_never_a_pass():
    rows = {r["target"]: r for r in targets_rows(_calibration(0, 0, 0, 0, 0, 0), {"sample_size": 0})}
    assert all(r["status"] == "not measured" for r in rows.values())


def test_judge_consistency_target():
    ok = targets_rows(None, {"sample_size": 20, "flag_agreement": 0.95})
    assert ok[-1]["status"] == "met"
    bad = targets_rows(None, {"sample_size": 20, "flag_agreement": 0.5})
    assert bad[-1]["status"] == "missed"
