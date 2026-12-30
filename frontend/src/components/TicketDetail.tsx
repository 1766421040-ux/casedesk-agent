import { useRef, useState } from "react";
import {
  Activity,
  ArrowRight,
  BookOpen,
  Check,
  CheckCircle2,
  ChevronRight,
  LoaderCircle,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import type { Knowledge, Order, Ticket } from "../api";
import { orderFacts } from "../lib/orderFacts";
import { OrderFactsCard } from "./OrderFacts";
import { TicketActions } from "./TicketActions";
import { PolicyCheck } from "./PolicyCheck";
import type { TicketDetailData } from "../types";
import { date, money } from "../lib/format";
import { stageNames } from "../lib/labels";
import { Badge, Empty, Json } from "./ui";

const terminationLabels: Record<string, string> = {
  proposal_submitted: "方案已提交",
  final_response: "最终结构化方案已提交",
  insufficient_evidence: "证据不足，转交人工",
  injection_flagged: "检测到越权指令",
  policy_rejected: "方案未通过规则校验",
  refund_declined: "客户已明确不退款",
  refund_needs_confirmation: "退款金额需人工确认",
  ticket_already_refunded: "本工单已为该订单办理过退款",
  refund_request_reused: "同一份申请已经用于其他订单",
  refund_source_unavailable: "缺少上次审批的申请记录，请人工核实",
  confirmation_amount_reused: "本工单曾为其他订单退过相同金额，请人工核实",
  proposal_rejected: "提案未通过规则校验",
  tool_budget_exceeded: "达到工具调用上限",
  round_budget_exceeded: "达到模型请求上限",
  timeout: "达到运行时限",
  context_changed: "业务信息已变化，旧方案未提交",
  checkpoint_invalid: "校验记录不完整或不兼容",
  process_interrupted: "校验完成前服务中断",
  provider_or_workflow_failed: "模型或工作流异常",
  invalid_tool_arguments: "工具参数不合规",
  unknown_tool: "请求了未授权工具",
  order_scope_denied: "订单不属于此工单",
  invalid_tool_call_id: "调用标识不合规",
  duplicate_tool_call_id: "调用标识重复",
  invalid_tool_call: "工具调用格式错误",
  invalid_provider_response: "模型协议不合规",
  ambiguous_submission: "提案与读取调用混在同一批次",
};

export function TicketDetail({
  detail,
  visibleTicket,
  knowledge,
  workspaceRevision,
  token,
  orders,
  onChanged,
  runDisabled,
  retrying,
  running,
  onRun,
  isReviewer,
  onApproval,
}: {
  detail: TicketDetailData;
  visibleTicket?: Ticket;
  knowledge: Knowledge[];
  workspaceRevision: number;
  token: string;
  orders: Order[];
  onChanged: () => Promise<void>;
  runDisabled: boolean;
  retrying: boolean;
  running: boolean;
  onRun: () => void;
  isReviewer: boolean;
  onApproval: (id: string) => void;
}) {
  const [tab, setTab] = useState("answer");
  const [runId, setRunId] = useState("");
  const source = useRef<{ run: string; call: string } | null>(null);
  const t = detail.ticket;
  const run =
    detail.runs.find((r) => r.id === runId) ||
    detail.runs.find((r) => r.id === t.latestRunId) ||
    detail.runs[0];
  const approval = detail.approvals.find((a) => a.id === run?.approvalId);
  const decided =
    approval && approval.status !== "pending" ? approval : undefined;
  const activeRun = detail.runs.some((r) => r.status === "running");
  const serverSummary = run?.responseSource === "server_refund_summary";
  const legacyRefund = run?.proposal?.action === "refund" && !serverSummary;
  const pending = detail.approvals.some((a) => a.status === "pending");
  const canRun = t.status === "open" && !isReviewer && !activeRun && !pending;
  const inputChanged =
    run &&
    detail.history?.some(
      (h) =>
        h.action === "ticket.updated" &&
        h.ticketVersion > (run.ticketVersion ?? 0),
    );
  const facts =
    run && !inputChanged && !running && !activeRun && !pending
      ? orderFacts(t, visibleTicket, run, knowledge)
      : undefined;
  return (
    <>
      <div className="detail-heading">
        <div className="detail-kicker">
          <span>工单详情</span>
          <Badge status={t.status} />
        </div>
        <h2>{t.subject}</h2>
        <div className="detail-facts">
          <span>
            客户 <strong>{t.customerName}</strong>
          </span>
          <span>
            订单 <strong>{t.orderId || "未关联"}</strong>
          </span>
          <span>
            创建于 <strong>{date(t.createdAt)}</strong>
          </span>
        </div>
        <div className="customer-message">
          <span>
            {t.description.includes("\n\n补充信息：")
              ? "工单描述（含补充，可在工单记录中核对录入人）"
              : "客户描述"}
          </span>
          <p>{t.description}</p>
        </div>
      </div>
      <TicketActions
        detail={detail}
        token={token}
        orders={orders}
        canConfirm={canRun && !!t.orderId}
        busy={running}
        onChanged={onChanged}
      />
      {/* Another ticket on this order may have changed the balance. */}
      <PolicyCheck
        key={`${t.version}:${workspaceRevision}`}
        ticket={t}
        token={token}
        disabled={running || activeRun}
      />
      <div className="agent-heading">
        <div>
          <span className="sparkle-box">
            <Sparkles size={20} />
          </span>
          <div>
            <h3>Agent 处理台</h3>
            <p>
              {run ? "可查看本次处理步骤" : "读取规则与订单，生成可复核的方案"}
            </p>
          </div>
        </div>
        <button
          className="primary small"
          disabled={runDisabled || !canRun}
          onClick={() => {
            setRunId("");
            setTab("answer");
            onRun();
          }}
        >
          {running ? (
            <LoaderCircle size={16} className="spin" />
          ) : (
            <Sparkles size={16} />
          )}{" "}
          {running
            ? "正在分析…"
            : retrying
              ? "重试上次请求"
              : run
                ? "重新运行"
                : "运行 Agent"}
        </button>
      </div>
      {canRun && retrying && !running && (
        <p className="read-only-hint">
          上次请求还未确认。重试时若已有记录，会取回原结果。修改工单后再运行会生成新记录。
        </p>
      )}
      {!canRun && (
        <p className="read-only-hint">
          {isReviewer
            ? "主管可查看处理记录，请到审批中心复核方案。"
            : activeRun
              ? "工单正在处理中，页面会自动更新。"
              : "此工单已进入审批或结案状态，处理记录以只读方式保留。"}
        </p>
      )}
      {running && (
        <div className="run-progress" role="status">
          <LoaderCircle className="spin" size={18} />
          <div>
            <strong>正在检索规则并校验方案</strong>
            <p>完成后展示持久化步骤。模型调用可能需要片刻。</p>
          </div>
        </div>
      )}
      {!run && !running ? (
        <div className="agent-empty">
          <div className="agent-orbit">
            <Sparkles size={30} />
          </div>
          <h3>这张工单还没有处理方案</h3>
          <p>
            点击“运行 Agent”查询政策和关联订单，
            <br />
            符合条件的退款申请会转交主管审批。
          </p>
          <div>
            <span>
              <BookOpen size={15} />
              政策原文
            </span>
            <span>
              <ShieldCheck size={15} />
              主管审批
            </span>
            <span>
              <Activity size={15} />
              工具记录
            </span>
          </div>
        </div>
      ) : (
        run && (
          <div className="run-result">
            <div className="run-meta">
              <span>
                <i />
                {run.provider === "demo"
                  ? "确定性演示模式"
                  : `模型：${run.provider}`}
              </span>
              {detail.runs.length > 1 ? (
                <select
                  aria-label="历史运行"
                  value={run.id}
                  disabled={running}
                  onChange={(e) => setRunId(e.target.value)}
                >
                  {detail.runs.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.id === t.latestRunId ? "最新" : "历史"}
                      {r.ticketVersion != null && ` · v${r.ticketVersion}`} · #
                      {r.id.slice(-8)}
                    </option>
                  ))}
                </select>
              ) : (
                <span title={date(run.createdAt)}>
                  运行 #{run.id.slice(-8)}
                  {run.ticketVersion != null && ` · v${run.ticketVersion}`}
                </span>
              )}
            </div>
            {run.id !== t.latestRunId && (
              <div className="snapshot-hint">
                正在查看 {date(run.createdAt)}{" "}
                的历史运行。重新运行会使用当前工单。
              </div>
            )}
            {run.ticketVersion !== undefined && inputChanged && (
              <div className="snapshot-hint">
                此方案基于工单 v{run.ticketVersion}。工单已修改，当前为 v
                {t.version}。请按新资料重新核对。
              </div>
            )}
            {run.recovery && (
              <div className="snapshot-hint">
                {run.recovery.trigger === "restart"
                  ? "服务重启后"
                  : "写入重试时"}
                已复核并恢复方案，未重复请求模型。恢复时间{" "}
                {date(run.recovery.recoveredAt)}。
              </div>
            )}
            {run.metrics && (
              <div className="run-metrics">
                <span>
                  {run.recovery?.trigger === "restart" ? "中断前耗时" : "耗时"}{" "}
                  <strong>{(run.metrics.durationMs / 1000).toFixed(2)}s</strong>
                </span>
                <span>
                  模型请求 <strong>{run.metrics.providerCalls}</strong>
                </span>
                <span>
                  工具调用 <strong>{run.metrics.toolCalls}</strong>
                </span>
                <span>
                  已报告 Token{" "}
                  <strong>
                    {run.metrics.tokenUsage?.total_tokens ?? "未报告"}
                  </strong>
                </span>
              </div>
            )}
            <div className="result-tabs">
              {[
                ["answer", "处理方案"],
                ["evidence", `引用证据 ${run.evidence.length}`],
                ["trace", `执行轨迹 ${run.steps.length}`],
                ["tools", `工具调用 ${run.toolCalls?.length ?? 0}`],
              ].map(([v, l]) => (
                <button
                  key={v}
                  className={tab === v ? "active" : ""}
                  onClick={() => setTab(v)}
                >
                  {l}
                </button>
              ))}
            </div>
            {tab === "answer" && (
              <div className="answer-content">
                <div className="answer-label">
                  <CheckCircle2 size={17} />
                  <strong>{serverSummary ? "退款处理记录" : "处理建议"}</strong>
                  <Badge status={run.status} />
                </div>
                <p className="answer-text">
                  {decided
                    ? decided.status === "approved"
                      ? `主管已批准 ${decided.orderId} 的 ${money(decided.amountCents)} 模拟退款。请在审批中心核对商家回执。`
                      : `主管已拒绝 ${decided.orderId} 的退款申请，未写入退款账本。`
                    : legacyRefund
                      ? "旧版退款提案，请到审批中心核对决定与模拟账本。"
                      : run.answer ||
                        run.error?.message ||
                        "本次运行未生成方案。"}
                </p>
                {decided && serverSummary && (
                  <details className="approval-request">
                    <summary>查看提交时的原始说明</summary>
                    <p>{run.answer}</p>
                  </details>
                )}
                {facts && (
                  <OrderFactsCard
                    facts={facts}
                    onSource={() => {
                      source.current = { run: run.id, call: facts.callId };
                      setTab("tools");
                    }}
                  />
                )}
                {run.proposal && (
                  <div className={`proposal-card ${run.proposal.action}`}>
                    <span className="eyebrow">
                      {decided ? "审批结果" : "本次建议"}
                    </span>
                    <div>
                      <h3>
                        {run.proposal.action === "refund"
                          ? decided
                            ? decided.status === "approved"
                              ? "模拟退款已批准"
                              : "申请已拒绝"
                            : "申请模拟退款"
                          : run.proposal.action === "abstain"
                            ? "转交人工处理"
                            : "回复客户"}
                      </h3>
                      {run.proposal.action === "refund" && (
                        <strong>{money(run.proposal.amountCents)}</strong>
                      )}
                    </div>
                    {!legacyRefund && (
                      <p>
                        {decided ? decided.decisionReason : run.proposal.reason}
                      </p>
                    )}
                    {run.approvalId && (
                      <button
                        className="text-button"
                        onClick={() => onApproval(run.approvalId!)}
                      >
                        前往审批中心 <ArrowRight size={16} />
                      </button>
                    )}
                  </div>
                )}
                <div className="evidence-summary">
                  <BookOpen size={16} />
                  <span>{run.evidence.length} 个规则片段作为依据</span>
                  <button onClick={() => setTab("evidence")}>
                    查看证据
                    <ChevronRight size={14} />
                  </button>
                </div>
              </div>
            )}
            {tab === "evidence" && (
              <div className="evidence-list">
                {run.evidence.length ? (
                  run.evidence.map((e, i) => (
                    <article key={e.chunkId}>
                      <div>
                        <span className="citation-number">{i + 1}</span>
                        <h4>{e.title}</h4>
                        <span className="version">v{e.version}</span>
                      </div>
                      <p>{e.text}</p>
                      <footer>
                        <code>{e.chunkId}</code>
                        <span>检索分值 {e.score.toFixed(3)}</span>
                      </footer>
                    </article>
                  ))
                ) : (
                  <Empty text="未检索到足够依据，系统不应据此执行退款。" />
                )}
              </div>
            )}
            {tab === "tools" && (
              <div className="tool-list">
                <p className="trace-footnote">
                  {run.provider === "demo"
                    ? "演示策略通过工具边界执行，无真实模型请求。"
                    : "工具参数保留模型原话，可能含有错误的金额或状态。请以审批记录和模拟账本为准。"}
                </p>
                {run.toolCalls?.length ? (
                  run.toolCalls.map((call, index) => (
                    <details key={`${call.id}:${index}`}>
                      <summary
                        ref={(element) => {
                          if (
                            element &&
                            source.current?.run === run.id &&
                            source.current.call === call.id
                          ) {
                            source.current = null;
                            element.focus({ preventScroll: true });
                            element.scrollIntoView({ block: "center" });
                          }
                        }}
                      >
                        <code>{call.name}</code>
                        <span>
                          {call.source === "model"
                            ? "模型选择"
                            : call.source === "demo"
                              ? "演示策略"
                              : "工作流预检"}
                        </span>
                        <Badge status={call.status} />
                      </summary>
                      <div className="trace-payload">
                        <small>CALL · {call.id}</small>
                        <p>参数</p>
                        <Json value={call.arguments} />
                        <p>结果</p>
                        <Json value={call.output} />
                      </div>
                    </details>
                  ))
                ) : (
                  <Empty text="此运行没有工具调用记录" />
                )}
                {run.terminationReason && (
                  <p className="trace-footnote">
                    停止原因：
                    {terminationLabels[run.terminationReason] ||
                      run.terminationReason}
                  </p>
                )}
              </div>
            )}
            {tab === "trace" && (
              <div className="trace-list">
                {run.provider !== "demo" && (
                  <p className="trace-footnote">
                    这里保留模型提交的原文供核查。实际处理状态请查看审批记录和模拟账本。
                  </p>
                )}
                {run.steps.map((s, i) => (
                  <details key={s.id}>
                    <summary>
                      <span className="trace-number">
                        {s.status === "failed" ? (
                          <X size={14} />
                        ) : (
                          <Check size={14} />
                        )}
                      </span>
                      <div>
                        <strong>
                          {String(i + 1).padStart(2, "0")} ·{" "}
                          {stageNames[s.name] || s.name}
                        </strong>
                        <small>{date(s.startedAt)}</small>
                      </div>
                      <Badge status={s.status} />
                      <ChevronRight size={15} />
                    </summary>
                    <div className="trace-payload">
                      <span>输入</span>
                      <Json value={s.input} />
                      <span>输出</span>
                      <Json value={s.output} />
                    </div>
                  </details>
                ))}
                <p className="trace-footnote">
                  回放展示已保存的输入输出，不会再次执行工具或退款。
                </p>
              </div>
            )}
          </div>
        )
      )}
    </>
  );
}
