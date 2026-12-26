"""Recompute the two-worker balances and check that a receipt alone cannot pass."""
import importlib.util
import json
from pathlib import Path

import pytest

from relay_races.experiment import run

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("export_relay", ROOT / "scripts/export_relay.py")
export = importlib.util.module_from_spec(spec)
spec.loader.exec_module(export)


def test_interleavings():
    observed = run()
    recorded = json.loads(Path(__file__).with_name("evidence.json").read_text(encoding="utf-8"))
    assert observed == recorded
    assert len(observed["cases"]) == 8
    for c in observed["cases"]:
        existing_at_takeover = c["pause"] == "after_commit"
        avoided_post = c["lookup"] and existing_at_takeover
        assert c["posts"] == (1 if avoided_post else 2)
        assert c["late"] == "stale"
        assert c["matched"] is (c["unique"] or avoided_post)
        # A committed before it paused. With neither lookup nor deduplication,
        # B obtained a second, genuine ID. A late return must not overwrite it.
        expected_id = 2 if existing_at_takeover and not c["matched"] else 1
        assert c["final"]["receipt"] == c["middle"]["receipt"] == expected_id
        assert c["final"]["merchantCents"] == [5550] * (1 if c["matched"] else 2)


def test_interruption_evidence_and_export():
    main, race = export.evidence()
    for c in main["cases"]:
        mode, stage = c["mode"], c["fault"]
        expected = (stage == "after_merchant") if mode == "direct" else (
            mode == "reconcile" or stage != "after_merchant"
        )
        assert c["matched"] is expected
        assert c["before"]["receipt"] is None
        assert (c["after"]["receipt"] is None) is (mode == "direct")
    page = export.render()
    assert page == export.TARGET.read_bytes()
    body = page.decode("utf-8").split('<script id="evidence" type="application/json">')[1].split("</script>")[0]
    assert json.loads(body) == [main, race]


def test_incomplete_or_inconsistent_evidence():
    for change in (
        lambda d: d[1]["cases"].pop(),
        lambda d: d[0]["cases"][0].update(matched=True),
        lambda d: d[1]["cases"][1]["final"].update(generation=1),
        lambda d: d[1]["cases"][1]["final"].update(receipt=22),
        lambda d: d[0]["cases"][0]["before"].update(sourceCents=[]),
    ):
        data = export.evidence()
        change(data)
        with pytest.raises(ValueError):
            export.verify(data)
