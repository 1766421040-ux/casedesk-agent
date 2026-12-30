"""Sample unsubmitted runs for review without changing a ticket or a payment."""
import json
from random import SystemRandom
from typing import Literal

from fastapi import Depends
from pydantic import Field, StrictInt, model_validator

from app.db import audit, dumps, now, uid
from review_queue import sampling, triage

from .main import APIError
from .models import StrictModel


class Draw(StrictModel):
    previous: str | None = Field(min_length=1, max_length=100)
    slots: StrictInt = Field(ge=1, le=24)
    reserve: StrictInt = Field(ge=0, le=24)

    @model_validator(mode="after")
    def check_reserve(self):
        if self.reserve > self.slots:
            raise ValueError("More random reviews than slots")
        return self


class Label(StrictModel):
    runId: str = Field(min_length=1, max_length=100)
    label: Literal["yes", "no", "unsure"]


class Submission(StrictModel):
    labels: list[Label] = Field(min_length=1, max_length=24)


def install(con):
    con.execute("""
        CREATE TABLE IF NOT EXISTS spot_batches (
            id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id),
            reviewer_id TEXT NOT NULL REFERENCES users(id), created_at TEXT NOT NULL,
            plan TEXT NOT NULL, population_ids TEXT NOT NULL,
            completed_at TEXT, labels TEXT, result TEXT,
            CHECK ((completed_at IS NULL AND labels IS NULL AND result IS NULL) OR
                   (completed_at IS NOT NULL AND labels IS NOT NULL AND result IS NOT NULL))
        )""")
    con.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS spot_one_open
        ON spot_batches(tenant_id, reviewer_id) WHERE completed_at IS NULL""")
    con.execute("""
        CREATE TABLE IF NOT EXISTS spot_items (
            run_id TEXT PRIMARY KEY REFERENCES runs(id),
            batch_id TEXT NOT NULL REFERENCES spot_batches(id),
            ticket_id TEXT NOT NULL REFERENCES tickets(id), version INTEGER NOT NULL,
            order_id TEXT, description TEXT NOT NULL, position INTEGER NOT NULL,
            UNIQUE(batch_id, position)
        )""")


# Starting a run increments the ticket's version once. Any further version
# change means today's text cannot be attributed to this completed run.
ELIGIBLE = """
    FROM tickets t
    JOIN runs r ON r.id=t.latest_run_id AND r.ticket_id=t.id AND r.tenant_id=t.tenant_id
    WHERE t.tenant_id=? AND t.status='open' AND r.status='completed'
      AND NOT EXISTS (SELECT 1 FROM approvals a WHERE a.run_id=r.id)
      AND NOT EXISTS (SELECT 1 FROM spot_items s WHERE s.run_id=r.id)
      AND CASE WHEN json_valid(r.payload) THEN
            json_type(r.payload, '$.ticketVersion')='integer'
            AND json_extract(r.payload, '$.ticketVersion')+1=t.version
            AND json_extract(r.payload, '$.ticketId')=t.id
            AND json_extract(r.payload, '$.id')=r.id
            AND json_extract(r.payload, '$.status')='completed'
            AND json_type(r.payload, '$.approvalId')='null'
            AND json_extract(r.payload, '$.proposal.action') IN ('reply','abstain')
          END
