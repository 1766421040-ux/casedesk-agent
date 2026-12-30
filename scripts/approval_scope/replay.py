"""Recreate the approval trials with the same source bytes and fresh SQLite files."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from check import DIRECTORY, digest, require, verify_project

BACKEND = DIRECTORY.parents[1] / "backend"
ARCHIVES = (
    DIRECTORY / "first",
    BACKEND / "assist_eval" / "baseline",
    BACKEND / "assist_eval" / "deployment" / "archive",
    BACKEND,
)
TRIALS = {"baseline": "frozen_app_same_source", "first": "first", "seen": "regression"}


def restore(sources, destination):
    for name, expected in sources.items():
        target = (destination / name).resolve()
        require(target.is_relative_to(destination) and target.suffix == ".py", "invalid source path")
        match = next((root / name for root in ARCHIVES
                      if (root / name).is_file() and digest(root / name) == expected), None)
        require(match is not None, f"missing locked source {name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(match, target)


def replay(trial, sources_only):
    expected = json.loads((DIRECTORY / f"{TRIALS[trial]}.json").read_bytes())
    driver = DIRECTORY / ("run.py" if trial == "baseline" else "run_workbench.py")
    require(digest(driver) == expected["driver"], "changed driver")
    with TemporaryDirectory(prefix="casedesk-approval-") as tmp:
        root = Path(tmp).resolve()
        restore(expected["sources"], root)
        print(trial, len(expected["sources"]), "sources matched", flush=True)
        if sources_only:
            return
        result = root / "report.json"
        subprocess.run([sys.executable, "-B", str(driver), "--backend", str(root), "--output", str(result)],
                       check=True, cwd=root, env={"HOME": tmp, "TMPDIR": tmp,
                                                  "PATH": os.defpath, "LANG": "en_US.UTF-8"})
        require(json.loads(result.read_bytes()) == expected, f"replay differs at {trial}")
        print(trial, "exact replay", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trial", choices=list(TRIALS))
    parser.add_argument("--sources-only", action="store_true")
    args = parser.parse_args()
    # check.py establishes equality of the original baseline and a replay
    # through its unchanged app on the first candidate's service tree.
    verify_project()
    for trial in ([args.trial] if args.trial else TRIALS):
        replay(trial, args.sources_only)


if __name__ == "__main__":
    main()
