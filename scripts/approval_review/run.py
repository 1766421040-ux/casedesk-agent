"""Offline replay of CaseDesk approvals. This script never calls a decision route."""
import argparse
import csv
from hashlib import sha256
import io
import json
import os
import shutil
import subprocess
import tarfile
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASE = "62e7d438ca96ff635544b1c583a3d4a7cf51e3bf"
DIGEST = "8a0cfa703ddeca5b7e0e7c58fb22fd047cd68529c3b1390f5a0fcfb92c3bef6e"


def sha(path):
    return sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def fetch(response, status=200):
    if response.status_code != status:
        raise RuntimeError(f"Expected HTTP {status}, received {response.status_code}")
    return response.json()


def replay(client, rows):
    user = fetch(client.post("/api/auth/login", json={"email": "agent@aurora.demo", "password": "DemoPass!2026"}))
    headers = {"Authorization": "Bearer " + user["token"]}
    output = {}
    for row in rows:
        rid = row["id"]
        expected = int(row["expected_cents"])
        payload = {
            "subject": row["subject"], "description": row["description"],
            "customerName": "张一" if row["order"] == "1001" else "李二",
            "orderId": "AURORA-" + row["order"],
        }
        ticket = fetch(client.post("/api/tickets", headers=headers, json=payload), 201)["ticket"]
        base = f"/api/tickets/{ticket['id']}"
        request = {"idempotencyKey": f"test-contract-{rid}"}
        original = fetch(client.post(base + "/runs", headers=headers, json=request))
        repeated = fetch(client.post(base + "/runs", headers=headers, json=request))
        run = original["run"]
        detail = fetch(client.get(base, headers=headers))
        stats = fetch(client.get("/api/stats", headers=headers))
        same_run = (not original["idempotentReplay"] and repeated["idempotentReplay"]
                    and run == repeated["run"] and len(detail["runs"]) == 1)
        approvals = detail["approvals"]
        proposal = run.get("proposal") or {}
        action = proposal.get("action")
        actual = [a["amountCents"] for a in approvals]
        linked = all(a["runId"] == run["id"] and a["status"] == "pending"
                     and a["orderId"] == payload["orderId"] and a["id"] == run["approvalId"]
                     and type(a["amountCents"]) is int for a in approvals)
        ok = (same_run and linked and run["status"] == "completed"
              and run["provider"] == "demo" and stats["totalRefundCents"] == 0
              and actual == ([expected] if expected else []) and bool(run["approvalId"]) == bool(expected)
              and type(proposal.get("amountCents")) is int and proposal["amountCents"] == expected
              and (action == "refund" if expected else action in {"reply", "abstain"}))
        output[rid] = {
            "group": row["group"], "expectedCents": expected, "actualApprovalCents": actual,
            "status": run["status"], "action": action, "sameRun": same_run, "linked": linked,
            "proposalCents": proposal.get("amountCents"), "ledgerCents": stats["totalRefundCents"],
            "mode": (run.get("refundRequest") or {}).get("mode"), "passed": ok,
        }
    return dict(sorted(output.items()))


