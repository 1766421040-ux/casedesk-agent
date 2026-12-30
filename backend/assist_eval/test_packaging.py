"""Verify the portable reports without running inference or changing published files."""
from hashlib import sha256
import json
import subprocess
import sys

from .export import render
from .snapshot import BACKEND, HERE, stage


def invoke(cwd, *args):
    subprocess.run([sys.executable, "-B", *map(str, args)], check=True, cwd=cwd)


def test_input_seals_and_approval_replay_sources():
    scope = BACKEND.parent / "scripts" / "approval_scope"
    invoke(scope, "-S", "check.py", "--regression", "regression.json")
    invoke(scope, "-S", "replay.py", "--sources-only")
    digest = sha256((HERE / "deployment/archive/assist/cards.py").read_bytes()).hexdigest()
    lock = json.loads((HERE / "deployment/lock.json").read_bytes())
    assert lock["code"]["assist/cards.py"] == digest


def test_offline_studies_rebuild_with_their_own_service(tmp_path):
    stage(tmp_path, release=True)
    invoke(tmp_path, "-S", "assist_eval/deployment/cases/pairs.py")
    invoke(tmp_path, "-m", "assist_eval.paired_review")
    invoke(tmp_path, "-m", "assist_eval.regression", "--counts-only")
    invoke(tmp_path, "-m", "assist_eval.export", "--check", HERE / "compare.html")


def test_customer_html_stays_in_json():
    hostile = "</script><img src=x>"
    page = render({"subject": hostile})
    assert hostile not in page
    assert r"\u003c/script>\u003cimg src=x>" in page
    assert "default-src 'none'" in page

