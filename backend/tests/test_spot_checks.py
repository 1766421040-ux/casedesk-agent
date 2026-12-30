"""Reviewing a missed request must never turn into a request to refund money."""
from concurrent.futures import ThreadPoolExecutor
import json

from fastapi.testclient import TestClient
import pytest

from workbench import create_app
from workbench.config import Settings

PATH = "/api/spot-checks"


@pytest.fixture
def app(tmp_path):
    return create_app(Settings(provider="demo", database_path=str(tmp_path / "workbench.sqlite3")))


def run(client, agent, number):
    response = client.post(f"/api/tickets/aurora-ticket-{number}/runs", headers=agent, json={})
    assert response.status_code == 200
    record = response.json()["run"]
    assert record["status"] == "completed"
    return record


def draw(client, reviewer, *, slots=1, reserve=0, previous=None):
    return client.post(PATH, headers=reviewer,
                       json={"previous": previous, "slots": slots, "reserve": reserve})


def send(client, reviewer, batch, values):
    return client.post(f"{PATH}/{batch['id']}/labels", headers=reviewer,
                       json={"labels": [{"runId": k, "label": v} for k, v in values]})


def current(client, reviewer):
    response = client.get(PATH, headers=reviewer)
    assert response.status_code == 200
    return response.json()


def test_one_draw_and_one_set_of_labels_survive_concurrent_writers_and_restart(client, auth):
    reviewer = auth("reviewer")
    for n in (1, 2, 3, 4):
        assert bool(run(client, auth(), n)["approvalId"]) == (n == 1)
    assert current(client, reviewer) == {"batch": None, "eligible": 3}
    with ThreadPoolExecutor(max_workers=4) as pool:
        attempts = list(pool.map(lambda _: draw(client, reviewer, slots=2, reserve=1), range(4)))
    assert sorted(a.status_code for a in attempts) == [200, 409, 409, 409]
    opened = current(client, reviewer)
    batch = opened["batch"]
    assert opened["eligible"] == 1 and batch["population"] == 3 and batch["result"] is None
    assert len(batch["items"]) == 2 and all(i["group"] is i["label"] is None for i in batch["items"])
    assert not {"seed", "tiers", "plan", "population_ids"}.intersection(batch)
    assert not any("customer" in k.lower() for item in batch["items"] for k in item)
    assert draw(client, reviewer, previous=batch["id"]).status_code == 409
    settings = client.app.state.settings
    with TestClient(create_app(settings)) as resumed:
        assert current(resumed, reviewer) == opened
        ids = [it["runId"] for it in batch["items"]]

        def label(value):
            return send(resumed, reviewer, batch, [(i, value) for i in ids])

        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(label, ("yes", "no", "no", "yes")))
        assert sorted(r.status_code for r in responses) == [200, 200, 409, 409]
        first = next(r.json() for r in responses if r.status_code == 200)
        assert all(r.json() == first for r in responses if r.status_code == 200)
    assert current(client, reviewer) == first
    result = first["batch"]["result"]
    assert {i["group"] for i in first["batch"]["items"]} == {"focus", "random"}
    assert result["found"] in (0, 2)
    assert result["estimatedTotal"] == ([3, 1] if result["found"] else [0, 1])
    assert draw(client, reviewer).status_code == 409
    more = draw(client, reviewer, previous=batch["id"]).json()
    assert more["eligible"] == 0 and more["batch"]["items"][0]["runId"] not in ids
    history = f"{PATH}/{batch['id']}"
    assert client.get(history, headers=reviewer).json()["batch"] == first["batch"]
    assert client.get(history, headers=auth("reviewer", "harbor")).status_code == 404
    assert client.get(history, headers=auth()).status_code == 403
    with client.app.state.db.connect() as con:
        rows = con.execute("SELECT action,detail FROM audit WHERE entity_id=? ORDER BY id", (batch["id"],))
        events = [(r["action"], json.loads(r["detail"])) for r in rows]
        assert events == [
            ("spot.started", {"population": 3, "slots": 2, "reserve": 1}),
            ("spot.completed", {"found": result["found"], "unsure": 0}),
        ]
        assert con.execute("SELECT COUNT(*) FROM approvals").fetchone()[0] == 1
        assert con.execute("SELECT COUNT(*) FROM refunds").fetchone()[0] == 0


