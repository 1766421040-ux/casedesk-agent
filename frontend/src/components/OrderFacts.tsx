import { ArrowUpRight, ClipboardCheck } from "lucide-react";
import { date, money } from "../lib/format";
import { RETURN_WINDOW_DAYS, type OrderFacts } from "../lib/orderFacts";

export function OrderFactsCard({
  facts,
  onSource,
}: {
  facts: OrderFacts;
  onSource: () => void;
}) {
  const days = facts.deliveryDays;
  const shipping = days === null ? "运输中，尚未签收" : `已签收 ${days} 天`;
  return (
    <section className="order-facts" aria-label="本次查单事实">
      <header>
        <h4>
          <ClipboardCheck size={16} aria-hidden />
          本次查单事实
        </h4>
        <time dateTime={facts.capturedAt}>
          执行时快照 · {date(facts.capturedAt)}
        </time>
      </header>
      <div className="order-facts-status">
        <strong>{shipping}</strong>
        {facts.topic === "refund" && (
          <>
            <span>退货标记{facts.returnEligible ? "允许" : "不允许"}</span>
            {days !== null && (
              <span>
                {days <= RETURN_WINDOW_DAYS ? "处于" : "超出"}{" "}
                {RETURN_WINDOW_DAYS} 天退货期
              </span>
            )}
          </>
        )}
      </div>
      {facts.topic === "refund" && (
        <>
          <dl>
            <div>
              <dt>订单实付</dt>
              <dd>{money(facts.paid)}</dd>
            </div>
            <div>
              <dt>累计已退</dt>
              <dd>{money(facts.refunded)}</dd>
            </div>
            <div>
              <dt>未退余额</dt>
              <dd>{money(facts.remaining)}</dd>
            </div>
            <div>
              <dt>本次查询上限</dt>
              <dd>{money(facts.ceiling)}</dd>
            </div>
          </dl>
          <p>
            上限受退货资格、余额、单笔限额和租户预算约束。退款仍需独立审批。
          </p>
        </>
      )}
      <footer>
        <span>仅供人工核对，未自动发送给客户。</span>
        <button type="button" onClick={onSource}>
          查看查单记录 <ArrowUpRight size={14} aria-hidden />
        </button>
      </footer>
    </section>
  );
}
