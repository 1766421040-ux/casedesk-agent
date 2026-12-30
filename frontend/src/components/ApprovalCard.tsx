import { useRef, useState } from "react";
import { Check, Clock3, FileCheck2, LoaderCircle, X } from "lucide-react";
import type { Review, User } from "../api";
import { date, money } from "../lib/format";
import { isExpired, useExpiry } from "../lib/useExpiry";
import { Badge } from "./ui";
import { ReceiptStatus } from "./ReceiptStatus";

export function ApprovalCard({
  approval: a,
  user,
  token,
  decide,
  refreshing,
  onReconcile,
}: {
  approval: Review;
  user: User;
  token: string;
  refreshing: boolean;
  onReconcile: (message: string) => Promise<void>;
  decide: (
    id: string,
    decision: "approve" | "reject",
    reason: string,
    key: string,
  ) => Promise<void>;
}) {
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const keys = useRef<Record<string, string>>({});
  const pending = a.status === "pending";
  const source = a.source;
  const confirmation = source?.confirmation;
  const expired = useExpiry(pending ? confirmation?.expiresAt : undefined);
  async function submit(decision: "approve" | "reject") {
    if (busy || (decision === "approve" && isExpired(confirmation?.expiresAt)))
      return;
    setBusy(true);
    setError("");
    const keyName = `${decision}:${reason}`;
    keys.current[keyName] ??= crypto.randomUUID();
    try {
      await decide(a.id, decision, reason, keys.current[keyName]);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const reviewer = user.role === "reviewer";
  const self = user.id === a.requestedBy;
  const disabled = refreshing || busy || reason.trim().length < 3;
  // The API archives one description, including any appended note. Its text
  // alone cannot prove the author or that the customer confirmed an amount.
  const hasSupplement = a.description?.includes("\n\n补充信息：");
  return (
    <article className="approval-card">
      <header>
        <span className="approval-icon">
          <FileCheck2 size={19} />
        </span>
        <Badge status={a.status} />
      </header>
      <h2>{a.subject || "旧版退款审批"}</h2>
      <span className="muted">
        {a.customerName && a.customerName + " · "}申请订单{" "}
        <strong>{a.orderId}</strong>
      </span>
      {a.currentOrderId !== a.orderId && (
        <div className="snapshot-hint">
          工单现已
          {a.currentOrderId ? `改绑 ${a.currentOrderId}` : "解除订单关联"}
          。本次审批仍对应 {a.orderId}。
        </div>
      )}
      <div className="approval-amount">
        <span>
          {a.status === "approved" ? "已批准的模拟退款" : "申请模拟退款"}
        </span>
        <strong>{money(a.amountCents)}</strong>
      </div>
      {a.description ? (
        <details className="approval-request">
          <summary>
            {a.archived ? "申请时的工单内容" : "查看当前工单（旧版未留存原文）"}
            {hasSupplement && "（含补充）"}
            {source?.requestedCents != null && (
              <>
                {" "}
                <span>申请金额 {money(source.requestedCents)}</span>
              </>
            )}
          </summary>
          <p>{a.description}</p>
        </details>
      ) : (
        <p>旧版未保存申请原文，请按审批编号查阅历史记录。</p>
      )}
      {confirmation && (
        <section
          className="confirmation-source"
          aria-label="本次确认来源"
          data-expired={expired || undefined}
        >
          <strong>客服补录的确认原话</strong>
          <p>
            {confirmation.note
              .split(/([A-Z0-9]+-\d+)/)
              .map((part, i) =>
                part === confirmation.orderId ? (
                  <bdi key={i}>{part}</bdi>
                ) : (
                  part
                ),
              )}
          </p>
          <div>
            {confirmation.recordedByName || confirmation.recordedBy} ·{" "}
            {date(confirmation.recordedAt)} · v{confirmation.ticketVersion}
            {expired && <> · 截止 {date(confirmation.expiresAt)}</>}
          </div>
          {pending && (
            <div aria-live="polite">
              {expired ? (
                <strong>
                  客户确认已过期，不能批准。主管拒绝后，客服需重开工单并重新核实。
                </strong>
              ) : (
                <>
                  请核对客户本人回复。审批期限至 {date(confirmation.expiresAt)}
                  ，提交时服务端会再次核验。
                </>
              )}
            </div>
          )}
        </section>
      )}
      {!confirmation && hasSupplement && pending && (
        <div className="snapshot-hint">
          补充信息可能由经办人转述。请核对客户确认的订单和退款金额。
        </div>
      )}
      {pending && source?.requestMode === "request" && (
        <div className="snapshot-hint">
          客户未写明金额。请先向客户确认本次退款数额，再决定是否批准。
        </div>
      )}
      {source?.recoveredAt && pending && (
        <div className="snapshot-hint">
          此方案于 {date(source.recoveredAt)} 恢复，请重新核对当时的申请。
        </div>
      )}
      {!source && pending && (
        <div className="snapshot-hint">
          原运行与审批记录不一致，请拒绝旧方案并重新核实。
        </div>
      )}
      {source && (
        <details className="approval-evidence">
          <summary>引用的规则（{source.evidence.length} 条）</summary>
          {source.evidence.map((e) => (
            <div key={e.chunkId}>
              <strong>
                {e.title} · v{e.version}
              </strong>
              <p>{e.text}</p>
              <code>{e.chunkId}</code>
            </div>
          ))}
        </details>
      )}
      {pending && reviewer && !self ? (
        <>
          <label>
            审批意见
            <textarea
              aria-label={`审批意见 ${a.id}`}
              placeholder="说明批准或拒绝的依据（至少 3 个字）"
              value={reason}
              minLength={3}
              maxLength={1000}
              onChange={(e) => setReason(e.target.value)}
              rows={2}
            />
          </label>
          <div className="approval-actions">
            <button
              className="secondary danger"
              onClick={() => void submit("reject")}
              disabled={disabled}
            >
              <X size={16} />
              拒绝方案
            </button>
            <button
              className="primary"
              onClick={() => void submit("approve")}
              disabled={
                disabled || expired || !source || a.currentOrderId !== a.orderId
              }
            >
              {busy ? (
                <LoaderCircle size={16} className="spin" />
              ) : (
                <Check size={16} />
              )}
              批准并执行
            </button>
          </div>
        </>
      ) : pending ? (
        <div className="approval-wait">
          <Clock3 size={16} />
          {reviewer
            ? "这笔申请由你提交，需请另一位主管复核。"
            : "等待主管审批，客服身份无法执行退款。"}
        </div>
      ) : (
        <div className="decision-record">
          <strong>{a.status === "approved" ? "审批通过" : "审批拒绝"}</strong>
          <p>{a.decisionReason}</p>
          <span>{date(a.decidedAt)}</span>
        </div>
      )}
      {a.status === "approved" && (
        <ReceiptStatus
          approval={a}
          reviewer={reviewer}
          token={token}
          onReconcile={onReconcile}
          refreshing={refreshing}
        />
      )}
      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}
      <footer>
        <span className="review-reference">
          审批号 <code>{a.id}</code>
        </span>
        <span>{date(a.createdAt)}</span>
      </footer>
    </article>
  );
}
