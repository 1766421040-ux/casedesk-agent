import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  CheckCircle2,
  History,
  LoaderCircle,
  MessageSquareQuote,
  Pencil,
  RotateCcw,
  X,
} from "lucide-react";
import { api, ApiError, type Order } from "../api";
import type { TicketDetailData } from "../types";
import { date, money } from "../lib/format";
import { useExpiry } from "../lib/useExpiry";
import { Json } from "./ui";

const eventNames: Record<string, string> = {
  "ticket.created": "创建工单",
  "ticket.updated": "补充与修改",
  "ticket.resolved": "人工结案",
  "ticket.reopened": "重新打开",
  "agent.started": "开始处理",
  "agent.completed": "处理完成",
  "agent.failed": "处理失败",
  "agent.recovered": "已恢复校验通过的方案",
  "agent.interrupted": "处理中断",
  "approval.requested": "提交审批",
  "approval.approved": "审批通过",
  "approval.rejected": "审批拒绝",
};

const actions = {
  edit: ["补充与修改工单", "保存修改"],
  confirm: ["补录退款确认", "保存原话"],
  resolve: ["人工结案", "确认结案"],
  reopen: ["重新打开工单", "确认重新打开"],
};
type Mode = keyof typeof actions;

// This only checks the form. A confirmation must come back from the server
// as a separate event, never from text found in a ticket's description.
function noteError(mode: Mode, note: string, orderId: string | null) {
  const zh = /^我确认本次申请给订单 (\S+) 退款 (\S+) 元。$/.exec(note);
  const en = /^I confirm a refund of CNY (\S+) for order (\S+)\.$/.exec(note);
  if (mode === "edit" && (zh || en))
    return "请先保存其他修改，再由客服单独补录退款确认。";
  if (mode !== "confirm") return "";
  if (!zh && !en) return "请核对原话的格式、空格和句号，只粘贴一条完整回复。";
  if ((zh?.[1] ?? en?.[2]) !== orderId)
    return "原话中的订单号与当前订单不符，请向客户核实。";
  const amount = zh?.[2] ?? en?.[1] ?? "";
  if (!/^(?:0|[1-9]\d{0,4})\.\d{2}$/.test(amount) || amount === "0.00")
    return "金额须大于零，整数最多五位，保留两位小数。请向客户核实。";
  return "";
}

