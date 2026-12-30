import { useEffect, useRef, useState } from "react";
import { RefreshCw, ScanSearch, X } from "lucide-react";
import { api } from "../api";
import { date } from "../lib/format";
import "./SpotChecks.css";

const choices = {
  yes: "明确要求",
  no: "没有要求",
  unsure: "无法判断",
};
type Label = keyof typeof choices;
type Item = {
  runId: string;
  orderId: string | null;
  version: number;
  description: string;
  changed: boolean;
  label: Label | null;
  group: "focus" | "random" | null;
};
type Batch = {
  id: string;
  population: number;
  slots: number;
  reserve: number;
  items: Item[];
  completedAt: string | null;
  result: {
    found: number;
    unsure: number;
    possibleTotal: [number, number];
    estimatedTotal: [number, number] | null;
    focusHits: number;
    randomHits: number;
  } | null;
};
type Checks = { eligible: number; batch: Batch | null };

function Sampling({
  eligible,
  next,
  blocked,
  start,
}: {
  eligible: number;
  next: boolean;
  blocked: boolean;
  start: (slots: number, reserve: number) => void;
}) {
  const limit = Math.min(eligible, 24);
  const [slots, setSlots] = useState(String(Math.min(6, limit)));
  const [reserve, setReserve] = useState(String(Math.ceil(Number(slots) / 3)));
  const n = Number(slots),
    r = Number(reserve);
  const issue =
    !Number.isInteger(n) || n < 1 || n > limit
      ? `本次可抽查 1 至 ${limit} 张工单。`
      : !reserve || !Number.isInteger(r) || r < 0 || r > n
        ? `随机名额须为 0 至 ${n} 的整数。`
        : "";
  if (!eligible)
    return (
      <>
        <h3>暂无可抽查的工单</h3>
        <p className="spot-hint">
          {next
            ? "已有新工单完成运行时，可重新载入查看。"
            : "请先让客服运行 Agent。这里只抽查运行后未再修改、仍待处理且未提交审批的工单。已抽过的运行不会重复入选。"}
        </p>
      </>
    );
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (!blocked && !issue) start(n, r);
      }}
    >
      <h3>
        {next && "下一批"}可抽查 {eligible} 张工单
        {eligible > limit && "，每批最多 24 张"}
      </h3>
      <div className="spot-counts">
        <label>
          抽查张数
          <input
            type="number"
            min={1}
            max={limit}
            value={slots}
            disabled={blocked}
            onChange={(e) => setSlots(e.target.value)}
            required
          />
        </label>
        <label>
          随机名额
          <input
            type="number"
            min={0}
            max={n}
            value={reserve}
            disabled={blocked}
            onChange={(e) => setReserve(e.target.value)}
            required
          />
        </label>
        <button className="primary" disabled={blocked || !!issue}>
          开始抽查
        </button>
      </div>
      <p className="spot-hint" aria-live="polite">
        {issue ||
          (n === eligible
            ? "本次将查完全部工单，无需估算总数。"
            : !r
              ? "只按规则挑选，无法估算漏单总数。建议保留随机名额。"
              : `${n > r ? `先按规则挑选 ${n - r} 张，再从其余工单中` : "从全部工单中"}随机抽取 ${r} 张，用于估算漏单总数。`)}
      </p>
    </form>
  );
}

function Results({ batch }: { batch: Batch }) {
  const result = batch.result!;
  const [low, high] = result.possibleTotal;
  const estimate = result.estimatedTotal;
  const focus = batch.slots - batch.reserve;
  const groups = [
    focus > 0 && `优先抽取的 ${focus} 张中有 ${result.focusHits} 张`,
    batch.reserve > 0 &&
      `随机抽取的 ${batch.reserve} 张中有 ${result.randomHits} 张`,
  ]
    .filter(Boolean)
    .join("，");
  return (
    <section className="spot-results" aria-label="抽查结果">
      <p className="spot-hint">
        本批已提交 · {date(batch.completedAt!)} · 已查 {batch.slots} /{" "}
        {batch.population} 张
      </p>
      <h3 className="spot-summary">明确要求 {result.found} 张</h3>
      <p>
        {groups}。{result.unsure > 0 && `另有 ${result.unsure} 张无法判断。`}
      </p>
      {low !== high && (
        <p className="spot-hint">
          抽查时的 {batch.population} 张工单中，可能有 {low} 至 {high}{" "}
          张明确要求退款。
          {estimate
            ? `按抽样结果估算约 ${Number((estimate[0] / estimate[1]).toFixed(1))} 张。`
            : result.unsure
              ? "仍有留言无法判断，暂不估算总数。"
              : "未留随机名额，无法估算总数。"}
        </p>
      )}
    </section>
  );
}

