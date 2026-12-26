import argparse
import json
from pathlib import Path

from .demo import replay


def main():
    parser = argparse.ArgumentParser(description="Replay synthetic approvals and offline mirror failures.")
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--json", action="store_true", help="print the deterministic report to stdout")
    options.add_argument("--verify", action="store_true", help="compare live replay with evidence.json")
    args = parser.parse_args()
    report = replay()
    rendered = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False)
    if args.json:
        print(rendered)
        return
    if args.verify:
        frozen = Path(__file__).with_name("evidence.json").read_text(encoding="utf-8")
        if rendered + "\n" != frozen:
            raise SystemExit("Replay differs from evidence.json. Inspect python -m relay --json.")
        print(f"Verified {len(report['cases'])} subprocess exits against evidence.json")
        return
    print("订单          设计        退出位置          源库(分)  商家镜像(分)     回执    恢复动作   两库一致")
    for case in report["cases"]:
        end = case["after"]
        print(f"{case['orderId']}  {case['mode']:10}  {case['fault']:15}  "
              f"{case['amountCents']:6}   {str(end['merchantCents']):14}  "
              f"{end['receipt'] or '-':>3}     {case['recovery']:9}  {'是' if case['matched'] else '否'}")


if __name__ == "__main__":
    main()
