import { useEffect, useState, useRef } from "react";
import { FileCheck2, Search } from "lucide-react";
import { api, type PageResult, type Review, type User } from "../api";
import { ApprovalCard } from "./ApprovalCard";
import { SpotChecks } from "./SpotChecks";
import { Pagination } from "./Pagination";
import { Empty } from "./ui";

const pageSize = 8;

export function ReviewQueue({
  token,
  user,
  focusId,
  revision,
  decide,
  onReconcile,
}: {
  token: string;
  user: User;
  focusId: string;
  revision: number;
  decide: (
    id: string,
    decision: "approve" | "reject",
    reason: string,
    key: string,
  ) => Promise<void>;
  onReconcile: (message: string) => Promise<void>;
}) {
  const [input, setInput] = useState(focusId);
  const [query, setQuery] = useState(focusId);
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  const [reload, setReload] = useState(0);
  const [data, setData] = useState<PageResult<Review>>();
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const sequence = useRef(0);

  useEffect(() => {
    const timer = setTimeout(() => {
      if (query !== input.trim()) {
        setQuery(input.trim());
        setOffset(0);
      }
    }, 200);
    return () => clearTimeout(timer);
  }, [input, query]);

  useEffect(() => {
    const seq = ++sequence.current;
    const ctl = new AbortController();
    const params = new URLSearchParams({
      q: query,
      limit: String(pageSize),
      offset: String(offset),
    });
    if (status) params.set("status", status);
    setBusy(true);
    setError("");
    api<PageResult<Review>>(`/reviews?${params}`, token, undefined, {
      signal: ctl.signal,
    })
      .then((page) => {
        if (seq !== sequence.current) return;
        if (offset > 0 && page.items.length === 0) {
          setOffset(
            Math.max(0, (Math.ceil(page.total / pageSize) - 1) * pageSize),
          );
        } else {
          setData(page);
        }
      })
      .catch((e) => {
        if (seq === sequence.current && e.name !== "AbortError") {
          setData(undefined);
          setError(e.message);
        }
      })
      .finally(() => {
        if (seq === sequence.current) setBusy(false);
      });
    return () => {
      sequence.current++;
      ctl.abort();
    };
  }, [token, status, query, offset, revision, reload]);

  return (
    <section aria-label="审批列表">
      <div className="review-tools">
        <label className="search-box">
          <Search size={16} />
          <input
            type="search"
            aria-label="搜索审批"
            value={input}
            maxLength={180}
            placeholder="原订单、客户、标题或编号"
            onChange={(e) => setInput(e.target.value)}
          />
        </label>
        {input && (
          <button className="text-button" onClick={() => setInput("")}>
            清除搜索
          </button>
        )}
        <select
          aria-label="筛选审批"
          value={status}
          onChange={(e) => {
            setStatus(e.target.value);
            setOffset(0);
          }}
        >
          <option value="">所有审批</option>
          <option value="pending">待审批</option>
          <option value="approved">已批准</option>
          <option value="rejected">已拒绝</option>
          <option value="unmatched">待对账或需核实</option>
        </select>
        {user.role === "reviewer" && <SpotChecks token={token} />}
      </div>
      {error && (
        <div className="error" role="alert">
          {error}
          <button
            className="text-button"
            onClick={() => setReload((x) => x + 1)}
          >
            重试
          </button>
        </div>
      )}
      <div className="approvals-grid" aria-busy={busy}>
        {data?.items.map((a) => (
          <ApprovalCard
            key={a.id}
            approval={a}
            user={user}
            token={token}
            refreshing={busy}
            decide={async (...args) => {
              await decide(...args);
              setReload((x) => x + 1);
            }}
            onReconcile={async (message) => {
              await onReconcile(message);
              setReload((x) => x + 1);
            }}
          />
        ))}
        {!data?.items.length && !error && (
          <div className="panel">
            <Empty
              icon={<FileCheck2 size={32} />}
              text={
                busy
                  ? "正在读取审批…"
                  : status || query
                    ? "没有符合条件的审批。"
                    : "还没有审批。客服在工单内提交退款方案后，主管可在此处理。"
              }
            />
          </div>
        )}
      </div>
      {data && data.total > pageSize && (
        <Pagination
          label="审批"
          total={data.total}
          offset={data.offset}
          limit={data.limit}
          loading={busy}
          onChange={setOffset}
        />
      )}
    </section>
  );
}
