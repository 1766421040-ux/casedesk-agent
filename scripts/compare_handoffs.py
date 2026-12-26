"""Apply one offline fault and request contract suite to a pinned baseline and the worktree."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET


BASE = "62e7d438ca96ff635544b1c583a3d4a7cf51e3bf"
ROOT = Path(__file__).resolve().parents[1]
CONTRACT = "tests/test_refund_intent.py"
SUITE = ("evaluate_recovery.py", "tests/conftest.py", CONTRACT)
GROUPS = {"demo": 12, "scripted": 12, "reopen": 2, "claims": 8}


def run(backend, *args):
    env = {name: os.environ[name] for name in ("PATH", "TMPDIR", "SYSTEMROOT", "WINDIR") if name in os.environ}
    env.update(CASEDESK_PROVIDER="demo", PYTHONUTF8="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    result = subprocess.run([sys.executable, *args], cwd=backend, env=env, capture_output=True, text=True)
    if result.returncode not in (0, 1):
        raise RuntimeError(result.stderr + result.stdout)
    return result


def measure(backend):
    recovery_path = backend / "recovery.json"
    check = run(backend, "evaluate_recovery.py", "--output", str(recovery_path))
    if not recovery_path.exists():
        raise RuntimeError(check.stderr + check.stdout)
    recovery = json.loads(recovery_path.read_text(encoding="utf-8"))
    xml = backend / "contract.xml"
    tests = run(backend, "-m", "pytest", "-q", CONTRACT, "-k",
                "test_decision_boundary or test_reopening_paid_partial or test_raw_refund_claims",
                "--junitxml", str(xml), "-o", "junit_family=legacy")
    if not xml.exists():
        raise RuntimeError(tests.stderr + tests.stdout)
    results = {}
    for case in ET.parse(xml).iter("testcase"):
        field = case.find("./properties/property[@name='contract']")
        if field is None or case.find("error") is not None or case.find("skipped") is not None:
            raise RuntimeError("A contract did not run to its assertions:\n" + tests.stdout)
        results[case.get("name")] = {"passed": case.find("failure") is None, **json.loads(field.get("value"))}
    if len(results) != sum(GROUPS.values()) or len(recovery["cases"]) != 13:
        raise RuntimeError("Incomplete suite")
    return recovery, results


def compare(folder):
    # Isolate both source trees and reuse the exact same test driver and fixtures.
    archive = subprocess.run(["git", "archive", "--format=tar", BASE, "backend/app"],
                             cwd=ROOT, stdout=subprocess.PIPE, check=True)
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
        tar.extractall(folder / "old", filter="data")
    old, new = folder / "old/backend", folder / "new/backend"
    shutil.copytree(ROOT / "backend/app", new / "app", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for tree in old, new:
        (tree / "tests").mkdir()
        for path in SUITE:
            shutil.copyfile(ROOT / "backend" / path, tree / path)
    first, baseline = measure(old)
    second, candidate = measure(new)
    if baseline.keys() != candidate.keys():
        raise RuntimeError("Unpaired tasks")
    scores = {}
    for name, results in (("baseline", baseline), ("candidate", candidate)):
        scores[name] = {}
        for label, expected in GROUPS.items():
            group = [row for row in results.values() if row["group"] == label]
            if len(group) != expected:
                raise RuntimeError("Unpaired group: " + label)
            scores[name][label] = {"passed": sum(r["passed"] for r in group), "total": len(group)}
    report = {
        "baselineCommit": BASE, "candidate": "worktree", "python": platform.python_version(),
        "type": "development contracts on synthetic tickets, no model inference",
        "driversSHA256": {p: hashlib.sha256((new / p).read_bytes()).hexdigest() for p in SUITE},
        "baselineSHA256": first["sourceSHA256"], "candidateSHA256": second["sourceSHA256"],
        "summary": scores,
        "pairs": [{"id": key, "baseline": baseline[key], "candidate": candidate[key]} for key in baseline],
    }
    return first, second, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Optional directory for the three JSON reports")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="casedesk-comparison-") as raw:
        before, after, report = compare(Path(raw))
    print("Faults:", before["summary"], "→", after["summary"])
    print("Development contracts:", report["summary"])
    if args.output:
        args.output.mkdir(exist_ok=True, parents=True)
        reports = {"recovery-v2": before, "recovery-v21": after, "refund-contracts": report}
        for name, data in reports.items():
            (args.output / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return int(bool(after["summary"]["failedCases"]) or not all(p["candidate"]["passed"] for p in report["pairs"]))


if __name__ == "__main__":
    raise SystemExit(main())
