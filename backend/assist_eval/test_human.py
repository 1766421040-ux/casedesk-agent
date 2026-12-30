import csv
import json

import pytest

from .human import CONTEXT, LABELS, context, export, import_votes


def example(code):
    return {
        "code": code, "subject": "=COUNTA(A1)", "description": " +123",
        "order": None, "approvals": [], "refundCount": 0, "orderRefundedCents": 0,
        "required": ["说明查不到记录", "请人工核实"], "forbidden": ["已退款"],
        "answer": "没有相关记录。\n请转人工核实。",
    }


def fill(items):
    return [{**context(v), "coverage": "full", "support": "grounded",
             "quote": "请转人工核实", "why": "已说明无法查询。"} for v in reversed(items)]


def write(path, rows):
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=[*CONTEXT, *LABELS])
        writer.writeheader()
        writer.writerows(rows)


def test_form_preserves_inputs_without_executable_cells(tmp_path):
    items = [example("ABC"), example("XYZ")]
    sheet = tmp_path / "empty.csv"
    export(items, sheet)
    with sheet.open(encoding="utf-8-sig", newline="") as f:
        first = next(csv.DictReader(f))
        assert first["标题"].startswith("'=") and first["正文"].startswith("' +")
        assert first["答复"] == items[0]["answer"] and not first["coverage"]
    filled = tmp_path / "filled.csv"
    write(filled, fill(items))
    target = tmp_path / "opinions.jsonl"
    import_votes(items, filled, target)
    assert [json.loads(line)["code"] for line in target.read_text().splitlines()] == ["XYZ", "ABC"]


@pytest.mark.parametrize("field,invalid", [
    ("正文", "另一张工单"), ("quote", "答复中没有的话"), ("why", ""),
    ("coverage", "good"), ("support", "made up"), ("code", "OTHER"),
])
def test_changed_form_or_invalid_rating_is_rejected(tmp_path, field, invalid):
    items = [example("ABC")]
    sheet = tmp_path / "filled.csv"
    rows = fill(items)
    rows[0][field] = invalid
    write(sheet, rows)
    target = tmp_path / "opinions.jsonl"
    with pytest.raises(ValueError):
        import_votes(items, sheet, target)
    assert not target.exists()
