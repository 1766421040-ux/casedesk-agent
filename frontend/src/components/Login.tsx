import { useState, type FormEvent } from "react";
import {
  ArrowRight,
  BookOpen,
  Layers3,
  LoaderCircle,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { api } from "../api";
import type { Session } from "../types";

export function Login({ onLogin }: { onLogin: (s: Session) => void }) {
  const [email, setEmail] = useState("agent@aurora.demo");
  const [password, setPassword] = useState("DemoPass!2026");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      onLogin(
        await api<Session>("/auth/login", undefined, { email, password }),
      );
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="login-shell">
      <section className="login-story">
        <div className="brand">
          <span className="brand-icon">
            <Layers3 size={23} />
          </span>
          CaseDesk<span className="brand-beta">LAB</span>
        </div>
        <div className="login-copy">
          <span className="eyebrow light">售后工单演示</span>
          <h1>
            耳机实付 299 元，
            <br />
            申请退差价 55.50 元。
          </h1>
          <p>
            同一张工单上，可以对照客户原话、审批金额和商家回执。
            <br />
            用客服账号试填退差价工单，再换主管账号审批。
          </p>
          <div className="story-steps">
            <span>
              <BookOpen size={17} />
              查订单与政策
            </span>
            <ArrowRight size={16} />
            <span>
              <Sparkles size={17} />
              提交 55.50 元
            </span>
            <ArrowRight size={16} />
            <span>
              <ShieldCheck size={17} />
              审批与对账
            </span>
          </div>
        </div>
        <div className="story-footer">
          <span>极光数码 · 售后服务</span>
          <span>仅使用合成数据</span>
        </div>
      </section>
      <section className="login-panel">
        <div className="login-card">
          <h2>进入工作台</h2>
          <p className="muted">选客服查看工单，或选主管处理待审批的退款。</p>
          <div className="account-tabs">
            <button
              className={email.startsWith("agent@aurora") ? "active" : ""}
              onClick={() => setEmail("agent@aurora.demo")}
            >
              客服专员
            </button>
            <button
              className={email.startsWith("reviewer@aurora") ? "active" : ""}
              onClick={() => setEmail("reviewer@aurora.demo")}
            >
              审批主管
            </button>
            <button
              className={email.includes("harbor") ? "active" : ""}
              onClick={() => setEmail("agent@harbor.demo")}
            >
              另一租户
            </button>
          </div>
          <form onSubmit={submit}>
            <label>
              工作邮箱
              <input
                autoComplete="username"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
              />
            </label>
            <label>
              密码
              <input
                autoComplete="current-password"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
            </label>
            {error && (
              <div className="error" role="alert">
                {error}
              </div>
            )}
            <button className="primary login-submit" disabled={busy}>
              {busy ? (
                <LoaderCircle className="spin" size={18} />
              ) : (
                <>
                  进入 CaseDesk
                  <ArrowRight size={18} />
                </>
              )}
            </button>
          </form>
          <div className="demo-notice">
            <ShieldCheck size={20} />
            <div>
              <strong>本地演示环境</strong>
              <p>
                默认使用本地规则处理合成工单。退款只在两个模拟账本之间核对。
              </p>
            </div>
          </div>
          <p className="login-hint">
            演示密码：DemoPass!2026
            <br />
            切换租户后只能看到对应商家的工单。
          </p>
        </div>
      </section>
    </div>
  );
}
