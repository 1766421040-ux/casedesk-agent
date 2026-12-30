"""Transactional outbox on one SQLite file, merchant receipts on another."""

from dataclasses import asdict, dataclass
import json
import sqlite3
import time

from app.db import Database


@dataclass(frozen=True)
class Event:
    tenant_id: str
    refund_id: str
    approval_id: str
    order_id: str
    amount_cents: int

    def __post_init__(self):
        ids = self.tenant_id, self.refund_id, self.approval_id, self.order_id
        if not all(isinstance(value, str) and value.strip() for value in ids):
            raise ValueError("missing business identifier")
        if type(self.amount_cents) is not int or self.amount_cents <= 0:
            raise ValueError("expected a positive integer in cents")

    @classmethod
    def from_row(cls, row):
        return cls(row["tenant_id"], row["refund_id"], row["approval_id"],
                   row["order_id"], row["amount_cents"])


@dataclass(frozen=True)
class Receipt:
    receipt_id: int
    event: Event


def valid_receipt(value):
    return (isinstance(value, Receipt) and type(value.receipt_id) is int
            and 0 < value.receipt_id < 2**63 and isinstance(value.event, Event))


class PayloadConflict(ValueError):
    def __init__(self, existing: Receipt):
        super().__init__("same merchant key, different payload")
        self.existing = existing


class InvalidEntry(ValueError):
    """The merchant row cannot be decoded as a valid refund."""


def read_receipt(row):
    if not row:
        return None
    try:
        return Receipt(row["receipt_id"], Event.from_row(row))
    except ValueError as exc:
        raise InvalidEntry("malformed merchant entry") from exc


class Merchant:
    """Independent local mirror. Only the merchant owns this transaction."""

    def __init__(self, db: Database):
        self.db = db

    def install(self):
        with self.db.connect(write=True) as con:
            con.execute("""
                CREATE TABLE IF NOT EXISTS merchant_entries (
                    receipt_id INTEGER PRIMARY KEY,
                    tenant_id TEXT NOT NULL, refund_id TEXT NOT NULL,
                    approval_id TEXT NOT NULL, order_id TEXT NOT NULL,
                    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
                    UNIQUE (tenant_id, refund_id)
                )""")

    @staticmethod
    def _find(con, tenant_id, refund_id):
        row = con.execute(
            "SELECT * FROM merchant_entries WHERE tenant_id=? AND refund_id=?",
            (tenant_id, refund_id),
        ).fetchone()
        return read_receipt(row)

    def lookup(self, tenant_id: str, refund_id: str) -> Receipt | None:
        with self.db.connect() as con:
            return self._find(con, tenant_id, refund_id)

    def lookup_by_id(self, tenant_id: str, receipt_id: int) -> Receipt | None:
        with self.db.connect() as con:
            row = con.execute(
                "SELECT * FROM merchant_entries WHERE tenant_id=? AND receipt_id=?",
                (tenant_id, receipt_id),
            ).fetchone()
            return read_receipt(row)

    @staticmethod
    def _insert(con, event):
        cursor = con.execute("""
            INSERT INTO merchant_entries (tenant_id,refund_id,approval_id,order_id,amount_cents)
            VALUES (:tenant_id,:refund_id,:approval_id,:order_id,:amount_cents)
            """, asdict(event))
        return Receipt(cursor.lastrowid, event)

    def post(self, event: Event) -> Receipt:
        # BEGIN IMMEDIATE serializes the check and insert even across processes.
        with self.db.connect(write=True) as con:
            existing = self._find(con, event.tenant_id, event.refund_id)
            if existing and existing.event != event:
                raise PayloadConflict(existing)
            return existing or self._insert(con, event)


@dataclass(frozen=True)
class Claim:
    event: Event
    generation: int