"""


def latest(con, user):
    return con.execute("""
        SELECT * FROM spot_batches WHERE tenant_id=? AND reviewer_id=?
        ORDER BY rowid DESC LIMIT 1""", (user["tenantId"], user["id"])).fetchone()


def owned_batch(con, user, batch_id):
    batch = con.execute("""
        SELECT * FROM spot_batches WHERE id=? AND tenant_id=? AND reviewer_id=?""",
                        (batch_id, user["tenantId"], user["id"])).fetchone()
    if not batch:
        raise APIError(404, "BATCH_NOT_FOUND", "找不到这批抽查记录。")
    return batch


def public(con, user, batch):
    size = con.execute("SELECT COUNT(*) " + ELIGIBLE, (user["tenantId"],)).fetchone()[0]
    if batch is None:
        return {"eligible": size, "batch": None}
    plan = json.loads(batch["plan"])
    labels = json.loads(batch["labels"]) if batch["labels"] else {}
    # Neither priority nor sampling group is shown before the reviewer commits.
    groups = {}
    if labels:
        runs = json.loads(batch["population_ids"])
        groups = {runs[line - 1]: key for key in ("focus", "random") for line in plan[key]}
    items = con.execute("""
        SELECT s.*, (t.version<>s.version OR t.latest_run_id IS NOT s.run_id
                     OR t.description<>s.description OR t.order_id IS NOT s.order_id) AS changed
        FROM spot_items s JOIN tickets t ON t.id=s.ticket_id AND t.tenant_id=?
        WHERE s.batch_id=? ORDER BY s.position""", (user["tenantId"], batch["id"]))
    return {
        "eligible": size,
        "batch": {
            "id": batch["id"], "createdAt": batch["created_at"], "completedAt": batch["completed_at"],
            "population": len(plan["tiers"]), "slots": plan["slots"], "reserve": plan["reserve"],
            "result": json.loads(batch["result"]) if labels else None,
            "items": [
                {"runId": s["run_id"], "ticketId": s["ticket_id"], "version": s["version"],
                 "description": s["description"], "orderId": s["order_id"], "changed": bool(s["changed"]),
                 "group": groups.get(s["run_id"]), "label": labels.get(s["run_id"])}
                for s in items
            ],
        },
    }


def start(con, user, request):
    previous = latest(con, user)
    if ((previous and previous["completed_at"] is None)
            or (previous["id"] if previous else None) != request.previous):
        raise APIError(409, "BATCH_CHANGED", "抽查批次有变化，请重新载入。")
    rows = con.execute("""
        SELECT t.id, t.version, t.order_id, t.description, r.id AS run_id
        """ + ELIGIBLE + " ORDER BY t.id", (user["tenantId"],)).fetchall()
    if len(rows) < request.slots:
        raise APIError(409, "POOL_CHANGED", "可抽查的工单不足，请重新载入后调整张数。")
    tiers = [triage.rank(row["description"]) for row in rows]
    rng = SystemRandom()
    plan = sampling.draw(tiers, request.slots, request.reserve, rng.getrandbits(53))
    # Use a different shuffle so the first cards do not identify the priority group.
    selection = plan["focus"] + plan["random"]
    rng.shuffle(selection)
    batch_id = uid("spot")
    con.execute("""
        INSERT INTO spot_batches (id,tenant_id,reviewer_id,created_at,plan,population_ids)
        VALUES(?,?,?,?,?,?)""", (batch_id, user["tenantId"], user["id"], now(), dumps(plan),
                                  dumps([r["run_id"] for r in rows])))
    for position, line in enumerate(selection):
        row = rows[line - 1]
        con.execute("""
            INSERT INTO spot_items (run_id,batch_id,ticket_id,version,order_id,description,position)
            VALUES(?,?,?,?,?,?,?)""", (row["run_id"], batch_id, row["id"], row["version"],
                                       row["order_id"], row["description"], position))
    audit(con, user, "spot.started", "spot", batch_id,
          {"population": len(rows), "slots": request.slots, "reserve": request.reserve})
    return public(con, user, latest(con, user))


def summarize(batch, answers):
    plan = json.loads(batch["plan"])
    runs = json.loads(batch["population_ids"])
    selected = {str(i): runs[i - 1] for i in plan["focus"] + plan["random"]}
    if set(answers) != set(selected.values()):
        raise APIError(409, "SAMPLE_CHANGED", "判断与本批抽中的运行不一致，请重新载入。")
    # Count only definite positives. Every unsure item can add one to the
    # upper bound and prevents extrapolation, even in a census.
    unknown = sum(v == "unsure" for v in answers.values())
    positive = {i: answers[key] == "yes" for i, key in selected.items()}
    result = sampling.estimate(plan, positive)
    if unknown:
        result["possibleTotal"][1] += unknown
        result["estimatedTotal"] = None
    result.pop("unsubmitted")  # Exposed as the original population in the batch.
    return {"unsure": unknown, **result}


def finish(con, user, batch_id, submission):
    batch = owned_batch(con, user, batch_id)
    answers = {entry.runId: entry.label for entry in submission.labels}
    if len(answers) != len(submission.labels):
        raise APIError(409, "DUPLICATE_LABEL", "同一次运行只能提交一个判断。")
    if batch["completed_at"]:
        if json.loads(batch["labels"]) != answers:
            raise APIError(409, "ALREADY_REVIEWED", "本批已提交其他判断，请重新载入。")
        return public(con, user, batch)
    result = summarize(batch, answers)
    con.execute("UPDATE spot_batches SET completed_at=?,labels=?,result=? WHERE id=?",
                (now(), dumps(answers), dumps(result), batch_id))
    audit(con, user, "spot.completed", "spot", batch_id, {"found": result["found"], "unsure": result["unsure"]})
    return public(con, user, latest(con, user))


def register(router, db, current_user):
    def reviewer(user=Depends(current_user)):
        if user["role"] != "reviewer":
            raise APIError(403, "REVIEWER_REQUIRED", "只有主管能抽查未提交的工单。")
        return user

    @router.get("/spot-checks")
    def current(user=Depends(reviewer)):
        with db.connect() as con:
            return public(con, user, latest(con, user))

    @router.get("/spot-checks/{batch_id}")
    def historical(batch_id: str, user=Depends(reviewer)):
        with db.connect() as con:
            return public(con, user, owned_batch(con, user, batch_id))

    @router.post("/spot-checks")
    def create(payload: Draw, user=Depends(reviewer)):
        with db.connect(write=True) as con:
            return start(con, user, payload)

    @router.post("/spot-checks/{batch_id}/labels")
    def submit(batch_id: str, payload: Submission, user=Depends(reviewer)):
        with db.connect(write=True) as con:
            return finish(con, user, batch_id, payload)
