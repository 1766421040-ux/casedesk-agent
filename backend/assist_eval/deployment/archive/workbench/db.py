"""Install the extra tables before startup attempts to settle interrupted runs."""
from app.db import (Database as CoreDatabase, approval_json, audit, dumps, event_json,
                    now, order_json, order_snapshot, ticket_event, ticket_json,
                    ticket_refunded, uid)
from relay.core import Outbox


class Database(CoreDatabase):
    def initialize(self, seed=True):
        super().initialize(seed)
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

