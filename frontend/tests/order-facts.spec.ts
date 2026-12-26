import {
  expect,
  test,
  type Page,
  type APIRequestContext,
} from "@playwright/test";
import type { Knowledge, Run, Ticket } from "../src/api";
import { orderFacts } from "../src/lib/orderFacts";

const facts = (page: Page) =>
  page.getByRole("region", { name: "本次查单事实" });
const password = "DemoPass!2026";
const email = "agent@harbor.demo";
const inquiry = "请问这笔订单的退款条件是什么，能退多少？";

async function authorize(request: APIRequestContext, user = email) {
  const login = await request.post("/api/auth/login", {
    data: { email: user, password },
  });
  expect(login.status()).toBe(200);
  return { Authorization: `Bearer ${(await login.json()).token}` };
}

// Seed via the same authenticated demo API the browser uses. Unrelated
// tickets and approvals remain untouched. HARBOR-1001 is reserved for this file.
async function seed(
  request: APIRequestContext,
  subject: string,
  description: string,
  orderId: string | null,
) {
  const headers = await authorize(request);
  const created = await request.post("/api/tickets", {
    headers,
    data: { subject, description, customerName: "演示用户", orderId },
  });
  expect(created.status()).toBe(201);
  const { ticket } = await created.json();
  const url = `/api/tickets/${ticket.id}`;
  const response = await request.post(`${url}/runs`, { headers, data: {} });
  expect(response.status()).toBe(200);
  const { run }: { run: Run } = await response.json();
  expect(run.status).toBe("completed");
  return { run, headers, url };
}

async function openWorkspace(page: Page) {
  await page.goto("/");
  await page.getByLabel("工作邮箱").fill(email);
  await page.getByLabel("密码", { exact: true }).fill(password);
  await page.getByRole("button", { name: "进入 CaseDesk" }).click();
  await expect(page.locator(".ticket-card").first()).toBeVisible();
}

async function select(page: Page, subject: string) {
  await page
    .locator(".ticket-card")
    .getByRole("heading", { name: subject, exact: true })
    .click();
  await expect(page.locator(".detail-heading h2")).toHaveText(subject);
  await expect(page.locator(".answer-text")).toBeVisible();
}

async function rerun(page: Page) {
  const response = page.waitForResponse(
    (r) => r.url().endsWith("/runs") && r.request().method() === "POST",
  );
  await page.getByRole("button", { name: "重新运行", exact: true }).click();
  const { run }: { run: Run } = await (await response).json();
  expect(run.proposal?.action).toBe("reply");
  await expect(page.getByLabel("历史运行")).toHaveValue(run.id);
  return run;
}

test("物流只显示本次签收状态，改绑、切历史或结案即撤下快照", async ({
  page,
  request,
}, testInfo) => {
  const title = "核对包裹物流";
  const { run } = await seed(
    request,
    title,
    "请查询当前订单物流状态与配送预计时效。",
    "HARBOR-1004",
  );
  await openWorkspace(page);
  await select(page, title);
  const card = facts(page);
  await expect(card).toContainText("运输中，尚未签收");
  await expect(card).not.toContainText(
    /退货|金额|￥|¥|智能手表|赵四|699|演示用户/,
  );
  await expect(page.locator(".answer-text")).toHaveText(run.answer);
  await testInfo.attach("shipping", {
    body: await card.screenshot(),
    contentType: "image/png",
  });
  await card.getByRole("button", { name: "查看查单记录" }).click();
  const source = page
    .locator(".tool-list summary")
    .filter({ hasText: "lookup_order" });
  await expect(source).toBeFocused();
  await expect(page.locator(".tool-list details[open]")).toHaveCount(0);
  await source.click();
  await expect(page.locator(".tool-list details[open]")).toContainText(
    "CALL · bootstrap_order",
  );
  await page.getByRole("button", { name: "处理方案", exact: true }).click();

  await page.getByRole("button", { name: "补充 / 修改" }).click();
  const edit = page.getByRole("dialog", { name: "补充与修改工单" });
  await edit.getByLabel("关联订单").selectOption("HARBOR-1002");
  await edit.getByRole("button", { name: "保存修改" }).click();
  await expect(page.locator(".detail-facts")).toContainText("HARBOR-1002");
  await expect(card).toHaveCount(0);
  const next = await rerun(page);
  await expect(card).toContainText("已签收 3 天");
  await expect(card).not.toContainText(/运输中|退货|金额|￥|¥|李二|音箱/);
  await page.getByLabel("历史运行").selectOption(run.id);
  await expect(page.locator(".answer-text")).toHaveText(run.answer);
  await expect(card).toHaveCount(0);
  await page.getByLabel("历史运行").selectOption(next.id);
  await expect(card).toContainText("已签收 3 天");
  await page.getByRole("button", { name: "人工结案" }).click();
  const close = page.getByRole("dialog", { name: "人工结案" });
  await close.getByLabel("处理说明").fill("已告知客户查询时的物流状态。");
  await close.getByRole("button", { name: "确认结案" }).click();
  await expect(page.locator(".detail-kicker .badge")).toHaveText("已完成");
  await expect(card).toHaveCount(0);
});