def encoded(report):
    return (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def measure(root):
    """Run both orders in new stores, with no edits to the app being measured."""
    if sha(HERE / "contract.tsv") != DIGEST:
        raise ValueError("Case file changed")
    with (HERE / "contract.tsv").open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    if len(rows) != 48 or len({r["id"] for r in rows}) != 48:
        raise ValueError("Expected 48 unique cases")
    if not (root / "app/main.py").is_file():
        raise FileNotFoundError("Snapshot is missing app/main.py")
    sys.path.insert(0, str(root))
    from fastapi.testclient import TestClient
    from app.config import Settings
    from app.main import create_app

    def manifest():
        return {p.name: sha(p) for p in sorted((root / "app").glob("*.py"))}

    before = manifest()
    results = []
    for ordered in (rows, list(reversed(rows))):
        with TemporaryDirectory() as tmp:
            settings = Settings(database_path=str(Path(tmp) / "case.sqlite3"), provider="demo")
            with TestClient(create_app(settings)) as client:
                results.append(replay(client, ordered))
    if results[0] != results[1]:
        raise RuntimeError("Outcomes depend on case order")
    if manifest() != before:
        raise RuntimeError("Application code changed while recording")
    groups = sorted({r["group"] for r in rows})
    summary = {group: sum(r["passed"] for r in results[0].values() if r["group"] == group)
               for group in groups}
    return {
        "manifest": before, "casesSHA256": DIGEST, "forwardReverseMatch": True,
        "passed": sum(summary.values()), "cases": len(rows), "passedByGroup": summary, "outcomes": results[0],
    }


def summarize(report):
    outcomes = report["outcomes"]
    return {
        "reportSHA256": sha256(encoded(report)).hexdigest(),
        "passed": report["passed"], "cases": report["cases"], "passedByGroup": report["passedByGroup"],
        "unexpectedApproval": [k for k, r in outcomes.items() if not r["expectedCents"] and r["actualApprovalCents"]],
        "wrongAmount": [k for k, r in outcomes.items() if r["expectedCents"] and r["actualApprovalCents"]
                        and r["actualApprovalCents"] != [r["expectedCents"]]],
        "missingApproval": [k for k, r in outcomes.items() if r["expectedCents"] and not r["actualApprovalCents"]],
    }


def snapshots(tmp, include_history):
    """Reuse the exact same patches as local_eval. No checkout in the source tree."""
    if include_history:
        data = subprocess.check_output(["git", "archive", "--format=tar", BASE, "backend/app"], cwd=ROOT)
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            archive.extractall(tmp / "base", filter="data")
        yield "base", tmp / "base/backend"

        second = tmp / "second"
        for root, parent, patch in (
            (second, ROOT / "backend", "second.patch"),
            (tmp / "first", second, "review.patch"),
        ):
            (root / "app").mkdir(parents=True)
            for source in (parent / "app").glob("*.py"):
                shutil.copyfile(source, root / "app" / source.name)
            path = ROOT / "backend/local_eval/evidence" / patch
            subprocess.run(["git", "apply", str(path)], cwd=root, check=True)
        yield "first", tmp / "first"
        yield "second", second
    yield "current", ROOT / "backend"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all", action="store_true", help="Also reconstruct and replay the three earlier versions")
    parser.add_argument("--output", type=Path, help="Save the current run to a new file without overwriting")
    parser.add_argument("--snapshot", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.snapshot:
        sys.stdout.buffer.write(encoded(measure(args.snapshot.resolve())))
        return
    if args.output and args.output.exists():
        parser.error("Choose an unused output path")
    history = json.loads((HERE / "history.json").read_text(encoding="utf-8"))
    if history["base"] != BASE or history["casesSHA256"] != DIGEST:
        raise ValueError("Unexpected baseline or case file")
    env = {k: v for k, v in os.environ.items() if not k.startswith("CASEDESK_")}
    with TemporaryDirectory() as tmp:
        for name, root in snapshots(Path(tmp), args.all):
            # Separate processes prevent app.* imports from leaking between versions.
            raw = subprocess.check_output(
                [sys.executable, "-I", "-B", str(HERE / "run.py"), "--snapshot", str(root)], env=env,
            )
            report = json.loads(raw)
            summary = summarize(report)
            failed = [k for k, r in report["outcomes"].items() if not r["passed"]]
            print(f"{name}: {report['passed']}/{report['cases']}  "
                  f"unexpected={len(summary['unexpectedApproval'])}  "
                  f"amount={len(summary['wrongAmount'])}  missing={len(summary['missingApproval'])}")
            if failed:
                print("  failed:", ", ".join(failed))
            if name == "current":
                if args.output:
                    with args.output.open("xb") as f:
                        f.write(raw)
                if sha(HERE / "current.json") != summary["reportSHA256"]:
                    raise RuntimeError("Current source manifest or observations changed. Inspect --output.")
            if summary != history["versions"][name]:
                raise RuntimeError(f"Expected observations changed for {name}")


if __name__ == "__main__":
    main()
