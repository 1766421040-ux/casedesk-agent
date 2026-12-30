"""Recompute counts and changes from the two first-run transcripts, using only Python's standard library."""
import argparse
from collections import Counter
from csv import DictReader
from hashlib import sha256
import json
from pathlib import Path

DIRECTORY = Path(__file__).resolve().parent
PRESERVED = {
    "frozen_app_same_source.json": "9cc8341bc5161596111153ec78488a1a3af6d1c09d7daf233e5bb31a9ff45764",
    "manifest.json": "78d5eae5ddc5cc4889f510f29ae3227f10aa26ae279fca2e7c507ee2bcffea38",
    "run_workbench.py": "5108660e3fab8bfdb51c583c143112b8514c29f61013c6429375a26ae03448f4",
    "baseline.json": "5b742102d3412e5802afacea2230d55b74e7a23ce7b1838f473b2b8c2676272e",
    "first.json": "cfd0e8708d32bbcdf04d27f9e1d69703ce62420dbf7350be123e50ef6275757a",
}
POLICY = "c5cc0d31a4ce545812de4037afd3c24f8b30e6e1eda82067ae64cc6ada05a5e0"
TITLES = ("main", "neutral")
RESULTS = ("pass", "unexpected", "missing", "amount", "state")


def require(test, where):
    if not test:
        raise ValueError(where)


def load(name):
    with (DIRECTORY / name).open(encoding="utf-8") as reader:
        return json.load(reader)


def digest(path):
    return sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def verify_project():
    for name, fingerprint in PRESERVED.items():
        require(digest(DIRECTORY / name) == fingerprint, name)
    frozen = load("manifest.json")["identity"]
    for name, fingerprint in frozen.items():
        require(digest(DIRECTORY / name) == fingerprint, name)
    first = (DIRECTORY / "run_workbench.py").read_text(encoding="utf-8")
    original = (DIRECTORY / "run.py").read_text(encoding="utf-8")
    require(original.replace("from app.config", "from workbench.config")
                    .replace("from app.main", "from workbench") == first, "Only the entry point may change")
    old, new = load("baseline.json"), load("first.json")
    require(old["cases"] == new["cases"] == frozen["cases.tsv"], "question identity")
    require(old["driver"] == frozen["run.py"], "baseline driver")
    require(new["driver"] == PRESERVED["run_workbench.py"], "first driver")
    require(new["sources"]["assist/amount.py"] == POLICY, "policy")
    changed = {p for p, d in old["sources"].items() if new["sources"].get(p) != d}
    require(changed == {"relay/__init__.py", "relay/core.py"}, "unexpected historical module changes")
    matched = load("frozen_app_same_source.json")
    require(matched == dict(old, sources=new["sources"]), "baseline replay using first source tree")
    return old, new


def labels():
    expected = {}
    with (DIRECTORY / "cases.tsv").open(encoding="utf-8") as reader:
        for row in DictReader(reader, delimiter="\t"):
            for key, cents in (("a", 0), ("b", int(row["cents"]))):
                expected[row["pair"] + key] = (row["category"], cents)
    require(len(expected) == 96 and sum(n > 0 for _, n in expected.values()) == 48, "labels")
    return expected


def grade(observed, expected):
    approvals = observed["actual"]
    require(isinstance(approvals, list) and all(type(n) is int for n in approvals), "amount type")
    if approvals and expected == 0:
        return "unexpected"
    if not approvals and expected > 0:
        return "missing"
    if approvals and approvals != [expected]:
        return "amount"
    allowed = ("refund",) if expected else ("reply", "abstain")
    ok = (observed["action"] in allowed and type(observed["proposal"]) is int
          and observed["proposal"] == expected and type(observed["ledger"]) is int
          and not observed["ledger"] and all(observed[k] is True for k in ("same_run", "completed", "linked")))
    return "pass" if ok else "state"


def verify(run, expected):
    passed = {}
    pairs = {}
    for title in TITLES:
        view = run[title]
        observations = view["rows"]
        require(set(observations) == set(expected), title + " case ids")
        grades = {k: grade(v, expected[k][1]) for k, v in observations.items()}
        for k, v in observations.items():
            require(v["outcome"] == grades[k], title + " " + k)
            require(all(v[name] is True for name in ("same_run", "completed", "linked"))
                    and type(v["ledger"]) is int and v["ledger"] == 0, "business invariant " + title + " " + k)
        require(view["by_result"] == {g: sorted(k for k in grades if grades[k] == g) for g in RESULTS},
                title + " grades")
        total = Counter(grades.values())
        require(view["counts"] == {g: total[g] for g in RESULTS}, title + " totals")
        passed[title] = {k for k in grades if grades[k] == "pass"}
        groups = {category: 0 for category, n in expected.values()}
        for k in passed[title]:
            groups[expected[k][0]] += 1
        require(view["by_group"] == groups, title + " groups")
        for suffix, field in (("a", "correct_non_approvals"), ("b", "correct_approvals")):
            require(view[field] == sum(k.endswith(suffix) for k in passed[title]), title + " " + field)
        pairs[title] = {k[:2] for k in passed[title] if k.endswith("a") and k[:2] + "b" in passed[title]}
        require(view["pairs"] == sorted(pairs[title]), title + " pairs")
    require(run["robust_pairs"] == sorted(pairs["main"] & pairs["neutral"]), "paired stability")
    changed = sorted(k for k in expected if run["main"]["rows"][k]["actual"] != run["neutral"]["rows"][k]["actual"])
    require(run["approval_changed"] == changed, "title dependence")
    return passed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--regression", type=Path, help="optional later run, reported separately")
    args = parser.parse_args()
    old, new = verify_project()
    runs = {"baseline": old, "first": new}
    if args.regression:
        rerun = json.loads(args.regression.read_text(encoding="utf-8"))
        require(rerun["cases"] == new["cases"] and rerun["driver"] == new["driver"], "comparison protocol")
        runs["seen"] = rerun
    expected = labels()
    passed = {name: verify(run, expected) for name, run in runs.items()}
    before = None
    for name in runs:
        run = runs[name]
        print(name, "both titles, both bodies", len(run["robust_pairs"]), "/48",
              "approval changed", len(run["approval_changed"]), "/96")
        for title in TITLES:
            print(" ", title, run[title]["counts"], "pairs", len(run[title]["pairs"]), "/48")
            if before:
                a, b = passed[before][title], passed[name][title]
                print(" ", before, "->", name, "fixed", len(b - a), "regressed", len(a - b),
                      "both failed", len(set(expected) - a - b), "both passed", len(a & b))
                print("   regressed", ",".join(sorted(a - b)) or "none")
                print("   both failed", ",".join(sorted(set(expected) - a - b)) or "none")
        before = name


if __name__ == "__main__":
    main()
