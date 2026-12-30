"""The recovery shortcut must use the recorded system for both rounds."""
from ast import literal_eval
from pathlib import Path
import subprocess
import sys


def replay(*args):
    return subprocess.run(
        [sys.executable, "-B", "-m", "assist_eval.snapshot", "paired", *args],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=120,
    )


def test_paired_review_uses_both_original_runs():
    result = replay()
    assert result.returncode == 0, result.stderr
    rows = dict(line.split(" ", 1) for line in result.stdout.splitlines()
                if line.startswith(("first ", "repeat ")))
    assert {name: literal_eval(body) for name, body in rows.items()} == {
        "first": {"B": 18, "demo": 18, "live": 29},
        "repeat": {"B": 20, "demo": 18, "live": 29},
    }


def test_paired_review_rejects_a_different_study_folder():
    result = replay("--folder", "assist_eval/evidence")
    assert result.returncode == 2
    assert "both fixed study folders" in result.stderr
