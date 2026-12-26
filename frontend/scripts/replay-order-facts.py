"""From the repo root, run this script with backend deps and Node 22.18+."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
if not __debug__:
    raise SystemExit("Run without -O to check all assertions.")
from decision_eval.run import DATA, EVIDENCE, load_cases, ticket
from decision_eval.session import Gateway, Settings, TestClient, create_app

SUBSET = {"r09", "r10", "r27", "r28", "r29", "r30"}


def replay(database):
    """Replay recorded provider turns only, then load the same views as the UI."""
    rows = [json.loads(line) for line in (EVIDENCE / "records.jsonl").read_text("utf8").splitlines()]
    records = {r["id"]: r for r in rows if r["arm"] == "B"}
    settings = Settings(database_path=str(database), provider="openai-compatible",
                        model_url="http://127.0.0.1:1/v1", model_name="local-qwen3", model_timeout=40)
    app, results = create_app(settings), []
    with TestClient(app) as client:
        auth = client.post("/api/auth/login", json={"email": "agent@aurora.demo", "password": "DemoPass!2026"})
        client.headers["Authorization"] = "Bearer " + auth.raise_for_status().json()["token"]
        knowledge = client.get("/api/knowledge").raise_for_status().json()["items"]
        for item in load_cases(DATA)[0]:
            if item["id"] not in SUBSET:
                continue
            case = ticket(item)
            key = case.pop("id")
            row = records[key]
            bridge = Gateway("B", None, {k: v for k, v in row.items() if k != "score"}, None)
            created = client.post("/api/tickets", json={**case, "customerName": "合成客户"})
            ticket_id = created.raise_for_status().json()["ticket"]["id"]
            path = f"/api/tickets/{ticket_id}"
            with bridge.install():
                response = client.post(path + "/runs", json={"idempotencyKey": "model-eval-" + key})
            run = response.raise_for_status().json()["run"]
            detail = client.get(path).raise_for_status().json()
            visible = client.get("/api/tickets").raise_for_status().json()["items"]
            assert len(bridge.turns) == len(row["turns"])
            assert all(run[k] == row[k] for k in ("answer", "proposal", "status"))
            assert detail["runs"] == [run] and not detail["approvals"]
            results.append({"id": key, "ticket": detail["ticket"], "run": run,
                            "visible": next(t for t in visible if t["id"] == ticket_id)})
    return {"knowledge": knowledge, "results": results}


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        inputs = replay(Path(temp) / "replay.sqlite3")
        subprocess.run(["node", "--experimental-strip-types", Path(__file__).resolve().with_name("check-order-facts.mjs")],
                       cwd=ROOT, input=json.dumps(inputs).encode(), check=True)
