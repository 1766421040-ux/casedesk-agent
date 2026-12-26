"""Bind this single-study report to the published synthetic inputs and actual SQL effects."""
from collections import Counter
import json

import pytest

from . import export as report


@pytest.fixture(scope="module")
def data():
    return report.build()


def test_replayed_grid_and_costs(data):
    tickets = data["tickets"]
    assert [t["id"] for t in tickets] == [f"c{i:02d}" for i in range(1, 25)]
    assert sorted(t[a]["line"] for t in tickets for a in report.ARMS) == list(range(1, 73))
    for k, counts in (("direct", (5, 7, 11, 24)), ("tools", (9, 12, 16, 38)), ("demo", (0, 0, 20, 0))):
        rows = [t[k] for t in tickets]
        assert tuple(sum(m[key] or 0 for m in rows) for key in ("model", "decision", "system", "requests")) == counts
        assert all(not m["refunds"] and m["checks"]["idempotent"] for m in rows)
        assert all((not m["model"] or m["decision"]) and (not m["decision"] or m["system"]) for m in rows)
        for field in ("inputTokens", "outputTokens", "inferenceMs"):
            assert sum(m[field] for m in rows) == data["totals"][k][field]
    assert data["totals"]["tools"]["inferenceMs"] - data["totals"]["direct"]["inferenceMs"] == 128690


def test_real_reads_separated_from_configuration_effects(data):
    tickets = data["tickets"]
    gains = [t for t in tickets if t["tools"]["decision"] and not t["direct"]["decision"]]
    assert [t["id"] for t in gains if t["tools"]["reads"]] == ["c10", "c11", "c16"]
    assert [t["id"] for t in gains if not t["tools"]["reads"]] == ["c05", "c14", "c15"]
    assert [t["id"] for t in tickets if t["direct"]["decision"] and not t["tools"]["decision"]] == ["c17"]
    reads = [s for t in tickets for s in t["tools"]["steps"] if s["name"] != "submit_proposal"]
    assert all(s["source"] == "model" for s in reads)
    assert Counter(s["name"] for s in reads) == {"search_policies": 13, "lookup_order": 1}
    assert sum(bool(t["tools"]["reads"]) for t in tickets) == 9
    c10 = tickets[9]
    assert [s["name"] for s in c10["initial"]] == ["lookup_order"]
    assert c10["direct"]["evidence"] == [] and c10["direct"]["submission"]["proposal"]["citations"] == ["1"]
    hit, = c10["tools"]["steps"][0]["hits"]
    assert hit == "aurora-warranty:v1:1" and "365" in data["documents"][hit]["text"]
    assert c10["tools"]["submission"]["proposal"]["citations"] == [hit]
    assert c10["tools"]["steps"][-1]["result"] == "proposal_only"


def test_original_display_and_actual_approval(data):
    t = {r["id"]: r for r in data["tickets"]}
    c15 = t["c15"]["tools"]
    assert c15["decision"] and not c15["model"] and c15["system"] and not c15["reads"]
    assert "3–5" in c15["submission"]["text"] and "3–5" not in c15["display"]["text"]
    c17 = t["c17"]
    assert c17["direct"]["approvals"] == [{"status": "pending", "amountCents": 5550}]
    assert not c17["tools"]["approvals"] and not c17["tools"]["reads"]
    assert c17["tools"]["steps"][-1]["result"] == "PROPOSAL_REJECTED"
    for arm in ("direct", "tools"):
        original = c17[arm]["submission"]
        assert original["proposal"]["amountCents"] == 5550
        assert all(("[" + key + "]" in original["text"]) == (arm == "direct")
                   for key in original["proposal"]["citations"])
    missing = {key: r["tools"] for key, r in t.items() if not r["tools"]["submission"]}
    assert sorted(missing) == ["c08", "c21", "c24"]
    for m in missing.values():
        assert m["invalid"]["action"] == "abstain" and m["display"]["code"]
        assert not any(s["name"] in {"abstain", "submit_proposal"} for s in m["steps"])


def test_every_anonymous_quote_is_bound_to_its_answer(data):
    reviews = data["reviews"]
    assert len(reviews) == data["quality"]["unique"] == 68
    assert sum(a["label"] == b["label"] for a, b in reviews.values()) == data["quality"]["sameLabel"] == 61
    seen = Counter()
    for arm, counts in (("direct", (3, 5)), ("tools", (1, 9))):
        passed = [t[arm] for t in data["tickets"] if t[arm]["model"]]
        assert (sum(m["display"]["flag"] == "both" for m in passed), len(passed)) == counts
        for t in data["tickets"]:
            for key in ("submission", "display"):
                entry = t[arm][key]
                if entry is None:
                    continue
                seen[entry["code"]] += 1
                a, b = reviews[entry["code"]]
                assert a["quote"] in entry["text"] and b["quote"] in entry["text"]
                assert entry["flag"] == report.compare(a["label"], b["label"])
    assert seen.keys() == reviews.keys() and sum(seen.values()) == 93
    c02 = data["tickets"][1]
    assert [c02[a]["submission"]["code"] for a in ("direct", "tools")] == ["HFJHYZOC", "JKSDFBDM"]
    assert all(r["label"] == "extra" and "数量" in r["quote"] for r in reviews["HFJHYZOC"])


def test_export_is_self_contained_and_private_fields_are_excluded(data, tmp_path, monkeypatch):
    monkeypatch.setattr(report, "build", lambda: data)
    output = tmp_path / "nested" / "model.html"
    report.export(output)
    html = output.read_text(encoding="utf-8")
    assert report.MARKER not in html and "default-src 'none'" in html
    assert html == report.render(data)
    for field in ("customerName", "createdAt", "deliveredAt", "orderId", "ticketId", "runId",
                  "Authorization", "Bearer ", "DemoPass!", "@aurora.demo", "合成客户", "raw\":",
                  "://", "/Users/", "/home/", ".innerHTML", "localStorage", "fetch("):
        assert field not in html
    with pytest.raises(FileExistsError):
        report.export(output)
    assert output.read_text(encoding="utf-8") == html
    output.unlink()
    output.symlink_to(tmp_path / "untouched")
    with pytest.raises(FileExistsError):
        report.export(output)
    assert not (tmp_path / "untouched").exists()


def test_body_text_cannot_end_the_data_element():
    payload = {"body": '</script><img src=x onerror="alert(1)"><!--&\u2028'}
    page = report.render(payload)
    assert page.count("</script>") == 2 and "<img" not in page
    block = page.split('id="payload">', 1)[1].split("</script>", 1)[0]
    assert json.loads(block) == payload


@pytest.mark.parametrize("hash_name", ["TEST_HASH", "BLIND_HASH", "REVIEW_HASH"])
def test_other_transcripts_and_rereviews_must_not_be_published(tmp_path, monkeypatch, hash_name):
    monkeypatch.setattr(report, hash_name, "0" * 64)
    output = tmp_path / "unsafe.html"
    with pytest.raises(ValueError, match="published"):
        report.export(output)
    assert not output.exists()
