import { useState } from "react";
import { ClipboardCheck, LoaderCircle } from "lucide-react";
import { api, type RefundConfirmation, type Ticket } from "../api";
import { date } from "../lib/format";
import { useExpiry } from "../lib/useExpiry";

type CheckResult = {
  ticketVersion: number;
  checkedAt: string;
  preview: {
    title: string;
    kind: "reply" | "refund" | "manual";
    text: string;
    citations: string[];
    orderId: string | null;
    confirmation?: RefundConfirmation | null;
  };
};

export function PolicyCheck({
  ticket,
  token,
  disabled,
}: {
  ticket: Ticket;
  token: string;
  disabled: boolean;
}) {
  const [result, setResult] = useState<CheckResult>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const card = result?.preview;
  const expired = useExpiry(card?.confirmation?.expiresAt);
  async function check() {
    if (disabled || busy) return;
    setBusy(true);
    setError("");
    setResult(undefined);
    try {
      const data = await api<CheckResult>(
        `/tickets/${encodeURIComponent(ticket.id)}/preview`,
        token,
      );
      if (
        data.ticketVersion !== ticket.version ||
        data.preview.orderId !== ticket.orderId
      ) {
        setError("工单资料已变动，请刷新后重新核对。");
      } else {
        setResult(data);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section aria-label="订单与政策核对" className="policy-check">
      <div>
        <button
          className="text-button"
          disabled={busy || disabled}
          onClick={() => void check()}
        >
          {busy ? (
            <LoaderCircle size={15} className="spin" />
          ) : (
            <ClipboardCheck size={15} />
          )}
          {busy ? "正在核对…" : result ? "重新核对" : "核对当前资料"}
        </button>
        <span>只查本单和现行政策，不提交审批</span>
      </div>
      {error && <p role="alert">{error}</p>}
      {result && card && !expired && (
        <article className={card.kind} aria-live="polite">
          <header>
            <strong>{card.title}</strong>
            <time dateTime={result.checkedAt}>
              {card.orderId || "未关联订单"} · {date(result.checkedAt)}
            </time>
          </header>
          <p>{card.text}</p>
          {card.confirmation && (
            <footer>
              补录人{" "}
              {card.confirmation.recordedByName || card.confirmation.recordedBy}{" "}
              · {date(card.confirmation.recordedAt)}
            </footer>
          )}
          {!!card.citations.length && (
            <footer>
              依据 <code>{card.citations.join(" · ")}</code>
            </footer>
          )}
        </article>
      )}
    </section>
  );
}