export function SpotChecks({ token }: { token: string }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const scroll = useRef<HTMLDivElement>(null);
  const request = useRef<AbortController | null>(null);
  const [data, setData] = useState<Checks>();
  const [answers, setAnswers] = useState<Record<string, Label>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [discard, setDiscard] = useState(false);
  const batch = data?.batch;
  const active = batch && !batch.completedAt;
  const count = Object.keys(answers).length;
  const blocked = busy || !!error || discard;

  useEffect(() => () => request.current?.abort(), []);
  useEffect(() => {
    if (!count) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [count]);

  function close() {
    request.current?.abort();
    request.current = null;
    dialog.current?.close();
    setData(undefined);
    setAnswers({});
    setError("");
    setBusy(false);
    setDiscard(false);
  }
  function cancel() {
    if (count) setDiscard(!discard);
    else close();
  }

  async function load(body?: unknown, path = "") {
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setError("");
    setBusy(true);
    try {
      const next = await api<Checks>("/spot-checks" + path, token, body, {
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      // Preserve drafts only for a reload of the very same unfinished batch.
      if (next.batch?.id !== batch?.id || next.batch?.completedAt) {
        setAnswers({});
        setDiscard(false);
        if (scroll.current) scroll.current.scrollTop = 0;
      }
      setData(next);
    } catch (e) {
      if (!controller.signal.aborted) setError((e as Error).message);
    } finally {
      if (request.current === controller) {
        request.current = null;
        setBusy(false);
      }
    }
  }

  const items = batch?.items.map((item, index) => (
    <fieldset
      key={item.runId}
      data-run-id={item.runId}
      className="spot-item"
      disabled={blocked}
    >
      <legend>
        第 {index + 1} 张 · {item.orderId || "未关联订单"} · v{item.version}
        {item.changed && <span>工单已更新，请按抽查时的原文判断</span>}
      </legend>
      <p>{item.description}</p>
      {active ? (
        <div className="spot-choices">
          {(Object.keys(choices) as Label[]).map((value) => (
            <label key={value}>
              <input
                type="radio"
                name={item.runId}
                value={value}
                checked={answers[item.runId] === value}
                onChange={() =>
                  setAnswers((old) => ({ ...old, [item.runId]: value }))
                }
              />
              {choices[value]}
            </label>
          ))}
        </div>
      ) : (
        item.label && (
          <strong>
            {item.group === "focus" ? "优先抽取" : "随机抽取"} ·{" "}
            {choices[item.label]}
          </strong>
        )
      )}
    </fieldset>
  ));

  return (
    <>
      <button
        className="secondary spot-open"
        onClick={() => {
          dialog.current?.showModal();
          void load();
        }}
      >
        <ScanSearch size={16} /> 漏单抽查
      </button>
      <dialog
        ref={dialog}
        className="spot-modal"
        aria-labelledby="spot-heading"
        onCancel={(e) => {
          e.preventDefault();
          cancel();
        }}
      >
        <header>
          <h2 id="spot-heading">漏单抽查</h2>
          <button
            className="text-button"
            disabled={busy || discard}
            onClick={() => void load()}
          >
            <RefreshCw size={14} className={busy ? "spin" : ""} /> 重新载入
          </button>
          <button
            className="icon-button"
            aria-label="关闭漏单抽查"
            onClick={cancel}
          >
            <X size={19} />
          </button>
        </header>
        {error && (
          <p role="alert" className="spot-warning">
            {error}
          </p>
        )}
        {active && (
          <div className="spot-question">
            <h3>客户有没有明确要求现在发起退款申请？</h3>
            <p>
              只看当时的留言，不核对政策或余额。仅咨询或已撤回选“没有要求”。
            </p>
          </div>
        )}
        <div className="spot-body" ref={scroll} aria-busy={busy}>
          {!data && busy && <p>正在读取抽查记录…</p>}
          {active
            ? items
            : data && (
                <>
                  {batch?.result ? (
                    <>
                      <Results batch={batch} />
                      <details>
                        <summary>查看本批明细（{batch.slots} 张）</summary>
                        {items}
                      </details>
                    </>
                  ) : (
                    data.eligible > 0 && (
                      <p className="spot-intro">
                        从未提交审批的工单中，找出客户已明确提出的退款申请。
                      </p>
                    )
                  )}
                  <Sampling
                    key={data.eligible}
                    eligible={data.eligible}
                    next={!!batch}
                    blocked={blocked}
                    start={(slots, reserve) =>
                      void load({ previous: batch?.id ?? null, slots, reserve })
                    }
                  />
                  {data.eligible > 0 && (
                    <p className="spot-hint">
                      抽查只记录判断，不改工单、不发起退款。
                    </p>
                  )}
                </>
              )}
        </div>
        {active && (
          <footer>
            {discard ? (
              <>
                <span>关闭会清空未提交的选择。已提交的判断会保留。</span>
                <button className="secondary" onClick={() => setDiscard(false)}>
                  继续判断
                </button>
                <button className="primary" onClick={close}>
                  放弃并关闭
                </button>
              </>
            ) : (
              <>
                <span aria-live="polite">
                  已判断 {count} / {batch.items.length} 张
                  {count === batch.items.length && (
                    <strong>提交后无法撤销</strong>
                  )}
                </span>
                <button
                  className="primary"
                  disabled={blocked || count !== batch.items.length}
                  onClick={() =>
                    void load(
                      {
                        labels: batch.items.map(({ runId }) => ({
                          runId,
                          label: answers[runId],
                        })),
                      },
                      `/${encodeURIComponent(batch.id)}/labels`,
                    )
                  }
                >
                  提交判断
                </button>
              </>
            )}
          </footer>
        )}
      </dialog>
    </>
  );
}
