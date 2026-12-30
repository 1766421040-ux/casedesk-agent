"""Install the extra tables before startup attempts to settle interrupted runs."""
from contextlib import contextmanager

from app.db import (Database as CoreDatabase, approval_json, audit, dumps, event_json,
                    now, order_json, order_snapshot, ticket_event, ticket_json,
                    ticket_refunded, uid)
from relay.core import Outbox


class Database(CoreDatabase):
    @contextmanager
    def connect(self, write=False):
        # With sqlite3 autocommit each SELECT would see a different instant.
        # A reader sees a single WAL snapshot from its first query to close.
        # Writers still use the core's BEGIN IMMEDIATE and commit/rollback.
        with super().connect(write=write) as con:
            if not write:
                con.execute("PRAGMA query_only=ON")
                con.execute("BEGIN")
            yield con

    def initialize(self, seed=True):
        # PRAGMA journal_mode and migrations require the writable, autocommit
        # bootstrap connection. Only ordinary reads use the snapshot above.
        CoreDatabase(self.path).initialize(seed=seed)
        Outbox(self).install()
        with self.connect(write=True) as con:
            con.execute("""
                CREATE TABLE IF NOT EXISTS approval_inputs (
                    approval_id TEXT PRIMARY KEY REFERENCES approvals(id),
                    tenant_id TEXT NOT NULL, ticket_id TEXT NOT NULL,
                    order_id TEXT NOT NULL, subject TEXT NOT NULL,
                    description TEXT NOT NULL, customer_name TEXT NOT NULL
                )""")
            # A reopened ticket can acquire a new title, description and order.
            # Save the old values in the same transaction as the original proposal.
            con.execute("""
                CREATE TRIGGER IF NOT EXISTS save_approval_input AFTER INSERT ON approvals
                BEGIN
                    INSERT INTO approval_inputs
                    SELECT NEW.id, t.tenant_id, t.id, t.order_id, t.subject,
                           t.description, t.customer_name
                    FROM tickets t WHERE t.id=NEW.ticket_id AND t.tenant_id=NEW.tenant_id
                        AND t.order_id=NEW.order_id;
                    SELECT CASE WHEN changes()<>1
                        THEN RAISE(ABORT, 'missing approval input') END;
                END""")
            con.execute("""
                CREATE INDEX IF NOT EXISTS tenant_approvals
                ON approvals(tenant_id, created_at DESC, id DESC)""")
            for op in ("UPDATE", "DELETE"):
                con.execute(f"""
                    CREATE TRIGGER IF NOT EXISTS immutable_input_{op}
                    BEFORE {op} ON approval_inputs BEGIN
                        SELECT RAISE(ABORT, 'approval inputs are immutable');
                    END""")

