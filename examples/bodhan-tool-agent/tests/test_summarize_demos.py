import importlib.util
import json
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "summarize_demos.py"
spec = importlib.util.spec_from_file_location("summarize_demos", SCRIPT)
sd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sd)


def _make_run(root: Path, name: str, status: str, cost: float, cached: bool) -> None:
    d = root / name
    d.mkdir(parents=True)
    report = {
        "task": "Do | something",
        "status": status,
        "total_steps": 4,
        "total_latency_ms": 12500,
        "total_cost_inr": cost,
        "verification": [{"status": "pass"}, {"status": "warn"}],
    }
    (d / "report.json").write_text(json.dumps(report), encoding="utf-8")
    (d / "trace.jsonl").write_text(json.dumps({"step": 1, "cached": cached}) + "\n", encoding="utf-8")


def test_table_is_built_from_reports(tmp_path: Path) -> None:
    _make_run(tmp_path, "demo_a", "completed", 0.0123, cached=False)
    _make_run(tmp_path, "demo_b", "cannot_complete", 0.0, cached=True)
    table = sd.build_table(tmp_path)
    assert "| `demo_a` | Do / something | `completed` | 4 | 12 s | 0.0123 | 1 pass, 1 warn, 0 fail |" in table
    assert "`cannot_complete`" in table and "0.0000 (cache used)" in table


def test_update_replaces_only_the_marked_block(tmp_path: Path) -> None:
    readme = tmp_path / "README.md"
    readme.write_text(f"before\n{sd.START}\nold\n{sd.END}\nafter\n", encoding="utf-8")
    sd.update_readme(readme, "NEW TABLE")
    assert readme.read_text(encoding="utf-8") == f"before\n{sd.START}\nNEW TABLE\n{sd.END}\nafter\n"