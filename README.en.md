# CaseDesk · After-sales support workbench

[简体中文](README.md) · English · [Quick start](#quick-start) · [Try eight tickets](backend/review_queue/practice.html?raw=1) · [Reviewer spot checks](docs/漏单抽查.md) · [Verification and evidence](#verification-and-evidence) · [Runbook](docs/运行与复核.md)

**[Try a case handoff (Chinese demo)](https://1766421040-ux.github.io/1766421040-ux/replay/casedesk-agent.html)** · [All projects](https://1766421040-ux.github.io/1766421040-ux/?lang=en#projects)

[![CaseDesk checks](https://github.com/1766421040-ux/casedesk-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/1766421040-ux/casedesk-agent/actions/workflows/ci.yml)
[![MIT license](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

CaseDesk lets support staff inspect an order, check the applicable policy and ask an agent to draft a reply with citations or propose a refund. A separate reviewer sees the original request and order, decides whether to approve it, and checks the simulated merchant receipt. Reviewers can also sample tickets that never reached the approval queue to find missed requests. At shift change, two people can work through the same list of tickets while reading each ticket's current version.

**Try turning the page.** You have read tickets 04 and 03. A colleague closes 04. Ticket 02 moves up from third place to second. Asking the live queue to skip the first two rows now skips an open ticket you have never seen.

![After 04 closes, offset pagination returns only 01. The handover list still returns 02 and 01.](docs/preview.png)

[Download the interactive replay](https://raw.githubusercontent.com/1766421040-ux/casedesk-agent/main/backend/shiftboard/replay.html), save it as `replay.html` and open it locally in a browser. If you see source code, right-click the link and choose **Save Link As**. Select **总数不变的例子** (unchanged count), then switch between **接班人** (incoming reviewer) and **交班人的下一轮** (outgoing agent’s next round). The file contains all 64 recorded scenarios and requires no installation or server.

The interface and most linked guides are in Chinese. Customers, tickets and orders are synthetic. The demo sends no customer messages and makes no real payments. The default provider uses local rules and needs no model or API key.

## Quick start

Use Git and Python 3.12 on macOS, Linux or WSL. Initial dependency installation requires network access. For native Windows, see the [PowerShell instructions](backend/README.md#独立启动与配置).

```bash
git clone https://github.com/1766421040-ux/casedesk-agent.git
cd casedesk-agent
python3.12 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements-lock.txt
```

Choose an entry point from the repository root. The two apps use separate databases by default, so actions in one demo do not affect the other.

| Goal | Start command | Local URL |
|---|---|---|
| Hand over a list, close or reopen tickets and add a new arrival | `(cd backend && ../.venv/bin/python -m shiftboard)` | [Handover desk](http://127.0.0.1:8755/) · [Replay](http://127.0.0.1:8755/replay) |
| Run the agent, check for missed requests, review proposals and reconcile refunds | Install the frontend and run the commands below | [Workbench](http://127.0.0.1:5173/) · [API docs](http://127.0.0.1:8000/docs) |

The full workbench also needs Node.js 22.x, at least 22.12. Use 22.18 or later in that series to replay the order cards.

```bash
npm --prefix frontend ci
CASEDESK_PROVIDER=demo bash scripts/dev.sh
```

Press Ctrl+C to stop. The workbench keeps its data across restarts. The handover desk discards its temporary database on exit. Both use these public accounts for local testing, all with password `DemoPass!2026`.

| Workspace | Support agent | Reviewer |
|---|---|---|
| Aurora (极光数码) | `agent@aurora.demo` | `reviewer@aurora.demo` |
| Harbor (海港生活) | `agent@harbor.demo` | `reviewer@harbor.demo` |

## Who has read which version?

Sign in to the handover desk as Aurora’s support agent (林晓). Choose 陈默 as the recipient, leave the keyword blank and create a list. Mark the first two tickets **看过 v1** (read v1). Expand the first one again and click **演示结案** (close). Sign in as Aurora’s reviewer in a second tab. Both people still see the same four positions. The first ticket is marked as having left the filter. The agent has read one current version, the reviewer none.

Click **演示重开** (reopen) and refresh the agent’s tab. The ticket is open again, but it has moved from v1 to v3 and needs another look. Add a sample ticket. The original list now reports one new match outside the list. Click **按原条件开下一轮** (start another round with the same filter). With no further changes, five tickets appear. Only the agent's acknowledgement of the unchanged second ticket carries over.

The [handover API](backend/shiftboard/api.py) reuses the workbench authentication and storage code. [List creation](backend/shiftboard/store.py) records matching IDs, positions and initial versions in one transaction. Each page reads current ticket details, status, progress and new matches in a single read transaction. An acknowledgement is specific to a user and ticket version. If a ticket changes while you read it, acknowledging the old version returns HTTP 409. When a customer confirmation expires, the ticket can remain marked as read while the workbench calls for a fresh check.

### Comparing five pagination strategies

The [experiment](backend/shiftboard/experiment.py) starts with four open tickets and a page size of two. Between reads, six events can each occur once or not at all. An already read ticket can close, an unread ticket can close, an edit can remove a match, a closed ticket can reopen, an edit can add a match, and a new ticket can arrive. All five strategies face the same 64 combinations.

| Strategy | All still-matching originals seen | Only original IDs, once each, in order | Also current versions on later pages |
|---|---:|---:|---:|
| Offset on the live queue | 52/64 | 2/64 | 2/64 |
| Cursor on creation time and ID | 64/64 | 4/64 | 4/64 |
| Cache complete rows | 64/64 | 64/64 | 16/64 |
| Save IDs on the client and fetch details again | 64/64 | 64/64 | 64/64 |
| Store a handover list on the server | 64/64 | 64/64 | 64/64 |

The first criterion allows duplicates and extra rows. A cursor suffices for that goal here. A single user who can get all initial IDs in one request can match the server's result by keeping those IDs locally. Storing the list on the server gives two people the same sequence, separate acknowledgements and a way to resume on another device.

These scenarios cover one interval between page requests. They cannot estimate incident rates in a live queue. Open pages need a refresh to show changes. A ticket that enters and leaves the filter between reads can go unseen. Each creator can have 24 active lists by default, each limited to 5,000 tickets and 24 hours. See the [handover guide](backend/shiftboard/README.md) for storage measurements and restart options, or inspect the [individual records](backend/shiftboard/receipts.json).

## From a CNY 55.50 refund to a CNY 243.50 balance

Start the full workbench with a [fresh demo database](docs/十分钟演示.md#准备独立的演示库). The customer paid CNY 299 for headphones on order `AURORA-1001`. Process a partial refund, then answer a balance enquiry on a second ticket titled “Request a refund”.

1. Sign in as the Aurora agent. Click **新建工单** (new ticket) and **试填 55.50 元退款** (sample refund). Check the order, create the ticket and click **运行 Agent**. One request is pending. The local ledger is still zero.
2. Sign in as the Aurora reviewer. Inspect the original text, amount and two policy citations, enter a reason and click **批准并执行** (approve). The local ledger now shows CNY 55.50. Merchant registration is still pending.
3. Click **登记并核对** (register and verify). Note the receipt ID. Click **再次核对** (check again). Both the receipt ID and the local refund total should stay the same.
4. As the agent, create a second ticket using **试填额度咨询** (balance enquiry). Click **核对当前资料** (check current details), then **运行 Agent**. Both should show **CNY 243.50**. The customer asked a question, so there should be no new approval request.

![The order card shows the original payment, the partial refund and the remaining amount.](docs/images/reviews/approval-balance.png)

If a reopened ticket is linked to a speaker order later, its [approval card](docs/审批原文与商家对账.md) still shows the original headphone order and text. If a customer changes their mind and confirms a CNY 15 refund, the agent can [record that confirmation as a separate event](docs/补录退款确认.md). The system checks the event, order, amount and timestamp. Pasting the same words into an old description creates no such event. A confirmation lasts 24 hours in this demo. An agent's transcription cannot authenticate the customer.

## Finding requests missing from the approval queue

A customer asks for a CNY 20 price adjustment. The agent fails to submit a request, so it never appears in the approval queue. Download the [eight-ticket exercise](backend/review_queue/practice.html?raw=1), save it as `practice.html` and open it locally. Decide whether each customer asked for action at that time, then submit your answers to see the explanations. The exercise includes reference labels. The live workbench leaves the decision to the reviewer.

In the [two-ticket walkthrough](docs/漏单抽查.md#客户后来改口应该按哪一句判), run the agent once on each ticket as support staff. Sign in as a reviewer and open **审批中心 → 漏单抽查** (Approval center → Spot checks). Set **抽查张数** (sample size) to 2 and **随机名额** (random slots) to 1. The workbench chooses one ticket using text rules and draws the other at random from the remainder. It reveals the groups only after submission.

The [sampling API](backend/workbench/spot_checks.py) considers only open tickets whose latest run completed without creating an approval request. The ticket must remain unchanged between that run and the draw. A run can be sampled only once. A later run can qualify again. If the ticket is relinked after selection, the reviewer sees the text and order from the sampled run. The handover list shows the current ticket. Submitting labels leaves tickets, approvals and refunds untouched.

The [six-batch replay](scripts/replay_spot_checks.py) processes 96 synthetic tickets in a temporary database using preset labels in place of human judgments. Six tickets already have approval requests. Across all six batches the script covers 90 distinct remaining runs and finds 12 explicit requests. Individual batches vary. The exercise selects six priority tickets and draws two at random from the remaining 84. Each additional request found in those two raises the [estimated total](docs/漏单抽查.md#同样多看八张估计值为什么会差-42-张) by 42. An **无法判断** (unsure) answer leaves only a range of possible totals.

Run both commands from the repository root without a model or browser. The first checks all six batches, including relinking and duplicate prevention. The second rebuilds the eight-ticket exercise with a fixed seed. Use a new output filename on repeated exports.

```bash
.venv/bin/python scripts/replay_spot_checks.py
(cd backend && ../.venv/bin/python -m review_queue.practice --output ../runs/practice.html)
```

## How the agent works

A [LangGraph workflow](backend/app/agent.py) classifies the request, retrieves policies for the current workspace and looks up the linked order. In `demo` mode, [local rules](backend/workbench/replies.py) draft a reply, search once more for a missing policy category if necessary and refer unresolved cases to staff. In `openai-compatible` mode, a model can request policy searches, inspect the linked order and submit a proposal. The server limits tools, arguments and call counts, and records raw model output and tool results.

Both providers go through `policy_guard`. Drafting, recovery and approval share the same [request and amount checks](backend/workbench/refund_request.py). The approval transaction checks the source, policy versions, time since delivery, remaining balance and workspace budget again. Amounts use integer fen, with 100 fen to the yuan. Models have no tool for approving or registering a refund.

The [current service](backend/workbench/__init__.py) runs as `workbench:app`. Historical experiments use `app.main:app` with a separate database. See the [architecture](docs/架构与验收.md), [backend API](backend/README.md) and [troubleshooting guide](docs/退款故障排查.md).

## Verification and evidence

Run these commands from the repository root. The first uses the Python standard library to validate the saved records and HTML. The second exercises the unchanged-count example through the local API with temporary SQLite storage. The third reruns all 64 cases and compares both artifacts.

```bash
python3 backend/shiftboard/tracecheck.py
(cd backend && ../.venv/bin/python -m shiftboard.experiment --case 9)
(cd backend && ../.venv/bin/python -m shiftboard.experiment --verify)
```

The next three commands reproduce the approval-card comparison, run the full backend suite and export two saved recovery reports to a local HTML page. Use a new filename on subsequent exports.

```bash
.venv/bin/python scripts/replay_reviews.py
(cd backend && ../.venv/bin/python -m pytest -q)
python3 scripts/export_recovery.py --output runs/recovery.html
```

### What the measurements cover

- **Which order appeared on the approval card?** In the [eight-card comparison](docs/审批原文与商家对账.md#实测与回归), the old UI needed nine reads and showed the newly linked order on the last card. One `/api/reviews` request now returns both the original snapshot and the current order. The count covers only approval-card reads.
- **Was a refund requested?** On [48 pairs of messages](scripts/approval_scope/README.md), prioritizing the body reduced approval requests made without authorization from 39/48 to 5/48. Missed requests rose from 2/48 to 6/48. The later 96/96 result was a regression run after inspecting the errors. A [separate title-only comparison](backend/review_queue/README.md#标题冲突) still missed ten requests.
- **Why did the proposal fail?** In [case 17](docs/退款故障排查.md#金额正确为什么还会拒绝), both model runs submitted 5,550 fen. One put citations only in the structured fields and omitted them from the reply. The system referred it to a person. The final zero amount alone hides the cause.
- **Did the answer help?** In an [earlier 36-ticket experiment](backend/decision_review/README.md), a model submitted actions, amounts and citation IDs. Twenty-six cases passed system checks and 18 also passed two AI content reviews. The [order card](docs/查单事实.md) was added later. On [another 36 tickets](backend/assist_eval/deployment/README.md), the old and revised rules passed both checks on 18 and 29 cases. Qwen3-14B passed on 18 initially and 20 on a repeat run. [Compare the replies](backend/assist_eval/compare.html?raw=1).
- **Which missed requests reach a reviewer?** In a [96-ticket study](backend/review_queue/README.md), 48 tickets warranted an approval request. The workbench version under test created 15. Reviewing 16 of the other 81 at random would include 6.52 missed requests on average. Reviewing the 16 that the model selected in both option orders included 14. In a separate set with fewer requests, limiting the model to one token instead of four cut flags from 75 to 17 and still covered all 12 misses. The first letters were identical. Extra explanations had failed the format check. With eight review slots, the model and rules covered an expected 6.86 and 6.55 misses. The study counted which errors were available for review. It did not measure corrections. [Inspect flags](backend/review_queue/demo.html?raw=1) · [Change the budget](backend/review_queue/selection.html?raw=1) · [Draw a sample](backend/review_queue/sampling.md).

These are results from the versions and synthetic cases recorded in each study. AI reviewers assessed reply content. There were no human support ratings. Repeated cases and regression runs do not provide fresh independent samples.

### What persisted after a crash?

In the [approval recovery comparison](docs/故障恢复与退款校验.md#故障对照), the older build passed 7 of 13 fault scenarios and the fix passed 13. On restart, the service reads committed state first. It completes a pending submission only if the validation result was saved and its evidence is still valid. Recovery never calls the model again or approves on a reviewer's behalf.

In the [merchant experiment](backend/relay/README.md), a CNY 55.50 entry reached the merchant before the dispatcher crashed without saving the receipt. Retrying against an append-only receiver left CNY 111 on the merchant side. All six fault cases reconciled when the local store kept a pending task and the merchant used the workspace and refund ID to find prior entries and prevent duplicates. See the [concurrent dispatch experiment](backend/relay_races/README.md), [offline replay](docs/relay.html?raw=1), [verification log](docs/验收记录.md) and [GitHub Actions](https://github.com/1766421040-ux/casedesk-agent/actions/workflows/ci.yml).

## Operating limits

- **Deployment.** Run one application process per workbench database. The approval and local refund commit in one store. The reviewer registers the merchant entry separately in another SQLite store. Demo limits are 30 days from delivery, CNY 500 per refund and CNY 1,000 per workspace in total. Chinese and English rules can misread reported speech, withdrawals and conditions. Duplicate requests across tickets still need human review.
- **Optional model.** A Chat Completions endpoint with function calling receives the current ticket, policy excerpts for that workspace and an order summary. Requests may incur charges. See [provider configuration](docs/运行与复核.md#接入真实模型) and [recorded model cases](backend/local_eval/cases.md).
- **Docker.** Run `docker compose up --build` from the repository root and open the [full workbench](http://127.0.0.1:8080/). `docker compose down` stops the containers and keeps the database. Launch the handover desk separately as described above. See [containers and storage](docs/运行与复核.md#docker-运行).

## Credits and contributions

CaseDesk uses FastAPI, LangGraph, rank-bm25, React, TypeScript and Playwright. The workflow, tool restrictions, approval and reconciliation logic, handover lists, UI and tests are implemented in this repository with AI-assisted development. See [dependencies and related projects](UPSTREAM.md) and the [MIT license](LICENSE). For bug reports, include the provider mode, a sanitized input, expected behavior and actual result.
