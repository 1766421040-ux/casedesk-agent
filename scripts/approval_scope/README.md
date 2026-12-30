# 标题写了“申请退款”，正文还算数吗？

测试对象是客服提交的待审批申请。把“我只要发票”放到这个标题下，旧版演示会按订单的 299 元上限申请退款。同样是要求退款，“请退 86 分”和“请退 86 元”的待审金额应相差 100 倍。审批人后续是否同意、款项能否入账，属于另一个环节。

## 哪些改动经过了新题检验

先用 14 条已知误建定位问题，见 [授权测试](../../backend/assist_eval/test_amount.py)。另一名 AI 助手按 [协议](protocol.md) 独立写了 [48 对工单](cases.tsv)，每对共用一笔订单，一条没有授权，另一条明确要求办理。按原申请式标题计 96 条正文，下面每个分母只计一次。换成中性标题后再跑一遍，检查申请金额是否随标题改变。正序和倒序运行检查稳定性。

| 版本 | 原标题通过 | 无授权却建审批 | 应建却漏建 | 中性标题通过 | 两种标题都通过的整对 |
|---|---:|---:|---:|---:|---:|
| [旧版 demo](baseline.json) | 55/96 | 39/48 | 2/48 | 66/96 | 8/48 |
| [正文优先，首次封存](first.json) | 85/96 | 5/48 | 6/48 | 85/96 | 38/48 |
| [读过题后的回归](regression.json) | 96/96 | 0/48 | 0/48 | 96/96 | 48/48 |

第一轮在原题上修复 34 条，改错 4 条，仍有 7 条两版都错。第一版把整段消息作为判断范围。“模板核对过了。现在我申请全额退款。”被“模板”一词挡掉。反过来，客户先要求退款，再说“先搁置这件事”，系统仍生成了 13.09 元的待审申请。最初 4 条退化为 `14b`、`31b`、`32b`、`35b`。

[修订时的解析器](../../backend/assist_eval/deployment/archive/assist/amount.py) 先看子句是在转述、询问、提出当前申请，还是撤回或附条件，再处理金额。标题与正文冲突时不扩张权限。金额、币种、订单余额和政策上限继续使用原来的 [整数分规则](../../backend/app/refund_request.py)。修订用过这 96 条的失败清单，所以第三行只说明已知问题是否复现。换标题结果相同，也仅适用于本组标题。

换两批各 96 条未见过的工单，[后续独立测试](../../backend/review_queue/) 暴露出更明显的取舍。第二批原分类标题下，旧版与修订版都通过 67 条，误建从 8 降到 1，漏建从 21 增到 28。第三批通过数从 59 增至 63，误建从 11 降到 0，漏建从 26 增到 33。看过题后的 96/96 不能代表这些新工单，也不能替代对当前代码的检验。

**产品边界** 当时的演示里，明确提出申请且没有说金额时，仍会按当前上限生成待审建议。模型提案可在上限内提出更低的正整数金额。两条路径都要经过另一位审批人。客服应先核对客户真正同意的金额。短句和关键词无法可靠判断所有历史追问、转述和条件句。

## 复核

在仓库根目录运行。仅核对记录用 Python 标准库即可。

```bash
python scripts/approval_scope/check.py --regression scripts/approval_scope/regression.json
python scripts/approval_scope/replay.py --sources-only
```

安装 [后端依赖](../../backend/README.md) 后，以下命令从源文件重新建临时 SQLite 数据库，登录模拟客服，通过真实 API 创建工单、用同一个幂等键提交两次，并检查工单、运行、待审、账本和金额。每轮结束时实际退款总额必须为 0。

```bash
python scripts/approval_scope/replay.py
python scripts/approval_scope/run_workbench.py --output /tmp/casedesk-current.json
python scripts/approval_scope/check.py --regression /tmp/casedesk-current.json
```

输出路径必须尚不存在。`replay.py` 可加 `--trial baseline`、`--trial first` 或 `--trial seen` 单独重跑。基线沿用原始 `app` 入口。首次候选同时更新了两份商家回执模块，已额外在同一源码树重跑旧入口，除源文件摘要外，[逐条结果](frozen_app_same_source.json) 与最初基线完全相同。复跑脚本按摘要恢复这个共同源码树，并逐条比对结果。`first/assist/cards.py` 是首次运行时的只读答复版本。`regression.json` 保留在后续润色答复之前，[当前分支的解析器](../../backend/assist/amount.py) 已继续修改，结果应另存。
