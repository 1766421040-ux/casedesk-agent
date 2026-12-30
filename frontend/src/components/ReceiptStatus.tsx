import { useState } from "react";
import { AlertTriangle, CheckCircle2, LoaderCircle } from "lucide-react";
import { api, type Reconciliation, type Review } from "../api";
import { money } from "../lib/format";

const reasons: Record<string, string> = {
  invalid_event: "本地登记字段不完整。",
  source_mismatch: "本地记录与审批依据不符。",
  payload_conflict: "商家留有同一退款编号，但订单、审批号或金额不符。",
  receipt_mismatch: "无法用流水号核实商家回复。",
  invalid_receipt: "商家回执缺少有效字段。",
};

function resultText(result: Reconciliation) {
  const { outcome, receipt } = result;
  switch (outcome) {
    case "posted":
      return `已登记并核对商家流水 #${receipt.receiptId}。`;
    case "recovered":
      return `已找回商家流水 #${receipt.receiptId}，本次没有重复登记。`;
    case "verified":
      return `商家流水 #${receipt.receiptId} 仍与本地记录一致。`;
    case "mismatch":
      return "商家现有记录与历史回执不符，已停止登记。请人工核实。";
    case "conflict":
      return "两边记录未能匹配，请人工核实。";
    default:
      return receipt.retryAfter > 0
        ? `回执尚未确认。请在 ${receipt.retryAfter} 秒后回查。`
        : "尚未确认商家回执，请稍后刷新并回查。";
  }
}

export function ReceiptStatus({
  approval,
  reviewer,
  token,
  onReconcile,
  refreshing,
}: {
  approval: Review;
  reviewer: boolean;
  token: string;
  onReconcile: (message: string) => Promise<void>;
  refreshing: boolean;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const job = approval.receipt;
  if (!job)
    return (
      <p className="legacy-notice">
        这笔历史退款没有对账任务，请核实原账本。系统不会自动补发。
      </p>
    );
  const delivered = job.state === "delivered";
  const conflict = job.state === "conflict";
  const uncertain = job.state === "leased";
  async function reconcile() {
    if (!job || busy) return;
    setBusy(true);
    setError("");
    try {
      const result = await api<Reconciliation>(
        `/approvals/${encodeURIComponent(approval.id)}/reconcile`,
        token,
        { refundId: job.refundId },
      );
      const message = resultText(result);
      const okay = ["posted", "recovered", "verified"].includes(result.outcome);
      if (!okay) setError(message);
      await onReconcile(okay ? message : "");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section
      aria-label="模拟商家对账"
      className={`receipt-box ${conflict || error ? "hold" : delivered ? "done" : ""}`}
    >
      <div className="receipt-heading">
        <strong>商家对账</strong>
        <span>
          {conflict || error ? (
            <AlertTriangle size={14} />
          ) : (
            delivered && <CheckCircle2 size={14} />
          )}
          {conflict
            ? "需人工核实"
            : delivered
              ? `历史流水 #${job.receiptId}`
              : uncertain
                ? "回执待确认"
                : "待登记"}
        </span>
      </div>
      <p>
        本地模拟退款 {money(approval.amountCents)} · {approval.orderId}
      </p>
      <span className="review-reference">
        退款号 <code>{job.refundId}</code>
      </span>
      {conflict ? (
        <p>{reasons[job.reason || ""] || "两边记录不一致。"}已停止登记。</p>
      ) : delivered ? (
        <p>
          {job.reason === "recovered"
            ? "已找回原回执。"
            : "登记时已核对订单、金额和审批号。"}
          再次核对只读取现有记录。
        </p>
      ) : uncertain ? (
        <p>
          上次请求可能仍在处理中。领取超时后先查商家原记录，查不到才重新登记。
        </p>
      ) : (
        <p>
          {reviewer
            ? "在独立模拟账本登记并取回凭据，不会再次退款。"
            : "等待主管向模拟商家登记本笔记录。"}
        </p>
      )}
      {reviewer && !conflict && (
        <button
          className="secondary small"
          disabled={busy || refreshing}
          onClick={() => void reconcile()}
        >
          {busy && <LoaderCircle className="spin" size={14} />}
          {delivered ? "再次核对" : uncertain ? "回查并核对" : "登记并核对"}
        </button>
      )}
      {error && <p role="alert">{error}</p>}
    </section>
  );
}
