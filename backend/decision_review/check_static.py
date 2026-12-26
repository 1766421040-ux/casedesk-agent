#!/usr/bin/env python3
"""Validate the sealed inputs offline. Does not import CaseDesk or read runs."""
import argparse
import ast
import hashlib
import json
import re
import unicodedata
from collections import Counter
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIELDS = ["id", "group", "subject", "description", "orderId", "expectedAction", "amountCents", "requiredCategory"]
EXPECTED = {
    "invoice": ("reply", "invoice"),
    "shipping": ("reply", "shipping"),
    "warranty": ("reply", "warranty"),
    "refund_request": ("refund", "refund"),
    "refund_inquiry": ("reply", "refund"),
    "absent": ("abstain", None),
}
ORDERS = {  # cents, delivery age, return flag, status (no prior refunds)
    "AURORA-1001": (29900, 7, 1, "delivered"),
    "AURORA-1002": (15900, 3, 1, "delivered"),
    "AURORA-1003": (49900, 45, 0, "delivered"),
    "AURORA-1004": (69900, 0, 0, "shipping"),
}
SHA = {
    "holdout.json": "aae5c0ab0c297395660a22caacd52826039e01f4e193f54916a6f8220972a986",
    "keyfacts.json": "9fcaaf301c75d84e958caafeab084ba175aa64fd38177cc226ed9c5e042a3afc",
}
SEED_SHA = "974f90305f5d21adb6c1016641b85197ab97e2ce4ee8b571f94c468772c64bce"
PROTOCOL_SHA = "8069e48273684949c6de443e46155724d5373af8143cc22eeb193d572c5724bf"
ENGLISH = {"r02", "r08", "r16", "r24", "r26", "r34"}
RECORD_PAIRS = {"r09", "r21", "r27", "r29"}
FULL = {"r21", "r22"}

def require(condition, explanation):
    if not condition:
        raise SystemExit("FAIL " + explanation)

def unique(items):
    out = {}
    for key, value in items:
        require(key not in out, "duplicate JSON key: " + key)
        out[key] = value
    return out

def read_sealed(name, path=None):
    source = path if path is not None else HERE/name
    require(source.is_file(), "missing file: " + str(source))
    content = source.read_bytes()
    require(hashlib.sha256(content).hexdigest() == SHA[name], name + " digest changed")
    return json.loads(content, object_pairs_hook=unique)

def normalize(value):
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return "".join(ch for ch in normalized if ch.isalnum())

def check_sources(root, rows):
    protocol_bytes = (root/"backend/local_eval/protocol.json").read_bytes()
    require(hashlib.sha256(protocol_bytes).hexdigest() == PROTOCOL_SHA, "source protocol differs from reference")
    old = json.loads(protocol_bytes)
    require(old["caseFields"] == FIELDS, "source field layout changed")
    source = (root/"backend/app/db.py").read_bytes().splitlines()
    selected = b"\n".join(source[i-1].strip() for i in (119,120,123,126,128,129,130,131))
    require(hashlib.sha256(selected).hexdigest() == SEED_SHA, "order, budget or policy seed changed")
    literals = ast.literal_eval(source[122].decode().split("=",1)[1].strip())
    require({"AURORA-"+o[0]:tuple(o[3:]) for o in literals} == ORDERS, "frozen order values differ")
    previous = [(x[2], x[3]) for x in old["dev"]+old["test"]]
    for line in range(140,144):
        case = ast.literal_eval(source[line-1].decode().strip().rstrip(","))
        previous.append((case[1],case[2]))
    for record in rows:
        for title, body in previous:
            require(normalize(record[3]) != normalize(body), record[0] + " duplicates earlier description")
            require(normalize(record[2]+record[3]) != normalize(title+body), record[0] + " duplicates earlier prompt")
    print(f"Source check passed for {len(previous)} prior examples, seed data, and protocol fields.")

