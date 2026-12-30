# 后端验证记录

最新的主管抽查、原文快照与并发验收见[工作台验收记录](../docs/验收记录.md)。以下保留各版的运行条件。

## v2.1 · 2026-12-26

在 macOS、Python 3.12.16 和 [后端锁定依赖](requirements-lock.txt) 下，从仓库根目录执行。

```bash
(cd backend && ../.venv/bin/python -m pytest -q tests)
.venv/bin/python backend/evaluate.py --output runs/eval-demo.json
.venv/bin/python scripts/compare_handoffs.py --output runs/comparison
```

| 检查 | 实际结果 | 判定范围 |
|---|---:|---|
| `backend/tests` | **235 passed, 17 subtests passed in 32.04s** | 82 项原有回归、37 项 [交接与审批来源检查](tests/test_handoff.py)、105 项 [退款意向、金额和展示内容检查](tests/test_refund_intent.py)、11 项 [静态回放检查](tests/test_recovery_report.py) |
| [原有离线场景](evidence/eval-demo.json) | **12/12** | 确定性 demo，不提交主管决定，模拟退款总额 0 |
| [进程与事务故障对照](../docs/故障恢复与退款校验.md) | **7/13 → 13/13** | 相同驱动执行旧版与当前版，检查真实本地数据库 |
| [定向开发对照](evidence/refund-contracts.json) | **2/12 → 12/12** | demo 和固定模拟模型分别运行同一组工单，两路结果相同 |
| 重开与错误话术 | **0/2 → 2/2，0/8 → 8/8** | 重开后重复申请，以及原始回答与业务状态矛盾 |

后面三行的当前版本场景已纳入 `backend/tests`，不重复计数。独立审批复核与真实模型实验另见 [两批各 16 条及本地模型](local_eval/README.md) 和 [48 条审批边界](../scripts/approval_review/README.md)。

## v2 历史记录

验证日期：2026-10-26。Python 3.12.14；依赖精确版本见 [requirements-lock.txt](requirements-lock.txt)。本文件记录本轮已运行的后端结果；全栈、浏览器和容器结果见 [统一验收记录](../docs/验收记录.md)。

### 实际命令与结果

从仓库根目录执行：

```bash
(cd backend && ../.venv/bin/python -m pytest -q)
(cd backend && ../.venv/bin/python evaluate.py)
```

- pytest：**82 passed in 9.42s**，包括原有 API 行为、v2 工具协议与业务生命周期回归。
- 固定合成场景：**12 / 12 passed**，`totalRefundCents = 0`，provider 为离线 `demo`。
- [v2 逐场景报告](https://github.com/1766421040-ux/casedesk-agent/blob/62e7d438ca96ff635544b1c583a3d4a7cf51e3bf/backend/evidence/eval-demo.json)：schemaVersion 2，保留动作、引用、节点状态、工具调用、停止原因和运行指标；[输入集](evals/cases.json) 为 12 条中英文合成工单。

### 测试范围

| 测试文件 | 检查重点 |
|---|---|
| [test_api.py](tests/test_api.py) | 登录、会话、租户、运行与审批幂等、独立审批、金额/引用校验、并发订单/预算限制、历史只读与重启 |
| [test_agent_v2.py](tests/test_agent_v2.py) | 多轮模型工具协议、工具 allowlist、绑定订单范围、参数 schema、调用 ID、最终提交独占、轮次/工具预算、时点变化、HTTP 故障、响应体限制与 telemetry |
| [test_workflow_v2.py](tests/test_workflow_v2.py) | 工单版本冲突、补资料、结案/重开、待审批编辑阻断、规则版本发布与正文保护、分页检索、签收日期重验、旧库迁移及中断工具恢复 |

v2 新增的关键检查包括：

1. 模型先查询绑定订单、再细化检索，收到对应 `tool_call_id` 的结果，最后单独提交方案。
2. 伪造工具、重复 ID、同租户其他订单、非法参数、超次数和不完整响应都受到明确处理；供应商 HTTP 错误不重试、不切换 demo。
3. 运行中规则更新后，旧引用不能提交有效方案；重新检索使用当前版本，旧查询仍留在轨迹中。
4. 确定性 demo 的非退款答复读取当前发布的政策，不继续使用此前硬编码的物流时效。
5. 重开已退款工单不重置账本；旧表单不能覆盖新版工单；政策发布保留历史并阻断旧提案批准。
6. 签收天数随日期计算，批准时再次验证；旧库增量迁移保留数据并且可重复启动。
7. 进程中断后的运行、节点和工具转为失败，工单历史只追加一次中断事件。

所有测试使用临时 SQLite 数据库。真实模型协议由 MockTransport / 测试替身验证，未用真实供应商测量模型回答质量、token 成本或延迟分布；demo 的模型请求数为 0。12 条场景与 82 项 pytest 分开计数。