def test_labels_belong_to_the_original_run_after_a_rebind(client, auth):
    agent, reviewer = auth(), auth("reviewer")
    old = run(client, agent, 2)
    batch = draw(client, reviewer).json()["batch"]
    item, = batch["items"]
    assert not item["changed"] and item["orderId"] == "AURORA-1004"
    path = "/api/tickets/" + item["ticketId"]
    edit = {"expectedVersion": item["version"], "description": "仅咨询这个耳机订单还能退多少钱。", "orderId": "AURORA-1001"}
    assert client.patch(path, headers=agent, json=edit).status_code == 200
    assert current(client, reviewer)["batch"]["items"] == [{**item, "changed": True}]
    new = run(client, agent, 2)
    assert new["id"] != old["id"] and not new["approvalId"]
    assert send(client, reviewer, batch, [(new["id"], "yes")]).status_code == 409
    before = client.get(path, headers=agent).json()
    out = send(client, reviewer, batch, [(old["id"], "no")]).json()
    assert out["batch"]["result"]["estimatedTotal"] == [0, 1]
    assert client.get(path, headers=agent).json() == before
    assert out["eligible"] == 1
    second = draw(client, reviewer, previous=batch["id"]).json()["batch"]
    assert second["items"][0]["runId"] == new["id"]
    assert second["items"][0]["description"] == edit["description"]
    assert send(client, reviewer, second, [(old["id"], "yes")]).status_code == 409


def test_changes_before_drawing_require_another_run(client, auth):
    agent, reviewer = auth(), auth("reviewer")
    record = run(client, agent, 2)
    assert current(client, reviewer)["eligible"] == 1
    patch = {"expectedVersion": record["ticketVersion"] + 1, "note": "现在想查询退货流程。"}
    assert client.patch("/api/tickets/aurora-ticket-2", headers=agent, json=patch).status_code == 200
    assert current(client, reviewer)["eligible"] == 0
    assert draw(client, reviewer).status_code == 409


def test_no_partial_cross_tenant_or_repeated_answers(client, auth):
    agent, reviewer, other = auth(), auth("reviewer"), auth("reviewer", "harbor")
    for n in (2, 3, 4):
        run(client, agent, n)
    assert client.get(PATH).status_code == 401
    assert client.get(PATH, headers=agent).status_code == 403
    assert draw(client, agent).status_code == 403
    batch = draw(client, reviewer, slots=2, reserve=1).json()["batch"]
    a, b = [(it["runId"], "yes") for it in batch["items"]]
    assert current(client, other) == {"eligible": 0, "batch": None}
    assert send(client, other, batch, [a, b]).status_code == 404
    assert send(client, agent, batch, [a, b]).status_code == 403
    assert send(client, reviewer, batch, [a]).status_code == 409
    assert send(client, reviewer, batch, [a, a, b]).status_code == 409
    assert send(client, reviewer, batch, [a, (b[0], True)]).status_code == 422
    assert current(client, reviewer)["batch"] == batch
    result = send(client, reviewer, batch, [(b[0], "unsure"), a]).json()["batch"]["result"]
    assert result["unsure"] == result["found"] == 1
    assert result["estimatedTotal"] is None and result["possibleTotal"] == [1, 3]


@pytest.mark.parametrize("slots,reserve,status", [(0, 0, 422), (25, 1, 422), (True, 0, 422),
                                                    (2, -1, 422), (1, 2, 422), (3, 1, 409)])
def test_bad_budget_never_reserves_any_runs(client, auth, slots, reserve, status):
    reviewer = auth("reviewer")
    run(client, auth(), 2)
    assert draw(client, reviewer, slots=slots, reserve=reserve).status_code == status
    assert current(client, reviewer) == {"eligible": 1, "batch": None}


def test_no_extrapolation_from_priority_only(client, auth):
    for n in (2, 3, 4):
        run(client, auth(), n)
    reviewer = auth("reviewer")
    batch = draw(client, reviewer).json()["batch"]
    values = [(batch["items"][0]["runId"], "yes")]
    result = send(client, reviewer, batch, values).json()["batch"]["result"]
    assert result == {"found": 1, "unsure": 0, "estimatedTotal": None, "focusHits": 1,
                      "randomHits": 0, "possibleTotal": [1, 3]}