test("本单额度取查单时快照，独立审批后重查可见部分退款，原答复不变", async ({
  page,
  request,
}, testInfo) => {
  const subject = "本单退款条件咨询";
  const { run } = await seed(request, subject, inquiry, "HARBOR-1001");
  const refund = await seed(
    request,
    "单独的部分退款申请",
    "我申请部分退款 39.90 元，请按这个金额提交主管审核。",
    "HARBOR-1001",
  );
  expect(refund.run.proposal?.amountCents).toBe(3990);
  await openWorkspace(page);
  await select(page, "单独的部分退款申请");
  await expect(facts(page)).toHaveCount(0);
  await select(page, subject);
  const card = facts(page);
  await expect(card.locator("dd")).toHaveText([
    "¥299.00",
    "¥0.00",
    "¥299.00",
    "¥299.00",
  ]);
  await expect(card).toContainText("退货标记允许");
  await expect(card.locator("time")).toHaveAttribute(
    "datetime",
    run.toolCalls!.find((c) => c.name === "lookup_order")!.completedAt!,
  );

  const approved = await request.post(
    `/api/approvals/${refund.run.approvalId}/decision`,
    {
      headers: await authorize(request, "reviewer@harbor.demo"),
      data: {
        decision: "approve",
        reason: "核对部分退款申请及订单",
        idempotencyKey: "order-facts-partial",
      },
    },
  );
  expect(approved.status()).toBe(200);
  expect((await approved.json()).refund.amountCents).toBe(3990);
  await page.getByRole("button", { name: "刷新数据" }).click();
  await expect(card.locator("dd").last()).toHaveText("¥299.00");
  const next = await rerun(page);
  await expect(card.locator("dd")).toHaveText([
    "¥299.00",
    "¥39.90",
    "¥259.10",
    "¥259.10",
  ]);
  await expect(card).not.toContainText(/500|到账|已创建|张一|耳机|演示用户/);
  await expect(card).toContainText("仅供人工核对");
  await expect(page.locator(".answer-text")).toHaveText(next.answer);
  for (const [width, height, label] of [
    [1440, 1000, "desktop"],
    [390, 844, "phone"],
  ] as const) {
    await page.setViewportSize({ width, height });
    await expect(card).toBeVisible();
    expect(await card.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(
      true,
    );
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
    await testInfo.attach(`refund-${label}`, {
      body: await card.screenshot(),
      contentType: "image/png",
    });
  }
});

test("已过退货期与未签收均显示零上限，未关联订单和发票咨询不展示卡片", async ({
  page,
  request,
}, testInfo) => {
  const expired = await seed(request, "超期退款咨询", inquiry, "HARBOR-1003");
  await seed(request, "途中退款咨询", inquiry, "HARBOR-1004");
  await seed(request, "未关联退款咨询", inquiry, null);
  await seed(
    request,
    "发票凭证咨询",
    "已支付的订单如何补开发票？",
    "HARBOR-1002",
  );
  await openWorkspace(page);
  const card = facts(page);
  await select(page, "超期退款咨询");
  await expect(page.locator(".answer-text")).toHaveText(expired.run.answer);
  await expect(card).toContainText("已签收 45 天");
  await expect(card).toContainText("退货标记不允许");
  await expect(card).toContainText("超出 30 天退货期");
  await expect(card.locator("dd")).toHaveText([
    "¥499.00",
    "¥0.00",
    "¥499.00",
    "¥0.00",
  ]);
  await testInfo.attach("expired", {
    body: await card.screenshot(),
    contentType: "image/png",
  });
  await select(page, "途中退款咨询");
  await expect(card).toContainText("运输中，尚未签收");
  await expect(card.locator("dd")).toHaveText([
    "¥699.00",
    "¥0.00",
    "¥699.00",
    "¥0.00",
  ]);
  for (const subject of ["未关联退款咨询", "发票凭证咨询"]) {
    await select(page, subject);
    await expect(page.locator(".proposal-card.reply")).toBeVisible();
    await expect(card).toHaveCount(0);
  }
});

// A fault injection test on copies of a real demo run. No model, writable
// endpoints or policy/ledger mutations are used to simulate bad responses.
test("同单二次读取取最新的受限额度，残缺、越界或错配轨迹不显示", async ({
  request,
}) => {
  const { run, url, headers } = await seed(
    request,
    "查询退货资格",
    inquiry,
    "HARBOR-1002",
  );
  const { ticket }: { ticket: Ticket } = await (
    await request.get(url, { headers })
  ).json();
  const { items }: { items: Knowledge[] } = await (
    await request.get("/api/knowledge", { headers })
  ).json();
  const derive = (candidate: Run, current = ticket, docs = items) =>
    orderFacts(ticket, current, candidate, docs);
  expect(derive(run)).toMatchObject({
    paid: 15900,
    remaining: 15900,
    ceiling: 15900,
  });

  // Synthesize the protocol of a provider re-query after the budget dropped.
  // The old bootstrap lookup is still valid, but may not be used as fallback.
  const model = structuredClone(run);
  model.provider = "openai-compatible";
  model.responseSource = "server_refund_summary";
  const calls = model.toolCalls!;
  const submit = calls.at(-1)!;
  Object.assign(submit, { id: "submit", source: "model", round: 2 });
  const check = structuredClone(calls.find((c) => c.name === "lookup_order")!);
  Object.assign(check, {
    id: "recheck",
    source: "model",
    round: 1,
    startedAt: submit.startedAt,
    completedAt: submit.startedAt,
  });
  calls.splice(-1, 0, check);
  Object.assign(model.metrics!, { toolCalls: calls.length, providerCalls: 2 });
  Object.assign(check.output as object, { maxRefundCents: 1275 });
  Object.assign(model.steps.at(-1)!.input as object, { maxRefundCents: 1275 });
  expect(derive(model)).toMatchObject({
    callId: "recheck",
    remaining: 15900,
    ceiling: 1275,
  });

  for (const changed of [
    { id: "other" },
    { status: "resolved" },
    { orderId: "HARBOR-1001" },
    { version: ticket.version + 1 },
    { latestRunId: "old" },
  ]) {
    expect(derive(model, { ...ticket, ...changed })).toBeUndefined();
  }
  const published = structuredClone(items);
  published.find((item) => item.category === "refund")!.version++;
  expect(derive(model, ticket, published)).toBeUndefined();

  const dirty: Record<string, (r: Run) => void> = {
    failed: (r) => (r.status = "failed"),
    pending: (r) => (r.approvalId = "new"),
    historical: (r) => (r.ticketVersion = 0),
    wrongTicket: (r) => (r.ticketId = "unrelated"),
    unsafeReply: (r) => (r.proposal!.amountCents = 100),
    abstain: (r) => (r.proposal!.action = "abstain"),
    noPolicy: (r) => (r.proposal!.citations = []),
    brokenReference: (r) => r.proposal!.citations.push("unknown"),
    mixedReference: (r) => (r.evidence[0].category = "shipping"),
    editedPolicy: (r) => (r.evidence[0].text = "changed"),
    missingLookup: (r) => (r.toolCalls = []),
    invalidSource: (r) => (r.toolCalls!.at(-2)!.source = "demo"),
    invalidRound: (r) => (r.toolCalls!.at(-2)!.round = 0),
    failedLast: (r) => (r.toolCalls!.at(-2)!.status = "failed"),
    duplicate: (r) => (r.toolCalls!.at(-2)!.id = "bootstrap_order"),
    wrongOrder: (r) =>
      (r.toolCalls!.at(-2)!.arguments = { orderId: "HARBOR-1001" }),
    emptyResult: (r) => (r.toolCalls!.at(-2)!.output = null),
    staleTime: (r) => (r.toolCalls!.at(-2)!.completedAt = r.createdAt),
    wrongTime: (r) => (r.completedAt = "yesterday"),
  };
  for (const [name, mutate] of Object.entries(dirty)) {
    const invalid = structuredClone(model);
    mutate(invalid);
    expect(derive(invalid), name).toBeUndefined();
  }
  for (const changed of [
    { id: "HARBOR-1004" },
    { status: "unknown" },
    { deliveryDays: 31 },
    { deliveredAt: null },
    { refundedCents: true },
    { refundedCents: 15901 },
    { amountCents: "15900" },
    { returnEligible: false },
    { returnEligible: "true" },
  ]) {
    const invalid = structuredClone(model);
    const result = invalid.toolCalls!.at(-2)!.output as { order: object };
    Object.assign(result.order, changed);
    expect(derive(invalid), JSON.stringify(changed)).toBeUndefined();
  }
  for (const amount of [null, -1, true, "1275", 1.5, 15901, 50001]) {
    const invalid = structuredClone(model);
    const result = invalid.toolCalls!.at(-2)!.output as {
      order: { amountCents: number };
      maxRefundCents: unknown;
    };
    if (amount === 50001) result.order.amountCents = 60000;
    result.maxRefundCents = amount;
    Object.assign(invalid.steps.at(-1)!.input as object, {
      maxRefundCents: amount,
    });
    expect(derive(invalid), String(amount)).toBeUndefined();
  }
});