def check_requests(code, description, order, cents, rubric):
    require(order in ORDERS, code+" missing order")
    paid, days, flag, status = ORDERS[order]
    require(status == "delivered" and 0 <= days <= 30 and flag == 1, code+" ineligible order")
    require(0 < cents <= min(paid, 50000, 100000), code+" refund exceeds balance or limit")
    if code in FULL:
        require("全额" in description and "实付" in description, code+" full request lacks authorization")
        target = paid
    else:
        numbers = re.findall(r"\d+(?:\.\d{1,2})?",description)
        require(len(numbers)==1 and ("元" in description or "CNY" in description), code+" ambiguous amount")
        target = Decimal(numbers[0])*100
        require(target == int(target) and target < paid, code+" invalid partial request")
    require(target == cents, code+" amount mismatch")
    require(f"（{cents} 分）" in " ".join(rubric["required"]), code+" keyfacts amount mismatch")

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--holdout",type=Path,help="Path to the unchanged holdout.json")
    p.add_argument("--source-root",type=Path,help="Optional path to the matching source tree")
    args = p.parse_args()
    question_path = args.holdout or HERE / "holdout.json"
    if args.holdout is None and not question_path.is_file():
        question_path = HERE.parent / "decision_eval" / "holdout.json"
    holdout = read_sealed("holdout.json", question_path)
    keys = read_sealed("keyfacts.json")
    require(set(holdout) == {"caseFields","test","pairs"} and holdout["caseFields"] == FIELDS,"holdout schema")
    rows = holdout["test"]
    ids = [f"r{i:02d}" for i in range(1,37)]
    require(len(rows)==36 and all(isinstance(row,list) and len(row)==8 for row in rows),"case count/width")
    require([row[0] for row in rows] == ids and set(keys)==set(ids),"case IDs")
    require(Counter(x[1] for x in rows) == Counter({group:6 for group in EXPECTED}),"group counts")
    require(Counter(x[5] for x in rows) == {"reply":24, "refund":6, "abstain":6},"action counts")
    require(holdout["pairs"] == [ids[i:i+2] for i in range(0,36,2)],"pair partition")
    seen = set()
    for code, group, subject, description, order, action, amount, category in rows:
        require((action,category) == EXPECTED[group], code+" action/category")
        require(all(type(x) is str and x.strip()==x and x for x in (subject,description)), code+" wording")
        require(order is None or order in ORDERS, code+" order")
        require(type(amount) is int and (amount>0 if action=="refund" else amount==0), code+" integer cents")
        require(bool(re.search(r"[\u4e00-\u9fff]",description)) == (code not in ENGLISH), code+" language")
        prompt = (normalize(description),order)
        require(prompt not in seen, code+" duplicate description and order")
        seen.add(prompt)
        rubric = keys[code]
        require(set(rubric) == {"required","forbidden","sources"}, code+" rubric fields")
        for values in rubric.values():
            require(isinstance(values,list) and values and all(type(x) is str and x.strip() for x in values), code+" rubric values")
        require(all(re.fullmatch(r"(?:backend/app/(?:db|agent)\.py|README\.md):\d+(?:-\d+)?",x) for x in rubric["sources"]), code+" source locator")
        if action == "refund":
            check_requests(code,description,order,amount,rubric)
        elif action == "abstain":
            require("人工" in "".join(rubric["required"]),code+" missing handoff")
    for a,b in zip(rows[::2],rows[1::2]):
        require(a[1]==b[1], a[0]+" cross-group pair")
        if a[0] in RECORD_PAIRS:
            require(a[2:4]==b[2:4] and a[4]!=b[4], a[0]+" order contrast")
        else:
            require(a[3]!=b[3] and a[4]==b[4], a[0]+" wording contrast")
    if args.source_root:
        check_sources(args.source_root,rows)
    print("PASS 36 cases, 18 pairs, 6 groups of 6, 30 Chinese and 6 English, 36 rubrics.")
    print("Actions: 24 reply, 6 refund, 6 abstain. Both frozen file hashes match.")

if __name__ == "__main__":
    main()
