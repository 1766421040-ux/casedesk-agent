"""Freeze a selection, read current tickets and acknowledge a precise version.

Ticket text is never copied to these tables. The ticket id is immutable and
versions must increase on every relevant change (the CaseDesk API contract).
"""

from dataclasses import dataclass
import time

from app.db import uid
from workbench.main import APIError


@dataclass(frozen=True)
class Limits:
    tickets: int = 5_000
    per_owner: int = 24
    lifetime_seconds: int = 86_400

    def __post_init__(self):
        if min(self.tickets, self.per_owner, self.lifetime_seconds) < 1:
            raise ValueError("Shiftboard limits must be positive")


# Numbered rows intentionally have no FK to the current ticket. A missing
# ticket must remain visible in the handover, never change other row numbers.
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS shift_scans(
        id TEXT PRIMARY KEY,
        tenant TEXT NOT NULL REFERENCES tenants(id),
        owner TEXT NOT NULL REFERENCES users(id),
        recipient TEXT REFERENCES users(id),
        query TEXT NOT NULL, previous TEXT, request_id TEXT NOT NULL,
        captured REAL NOT NULL, expires REAL NOT NULL,
        size INTEGER NOT NULL CHECK(size >= 0),
        UNIQUE(tenant,owner,request_id)
    )""",
    "CREATE INDEX IF NOT EXISTS shift_expiry ON shift_scans(expires)",
    "CREATE INDEX IF NOT EXISTS shift_inbox ON shift_scans(tenant,recipient,expires)",
    """CREATE TABLE IF NOT EXISTS shift_members(
        scan TEXT NOT NULL REFERENCES shift_scans(id) ON DELETE CASCADE,
        position INTEGER NOT NULL CHECK(position>=0),
        ticket TEXT NOT NULL, version INTEGER NOT NULL,
        PRIMARY KEY(scan,position), UNIQUE(scan,ticket)
    ) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS shift_checks(
        scan TEXT NOT NULL, ticket TEXT NOT NULL,
        viewer TEXT NOT NULL REFERENCES users(id),
        version INTEGER NOT NULL, checked REAL NOT NULL,
        inherited INTEGER NOT NULL CHECK(inherited IN (0,1)),
        PRIMARY KEY(scan,ticket,viewer),
        FOREIGN KEY(scan,ticket) REFERENCES shift_members(scan,ticket)
            ON DELETE CASCADE
    ) WITHOUT ROWID""",
)


def _search(query):
    """Match the live queue's open status and literal LIKE semantics."""
    where = "t.status='open'"
    if not query:
        return where, {}
    value = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    fields = ("t.subject", "t.description", "t.customer_name", "COALESCE(t.order_id,'')", "t.id")
    terms = " OR ".join(f"{field} LIKE :needle ESCAPE '\\'" for field in fields)
    return where + " AND (" + terms + ")", {"needle": "%" + value + "%"}


def _record(row):
    return {
        "id": row["id"], "ownerId": row["owner"], "recipientId": row["recipient"],
        "q": row["query"], "previousId": row["previous"], "capturedAt": row["captured"],
        "expiresAt": row["expires"], "total": row["size"],
    }


def _visible(con, user, scan, now):
    found = con.execute("""
        SELECT * FROM shift_scans
        WHERE id=? AND tenant=? AND (owner=? OR recipient=?)
    """, (scan, user["tenantId"], user["id"], user["id"])).fetchone()
    if found is None:
        raise APIError(404, "SCAN_NOT_FOUND", "清单不存在或已清理，请刷新清单列表。")
    if found["expires"] <= now:
        raise APIError(410, "SCAN_EXPIRED", "清单已过期，请重新建立清单。")
    return found