export function TicketActions({
  detail,
  token,
  orders,
  canConfirm,
  busy,
  onChanged,
}: {
  detail: TicketDetailData;
  token: string;
  orders: Order[];
  canConfirm: boolean;
  busy: boolean;
  onChanged: () => Promise<void>;
}) {
  const [mode, setMode] = useState<Mode | null>(null);
  const t = detail.ticket;
  const lastEdit = detail.history?.find(
    (h) => h.action === "ticket.updated" || h.action === "ticket.reopened",
  );
  const recorded = lastEdit?.detail.confirmation;
  const superseded =
    !recorded && detail.history?.some((h) => h.detail.confirmation);
  const pending = detail.approvals.some((a) => a.status === "pending");
  const expired = useExpiry(
    t.status === "open" || pending ? recorded?.expiresAt : undefined,
  );
  const locked =
    busy || pending || detail.runs.some((r) => r.status === "running");
  return (
    <>
      <div className="ticket-actions">
        <span>工单版本 v{t.version}</span>
        {t.status === "open" && (
          <>
            <button
              className="text-button"
              disabled={locked}
              onClick={() => setMode("edit")}
            >
              <Pencil size={14} />
              补充 / 修改
            </button>
            {canConfirm && (
              <button
                className="text-button"
                disabled={locked}
                onClick={() => setMode("confirm")}
              >
                <MessageSquareQuote size={14} />
                补录退款确认
              </button>
            )}
            <button
              className="text-button"
              disabled={locked}
              onClick={() => setMode("resolve")}
            >
              <CheckCircle2 size={14} />
              人工结案
            </button>
          </>
        )}
        {["resolved", "rejected"].includes(t.status) && (
          <button
            className="text-button"
            disabled={locked}
            onClick={() => setMode("reopen")}
          >
            <RotateCcw size={14} />
            重新打开
          </button>
        )}
        {recorded && (canConfirm || expired) && (
          <p
            className="recorded-note"
            aria-live="polite"
            data-expired={expired || undefined}
          >
            <span>
              已补录 <strong>{recorded.orderId}</strong> ·{" "}
              {money(recorded.amountCents)}
              {expired && <> · 截止 {date(recorded.expiresAt)}</>}
            </span>
            {expired ? (
              <strong>
                客户确认已过期。
                {pending
                  ? "请主管先拒绝本次申请，重开工单后再核实。"
                  : "请向客户重新核实订单和金额，再补录本次回复。"}
              </strong>
            ) : (
              <span>
                请运行 Agent，主管审批截止{" "}
                <time dateTime={recorded.expiresAt}>
                  {date(recorded.expiresAt)}
                </time>
                。
              </span>
            )}
          </p>
        )}
        {t.status === "open" && superseded && (
          <p className="recorded-note" aria-live="polite">
            此前的确认仅供查阅。如需退款，请重新向客户核实本次订单和金额。
          </p>
        )}
      </div>
      {!!detail.history?.length && (
        <details className="ticket-history">
          <summary>
            <History size={14} />
            工单记录 · {detail.history.length} 条
          </summary>
          <ol>
            {detail.history.map((h) => (
              <li key={h.id}>
                <div>
                  <strong>
                    {h.detail.confirmation
                      ? "补录退款确认"
                      : eventNames[h.action] || h.action}
                  </strong>
                  <span>
                    {date(h.createdAt)} · {h.actorName || h.actorId} · v
                    {h.ticketVersion}
                  </span>
                </div>
                {!!h.detail.reason && <p>{String(h.detail.reason)}</p>}
                {!!h.detail.note && <p>{String(h.detail.note)}</p>}
                <details>
                  <summary>记录详情</summary>
                  <Json value={h.detail} />
                </details>
              </li>
            ))}
          </ol>
        </details>
      )}
      {mode && (
        <TicketEditDialog
          key={`${mode}:${t.version}`}
          detail={detail}
          token={token}
          orders={orders}
          mode={mode}
          onClose={() => setMode(null)}
          onChanged={onChanged}
        />
      )}
    </>
  );
}
function TicketEditDialog({
  detail,
  token,
  orders,
  mode,
  onClose,
  onChanged,
}: {
  detail: TicketDetailData;
  token: string;
  orders: Order[];
  mode: Mode;
  onClose: () => void;
  onChanged: () => Promise<void>;
}) {
  const t = detail.ticket;
  const [subject, setSubject] = useState(t.subject);
  const [description, setDescription] = useState(t.description);
  const [orderId, setOrderId] = useState(t.orderId || "");
  const [note, setNote] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    dialog.current?.showModal();
    return () => dialog.current?.close();
  }, []);
  const [title, saveLabel] = actions[mode];
  const issue = noteError(mode, note.trim(), t.orderId);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || conflict || issue) return;
    setBusy(true);
    setError("");
    try {
      if (mode === "confirm")
        await api(
          `/tickets/${t.id}`,
          token,
          { expectedVersion: t.version, note: note.trim() },
          { method: "PATCH" },
        );
      else if (mode === "edit")
        await api(
          `/tickets/${t.id}`,
          token,
          {
            expectedVersion: t.version,
            subject,
            description,
            orderId: orderId || null,
            ...(note.trim() ? { note } : {}),
          },
          { method: "PATCH" },
        );
      else
        await api(`/tickets/${t.id}/transition`, token, {
          expectedVersion: t.version,
          action: mode,
          reason,
        });
      await onChanged();
      onClose();
    } catch (e) {
      setError((e as Error).message);
      setConflict(e instanceof ApiError && e.status === 409);
    } finally {
      setBusy(false);
    }
  }
  return (
    <dialog
      ref={dialog}
      className="create-dialog"
      aria-labelledby="edit-ticket-title"
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onClose();
      }}
    >
      <div className="modal-heading">
        <div>
          <span className="eyebrow">CASE UPDATE · V{t.version}</span>
          <h2 id="edit-ticket-title">{title}</h2>
        </div>
        <button
          className="icon-button"
          aria-label="关闭工单修改"
          disabled={busy}
          onClick={onClose}
        >
          <X size={21} />
        </button>
      </div>
      <form onSubmit={submit}>
        {mode === "confirm" ? (
          <div className="confirm-refund">
            <p>
              当前订单 <strong>{t.orderId}</strong>
            </p>
            <p>请先取得客户本人对本次订单和金额的明确确认，勿代填或改写。</p>
            <details>
              <summary>查看中英文格式示例（虚构单号）</summary>
              <p>我确认本次申请给订单 DEMO-0000 退款 15.00 元。</p>
              <p lang="en">
                I confirm a refund of CNY 15.00 for order DEMO-0000.
              </p>
            </details>
            <label>
              客户确认原话
              <textarea
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder="粘贴一条完整回复"
                rows={3}
                maxLength={2000}
                required
                aria-invalid={!!(note && issue)}
                aria-describedby={
                  note && issue ? "note-issue" : "confirmation-help"
                }
              />
            </label>
            <p className="form-help" id="confirmation-help">
              仅保存到工单，不发送消息。请再运行
              Agent，主管批准后才记入模拟账本。
            </p>
          </div>
        ) : mode === "edit" ? (
          <>
            <label>
              工单标题
              <input
                value={subject}
                onChange={(e) => setSubject(e.target.value)}
                minLength={3}
                maxLength={180}
                required
              />
            </label>
            <label>
              关联订单
              <select
                value={orderId}
                onChange={(e) => setOrderId(e.target.value)}
              >
                <option value="">暂不关联订单</option>
                {orders.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.id} · {o.customerName}
                  </option>
                ))}
              </select>
            </label>
            <label>
              问题描述
              <textarea
                aria-label="问题描述"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                rows={5}
                minLength={5}
                maxLength={8000}
                required
              />
            </label>
            <label>
              追加信息（可选）
              <textarea
                value={note}
                onChange={(e) => setNote(e.target.value)}
                rows={2}
                minLength={3}
                maxLength={2000}
                placeholder="记录客户补充的原话，保留金额、单位和条件"
              />
            </label>
            <p className="form-help">
              {orderId !== (t.orderId || "")
                ? "改绑不会确认退款。请先保存，再向客户核实新订单和退款金额。"
                : "追加信息会并入工单描述，请勿填写内部备注。保存后请重新运行，历史方案会保留。"}
              {detail.history?.some((h) => h.detail.confirmation) &&
                "修改后原确认失效，记录保留。"}
            </p>
          </>
        ) : (
          <>
            <p className="form-help">
              {mode === "reopen"
                ? "保留此前的方案、审批和退款账本。已退款的工单可重开复核，同一订单需要再次退款时请另建工单。"
                : "记录人工处理结果并结束工单。此操作不会发送消息或执行退款。"}
            </p>
            <label>
              处理说明
              <textarea
                autoFocus
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                rows={4}
                minLength={3}
                maxLength={2000}
                required
              />
            </label>
          </>
        )}
        {note && issue && (
          <div id="note-issue" className="snapshot-hint" aria-live="polite">
            {issue}
          </div>
        )}
        {error && (
          <div className="error" role="alert">
            {error}
          </div>
        )}
        {conflict && (
          <button
            type="button"
            className="text-button"
            onClick={async () => {
              await onChanged();
              onClose();
            }}
          >
            加载最新工单后重新编辑
          </button>
        )}
        <div className="modal-footer">
          <button
            type="button"
            className="secondary"
            disabled={busy}
            onClick={onClose}
          >
            取消
          </button>
          <button className="primary" disabled={busy || conflict || !!issue}>
            {busy && <LoaderCircle size={16} className="spin" />}
            {saveLabel}
          </button>
        </div>
      </form>
    </dialog>
  );
}
