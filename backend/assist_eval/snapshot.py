"""Replay the signed-off experiment, including its historical amount parser."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent


def stage(destination, *, release=False, after_repair=False):
    """Materialize only the original runnable sources and published fixtures."""
    if release:
        code = json.loads((HERE / "deployment" / "lock.json").read_bytes())["code"]
        if after_repair:
            after = json.loads((HERE / "deployment" / "seen-after-repair.json").read_bytes())
            code.update(after["changedSources"])
    else:
        lock = json.loads((HERE / "lock.json").read_bytes())["code"]
        manifest = json.loads((HERE / "evidence" / "manifest.json").read_bytes())
        code = {**lock, **manifest["service"]}
    includes = [
        "app/*.py", "relay/__init__.py", "local_eval/__init__.py",
        "decision_eval/__init__.py", "decision_eval/holdout.json",
        "decision_eval/evidence/records.jsonl", "decision_eval/evidence/manifest.json",
        "decision_review/__init__.py", "decision_review/check_static.py", "decision_review/keyfacts.json",
        "assist_eval/lock.json", "assist_eval/cases/*.json",
    ]
    if release:
        includes.extend("assist_eval/" + name for name in (
            "snapshot.py", "regression.py", "check_release.py", "paired_review.py", "human.py", "current.py",
            "export.py", "viewer.html", "baseline/*/*.py", "evidence/*.json", "evidence/*.jsonl",
            "deployment/*.json", "deployment/cases/*.json", "deployment/cases/pairs.py",
            "deployment/*/*.jsonl", "deployment/*/*.json",
        ))
    for pattern in includes:
        for path in BACKEND.glob(pattern):
            relative = path.relative_to(BACKEND).as_posix()
            code.setdefault(relative, None)
    for relative, expected in code.items():
        target = destination / relative
        if not target.resolve().is_relative_to(destination.resolve()):
            raise ValueError("Unexpected archive entry")
        roots = (HERE / "baseline", HERE / "deployment" / "archive",
                 HERE / "deployment" / "after", BACKEND)
        source = next((root / relative for root in roots if (root / relative).is_file()
                       and (not expected or sha256((root / relative).read_bytes()).hexdigest() == expected)), None)
        if source is None:
            raise ValueError(f"Missing locked source: {relative}")
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(source, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("verify", "review", "packet", "generate", "restore", "paired"))
    parser.add_argument("--folder", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--python", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--save", action="store_true", help="Create review.json from two new review files.")
    parser.add_argument("--after-repair", action="store_true", help="Restore the later inspection-only regression.")
    args = parser.parse_args()
    if args.after_repair and args.action != "restore":
        parser.error("--after-repair is for restore only")
    if args.save and args.action != "review":
        parser.error("use --save with review only")
    if args.action in ("generate", "packet", "restore") and args.output is None:
        parser.error("choose a new --output directory")
    if args.action == "restore":
        args.output.mkdir(parents=True, exist_ok=False)
        stage(args.output, release=True, after_repair=args.after_repair)
        print(f"Frozen workbench and studies ready in {args.output.resolve()}")
        return
    if args.action == "generate" and not (args.python and args.model):
        parser.error("fresh generation requires --python and --model")
    if args.action == "paired":
        if any((args.output, args.model, args.python, args.folder)):
            parser.error("paired uses both fixed study folders and no model")
        cmd = ["assist_eval.paired_review"]
    elif args.action in ("verify", "generate"):
        cmd = ["assist_eval.run", args.action]
        if args.python:
            cmd += ["--python", str(args.python.absolute())]
        if args.model:
            cmd += ["--model", str(args.model.resolve(strict=True))]
        if args.action == "generate":
            cmd += ["--output", str(args.output.absolute())]
    else:
        cmd = ["assist_eval.review"]
        if args.save:
            cmd.append("--save")
        if args.action == "packet":
            cmd += ["--packet", str(args.output.absolute())]
    if args.action not in ("generate", "paired"):
        folder = args.folder or HERE / "evidence"
        cmd += ["--folder", str(folder.resolve(strict=True))]
    with TemporaryDirectory(prefix="casedesk-snapshot-") as tmp:
        stage(Path(tmp), release=args.action == "paired")
        subprocess.run([sys.executable, "-B", "-m", *cmd], cwd=tmp, check=True,
                       env={"PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8", "HOME": tmp, "TMPDIR": tmp})


if __name__ == "__main__":
    main()