class Outbox:
    def __init__(self, source: Database, *, clock=time.time, lease_seconds=30, on_transition=None):
        if lease_seconds <= 0:
            raise ValueError("lease must be positive")
        self.source = source
        self.clock = clock
        self.lease_seconds = lease_seconds
        self.on_transition = on_transition

    def install(self):
        with self.source.connect(write=True) as con:
            con.execute("""
                CREATE TABLE IF NOT EXISTS relay_outbox (
                    tenant_id TEXT NOT NULL, refund_id TEXT NOT NULL REFERENCES refunds(id),
                    approval_id TEXT NOT NULL, order_id TEXT NOT NULL, ticket_order_id TEXT,
                    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
                    state TEXT NOT NULL DEFAULT 'ready'
                        CHECK (state IN ('ready','leased','delivered','conflict')),
                    generation INTEGER NOT NULL DEFAULT 0, lease_until REAL,
                    receipt_id INTEGER, reason TEXT, observed TEXT,
                    PRIMARY KEY (tenant_id,refund_id),
                    CHECK ((state='leased') = (lease_until IS NOT NULL)),
                    CHECK ((state='delivered') = (receipt_id IS NOT NULL))
                )""")
            # The API opens a fresh connection per request. Snapshot the ticket
            # binding here, since a reopened ticket can later change its order.
            con.execute("""
                CREATE TRIGGER IF NOT EXISTS relay_enqueue AFTER INSERT ON refunds
                BEGIN
                    INSERT INTO relay_outbox
                        (tenant_id,refund_id,approval_id,order_id,amount_cents,ticket_order_id)
                    VALUES (NEW.tenant_id,NEW.id,NEW.approval_id,NEW.order_id,NEW.amount_cents,
                        (SELECT t.order_id FROM approvals a JOIN tickets t ON t.id=a.ticket_id
                         WHERE a.id=NEW.approval_id AND t.tenant_id=NEW.tenant_id));
                END""")

    def _record(self, con, key):
        # Optional workbench audit. The change and its audit entry commit together.
        if self.on_transition is not None:
            row = con.execute("""
                SELECT tenant_id, refund_id, approval_id, state, generation, receipt_id, reason
                FROM relay_outbox WHERE tenant_id=? AND refund_id=?""", key).fetchone()
            self.on_transition(con, row)

    def claim(self, *, key: tuple[str, str] | None = None) -> Claim | None:
        """Workers take the next eligible job. A reviewer can only take one exact key."""
        scope = "AND tenant_id=? AND refund_id=?" if key is not None else ""
        with self.source.connect(write=True) as con:
            now = self.clock()
            while True:
                row = con.execute(f"""
                    SELECT rowid,* FROM relay_outbox
                    WHERE (state='ready' OR (state='leased' AND lease_until<=?)) {scope}
                    ORDER BY rowid LIMIT 1""", (now, *(key or ()))).fetchone()
                if not row:
                    return None
                try:
                    event = Event.from_row(row)
                    break
                except ValueError:
                    # SQLite INTEGER affinity can still store a fraction.
                    con.execute("""
                        UPDATE relay_outbox SET state='conflict', lease_until=NULL,
                            reason='invalid_event' WHERE rowid=?""", (row["rowid"],))
                    self._record(con, (row["tenant_id"], row["refund_id"]))
            generation = row["generation"] + 1
            con.execute("""
                UPDATE relay_outbox SET state='leased', generation=?, lease_until=?
                WHERE rowid=?""", (generation, now + self.lease_seconds, row["rowid"]))
            self._record(con, (event.tenant_id, event.refund_id))
            return Claim(event, generation)

    def deliver(self, claim: Claim, merchant: Merchant) -> str:
        event = claim.event
        key = event.tenant_id, event.refund_id
        with self.source.connect() as con:
            row = con.execute("""
                SELECT q.*, EXISTS (
                    SELECT 1 FROM refunds f JOIN approvals a ON a.id=f.approval_id
                    JOIN orders o ON o.id=f.order_id AND o.tenant_id=f.tenant_id
                    JOIN users u ON u.id=a.decided_by AND u.role='reviewer' AND u.tenant_id=a.tenant_id
                    JOIN users p ON p.id=a.requested_by AND p.tenant_id=a.tenant_id
                    JOIN runs r ON r.id=a.run_id AND r.tenant_id=a.tenant_id AND r.ticket_id=a.ticket_id
                    WHERE f.id=q.refund_id AND f.tenant_id=q.tenant_id AND a.tenant_id=q.tenant_id
                      AND f.approval_id=q.approval_id AND f.order_id=q.order_id AND a.order_id=q.order_id
                      AND f.amount_cents=q.amount_cents AND a.amount_cents=q.amount_cents
                      AND q.ticket_order_id=q.order_id AND r.created_by=p.id AND r.status='completed'
                      AND a.status='approved' AND a.decided_by<>a.requested_by
                ) AS approved FROM relay_outbox q
                WHERE tenant_id=? AND refund_id=? AND state='leased' AND generation=?""",
                (*key, claim.generation)).fetchone()
        if not row or row["lease_until"] <= self.clock() or Event.from_row(row) != event:
            return "stale"
        if not row["approved"]:
            return self._finish(claim, "source_mismatch", None)

        # No source transaction spans a call to the merchant. An expired worker
        # could still be inside post(), so lookup alone cannot prevent a duplicate.
        try:
            reason, receipt = self._send(claim, merchant)
        except PayloadConflict as exc:
            reason = "payload_conflict"
            receipt = exc.existing if valid_receipt(exc.existing) else None
        except InvalidEntry:
            reason, receipt = "invalid_receipt", None
        except (TimeoutError, ConnectionError, sqlite3.OperationalError):
            return "unknown"  # Keep the lease. The next generation checks the merchant.
        return self._finish(claim, reason, receipt)

    @staticmethod
    def _send(claim, merchant):
        event = claim.event
        receipt = merchant.lookup(event.tenant_id, event.refund_id) if claim.generation > 1 else None
        if receipt is None:
            receipt, reason = merchant.post(event), "posted"
        else:
            reason = "recovered"
        if not valid_receipt(receipt):
            return "invalid_receipt", None
        if receipt.event != event:
            return "payload_conflict", receipt
        # A plausible envelope can still carry the wrong merchant sequence number.
        by_id = getattr(merchant, "lookup_by_id", None)
        confirmed = by_id(event.tenant_id, receipt.receipt_id) if callable(by_id) else None
        if not valid_receipt(confirmed) or confirmed != receipt:
            return "receipt_mismatch", receipt
        return reason, receipt

    def _finish(self, claim: Claim, reason: str, receipt: Receipt | None) -> str:
        delivered = reason in ("posted", "recovered")
        with self.source.connect(write=True) as con:
            cursor = con.execute("""
                UPDATE relay_outbox
                SET state=?, lease_until=NULL, receipt_id=?, reason=?, observed=?
                WHERE tenant_id=? AND refund_id=? AND state='leased'
                  AND generation=? AND lease_until>?""",
                ("delivered" if delivered else "conflict",
                 receipt.receipt_id if delivered else None, reason,
                 json.dumps(asdict(receipt)) if receipt else None,
                 claim.event.tenant_id, claim.event.refund_id, claim.generation, self.clock()))
            if not cursor.rowcount:
                return "stale"
            self._record(con, (claim.event.tenant_id, claim.event.refund_id))
        return reason if delivered else "conflict"