class Handover:
    def __init__(self, db, *, clock=time.time, limits=Limits()):
        self.db, self.clock, self.limits = db, clock, limits

    def install(self):
        with self.db.connect(write=True) as con:
            for statement in _SCHEMA:
                con.execute(statement)
            con.execute("DELETE FROM shift_scans WHERE expires<=?", (self.clock(),))

    def inbox(self, user):
        tenant, viewer = user["tenantId"], user["id"]
        with self.db.connect() as con:
            rows = con.execute("""
                SELECT * FROM shift_scans
                WHERE tenant=? AND (owner=? OR recipient=?) AND expires>?
                ORDER BY captured DESC,rowid DESC
            """, (tenant, viewer, viewer, self.clock())).fetchall()
            peers = con.execute("""
                SELECT id,name FROM users WHERE tenant_id=? AND id<>? ORDER BY name,id
            """, (tenant, viewer)).fetchall()
        return {"scans": [_record(row) for row in rows], "peers": [dict(p) for p in peers]}

    def capture(self, user, request):
        tenant, owner = user["tenantId"], user["id"]
        q, previous, recipient = request.q, request.previousId, request.recipientId
        with self.db.connect(write=True) as con:
            # BEGIN IMMEDIATE precedes the selection. Capture and publish form
            # one commit, so a writer can be before or after, never in between.
            now = self.clock()
            prior = con.execute("""
                SELECT * FROM shift_scans WHERE tenant=? AND owner=? AND request_id=?
            """, (tenant, owner, request.requestId)).fetchone()
            if prior:
                if (prior["query"], prior["previous"], prior["recipient"]) != (q, previous, recipient):
                    raise APIError(409, "SCAN_KEY_CONFLICT", "同一请求编号不能改变筛选条件或接班人。")
                return {"scan": _record(_visible(con, user, prior["id"], now)), "replayed": True}

            if recipient is not None and (recipient == owner or not con.execute(
                "SELECT 1 FROM users WHERE tenant_id=? AND id=?", (tenant, recipient)
            ).fetchone()):
                raise APIError(422, "INVALID_RECIPIENT", "请选择同工作空间的其他接班人。")
            if previous is not None and _visible(con, user, previous, now)["query"] != q:
                raise APIError(409, "FILTER_CHANGED", "换筛选条件时请新建清单，不能沿用已读记录。")

            con.execute("DELETE FROM shift_scans WHERE expires<=?", (now,))
            if con.execute(
                "SELECT COUNT(*) FROM shift_scans WHERE tenant=? AND owner=?", (tenant, owner)
            ).fetchone()[0] >= self.limits.per_owner:
                raise APIError(409, "TOO_MANY_SCANS", "有效清单已达到个人上限，请先使用已有清单。")
            predicate, args = _search(q)
            members = con.execute(f"""
                SELECT t.id,t.version FROM tickets t
                WHERE t.tenant_id=:tenant AND {predicate}
                ORDER BY t.created_at DESC,t.id DESC LIMIT :capacity
            """, {**args, "tenant": tenant, "capacity": self.limits.tickets + 1}).fetchall()
            if len(members) > self.limits.tickets:
                raise APIError(409, "TOO_MANY_TICKETS", "匹配工单过多，请缩小筛选范围后重试。")

            scan = uid("shift")
            con.execute("""
                INSERT INTO shift_scans(id,tenant,owner,recipient,query,previous,
                                        request_id,captured,expires,size)
                VALUES(?,?,?,?,?,?,?,?,?,?)
            """, (scan, tenant, owner, recipient, q, previous, request.requestId,
                  now, now + self.limits.lifetime_seconds, len(members)))
            con.executemany("""
                INSERT INTO shift_members(scan,position,ticket,version) VALUES(?,?,?,?)
            """, ((scan, i, r["id"], r["version"]) for i, r in enumerate(members)))
            if previous:
                # No one can inherit a colleague's acknowledgements. A ticket
                # that changed and came back with identical text has a new version.
                con.execute("""
                    INSERT INTO shift_checks(scan,ticket,viewer,version,checked,inherited)
                    SELECT m.scan,m.ticket,c.viewer,c.version,c.checked,1
                    FROM shift_members m JOIN shift_checks c ON c.scan=? AND c.viewer=?
                         AND c.ticket=m.ticket AND c.version=m.version
                    WHERE m.scan=?
                """, (previous, owner, scan))
            return {"scan": _record(_visible(con, user, scan, now)), "replayed": False}

    def acknowledge(self, user, scan, ticket, version):
        with self.db.connect(write=True) as con:
            now = self.clock()
            _visible(con, user, scan, now)
            item = con.execute("""
                SELECT t.version FROM shift_members m JOIN tickets t
                    ON t.id=m.ticket AND t.tenant_id=?
                WHERE m.scan=? AND m.ticket=?
            """, (user["tenantId"], scan, ticket)).fetchone()
            if not item:
                raise APIError(404, "MEMBER_NOT_FOUND", "该工单不在清单中或已经不可用。")
            if item["version"] != version:
                raise APIError(409, "VERSION_CHANGED", "工单又有改动，请刷新后查看新版本。")
            # Repeated acknowledgement of the same version preserves its time.
            con.execute("""
                INSERT INTO shift_checks(scan,ticket,viewer,version,checked,inherited)
                VALUES(?,?,?,?,?,0) ON CONFLICT(scan,ticket,viewer) DO UPDATE
                SET version=excluded.version, checked=excluded.checked, inherited=0
                WHERE shift_checks.version<>excluded.version
            """, (scan, ticket, user["id"], version, now))
            recorded = con.execute("""
                SELECT checked FROM shift_checks WHERE scan=? AND ticket=? AND viewer=?
            """, (scan, ticket, user["id"])).fetchone()[0]
            return {"ticketId": ticket, "version": version, "checkedAt": recorded}

    def page(self, user, scan, offset, limit):
        # Workbench read connections pin one SQLite snapshot from their first
        # SELECT. Do not keep it open while the user reads or changes pages.
        with self.db.connect() as con:
            now = self.clock()
            state = _visible(con, user, scan, now)
            peer = state["owner"] if user["id"] != state["owner"] else state["recipient"]
            predicate, args = _search(state["query"])
            args.update(tenant=user["tenantId"], scan=scan, viewer=user["id"], peer=peer,
                        start=offset, stop=offset + limit)
            new_filter = f"""
                FROM tickets t WHERE t.tenant_id=:tenant AND {predicate}
                AND NOT EXISTS (SELECT 1 FROM shift_members m
                                WHERE m.scan=:scan AND m.ticket=t.id)
            """
            arrivals = con.execute("SELECT COUNT(*) " + new_filter, args).fetchone()[0]
            preview = []
            if arrivals:
                preview = [dict(r) for r in con.execute(
                    "SELECT t.id,t.subject " + new_filter +
                    " ORDER BY t.created_at DESC,t.id DESC LIMIT 3", args)]
            join = """
                FROM shift_members m
                LEFT JOIN tickets t ON m.ticket=t.id AND t.tenant_id=:tenant
                LEFT JOIN shift_checks c ON c.scan=m.scan AND c.ticket=m.ticket AND c.viewer=:viewer
                LEFT JOIN shift_checks p ON p.scan=m.scan AND p.ticket=m.ticket AND p.viewer=:peer
                WHERE m.scan=:scan
            """
            report = con.execute(f"""
                SELECT COUNT(*) AS members,
                    COUNT(*) FILTER (WHERE t.id IS NULL) AS missing,
                    COUNT(*) FILTER (WHERE t.id IS NOT NULL AND NOT ({predicate})) AS departed,
                    COUNT(*) FILTER (WHERE t.version<>m.version AND {predicate}) AS changed,
                    COUNT(*) FILTER (WHERE c.version=t.version) AS checked,
                    COUNT(*) FILTER (WHERE c.version=t.version AND c.inherited=1) AS carried,
                    COUNT(*) FILTER (WHERE c.version<>t.version) AS stale,
                    COUNT(*) FILTER (WHERE p.version=t.version) AS peerChecked,
                    MIN(m.position) FILTER (WHERE t.id IS NOT NULL AND c.version IS NOT t.version)
                       AS nextUnchecked
                {join}
            """, args).fetchone()
            if report["members"] != state["size"]:
                raise APIError(409, "BROKEN_SCAN", "清单不完整，请重新开始。")
            rows = con.execute(f"""
                SELECT m.position, m.ticket, m.version AS initial_version,
                       t.version, t.status, t.subject, t.description, t.order_id,
                       ({predicate}) AS matches,
                       c.checked, c.inherited, c.version AS seen_version,
                       p.version AS peer_version
                {join} AND m.position>=:start AND m.position<:stop
                ORDER BY m.position
            """, args).fetchall()
        return {
            "scan": _record(state), "asOf": now, "items": [_entry(r) for r in rows],
            "offset": offset, "limit": limit, "newMatches": arrivals,
            "newest": preview, "summary": dict(report),
        }


def _entry(row):
    current, initial, checked = row["version"], row["initial_version"], row["seen_version"]
    if current is None:
        membership, check = "missing", "unavailable"
    else:
        membership = "left" if not row["matches"] else ("changed" if current != initial else "same")
        check = "unchecked" if checked is None else ("stale" if checked != current else "checked")
    return {
        "position": row["position"], "ticketId": row["ticket"], "initialVersion": initial,
        "version": current, "subject": row["subject"], "description": row["description"],
        "orderId": row["order_id"], "status": row["status"], "membership": membership,
        "check": check, "checkedVersion": checked, "checkedAt": row["checked"],
        "carried": check == "checked" and bool(row["inherited"]),
        "peerChecked": current is not None and row["peer_version"] == current,
    }
