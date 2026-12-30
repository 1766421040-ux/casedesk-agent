"""Measure retained logical SQLite pages in a fresh synthetic store, without timing claims."""

import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient
from workbench.config import Settings

from .api import create_app
from .experiment import URL, login


def used(db):
    with db.connect() as con:
        pages = con.execute("PRAGMA page_count").fetchone()[0]
        free = con.execute("PRAGMA freelist_count").fetchone()[0]
        size = con.execute("PRAGMA page_size").fetchone()[0]
        return (pages - free) * size


def measure(n, body_length):
    with TemporaryDirectory(prefix="shift-size-") as tmp:
        app = create_app(Settings(database_path=str(Path(tmp) / "synthetic.sqlite3")))
        with TestClient(app) as client:
            auth = login(client)
            db = app.state.db
            with db.connect(write=True) as con:
                con.executemany("""
                    INSERT INTO tickets(id,tenant_id,created_by,subject,description,customer_name,
                                        order_id,status,created_at,updated_at,latest_run_id,version)
                    VALUES(?,'aurora','aurora-agent','容量演示',?,'合成客户',NULL,'open',
                           '2000-01-01T00:00:00Z','2000-01-01T00:00:00Z',NULL,1)
                """, ((f"ticket_{idx:016d}", "a" * body_length) for idx in range(n)))
            baseline = used(db)
            response = client.post(URL, headers=auth, json={"q": "容量演示", "requestId": "capacity-01"})
            response.raise_for_status()
            report = response.json()["scan"]
            captured = used(db)
            if report["total"] != n:
                raise ValueError("Unexpected cut")
            # Use the actual reader to check the tail without returning all rows.
            response = client.get(URL + "/" + report["id"], headers=auth, params={"offset": n-1, "limit": 1})
            response.raise_for_status()
            if response.json()["items"][0]["ticketId"] != "ticket_0000000000000000":
                raise ValueError("Unexpected last ticket")
            # Bulk fixture for the storage of n checks. This is not a timing
            # benchmark of n HTTP requests. Check values follow the same schema.
            with db.connect(write=True) as con:
                con.execute("""
                    INSERT INTO shift_checks(scan,ticket,viewer,version,checked,inherited)
                    SELECT scan,ticket,'aurora-agent',version,?,0
                    FROM shift_members WHERE scan=?
                """, (report["capturedAt"] + 1, report["id"]))
                page_size = con.execute("PRAGMA page_size").fetchone()[0]
            checked = used(db)
            if client.get(URL + "/" + report["id"], headers=auth).json()["summary"]["checked"] != n:
                raise ValueError("Incomplete fixture")
            return {"tickets": n, "messageBytes": body_length, "pageSize": page_size,
                    "scanBytes": captured - baseline, "allCheckedIncrement": checked - captured}


def main():
    samples = [measure(n, length) for n in (500, 5000) for length in (32, 1024)]
    print(json.dumps({"sqlite": sqlite3.sqlite_version, "samples": samples}, indent=2))


if __name__ == "__main__":
    main()
