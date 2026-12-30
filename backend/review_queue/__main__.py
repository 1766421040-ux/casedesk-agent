"""Run the published review experiment on the service it actually tested.

The workbench keeps evolving. Rebuild the service files recorded at the
start of the study before using the original generation, scoring or replay
modules. Resolve output and model paths relative to the caller's directory.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from assist_eval.snapshot import stage

HERE = Path(__file__).resolve().parent


def restore(root: Path):
    stage(root, release=True)
    manifest = Path("local_eval/evidence/manifest.json")
    (root / manifest.parent).mkdir(exist_ok=True)
    shutil.copyfile(HERE.parent / manifest, root / manifest)
    for pattern in ("*.py", "lock.json", "plan.md", "rubric.md", "template.html",
                    "data/*.json", "data/*.jsonl", "data/*.tsv", "data/binding/*.json", "data/binding/rubric.md",
                    "data/mixed/*.md", "data/mixed/*.json", "data/mixed/*.jsonl"):
        for source in HERE.glob(pattern):
            target = root / "review_queue" / source.relative_to(HERE)
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(source, target)


def restore_binding(root: Path):
    """Rebuild the later, single-order binding trial, including its control."""
    restore(root)
    changes = json.loads((HERE / "data/binding/source.json").read_bytes())
    for name, expected in changes.items():
        path = Path(name)
        if (len(path.parts) != 2 or path.parts[0] not in {"workbench", "assist"}
                or path.suffix != ".py" or not path.stem.isidentifier()):
            raise ValueError("Unexpected workbench entry")
        previous = root / "assist_eval/deployment/archive" / path
        previous.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(root / path, previous)
        candidates = (HERE.parent / "assist_eval/deployment/after" / path, HERE.parent / path)
        for source in candidates:
            if source.is_file() and sha256(source.read_bytes()).hexdigest() == expected:
                shutil.copyfile(source, root / path)
                break
        else:
            raise ValueError(f"Missing binding source: {name}")


def main():
    parser = argparse.ArgumentParser(prog="python -m review_queue", description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    score = sub.add_parser("score", help="Check published votes or a fresh run")
    score.add_argument("--case", help="Show one synthetic ticket")
    score.add_argument("--new", type=Path, help="Directory with a fresh model run")
    mixed = sub.add_parser("mixed", help="Compare equal review budgets on the mixed queue")
    mixed.add_argument("--replay", action="store_true")
    for arg in ("output", "model", "python", "new"):
        mixed.add_argument("--" + arg, type=Path)
    sub.add_parser("replay", help="Re-run the frozen ASGI services on both sets")
    binding = sub.add_parser("binding", help="Verify the later order and withdrawal checks")
    binding.add_argument("--replay", action="store_true", help="Include ASGI replay")
    for action in ("experiment", "export"):
        command = sub.add_parser(action)
        keys = ("output", "python", "model") if action == "experiment" else ("output",)
        for key in keys:
            command.add_argument("--" + key, type=Path, required=True)
    args = vars(parser.parse_args())
    module = args.pop("action")
    cmd = [sys.executable, "-E", "-s", "-B", "-m", "review_queue." + module]
    for name, value in args.items():
        if type(value) is bool:
            if value:
                cmd.append("--" + name)
        elif value is not None:
            cmd += ["--" + name, str(value.absolute()) if isinstance(value, Path) else value]
    with TemporaryDirectory(prefix="casedesk-queue-") as temp:
        (restore_binding if module == "binding" else restore)(Path(temp))
        # The frozen entry points each check their lock before processing data.
        raise SystemExit(subprocess.call(cmd, cwd=temp))


if __name__ == "__main__":
    main()
