"""Standalone tests for the saved evidence viewer, with no model or database."""
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import shutil
import tempfile
import unittest

BACKEND = Path(__file__).resolve().parents[1]
SPEC = spec_from_file_location("export_recovery", BACKEND.parent / "scripts/export_recovery.py")
report = module_from_spec(SPEC)
SPEC.loader.exec_module(report)


class RecoveryReport(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.backend = Path(temp.name)
        self.folder = self.backend / "evidence"
        self.folder.mkdir()
        for name in report.REPORTS:
            shutil.copyfile(BACKEND / "evidence" / name, self.folder / name)
        shutil.copyfile(BACKEND / "evaluate_recovery.py", self.backend / "evaluate_recovery.py")
        self.new = self.folder / report.REPORTS[1]
        self.original = self.new.read_bytes()

    def change(self, fn):
        raw = json.loads(self.original)
        fn(raw)
        self.new.write_text(json.dumps(raw), encoding="utf-8")

    def read(self):
        page = report.render(self.backend)
        marker = '<script type="application/json" id="payload">'
        self.assertEqual(page.count(marker), 1)
        return json.loads(page.split(marker)[1].split("</script>")[0])

    def test_both_complete_sweeps(self):
        data = self.read()
        self.assertEqual(data["driver"], sha256((self.backend / "evaluate_recovery.py").read_bytes()).hexdigest())
        a, b = data["reports"]
        self.assertEqual([r["passed"] for r in (a, b)], [7, 13])
        for r in (a, b):
            self.assertEqual(set(r["rows"]), set(report.SCENARIOS))
            for row in r["rows"].values():
                self.assertEqual(len(row["states"]), 3)
                self.assertEqual(len(row["checks"]), 11)
        self.assertEqual(b["sha256"], sha256(self.original).hexdigest())

    def test_pending_approval_is_not_a_payment(self):
        a, b = [r["rows"]["handoff_timeout_after"]["states"] for r in self.read()["reports"]]
        self.assertEqual([a[1]["run"], b[1]["run"]], ["failed", "completed"])
        for row in (a, b):
            self.assertEqual(row[1]["approvals"], ["pending"])
            self.assertEqual(row[1]["ledger"], [])
        self.assertEqual(a[2]["ledger"], [])
        self.assertEqual(b[2]["ledger"], [29900])
        self.assertEqual(b[2]["receipts"], 1)

    def test_already_approved_decision_is_stable(self):
        for run in self.read()["reports"]:
            states = run["rows"]["decision_committed"]["states"]
            self.assertEqual([s["ledger"] for s in states], [[29900]] * 3)
            self.assertEqual([s["receipts"] for s in states], [1] * 3)

    def test_incomplete_or_duplicated_grid(self):
        for fn in (lambda d: d["cases"].pop(),
                   lambda d: d["cases"].__setitem__(2, d["cases"][0]),
                   lambda d: d["cases"][0].update(boundary="decision"),
                   lambda d: d["cases"][0]["checks"].pop("sameRun"),
                   lambda d: d["cases"][0]["checks"].update(sameRun=1)):
            with self.subTest(fn=fn):
                self.change(fn)
                with self.assertRaises(ValueError):
                    report.render(self.backend)

    def test_reject_other_protocols(self):
        for change in ({"realPayments": True}, {"networkModelCalls": 1}, {"concurrentRetries": 3},
                       {"schemaVersion": True}, {"networkModelCalls": False}):
            with self.subTest(change=change):
                self.change(lambda d: d.update(change))
                with self.assertRaises(ValueError):
                    report.render(self.backend)

    def test_unexpected_case_or_summary_fails_closed(self):
        for fn in (lambda d: d["summary"].update(passed=12),
                   lambda d: d["cases"][0].update(passed=False),
                   lambda d: d["cases"][0].update(scriptedRequests=2),
                   lambda d: d["cases"][0]["afterRestart"].update(ledger=[29900]),
                   lambda d: d["cases"][1]["afterRetries"].update(receipts=2),
                   lambda d: d["cases"][1]["afterRetries"].update(ledger=[29900.0]),
                   lambda d: d["cases"][1]["beforeRestart"].update(receipts=True)):
            with self.subTest(fn=fn):
                self.change(fn)
                with self.assertRaises(ValueError):
                    report.render(self.backend)

    def test_inconsistent_story_rejected_even_if_score_unchanged(self):
        self.change(lambda d: d["cases"][1].update(recovery="write_retry"))
        with self.assertRaisesRegex(ValueError, "Outcomes changed"):
            report.render(self.backend)

    def test_bad_driver_or_swapped_sweeps(self):
        self.change(lambda d: d["sourceSHA256"].update({"evaluate_recovery.py": "a" * 64}))
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            report.render(self.backend)
        old = self.folder / report.REPORTS[0]
        self.new.write_bytes(old.read_bytes())
        old.write_bytes(self.original)
        with self.assertRaisesRegex(ValueError, "Outcomes changed"):
            report.render(self.backend)

    def test_unknown_metadata_is_not_embedded(self):
        marker = "</script><script>alert('PRIVATE_EXAMPLE')</script>"
        self.change(lambda d: d["cases"][0]["beforeRestart"].update(secret=marker))
        page = report.render(self.backend)
        self.assertNotIn("PRIVATE_EXAMPLE", page)
        self.assertNotIn("innerHTML", page)
        self.assertNotIn("AURORA-1001", page)
        self.assertNotIn("http://", page)
        self.assertNotIn("https://", page)
        self.assertIn("default-src 'none'", page)
        self.change(lambda d: d["cases"][0]["beforeRestart"].update(run=marker))
        with self.assertRaises(ValueError):
            report.render(self.backend)

    def test_duplicate_json_key(self):
        self.new.write_bytes(b'{"schemaVersion":1,' + self.original[1:])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            report.render(self.backend)

    def test_exclusive_writes(self):
        path = self.backend / "demo" / "report.html"
        report.export(path, self.backend)
        self.assertEqual(path.read_text(encoding="utf-8"), report.render(self.backend))
        for target in (path, self.new):
            with self.assertRaises(FileExistsError):
                report.export(target, self.backend)
        self.assertEqual(self.new.read_bytes(), self.original)


if __name__ == "__main__":
    unittest.main()
