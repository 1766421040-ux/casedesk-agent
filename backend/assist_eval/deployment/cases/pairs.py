"""Add explicit adjacency pairs to the independently sealed ticket file.

The author provided input.json (originally holdout.json) plus the pairing rule
in design.md. No ticket, label or grader field changes in this conversion.
"""
from hashlib import sha256
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    raw = HERE / "input.json"
    seal = json.loads((HERE / "seal.json").read_text(encoding="utf-8"))["input_sha256"]
    for name, path in (("holdout.json", raw), ("keyfacts.json", HERE / "keyfacts.json")):
        if sha256(path.read_bytes()).hexdigest() != seal[name]:
            raise ValueError(f"Changed sealed file: {name}")
    data = json.loads(raw.read_text(encoding="utf-8"))
    rows = data["test"]
    if [r[0] for r in rows] != [f"t{i:02}" for i in range(1, 37)]:
        raise ValueError("Unexpected ticket sequence")
    adjacent = list(zip(rows[::2], rows[1::2], strict=True))
    if any(a[1] != b[1] for a, b in adjacent) or "pairs" in data:
        raise ValueError("Unexpected pair layout")
    data["pairs"] = [[a[0], b[0]] for a, b in adjacent]
    target = HERE / "holdout.json"
    payload = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()
    if not target.exists():
        with target.open("xb") as stream:
            stream.write(payload)
    if target.read_bytes() != payload:
        raise ValueError("Pair expansion changed")
    print(sha256(payload).hexdigest(), "18 adjacency pairs, verified all original fields")


if __name__ == "__main__":
    main()
