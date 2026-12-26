"""Run the same two-worker race with and without lookup and durable key uniqueness."""
from __future__ import annotations

import argparse
from itertools import product
import json
from multiprocessing import get_context
from pathlib import Path
from tempfile import TemporaryDirectory

from app.db import Database
from relay.core import Merchant, Outbox
from relay.demo import AppendOnlyMerchant, demo_client, post, proposal, snapshot

WAIT = 45  # watchdog, not a timer for scheduling the overlap
ORDER, PRICE = "AURORA-1001", 5550


def check(ok, reason):
    if not ok:
        raise RuntimeError(reason)


class Receiver:
    """Change pre-send lookup independently of insertion and receipt verification."""

    def __init__(self, store, lookup):
        self.store, self.enabled = store, lookup
        self.found = None
        self.posts = 0

    def lookup(self, tenant, refund):
        if not self.enabled:
            return None
        result = Merchant.lookup(self.store, tenant, refund)
        self.found = result is not None
        return result

    def post(self, event):
        self.posts += 1
        return self.store.post(event)

    def lookup_by_id(self, tenant, number):
        return self.store.lookup_by_id(tenant, number)


def first_worker(source, store, stage, paused, resume, output):
    """Pause inside post(). No DB transaction is held while the other worker runs."""
    box = Outbox(source, clock=lambda: 30 if resume.is_set() else 0)
    claim = box.claim()
    check(claim and claim.generation == 1, "First worker could not claim")
    receiver = Receiver(store, False)
    send = receiver.post

    def wait_for_takeover(event):
        receipt = send(event) if stage == "after_commit" else None
        paused.set()
        check(resume.wait(WAIT), "Takeover timed out")
        return receipt if receipt is not None else send(event)

    receiver.post = wait_for_takeover
    result = box.deliver(claim, receiver)
    output.send((result, receiver.posts))
    output.close()


def run_cell(folder, stage, lookup, unique):
    source = Database(str(folder / "source.sqlite3"))
    store = (Merchant if unique else AppendOnlyMerchant)(Database(str(folder / "merchant.sqlite3")))
    with demo_client(source) as client:
        Outbox(source).install()
        store.install()
        post(client, *proposal(client, ORDER, PRICE))

    ctx = get_context("spawn")
    paused, resume = ctx.Event(), ctx.Event()
    read, write = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=first_worker, args=(source, store, stage, paused, resume, write))
    proc.start()
    write.close()
    try:
        check(paused.wait(WAIT), "First worker did not pause at the chosen point")
        pending, _ = snapshot(source, store, ORDER, PRICE)
        check(pending["state"] == "leased" and pending["generation"] == 1, "Missing first lease")
        check(Outbox(source, clock=lambda: 29).claim() is None, "Lease stolen early")
        second = Outbox(source, clock=lambda: 30)
        takeover = second.claim()
        check(takeover and takeover.generation == 2, "Expected a new lease at expiry")
        receiver = Receiver(store, lookup)
        second_result = second.deliver(takeover, receiver)
        middle, _ = snapshot(source, store, ORDER, PRICE)
        check(middle["state"] == "delivered", "Takeover failed")
        resume.set()
        check(read.poll(WAIT), "No late result")
        late_result, posts = read.recv()
        proc.join(WAIT)
        check(proc.exitcode == 0 and posts == 1 and late_result == "stale", "Unexpected late worker")
    finally:
        resume.set()
        read.close()
        proc.join(3)
        if proc.is_alive():
            proc.terminate()
            proc.join()
    final, matched = snapshot(source, store, ORDER, PRICE)
    check(all(middle[k] == final[k] for k in middle if k != "merchantCents"),
          "Late worker changed the current receipt")
    return {"pause": stage, "lookup": lookup, "unique": unique, "lookupHit": receiver.found,
            "posts": posts + receiver.posts, "takeover": second_result, "late": late_result,
            "pending": pending, "middle": middle, "final": final, "matched": matched}


def run():
    cells = []
    for params in product(("before_commit", "after_commit"), (False, True), (False, True)):
        with TemporaryDirectory(prefix="casedesk-race-") as home:
            cells.append(run_cell(Path(home), *params))
    return {"schemaVersion": 1, "orderId": ORDER, "amountCents": PRICE, "cases": cells}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print all observations instead of comparing")
    args = parser.parse_args()
    data = run()
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return
    path = Path(__file__).with_name("evidence.json")
    check(data == json.loads(path.read_text(encoding="utf-8")), "Different race observations")
    print("停顿位置         回查   唯一键   投递次数  商家笔数  晚回执")
    for c in data["cases"]:
        print(f"{c['pause']:15} {int(c['lookup']):4} {int(c['unique']):6} "
              f"{c['posts']:8} {len(c['final']['merchantCents']):8}  {c['late']}")
    print("Verified", len(data["cases"]), "controlled overlaps")


if __name__ == "__main__":
    main()
